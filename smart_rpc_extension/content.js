(() => {
  if (window.__smartRpcBridgeInjected) return;
  window.__smartRpcBridgeInjected = true;

  const BRIDGE_PORT = 6465;
  const BRIDGE_URL = `http://127.0.0.1:${BRIDGE_PORT}/browser-update`;
  const HEARTBEAT_MS = 10000;
  const IS_TOP = window.top === window.self;

  let lastUrl = window.location.href;
  let lastTitle = document.title;
  let wasPlayingInFrame = false;
  let sendTimer = null;

  function toAbsHttpUrl(raw) {
    if (!raw || typeof raw !== "string") return "";
    const trimmed = raw.trim();
    if (!trimmed || trimmed.startsWith("data:") || trimmed.startsWith("blob:")) return "";
    try {
      const resolved = new URL(trimmed, window.location.href).href;
      return /^https?:\/\//i.test(resolved) ? resolved : "";
    } catch (_) {
      return "";
    }
  }

  function isLikelyIcon(url) {
    if (!url) return true;
    const low = url.toLowerCase();
    return low.includes("favicon") || /\.ico(\?|$)/i.test(low) || /\.svg(\?|$)/i.test(low);
  }

  function getFaviconUrl() {
    if (!IS_TOP) return "";
    try {
      const links = Array.from(
        document.querySelectorAll("link[rel~='icon'], link[rel~='apple-touch-icon'], link[rel='shortcut icon']")
      );
      let bestUrl = "";
      let bestScore = -1;
      for (const el of links) {
        const href = toAbsHttpUrl(el && el.href ? String(el.href) : "");
        if (!href) continue;
        const lowUrl = href.toLowerCase();
        const rel = String(el.getAttribute("rel") || "").toLowerCase();
        const type = String(el.getAttribute("type") || "").toLowerCase();
        let score = 0;

        // Strongly prefer Discord-compatible raster PNG/WebP over ICO/SVG
        if (/\.png(\?|$)/i.test(lowUrl) || type === "image/png") score += 200;
        else if (/\.webp(\?|$)/i.test(lowUrl) || type === "image/webp") score += 160;
        else if (/\.jpe?g(\?|$)/i.test(lowUrl) || type === "image/jpeg") score += 140;
        else if (/\.svg(\?|$)/i.test(lowUrl) || type.includes("svg")) score -= 200;
        else if (/\.ico(\?|$)/i.test(lowUrl) || type.includes("icon")) score -= 50;

        if (rel.includes("apple-touch-icon")) score += 80;
        if (href.length <= 256) score += 20;

        const sizes = String(el.getAttribute("sizes") || "");
        const sizeMatch = sizes.match(/(\d+)x(\d+)/i);
        if (sizeMatch) {
          score += Math.min(Number(sizeMatch[1]) || 0, 256) / 4;
        }

        if (score > bestScore) {
          bestScore = score;
          bestUrl = href;
        }
      }
      if (bestUrl) return bestUrl;
    } catch (_) {}
    return "";
  }

  function getSiteName() {
    if (!IS_TOP) return "";
    try {
      const og = document.querySelector("meta[property='og:site_name'], meta[name='application-name']");
      if (og && og.content) {
        return String(og.content).trim();
      }
    } catch (_) {}
    return "";
  }

  function getYouTubeThumb() {
    try {
      const u = window.location.href;
      const m = u.match(/(?:youtube\.com\/(?:watch\?.*v=|shorts\/|live\/|embed\/)|youtu\.be\/)([a-zA-Z0-9_-]{11})/);
      if (m && m[1]) {
        return `https://i.ytimg.com/vi/${m[1]}/hqdefault.jpg`;
      }
    } catch (_) {}
    return "";
  }

  function getMediaSessionThumbnail() {
    try {
      const artwork = navigator.mediaSession && navigator.mediaSession.metadata && navigator.mediaSession.metadata.artwork;
      if (!Array.isArray(artwork) || !artwork.length) return "";
      let bestUrl = "";
      let bestArea = -1;
      for (const item of artwork) {
        const abs = toAbsHttpUrl(item && item.src);
        if (!abs || isLikelyIcon(abs)) continue;
        let area = 0;
        if (item && typeof item.sizes === "string") {
          const m = item.sizes.match(/(\d+)x(\d+)/i);
          if (m) area = Number(m[1]) * Number(m[2]);
        }
        if (area >= bestArea) {
          bestArea = area;
          bestUrl = abs;
        }
      }
      return bestUrl;
    } catch (_) {
      return "";
    }
  }

  function extractJsonLdImage(node) {
    if (!node) return "";
    if (typeof node === "string") {
      const abs = toAbsHttpUrl(node);
      return abs && !isLikelyIcon(abs) ? abs : "";
    }
    if (Array.isArray(node)) {
      for (const item of node) {
        const found = extractJsonLdImage(item);
        if (found) return found;
      }
      return "";
    }
    if (typeof node === "object") {
      for (const key of ["thumbnailUrl", "image", "contentUrl"]) {
        if (node[key]) {
          const found = extractJsonLdImage(node[key]);
          if (found) return found;
        }
      }
      if (node.url) {
        const abs = toAbsHttpUrl(node.url);
        if (abs && !isLikelyIcon(abs)) return abs;
      }
    }
    return "";
  }

  function getJsonLdThumbnail() {
    try {
      const scripts = document.querySelectorAll("script[type='application/ld+json']");
      for (const s of scripts) {
        const raw = (s.textContent || "").trim();
        if (!raw) continue;
        try {
          const parsed = JSON.parse(raw);
          const found = extractJsonLdImage(parsed);
          if (found) return found;
        } catch (_) {}
      }
    } catch (_) {}
    return "";
  }

  function getMetaThumbnail() {
    try {
      const selectors = [
        "meta[property='og:image']",
        "meta[property='og:image:secure_url']",
        "meta[name='twitter:image']",
        "meta[name='twitter:image:src']",
        "link[rel='image_src']"
      ];
      for (const sel of selectors) {
        const el = document.querySelector(sel);
        const val = el && (el.content || el.href);
        const abs = toAbsHttpUrl(val);
        if (abs && !isLikelyIcon(abs)) return abs;
      }
    } catch (_) {}
    return "";
  }

  function inspectVideos() {
    try {
      const videos = Array.from(document.querySelectorAll("video"));
      let activeVideo = null;
      for (const v of videos) {
        if (!v.paused && !v.ended && v.readyState > 2) {
          activeVideo = v;
          break;
        }
      }
      if (!activeVideo) {
        return { is_playing: false, currentTime: null, duration: null, poster: "" };
      }
      const cur = Number.isFinite(activeVideo.currentTime) ? activeVideo.currentTime : null;
      const dur =
        Number.isFinite(activeVideo.duration) && activeVideo.duration > 0
          ? activeVideo.duration
          : null;
      const poster = toAbsHttpUrl(activeVideo.poster || "");
      return {
        is_playing: true,
        currentTime: cur,
        duration: dur,
        poster
      };
    } catch (_) {
      return { is_playing: false, currentTime: null, duration: null, poster: "" };
    }
  }

  function resolveThumbnailUrl(video) {
    return (
      getYouTubeThumb() ||
      getMediaSessionThumbnail() ||
      (video && video.poster && !isLikelyIcon(video.poster) ? video.poster : "") ||
      getMetaThumbnail() ||
      getJsonLdThumbnail() ||
      ""
    );
  }

  function buildPayload() {
    const video = inspectVideos();
    return {
      is_top_frame: IS_TOP,
      title: String(document.title || "").trim(),
      url: String(window.location.href || ""),
      domain: String(window.location.hostname || ""),
      site_name: getSiteName(),
      favicon_url: getFaviconUrl(),
      thumbnail_url: resolveThumbnailUrl(video),
      is_playing: Boolean(video.is_playing),
      currentTime: video.currentTime,
      duration: video.duration,
      ts: Date.now()
    };
  }

  function dispatchPayload(payload) {
    try {
      if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.sendMessage) {
        chrome.runtime.sendMessage({ type: "SMARTRPC_BROWSER_STATE", payload }, () => {
          void chrome.runtime.lastError;
        });
        return;
      }
    } catch (_) {}

    try {
      fetch(BRIDGE_URL, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        keepalive: true
      }).catch(() => {});
    } catch (_) {}
  }

  function sendUpdate(force = false, fromVideoEvent = false) {
    const payload = buildPayload();
    if (!force && document.hidden && !payload.is_playing) return;

    if (!IS_TOP) {
      if (payload.is_playing) {
        wasPlayingInFrame = true;
        dispatchPayload(payload);
      } else if (fromVideoEvent && wasPlayingInFrame) {
        wasPlayingInFrame = false;
        dispatchPayload(payload);
      }
      return;
    }

    wasPlayingInFrame = payload.is_playing;
    dispatchPayload(payload);
  }

  function scheduleUpdate(delayMs = 80, force = false, fromVideoEvent = false) {
    if (sendTimer) clearTimeout(sendTimer);
    sendTimer = setTimeout(() => {
      sendTimer = null;
      sendUpdate(force, fromVideoEvent);
    }, delayMs);
  }

  for (const evtName of ["play", "playing", "pause", "ended", "seeked", "loadedmetadata"]) {
    document.addEventListener(
      evtName,
      (e) => {
        if (e && e.target && e.target.tagName === "VIDEO") {
          scheduleUpdate(60, evtName === "pause" || evtName === "ended", true);
        }
      },
      true
    );
  }

  if (IS_TOP) {
    window.addEventListener("focus", () => scheduleUpdate(50));
    window.addEventListener("popstate", () => scheduleUpdate(120));
    window.addEventListener("hashchange", () => scheduleUpdate(120));
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) scheduleUpdate(50);
    });

    try {
      const titleEl = document.querySelector("title") || document.head || document.documentElement;
      if (titleEl) {
        const obs = new MutationObserver(() => {
          if (document.title !== lastTitle || window.location.href !== lastUrl) {
            lastTitle = document.title;
            lastUrl = window.location.href;
            scheduleUpdate(100);
          }
        });
        obs.observe(titleEl, { subtree: true, childList: true, characterData: true });
      }
    } catch (_) {}

    setInterval(() => {
      if (document.hidden) return;
      if (window.location.href !== lastUrl || document.title !== lastTitle) {
        lastTitle = document.title;
        lastUrl = window.location.href;
        scheduleUpdate(80);
      }
    }, 1000);
  }

  setInterval(() => {
    sendUpdate(false, false);
  }, HEARTBEAT_MS);

  if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.onMessage) {
    chrome.runtime.onMessage.addListener((msg) => {
      if (msg && msg.type === "SMARTRPC_COLLECT") {
        if (IS_TOP) {
          sendUpdate(true, false);
        } else {
          scheduleUpdate(60, true, false);
        }
      }
    });
  }

  if (IS_TOP && !document.hidden) {
    sendUpdate(false, false);
  }
})();
