const BRIDGE_PORT = 6465;
const BRIDGE_URL = `http://127.0.0.1:${BRIDGE_PORT}/browser-update`;

// Remember latest top-frame thumbnail/site_name per tab so iframe video updates preserve them
const topTabMeta = new Map();

function postToBridge(payload) {
  try {
    fetch(BRIDGE_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    }).catch(() => {});
  } catch (_) {}
}

function getHostname(urlStr) {
  try {
    return new URL(urlStr).hostname || "";
  } catch (_) {
    return "";
  }
}

function postTabFallback(tab) {
  if (!tab || !tab.url || !/^https?:\/\//i.test(tab.url)) return;
  const cached = topTabMeta.get(tab.id) || {};
  postToBridge({
    title: String(tab.title || "").trim(),
    url: tab.url,
    domain: getHostname(tab.url),
    site_name: cached.site_name || "",
    favicon_url: String(tab.favIconUrl || cached.favicon_url || ""),
    thumbnail_url: cached.thumbnail_url || "",
    is_playing: false,
    currentTime: null,
    duration: null,
    ts: Date.now()
  });
}

chrome.runtime.onMessage.addListener((msg, sender) => {
  if (!msg || msg.type !== "SMARTRPC_BROWSER_STATE" || !msg.payload) return;
  const tab = sender && sender.tab;
  if (tab && !tab.active) return;

  const p = msg.payload;
  const isTop = p.is_top_frame !== false;
  if (tab && isTop) {
    topTabMeta.set(tab.id, {
      site_name: p.site_name || "",
      favicon_url: p.favicon_url || tab.favIconUrl || "",
      thumbnail_url: p.thumbnail_url || ""
    });
  }

  let outgoing;
  if (isTop) {
    outgoing = {
      title: p.title || (tab && tab.title) || "",
      url: p.url || (tab && tab.url) || "",
      domain: p.domain || getHostname((tab && tab.url) || ""),
      site_name: p.site_name || "",
      favicon_url: p.favicon_url || (tab && tab.favIconUrl) || "",
      thumbnail_url: p.thumbnail_url || "",
      is_playing: Boolean(p.is_playing),
      currentTime: p.currentTime,
      duration: p.duration,
      ts: p.ts || Date.now()
    };
  } else {
    // Subframe video player: merge video status & poster with the authoritative parent tab
    const cached = (tab && topTabMeta.get(tab.id)) || {};
    const topUrl = (tab && tab.url) || p.url || "";
    outgoing = {
      title: (tab && tab.title) || p.title || "",
      url: topUrl,
      domain: getHostname(topUrl) || p.domain || "",
      site_name: cached.site_name || "",
      favicon_url: (tab && tab.favIconUrl) || cached.favicon_url || "",
      thumbnail_url: p.thumbnail_url || cached.thumbnail_url || "",
      is_playing: Boolean(p.is_playing),
      currentTime: p.currentTime,
      duration: p.duration,
      ts: p.ts || Date.now()
    };
  }

  if (outgoing.url && /^https?:\/\//i.test(outgoing.url)) {
    postToBridge(outgoing);
  }
});

async function notifyActiveTab(tabId) {
  if (!tabId) return;
  try {
    const tab = await chrome.tabs.get(tabId);
    if (!tab || !tab.active || !tab.url || !/^https?:\/\//i.test(tab.url)) return;

    try {
      await chrome.tabs.sendMessage(tabId, { type: "SMARTRPC_COLLECT" });
    } catch (_) {
      try {
        await chrome.scripting.executeScript({
          target: { tabId, allFrames: true },
          files: ["content.js"]
        });
      } catch (_) {
        postTabFallback(tab);
      }
    }
  } catch (_) {}
}

chrome.tabs.onRemoved.addListener((tabId) => {
  topTabMeta.delete(tabId);
});

chrome.tabs.onActivated.addListener((activeInfo) => {
  if (activeInfo && activeInfo.tabId) {
    notifyActiveTab(activeInfo.tabId);
  }
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  if (!tab || !tab.active) return;
  if (changeInfo.status === "complete" || changeInfo.title || changeInfo.url || changeInfo.favIconUrl) {
    notifyActiveTab(tabId);
  }
});

chrome.windows.onFocusChanged.addListener((windowId) => {
  if (!windowId || windowId === chrome.windows.WINDOW_ID_NONE) return;
  chrome.tabs.query({ active: true, windowId }, (tabs) => {
    if (chrome.runtime.lastError || !tabs || !tabs.length) return;
    notifyActiveTab(tabs[0].id);
  });
});

function pollFocusedTab() {
  try {
    chrome.tabs.query({ active: true, lastFocusedWindow: true }, (tabs) => {
      if (chrome.runtime.lastError || !tabs || !tabs.length) return;
      notifyActiveTab(tabs[0].id);
    });
  } catch (_) {}
}

if (chrome.alarms) {
  try {
    chrome.alarms.create("smartrpc-keepalive", { periodInMinutes: 0.5 });
    chrome.alarms.onAlarm.addListener((alarm) => {
      if (alarm && alarm.name === "smartrpc-keepalive") {
        pollFocusedTab();
      }
    });
  } catch (_) {}
}
