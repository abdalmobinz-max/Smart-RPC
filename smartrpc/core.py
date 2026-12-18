"""
SmartRPC Core Engine — Activity detection, Sensitive Mode filtering,
Icon resolution, Dual Discord bridge transport (Vesktop Vencord + Named Pipe IPC).
"""

import asyncio
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import json
import logging
import os
import re
import struct
import sys
import tempfile
import threading
import time
from typing import Callable
import urllib.parse
import uuid

import psutil
import pythoncom
import pywintypes
import requests
import uiautomation as auto
import websockets
import win32api
import win32event
import win32file
import win32gui
import win32process
import winerror
from winsdk.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as MediaManager

from smartrpc import APP_NAME, LEGACY_MUTEX_NAME, MUTEX_NAME, VERSION
from smartrpc.browser_bridge import (
    BrowserBridgeServer,
    BrowserBridgeStateStore,
    browser_gsmtc_matches_tab,
    build_browser_rpc_payload,
    is_native_discord_domain,
    normalize_domain,
    validate_discord_image_url,
)
from smartrpc.config import AppConfig
from smartrpc.habitly_bridge import HabitlyTelemetryBridge

logger = logging.getLogger(APP_NAME)

SELFHST_CDN = "https://cdn.jsdelivr.net/gh/selfhst/icons/png"
DASHBOARD_CDN = "https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png"
ICONS8_CDN = "https://img.icons8.com/color/240"
DEFAULT_ICON_URL = f"{SELFHST_CDN}/microsoft-windows.png"
CACHE_VERSION = 8
ICON_CACHE_TTL = 7 * 24 * 3600.0
MAX_IPC_BODY_BYTES = 1024 * 1024
SHOW_EVENT_NAME = "Global\\SmartRPC_ProjectLuna_ShowWindow_Event"

IGNORED_SHELL_EXES = {
    "",
    "shellexperiencehost.exe",
    "searchhost.exe",
    "startmenuexperiencehost.exe",
    "lockapp.exe",
    "taskmgr.exe",
    "snippingtool.exe",
    "screenclippinghost.exe",
    "credentialuibroker.exe",
    "csrss.exe",
    "dwm.exe",
    "conhost.exe",
}

UWP_TITLE_EXE_MAP = {
    "claude": "claude.exe",
    "whatsapp": "whatsapp.exe",
    "spotify": "spotify.exe",
    "telegram": "telegram.exe",
    "notion": "notion.exe",
    "figma": "figma.exe",
    "netflix": "netflix.exe",
    "outlook": "olk.exe",
    "copilot": "copilot.exe",
    "powertoys": "powertoys.exe",
    "chatgpt": "chatgpt.exe",
    "slack": "slack.exe",
    "obsidian": "obsidian.exe",
    "settings": "explorer.exe",
}

EXE_ICON_SLUGS = {
    "claude.exe": ["claude", "claude-light", "anthropic"],
    "chatgpt.exe": ["chatgpt", "openai"],
    "copilot.exe": ["microsoft-copilot"],
    "midjourney.exe": ["midjourney"],
    "runway.exe": ["runway"],
    "antigravity ide.exe": ["google-antigravity", "antigravity", "google-gemini"],
    "antigravity.exe": ["google-antigravity", "antigravity", "google-gemini"],
    "discord.exe": ["discord"],
    "vesktop.exe": ["discord"],
    "javaw.exe": ["minecraft"],
    "minecraft.exe": ["minecraft"],
    "blender.exe": ["blender"],
    "code.exe": ["visual-studio-code"],
    "idea64.exe": ["intellij"],
    "idea.exe": ["intellij"],
    "chrome.exe": ["google-chrome"],
    "msedge.exe": ["microsoft-edge"],
    "brave.exe": ["brave"],
    "firefox.exe": ["firefox"],
    "opera.exe": ["opera"],
    "spotify.exe": ["spotify"],
    "vlc.exe": ["vlc"],
    "obs64.exe": ["obs-studio"],
    "obs32.exe": ["obs-studio"],
    "youtube.exe": ["youtube"],
    "netflix.exe": ["netflix"],
    "twitch.exe": ["twitch"],
    "reddit.exe": ["reddit"],
    "pinterest.exe": ["pinterest"],
    "x.exe": ["x"],
    "instagram.exe": ["instagram"],
    "steam.exe": ["steam"],
    "epicgameslauncher.exe": ["epic-games"],
    "photoshop.exe": ["adobe-photoshop"],
    "lightroom.exe": ["adobe-lightroom"],
    "adobe lightroom classic.exe": ["adobe-lightroom"],
    "lightroom classic.exe": ["adobe-lightroom"],
    "afterfx.exe": ["adobe-after-effects"],
    "adobe premiere pro.exe": ["adobe-premiere-pro"],
    "resolve.exe": ["davinci-resolve"],
    "davinci resolve.exe": ["davinci-resolve"],
    "acrobat.exe": ["adobe-acrobat"],
    "acrord32.exe": ["adobe-acrobat"],
    "fusion360.exe": ["autodesk-fusion-360"],
    "obsidian.exe": ["obsidian"],
    "notion.exe": ["notion"],
    "figma.exe": ["figma"],
    "slack.exe": ["slack"],
    "trello.exe": ["trello"],
    "dropbox.exe": ["dropbox"],
    "zoom.exe": ["zoom"],
    "cpthost.exe": ["zoom"],
    "olk.exe": ["microsoft-outlook"],
    "outlook.exe": ["microsoft-outlook"],
    "winword.exe": ["microsoft-word"],
    "excel.exe": ["microsoft-excel"],
    "powerpnt.exe": ["microsoft-powerpoint"],
    "onenote.exe": ["microsoft-onenote"],
    "office.exe": ["microsoft-office", "microsoft-365"],
    "powertoys.exe": ["microsoft-powertoys"],
    "powertoys.settings.exe": ["microsoft-powertoys"],
    "explorer.exe": ["microsoft-windows"],
    "windowsterminal.exe": ["windows-terminal"],
    "powershell.exe": ["powershell"],
    "pwsh.exe": ["powershell"],
    "cmd.exe": ["windows-terminal"],
    "whatsapp.exe": ["whatsapp"],
    "whatsapp.root.exe": ["whatsapp"],
    "telegram.exe": ["telegram"],
}

PY_LABEL = f"Python {sys.version_info.major}.{sys.version_info.minor}"
EXT_LANG_MAP = {
    ".py": ("python", PY_LABEL),
    ".js": ("javascript", "JavaScript"),
    ".mjs": ("javascript", "JavaScript"),
    ".cjs": ("javascript", "JavaScript"),
    ".ts": ("typescript", "TypeScript"),
    ".tsx": ("react", "TypeScript React"),
    ".jsx": ("react", "React"),
    ".rs": ("rust", "Rust"),
    ".go": ("go", "Go"),
    ".cpp": ("cplusplus", "C++"),
    ".cc": ("cplusplus", "C++"),
    ".c": ("c", "C"),
    ".h": ("c", "C/C++ Header"),
    ".hpp": ("cplusplus", "C++ Header"),
    ".java": ("java", "Java"),
    ".cs": ("csharp", "C#"),
    ".html": ("html5", "HTML"),
    ".css": ("css3", "CSS"),
    ".json": ("json", "JSON"),
    ".md": ("markdown", "Markdown"),
    ".sql": ("postgresql", "SQL"),
    ".sh": ("gnubash", "Shell"),
    ".ps1": ("powershell", "PowerShell"),
}

BROWSERS = {"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "opera.exe"}
BROWSER_GSMTC_TOKENS = ("brave", "chrome", "msedge", "edge", "firefox", "opera", "vivaldi", "chromium")
NATIVE_DISCORD_INTEGRATED_APPS = {
    "spotify.exe",
    "crunchyroll.exe",
    "plex.exe",
    "plexhtpc.exe",
    "netflix.exe",
}
NATIVE_DISCORD_BROWSER_WEB_APPS = {"spotify.exe", "crunchyroll.exe", "plex.exe"}
NATIVE_DISCORD_GSMTC_TOKENS = ("spotify", "crunchyroll", "plex", "netflix")
TERMINALS = {"windowsterminal.exe", "powershell.exe", "pwsh.exe", "cmd.exe"}


def is_browser_gsmtc_source(source_app: str | None) -> bool:
    """Return True if a Windows GSMTC session comes from a web browser."""
    s = (source_app or "").strip().lower()
    if not s or "spotify" in s:
        return False
    return any(tok in s for tok in BROWSER_GSMTC_TOKENS)


def is_spotify_gsmtc_source(source_app: str | None) -> bool:
    """Return True strictly when a Windows GSMTC session originates from Spotify."""
    return "spotify" in (source_app or "").strip().lower()


def is_native_discord_gsmtc_source(source_app: str | None) -> bool:
    """Return True if Windows GSMTC audio comes from an app Discord integrates natively."""
    s = (source_app or "").strip().lower()
    if not s:
        return False
    return any(tok in s for tok in NATIVE_DISCORD_GSMTC_TOKENS)
FALLBACK_ICON_FILENAMES = ("windows-11.png", "microsoft-windows.png")
BLOCKED_ICON_HOSTS = {"qu.ax", "catbox.moe", "0x0.st", "litterbox.catbox.moe"}

BROWSER_SUFFIX_RE = re.compile(
    r"\s*-\s*(?:(?:Work|Personal|Profile\s*\d+)\s*-\s*)?(?:Google Chrome|Microsoft\s*Edge|Brave|Mozilla Firefox|Opera)(?:\s*-\s*Profile\s*\d+)?$",
    re.IGNORECASE,
)
YOUTUBE_ID_RE = re.compile(r"(?:v=|youtu\.be/|shorts/|live/)([a-zA-Z0-9_-]{11})")
CLI_SPINNER_RE = re.compile(r"^[\s✳⠐⠂⠄⠁⠃⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏•●\-\*]+")
URL_BAR_NAMES = (
    "Address and search bar",
    "Search with Google or enter address",
    "Address",
)


def terminate_older_smartrpc_processes(only_different_exe: bool = True) -> int:
    """Gracefully stop older SmartRPC processes so Discord IPC & install files are released."""
    terminated = 0
    my_pid = os.getpid()
    my_exe = os.path.normcase(os.path.abspath(sys.executable)) if getattr(sys, "frozen", False) else ""
    procs = []
    for proc in psutil.process_iter(["pid", "name", "exe"]):
        try:
            pid = proc.info.get("pid")
            name = (proc.info.get("name") or "").lower()
            exe_path = proc.info.get("exe") or ""
            if not pid or pid == my_pid:
                continue
            if not name.startswith("smartrpc"):
                continue
            if only_different_exe and my_exe and exe_path:
                if os.path.normcase(os.path.abspath(exe_path)) == my_exe:
                    continue
            proc.terminate()
            procs.append(proc)
            terminated += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            continue

    if procs:
        _, alive = psutil.wait_procs(procs, timeout=3.0)
        for proc in alive:
            try:
                proc.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                pass
    return terminated


class SingleInstanceMutex:
    """Windows named mutex guard to prevent duplicate RPC instances."""

    def __init__(self, name: str = MUTEX_NAME):
        self.name = name
        self.handle = None

    def acquire(self) -> bool:
        try:
            # If an older v1.0.x instance holds the legacy mutex, terminate it first
            legacy = win32event.CreateMutex(None, False, LEGACY_MUTEX_NAME)
            legacy_exists = win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS
            if legacy:
                win32api.CloseHandle(legacy)
            if legacy_exists:
                terminate_older_smartrpc_processes(only_different_exe=False)

            self.handle = win32event.CreateMutex(None, False, self.name)
            if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
                # If a different SmartRPC binary holds the mutex, replace it so the newer build takes over
                if terminate_older_smartrpc_processes(only_different_exe=True) > 0:
                    self.release()
                    self.handle = win32event.CreateMutex(None, False, self.name)
                    if win32api.GetLastError() != winerror.ERROR_ALREADY_EXISTS:
                        return True
                self.release()
                return False
            return True
        except Exception as exc:
            logger.debug("Mutex check skipped: %s", exc)
            return True

    def release(self) -> None:
        if self.handle is not None:
            try:
                win32api.CloseHandle(self.handle)
            except Exception:
                pass
            self.handle = None


def signal_existing_instance() -> bool:
    """Signal an already-running SmartRPC GUI instance to show its window."""
    try:
        ev = win32event.OpenEvent(win32event.EVENT_MODIFY_STATE, False, SHOW_EVENT_NAME)
        win32event.SetEvent(ev)
        win32api.CloseHandle(ev)
        return True
    except Exception:
        return False


class TTLCache:
    """Thread-safe bounded LRU cache with per-entry TTL expiration."""

    def __init__(self, max_size: int = 256, ttl: float = 600.0):
        self.max_size = max(1, max_size)
        self.ttl = ttl
        self._data: OrderedDict[object, tuple[object, float]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: object, default: object = None) -> tuple[bool, object]:
        now = time.monotonic()
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return False, default
            value, ts = entry
            if (now - ts) >= self.ttl:
                del self._data[key]
                return False, default
            self._data.move_to_end(key)
            return True, value

    def set(self, key: object, value: object) -> None:
        now = time.monotonic()
        with self._lock:
            self._data[key] = (value, now)
            self._data.move_to_end(key)
            while len(self._data) > self.max_size:
                self._data.popitem(last=False)

    def delete(self, key: object) -> None:
        with self._lock:
            self._data.pop(key, None)


class HttpPool:
    """Manages thread-local requests.Session instances cleanly."""

    def __init__(self):
        self._local = threading.local()
        self._sessions: list[requests.Session] = []
        self._lock = threading.Lock()

    def get_session(self) -> requests.Session:
        sess = getattr(self._local, "session", None)
        if sess is None:
            sess = requests.Session()
            sess.headers.update({"User-Agent": f"{APP_NAME}/{VERSION}"})
            self._local.session = sess
            with self._lock:
                self._sessions.append(sess)
        return sess

    def close_all(self) -> None:
        with self._lock:
            for sess in self._sessions:
                try:
                    sess.close()
                except Exception:
                    pass
            self._sessions.clear()


def _init_com_sta_thread() -> None:
    pythoncom.CoInitialize()


def _strip_zw(text: str | None) -> str:
    return (text or "").replace("\u200b", "").replace("\ufeff", "")


def fit_rpc_text(text: str | None, fallback: str = "Active", max_len: int = 128) -> str:
    cleaned = _strip_zw(text).strip()
    if len(cleaned) < 2:
        cleaned = fallback if len(fallback) >= 2 else "Active"
    if len(cleaned) > max_len:
        return cleaned[: max_len - 1].rstrip() + "…"
    return cleaned


def _is_bad_cached_icon(url: str) -> bool:
    if not isinstance(url, str) or not url.startswith("https://"):
        return True
    lower = url.lower()
    if any(lower.endswith(f"/{fn}") or lower.endswith(fn) for fn in FALLBACK_ICON_FILENAMES):
        return True
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
        if any(host == h or host.endswith(f".{h}") for h in BLOCKED_ICON_HOSTS):
            return True
    except Exception:
        return True
    return False


class IconResolver:
    """Resolves application icons with TTL-stamped anti-poisoning cache and MIME validation."""

    def __init__(self, cache_file: str, http_pool: HttpPool):
        self.cache_file = cache_file
        self.http_pool = http_pool
        self._lock = threading.Lock()
        self._miss_cache = TTLCache(max_size=256, ttl=600.0)
        self._image_bytes_cache = TTLCache(max_size=128, ttl=3600.0)
        self._cache = self._load()

    def _load(self) -> dict:
        if os.path.exists(self.cache_file):
            try:
                with open(self.cache_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict) and data.get("_version") == CACHE_VERSION:
                    now = time.time()
                    cleaned: dict = {"_version": CACHE_VERSION}
                    for k, v in data.items():
                        if k.startswith("_"):
                            continue
                        if isinstance(v, dict):
                            url = v.get("url", "")
                            ts = float(v.get("ts", 0.0))
                            if not _is_bad_cached_icon(url) and (now - ts) < ICON_CACHE_TTL:
                                cleaned[k] = {"url": url, "ts": ts}
                    if len(cleaned) != len(data):
                        self._save(cleaned)
                    return cleaned
            except Exception as exc:
                logger.debug("Icon cache load failed: %s", exc)
        return {"_version": CACHE_VERSION}

    def _save(self, cache: dict) -> None:
        with self._lock:
            try:
                snapshot = dict(cache)
                snapshot["_version"] = CACHE_VERSION
                cache_dir = os.path.dirname(os.path.abspath(self.cache_file)) or "."
                os.makedirs(cache_dir, exist_ok=True)
                fd, tmp_path = tempfile.mkstemp(prefix=".vicon_cache_", suffix=".tmp", dir=cache_dir)
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as f:
                        json.dump(snapshot, f, indent=2)
                    os.replace(tmp_path, self.cache_file)
                except Exception:
                    if os.path.exists(tmp_path):
                        os.unlink(tmp_path)
                    raise
            except Exception as exc:
                logger.debug("Icon cache save failed: %s", exc)

    @staticmethod
    def verify_png_url(sess: requests.Session, url: str) -> bool:
        if _is_bad_cached_icon(url):
            return False
        try:
            res = sess.head(url, timeout=2.0, allow_redirects=True)
            if res.status_code != 200:
                return False
            ctype = (res.headers.get("Content-Type") or "").lower()
            return ("image/png" in ctype) or ("image/" in ctype) or (ctype == "")
        except Exception:
            return False

    def _resolve_sync(self, exe: str) -> str:
        if not exe:
            return DEFAULT_ICON_URL

        exe_lower = exe.lower()
        now_wall = time.time()
        evicted = False
        with self._lock:
            entry = self._cache.get(exe_lower)
            if isinstance(entry, dict):
                url = entry.get("url", "")
                ts = float(entry.get("ts", 0.0))
                if not _is_bad_cached_icon(url) and (now_wall - ts) < ICON_CACHE_TTL:
                    return url
                del self._cache[exe_lower]
                evicted = True
        if evicted:
            self._save(self._cache)

        hit, _ = self._miss_cache.get(exe_lower)
        if hit:
            return DEFAULT_ICON_URL

        default_slug = exe_lower.replace(".exe", "").replace(" ", "-").replace("_", "-")
        slugs = EXE_ICON_SLUGS.get(exe_lower, [default_slug])
        sess = self.http_pool.get_session()

        for slug in slugs:
            for base in (SELFHST_CDN, DASHBOARD_CDN, ICONS8_CDN):
                url = f"{base}/{slug}.png"
                if self.verify_png_url(sess, url):
                    self._miss_cache.delete(exe_lower)
                    with self._lock:
                        self._cache[exe_lower] = {"url": url, "ts": now_wall}
                    self._save(self._cache)
                    return url

        self._miss_cache.set(exe_lower, True)
        return DEFAULT_ICON_URL

    async def get_icon(self, exe: str) -> str:
        if not exe:
            return DEFAULT_ICON_URL
        exe_lower = exe.lower()
        now_wall = time.time()
        with self._lock:
            entry = self._cache.get(exe_lower)
        if isinstance(entry, dict):
            url = entry.get("url", "")
            ts = float(entry.get("ts", 0.0))
            if not _is_bad_cached_icon(url) and (now_wall - ts) < ICON_CACHE_TTL:
                return url
        hit, _ = self._miss_cache.get(exe_lower)
        if hit:
            return DEFAULT_ICON_URL
        return await asyncio.to_thread(self._resolve_sync, exe_lower)

    def fetch_image_bytes_sync(self, url: str) -> bytes | None:
        if not url or not url.startswith("https://"):
            return None
        hit, cached = self._image_bytes_cache.get(url)
        if hit:
            return cached if isinstance(cached, bytes) and len(cached) > 0 else None
        try:
            res = self.http_pool.get_session().get(url, timeout=3.0)
            if res.status_code == 200 and res.content:
                self._image_bytes_cache.set(url, res.content)
                return res.content
        except Exception:
            pass
        self._image_bytes_cache.set(url, b"")
        return None


def _is_ws_open(ws) -> bool:
    if ws is None:
        return False
    closed = getattr(ws, "closed", None)
    if closed is not None:
        return not closed
    state = getattr(ws, "state", None)
    if state is not None:
        return getattr(state, "name", "") == "OPEN"
    return True


class VesktopVencordBridge:
    """Chrome DevTools Protocol bridge for Vesktop + Vencord."""

    def __init__(self, client_ids: dict[str, str], http_pool: HttpPool, port: int = 9222):
        self.client_ids = client_ids
        self.http_pool = http_pool
        self.port = port
        self.ws = None
        self.msg_id = 0
        self.last_probe_ts = 0.0

    @property
    def is_connected(self) -> bool:
        return _is_ws_open(self.ws)

    async def connect(self) -> bool:
        now = time.monotonic()
        if now - self.last_probe_ts < 30.0:
            return False
        self.last_probe_ts = now

        await self.close()
        try:
            def _fetch_targets():
                return self.http_pool.get_session().get(
                    f"http://127.0.0.1:{self.port}/json", timeout=0.6
                ).json()

            targets = await asyncio.to_thread(_fetch_targets)
            page = next(
                (t for t in targets if t.get("type") == "page" and "discord.com" in t.get("url", "")),
                None,
            )
            if not page or not page.get("webSocketDebuggerUrl"):
                return False
            self.ws = await websockets.connect(page["webSocketDebuggerUrl"], open_timeout=1.5)
            return True
        except Exception:
            self.ws = None
            return False

    async def _eval_js(self, js: str) -> bool:
        if not self.is_connected:
            return False
        self.msg_id += 1
        req = {
            "id": self.msg_id,
            "method": "Runtime.evaluate",
            "params": {"expression": js, "awaitPromise": True, "returnByValue": True},
        }
        try:
            await self.ws.send(json.dumps(req))
            raw_res = await asyncio.wait_for(self.ws.recv(), timeout=2.0)
            res = json.loads(raw_res)
            val = res.get("result", {}).get("result", {}).get("value")
            if val == "ok":
                return True
            await self.close()
            return False
        except Exception:
            await self.close()
            return False

    async def set_activity(self, data: dict, start_ts: int) -> bool:
        if not self.is_connected:
            if not await self.connect():
                return False

        app_id = json.dumps(self.client_ids[data["profile"]])
        name = json.dumps(fit_rpc_text(data["app_name"], "Desktop"))
        rpc_type = int(data.get("rpc_type", 0))
        details = json.dumps(fit_rpc_text(data["details"], "Active"))
        state = json.dumps(fit_rpc_text(data["state"], "Using App"))
        large_image = json.dumps(data.get("large_image") or "")
        large_text = json.dumps(fit_rpc_text(data.get("large_text"), data["app_name"]))
        small_image = json.dumps(data.get("small_image") or "")
        small_text = json.dumps(
            fit_rpc_text(data.get("small_text"), "Active") if data.get("small_image") else ""
        )
        start_ms = int(start_ts) * 1000
        end_ts_val = data.get("end_ts")
        if end_ts_val and int(end_ts_val) > int(start_ts):
            timestamps_js = json.dumps({"start": start_ms, "end": int(end_ts_val) * 1000})
        else:
            timestamps_js = json.dumps({"start": start_ms})

        js = f"""
        (async () => {{
            const V = window.Vencord;
            if (!V || !V.Webpack) return "no-vencord";
            const dispatcher = V.Webpack.Common?.FluxDispatcher || V.Webpack.findByProps("dispatch", "subscribe");
            if (!dispatcher) return "no-dispatcher";
            const appId = {app_id};
            let img = {large_image};
            let smImg = {small_image};
            const toFetch = [img, smImg].filter(u => u && u.startsWith("http"));
            if (toFetch.length) {{
                try {{
                    const mod = V.Webpack.findByProps("fetchAssetIds");
                    if (mod && mod.fetchAssetIds) {{
                        const ids = await mod.fetchAssetIds(appId, toFetch);
                        let idx = 0;
                        if (img && img.startsWith("http")) {{
                            if (ids[idx]) img = ids[idx];
                            idx++;
                        }}
                        if (smImg && smImg.startsWith("http")) {{
                            if (ids[idx]) smImg = ids[idx];
                            idx++;
                        }}
                    }}
                }} catch (e) {{}}
            }}
            const assets = {{}};
            if (img) {{ assets.large_image = img; assets.large_text = {large_text}; }}
            if (smImg) {{ assets.small_image = smImg; assets.small_text = {small_text}; }}
            dispatcher.dispatch({{
                type: "LOCAL_ACTIVITY_UPDATE",
                socketId: "SmartRPCTask",
                activity: {{
                    application_id: appId,
                    name: {name},
                    type: {rpc_type},
                    status_display_type: 1,
                    details: {details},
                    state: {state},
                    timestamps: {timestamps_js},
                    assets: Object.keys(assets).length ? assets : undefined
                }}
            }});
            return "ok";
        }})()
        """
        return await self._eval_js(js)

    async def clear_activity(self) -> bool:
        if not self.is_connected:
            return False
        js = """
        (() => {
            const V = window.Vencord;
            if (!V || !V.Webpack) return "no-vencord";
            const dispatcher = V.Webpack.Common?.FluxDispatcher || V.Webpack.findByProps("dispatch", "subscribe");
            if (!dispatcher) return "no-dispatcher";
            dispatcher.dispatch({
                type: "LOCAL_ACTIVITY_UPDATE",
                socketId: "SmartRPCTask",
                activity: null
            });
            return "ok";
        })()
        """
        return await self._eval_js(js)

    async def close(self) -> None:
        if self.ws:
            try:
                await self.ws.close()
            except Exception:
                pass
            self.ws = None


class DirectDiscordIPC:
    """Direct Win32 Named Pipe IPC client prioritizing discord-ipc-1..9 before 0."""

    PIPE_ORDER = list(range(1, 10)) + [0]

    def __init__(self, client_id: str):
        self.client_id = client_id
        self.handle = None
        self.pipe_name = None
        self._caps: tuple[set[tuple[int, bool]], bool] | None = None
        self.last_busy_pipes: set[str] = set()

    @property
    def is_connected(self) -> bool:
        return self.handle is not None

    def _connect_sync(self) -> bool:
        self.close()
        self.last_busy_pipes.clear()
        for i in self.PIPE_ORDER:
            pipe_path = rf"\\.\pipe\discord-ipc-{i}"
            try:
                handle = win32file.CreateFile(
                    pipe_path,
                    win32file.GENERIC_READ | win32file.GENERIC_WRITE,
                    0,
                    None,
                    win32file.OPEN_EXISTING,
                    0,
                    None,
                )
                self.handle = handle
                self.pipe_name = pipe_path
                self._send_sync(0, {"v": 1, "client_id": self.client_id})
                op, data = self._recv_sync()
                if op == 1 and data.get("evt") == "READY":
                    return True
                self.close()
            except pywintypes.error as exc:
                if getattr(exc, "winerror", None) == winerror.ERROR_PIPE_BUSY:
                    self.last_busy_pipes.add(pipe_path)
                    logger.debug("Pipe %s busy (ERROR_PIPE_BUSY 231); skipping", pipe_path)
                self.close()
                continue
            except (ConnectionError, OSError, ValueError, struct.error):
                self.close()
                continue
        return False

    async def connect(self) -> bool:
        return await asyncio.to_thread(self._connect_sync)

    def _read_exact_sync(self, num_bytes: int) -> bytes:
        chunks = []
        remaining = num_bytes
        while remaining > 0:
            _, chunk = win32file.ReadFile(self.handle, remaining)
            if not chunk:
                raise ConnectionError("IPC pipe closed during read")
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    def _send_sync(self, opcode: int, payload: dict) -> None:
        raw = json.dumps(payload).encode("utf-8")
        header = struct.pack("<II", opcode, len(raw))
        win32file.WriteFile(self.handle, header + raw)

    def _recv_sync(self) -> tuple[int, dict]:
        header = self._read_exact_sync(8)
        opcode, length = struct.unpack("<II", header)
        if length > MAX_IPC_BODY_BYTES:
            raise ConnectionError(f"IPC frame too large: {length} bytes")
        body = self._read_exact_sync(length) if length > 0 else b"{}"
        return opcode, json.loads(body.decode("utf-8"))

    def _set_activity_sync(self, data: dict, start_ts: int) -> bool:
        if not self.is_connected:
            raise RuntimeError("IPC pipe not connected")

        def _build_packet(rpc_type: int, modern_fields: bool) -> dict:
            app_name = fit_rpc_text(data["app_name"], "Desktop")
            assets = {
                "large_image": data["large_image"],
                "large_text": fit_rpc_text(data.get("large_text"), app_name),
            }
            if data.get("small_image"):
                assets["small_image"] = data["small_image"]
                assets["small_text"] = fit_rpc_text(data.get("small_text"), "Active")

            ts_payload = {"start": int(start_ts)}
            if data.get("end_ts") and int(data["end_ts"]) > int(start_ts):
                ts_payload["end"] = int(data["end_ts"])
            activity = {
                "details": fit_rpc_text(data["details"], "Active"),
                "state": fit_rpc_text(data["state"], "Using App"),
                "timestamps": ts_payload,
                "assets": assets,
            }
            if modern_fields:
                activity["name"] = app_name
                activity["status_display_type"] = 1
            if rpc_type != 0:
                activity["type"] = int(rpc_type)

            return {
                "cmd": "SET_ACTIVITY",
                "args": {"pid": os.getpid(), "activity": activity},
                "nonce": str(uuid.uuid4()),
            }

        want_type = int(data.get("rpc_type", 0))
        if self._caps is not None:
            rejected_combos, can_modern = self._caps
            candidate_types = [want_type, 3, 0]
            chosen = next(
                ((t, can_modern) for t in candidate_types if (t, can_modern) not in rejected_combos),
                None,
            )
            if chosen is not None:
                self._send_sync(1, _build_packet(*chosen))
                _, reply = self._recv_sync()
                if reply.get("evt") != "ERROR":
                    return True
            self._caps = None

        attempts = [
            (want_type, True),
            (3, True),
            (0, True),
            (want_type, False),
            (3, False),
            (0, False),
        ]
        seen = set()
        rejected: set[tuple[int, bool]] = set()
        for combo in attempts:
            if combo in seen:
                continue
            seen.add(combo)
            t, modern = combo
            self._send_sync(1, _build_packet(t, modern))
            _, reply = self._recv_sync()
            if reply.get("evt") != "ERROR":
                self._caps = (rejected, modern)
                return True
            rejected.add(combo)
        return False

    async def set_activity(self, data: dict, start_ts: int) -> bool:
        return await asyncio.to_thread(self._set_activity_sync, data, start_ts)

    def _clear_activity_sync(self) -> bool:
        if not self.is_connected:
            return False
        try:
            self._send_sync(
                1,
                {
                    "cmd": "SET_ACTIVITY",
                    "args": {"pid": os.getpid(), "activity": None},
                    "nonce": str(uuid.uuid4()),
                },
            )
            _, reply = self._recv_sync()
            return reply.get("evt") != "ERROR"
        except Exception:
            return False

    async def clear_activity(self) -> bool:
        return await asyncio.to_thread(self._clear_activity_sync)

    def close(self) -> None:
        if self.handle is not None:
            try:
                win32file.CloseHandle(self.handle)
            except Exception:
                pass
            self.handle = None
            self.pipe_name = None


class ActivityDetector:
    """Detects foreground window context, sensitive mode blocks, ignored apps, and media."""

    def __init__(
        self,
        config: AppConfig,
        icons: IconResolver,
        http_pool: HttpPool,
        browser_store: BrowserBridgeStateStore | None = None,
    ):
        self.config = config
        self.icons = icons
        self.http_pool = http_pool
        self.browser_store = browser_store

        self.art_cache = TTLCache(max_size=256, ttl=1800.0)
        self.url_cache = TTLCache(max_size=128, ttl=15.0)
        self.media_image_cache = TTLCache(max_size=256, ttl=600.0)
        self.pid_exe_cache = TTLCache(max_size=512, ttl=10.0)
        self.project_sessions: dict[str, tuple[int, int]] = {}
        self._native_game_cache: tuple[bool, float] = (False, 0.0)
        self.last_work_data: dict | None = None
        self.last_work_ts: float = 0.0
        self.pinned_announced_for: str | None = None

        self._com_executor = ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="uia_sta",
            initializer=_init_com_sta_thread,
        )

    @property
    def native_apps(self) -> set[str]:
        return {a.lower() for a in self.config.native_rpc_apps}

    @property
    def native_keywords(self) -> tuple[str, ...]:
        return tuple(k.lower() for k in self.config.native_game_title_keywords)

    @property
    def blacklist(self) -> list[str]:
        return [k.lower() for k in self.config.blacklist_keywords if k]

    @property
    def ignored_apps(self) -> set[str]:
        return {a.lower() for a in self.config.ignored_apps}

    def close(self) -> None:
        self._com_executor.shutdown(wait=False)

    def get_sticky_start(self, session_key: str) -> int:
        now = int(time.time())
        timeout = self.config.session_timeout
        if len(self.project_sessions) > 512:
            expired = [k for k, (_, last) in self.project_sessions.items() if now - last >= timeout]
            for k in expired:
                del self.project_sessions[k]

        if session_key in self.project_sessions:
            start_ts, last_seen = self.project_sessions[session_key]
            if now - last_seen < timeout:
                self.project_sessions[session_key] = (start_ts, now)
                return start_ts
        self.project_sessions[session_key] = (now, now)
        return now

    def _pid_to_exe(self, pid: int) -> str:
        try:
            proc = psutil.Process(pid)
            ctime = proc.create_time()
        except (psutil.NoSuchProcess, psutil.AccessDenied, ValueError):
            self.pid_exe_cache.delete(pid)
            return ""

        hit, cached = self.pid_exe_cache.get(pid)
        if hit and isinstance(cached, tuple) and abs(cached[1] - ctime) < 0.01:
            return str(cached[0])

        try:
            exe = proc.name().lower()
            if exe:
                self.pid_exe_cache.set(pid, (exe, ctime))
            return exe
        except (psutil.NoSuchProcess, psutil.AccessDenied, ValueError):
            self.pid_exe_cache.delete(pid)
            return ""

    def unwrap_uwp_window(self, hwnd, pid: int, exe: str, title: str) -> str:
        if exe != "applicationframehost.exe":
            return exe

        found = []

        def callback(child_hwnd, _):
            _, c_pid = win32process.GetWindowThreadProcessId(child_hwnd)
            if c_pid and c_pid > 0 and c_pid != pid:
                name = self._pid_to_exe(c_pid)
                if name and name != "applicationframehost.exe":
                    found.append(name)
                    return False
            return True

        try:
            win32gui.EnumChildWindows(hwnd, callback, None)
        except Exception:
            pass

        if found:
            return found[0]

        try:
            core_hwnd = win32gui.FindWindowEx(hwnd, 0, "Windows.UI.Core.CoreWindow", None)
            if core_hwnd:
                _, c_pid = win32process.GetWindowThreadProcessId(core_hwnd)
                if c_pid and c_pid != pid:
                    name = self._pid_to_exe(c_pid)
                    if name and name != "applicationframehost.exe":
                        return name
        except Exception:
            pass

        t_lower = (title or "").lower()
        for keyword, mapped_exe in UWP_TITLE_EXE_MAP.items():
            if keyword == t_lower or t_lower.endswith(f"- {keyword}") or keyword in t_lower:
                return mapped_exe

        return exe

    def get_active_window(self):
        try:
            hwnd = win32gui.GetForegroundWindow()
        except Exception:
            return None, "", None
        if not hwnd:
            return None, "", None
        try:
            title = win32gui.GetWindowText(hwnd) or ""
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
        except Exception:
            return None, "", None
        if not pid or pid <= 0:
            return "", title, hwnd
        exe = self.unwrap_uwp_window(hwnd, pid, self._pid_to_exe(pid), title)
        return exe, title, hwnd

    @staticmethod
    def _get_browser_url_sta(hwnd: int) -> str:
        try:
            ctrl = auto.ControlFromHandle(hwnd)
            for name in URL_BAR_NAMES:
                edit = ctrl.EditControl(Name=name)
                if edit.Exists(0, 0):
                    val = edit.GetValuePattern().Value or ""
                    if val:
                        return val
        except Exception:
            pass
        return ""

    async def get_browser_url(self, hwnd: int | None, title: str) -> str:
        if not hwnd:
            return ""
        key = (hwnd, title)
        hit, cached_url = self.url_cache.get(key)
        if hit:
            return str(cached_url)
        loop = asyncio.get_running_loop()
        url = await loop.run_in_executor(self._com_executor, self._get_browser_url_sta, hwnd)
        self.url_cache.set(key, url)
        return url

    def _fetch_itunes_art_sync(self, query: str) -> str:
        hit, cached_art = self.art_cache.get(query)
        if hit:
            return str(cached_art)
        art = ""
        try:
            url = f"https://itunes.apple.com/search?term={urllib.parse.quote(query)}&limit=1&media=music"
            res = self.http_pool.get_session().get(url, timeout=2.0).json()
            if res.get("results"):
                art = res["results"][0]["artworkUrl100"].replace("100x100bb", "600x600bb")
        except Exception:
            pass
        self.art_cache.set(query, art)
        return art

    async def fetch_itunes_art(self, query: str) -> str:
        art = await asyncio.to_thread(self._fetch_itunes_art_sync, query)
        return art or await self.icons.get_icon("spotify.exe")

    async def build_media_payload(
        self,
        track: str,
        artist: str | None,
        source_app: str = "spotify",
    ) -> dict:
        is_spot = is_spotify_gsmtc_source(source_app)
        app_label = "Spotify" if is_spot else "Music"
        state_lbl = "Listening on Spotify" if is_spot else "Listening to Music"
        small_img = f"{SELFHST_CDN}/spotify.png" if is_spot else DEFAULT_ICON_URL
        art = await self.fetch_itunes_art(f"{track} {artist or ''}") if is_spot else await self.icons.get_icon("vlc.exe")
        if is_spot and not art:
            art = await self.icons.get_icon("spotify.exe")
        return {
            "profile": "media",
            "app_name": app_label,
            "rpc_type": 2,
            "stack_type": 2,
            "details": f"{track} — {artist}"[:120] if artist else track[:120],
            "state": state_lbl,
            "large_image": art,
            "large_text": app_label,
            "small_image": small_img,
            "small_text": app_label,
            "session_key": f"media:{app_label}:{track}",
        }

    async def parse_claude(self, title: str, mode: str = "desktop") -> dict:
        clean = _strip_zw(title)
        clean = BROWSER_SUFFIX_RE.sub("", clean).strip()
        clean = re.sub(r"\s*-\s*Claude(?:\.ai)?$", "", clean, flags=re.IGNORECASE).strip()
        clean = CLI_SPINNER_RE.sub("", clean).strip()

        if mode == "cli":
            app_label = "Claude Code"
            details = clean if clean and clean.lower() not in {"claude", "claude code"} else "Terminal Session"
            state = "Coding with Claude Code"
            session_key = "app:claude-code"
            stack_type = 5
        else:
            app_label = "Claude"
            details = clean if clean and clean.lower() != "claude" else "AI Workspace"
            state = "Chatting with Claude"
            session_key = "app:claude"
            stack_type = 3

        return {
            "profile": "default",
            "app_name": app_label,
            "rpc_type": 0,
            "stack_type": stack_type,
            "details": details[:120],
            "state": state,
            "large_image": await self.icons.get_icon("claude.exe"),
            "large_text": app_label,
            "session_key": session_key,
        }

    async def parse_blender(self, title: str) -> dict:
        t = title or ""
        if "blender render" in t.lower():
            project = "Rendering Scene"
            state = "Rendering in Blender"
        else:
            bracket_match = re.search(r"\[([^\]]+\.blend\d?)\]", t, re.IGNORECASE)
            dash_match = re.search(r"([^\[\]\\/]+\.blend\d?)", t, re.IGNORECASE)
            if bracket_match:
                project = os.path.basename(bracket_match.group(1))
            elif dash_match:
                project = dash_match.group(1).strip()
            else:
                project = "Unsaved Scene"
            state = "Modeling in Blender"

        dirty = " (Unsaved)" if "*" in t else ""
        return {
            "profile": "blender",
            "app_name": "Blender",
            "rpc_type": 0,
            "stack_type": 5,
            "details": f"{project}{dirty}",
            "state": state,
            "large_image": await self.icons.get_icon("blender.exe"),
            "large_text": "Blender 3D",
            "session_key": f"blender:{project}",
        }

    async def parse_ide(self, title: str, exe: str) -> dict:
        if "antigravity" in exe:
            app_label = "Antigravity"
        elif "idea" in exe:
            app_label = "IntelliJ IDEA"
        else:
            app_label = "VS Code"
        parts = [p.strip() for p in re.split(r"\s+[-\u2013]\s+", title or "") if p.strip()]
        filtered = [
            p
            for p in parts
            if p.lower() not in {"visual studio code", "antigravity ide", "antigravity", "intellij idea"}
        ]

        filename = ""
        if len(filtered) >= 2:
            if "." in filtered[-1] and "." not in filtered[0]:
                workspace, filename = filtered[0], re.sub(r"^[●•*]\s*", "", filtered[-1])
            else:
                filename, workspace = re.sub(r"^[●•*]\s*", "", filtered[0]), filtered[-1]
            details = f"{filename} • {workspace}"
            session_key = f"ide:{workspace}"
        elif len(filtered) == 1:
            workspace = re.sub(r"^[●•*]\s*", "", filtered[0])
            details = workspace
            session_key = f"ide:{workspace}"
        else:
            details = "Active Project"
            session_key = f"ide:{app_label}"

        ext = os.path.splitext(filename)[1].lower() if filename else ""
        lang_info = EXT_LANG_MAP.get(ext)
        small_img = f"{SELFHST_CDN}/{lang_info[0]}.png" if lang_info else ""
        small_txt = lang_info[1] if lang_info else ""

        return {
            "profile": "default",
            "app_name": app_label,
            "rpc_type": 0,
            "stack_type": 5,
            "details": details[:120],
            "state": f"Coding in {app_label}",
            "large_image": await self.icons.get_icon(exe),
            "large_text": app_label,
            "small_image": small_img,
            "small_text": small_txt,
            "session_key": session_key,
        }

    async def parse_creative_app(
        self, title: str, exe: str, app_label: str, state: str, suffix_re: str = ""
    ) -> dict:
        clean = _strip_zw(title)
        if suffix_re:
            clean = re.sub(suffix_re, "", clean, flags=re.IGNORECASE).strip()
        clean = re.sub(r"^\*\s*", "", clean).strip()
        details = clean[:120] if clean and clean.lower() != app_label.lower() else f"Active in {app_label}"
        return {
            "profile": "default",
            "app_name": app_label,
            "rpc_type": 0,
            "stack_type": 5,
            "details": details,
            "state": state,
            "large_image": await self.icons.get_icon(exe),
            "large_text": app_label,
            "session_key": f"creative:{app_label}:{details[:40]}",
        }

    async def parse_obsidian(self, title: str) -> dict:
        clean = re.sub(r"\s*-\s*Obsidian.*$", "", _strip_zw(title), flags=re.IGNORECASE).strip()
        parts = [p.strip() for p in clean.split(" - ") if p.strip()]
        if len(parts) >= 2:
            details = f"{parts[0]} • {parts[-1]}"
            sess = f"obsidian:{parts[-1]}"
        else:
            details = clean or "Knowledge Vault"
            sess = "obsidian:vault"
        return {
            "profile": "default",
            "app_name": "Obsidian",
            "rpc_type": 0,
            "stack_type": 5,
            "details": details[:120],
            "state": "Writing Notes",
            "large_image": await self.icons.get_icon("obsidian.exe"),
            "large_text": "Obsidian",
            "session_key": sess,
        }

    async def parse_obs(self, title: str) -> dict:
        clean = re.sub(r"^OBS\s+[\d.]+\s*-\s*", "", _strip_zw(title), flags=re.IGNORECASE).strip()
        return {
            "profile": "default",
            "app_name": "OBS Studio",
            "rpc_type": 0,
            "stack_type": 3,
            "details": (clean[:120] if clean else "Scene Workspace"),
            "state": "Streaming / Recording",
            "large_image": await self.icons.get_icon("obs64.exe"),
            "large_text": "OBS Studio",
            "session_key": "app:obs",
        }

    async def parse_vlc(self, title: str) -> dict:
        clean = re.sub(r"\s*-\s*VLC media player$", "", _strip_zw(title), flags=re.IGNORECASE).strip()
        return {
            "profile": "media",
            "app_name": "VLC Media Player",
            "rpc_type": 3,
            "stack_type": 3,
            "details": (clean[:120] if clean and clean.lower() != "vlc media player" else "Media Playback"),
            "state": "Watching in VLC",
            "large_image": await self.icons.get_icon("vlc.exe"),
            "large_text": "VLC Media Player",
            "session_key": f"vlc:{clean[:50] or 'idle'}",
        }

    async def parse_spotify(self, title: str) -> dict:
        track, artist = await self.get_gsmtc_media()
        if track:
            details = f"{track} — {artist}"[:120] if artist else track[:120]
            art = await self.fetch_itunes_art(f"{track} {artist or ''}")
            sess = f"spotify:{track}"
        else:
            clean = BROWSER_SUFFIX_RE.sub("", _strip_zw(title)).strip()
            clean = re.sub(r"\s*[-\u2022]\s*Spotify.*$", "", clean, flags=re.IGNORECASE).strip()
            details = clean[:120] if clean and "spotify" not in clean.lower() else "Browsing Spotify"
            art = await self.icons.get_icon("spotify.exe")
            sess = "spotify:browse"
        return {
            "profile": "media",
            "app_name": "Spotify",
            "rpc_type": 2,
            "stack_type": 2,
            "details": details,
            "state": "Listening on Spotify",
            "large_image": art,
            "large_text": "Spotify",
            "small_image": await self.icons.get_icon("spotify.exe"),
            "small_text": "Spotify",
            "session_key": sess,
        }

    async def parse_named_app(
        self,
        title: str,
        exe: str,
        app_label: str,
        state: str,
        fallback_details: str,
        strip_re: str = "",
        rpc_type: int = 0,
        stack_type: int = 3,
        profile: str = "default",
    ) -> dict:
        clean = BROWSER_SUFFIX_RE.sub("", _strip_zw(title)).strip()
        clean = re.sub(r"^\(\d+\)\s*", "", clean)
        if strip_re:
            clean = re.sub(strip_re, "", clean, flags=re.IGNORECASE).strip()
        details = clean[:120] if clean and clean.lower() != app_label.lower() else fallback_details
        return {
            "profile": profile,
            "app_name": app_label,
            "rpc_type": rpc_type,
            "stack_type": stack_type,
            "details": details,
            "state": state,
            "large_image": await self.icons.get_icon(exe),
            "large_text": app_label,
            "session_key": f"app:{app_label.lower()}",
        }

    def detect_browser_webapp(self, title: str, url: str) -> str | None:
        """Identify known web apps from browser title/URL and return virtual exe key."""
        t = (title or "").lower()
        u = (url or "").lower()
        if "youtube" in t or "youtube.com" in u or "youtu.be" in u:
            return "youtube.exe"
        if t.endswith("- claude") or "claude.ai" in t or "claude.ai" in u:
            return "claude.exe"
        if "chatgpt" in t or "chatgpt.com" in u or "chat.openai.com" in u:
            return "chatgpt.exe"
        if "copilot" in t or "copilot.microsoft.com" in u:
            return "copilot.exe"
        if "midjourney" in t or "midjourney.com" in u:
            return "midjourney.exe"
        if "runwayml.com" in u or "app.runwayml" in u or re.search(r"\brunway\b", t):
            return "runway.exe"
        if "netflix" in t or "netflix.com" in u:
            return "netflix.exe"
        if "twitch" in t or "twitch.tv" in u:
            return "twitch.exe"
        if "reddit" in t or "reddit.com" in u:
            return "reddit.exe"
        if "pinterest" in t or "pinterest." in u:
            return "pinterest.exe"
        if "instagram" in t or "instagram.com" in u:
            return "instagram.exe"
        if "x.com" in u or "twitter.com" in u or re.search(r"[/\-]\s*x\s*$", BROWSER_SUFFIX_RE.sub("", t)):
            return "x.exe"
        if "open.spotify.com" in u or "spotify" in t:
            return "spotify.exe"
        if "crunchyroll.com" in u or "crunchyroll" in t:
            return "crunchyroll.exe"
        if "plex.tv" in u or "app.plex.tv" in u:
            return "plex.exe"
        if "figma" in t or "figma.com" in u:
            return "figma.exe"
        if "notion.so" in u or re.search(r"[-\u2013|]\s*notion\b", t):
            return "notion.exe"
        if "slack" in t or "slack.com" in u:
            return "slack.exe"
        if "trello" in t or "trello.com" in u:
            return "trello.exe"
        if "dropbox" in t or "dropbox.com" in u:
            return "dropbox.exe"
        if "outlook.live.com" in u or "outlook.office" in u or "outlook" in t:
            return "olk.exe"
        if "web.whatsapp.com" in u or "whatsapp" in t:
            return "whatsapp.exe"
        if "office.com" in u or "microsoft 365" in t:
            return "office.exe"
        return None

    async def parse_browser_webapp(self, web_exe: str, title: str, url: str) -> dict:
        if web_exe == "youtube.exe":
            return await self.parse_youtube(title, url)
        if web_exe == "claude.exe":
            return await self.parse_claude(title, mode="web")
        if web_exe == "spotify.exe":
            return await self.parse_spotify(title)

        web_specs = {
            "chatgpt.exe": ("ChatGPT", "Chatting with ChatGPT", "AI Conversation", r"\s*[-\u2013|]\s*ChatGPT$", 0, 3, "default"),
            "copilot.exe": ("Microsoft Copilot", "Working with Copilot", "AI Assistant", r"\s*[-\u2013|]\s*(?:Microsoft\s*)?Copilot$", 0, 3, "default"),
            "midjourney.exe": ("Midjourney", "Creating AI Art", "Midjourney Workspace", r"\s*[-\u2013|]\s*Midjourney.*$", 0, 5, "default"),
            "runway.exe": ("Runway", "Generating AI Video", "Runway Studio", r"\s*[-\u2013|]\s*Runway.*$", 0, 5, "default"),
            "netflix.exe": ("Netflix", "Watching Netflix", "Streaming on Netflix", r"\s*[-\u2013|]\s*Netflix.*$", 3, 3, "media"),
            "twitch.exe": ("Twitch", "Watching Twitch", "Live Stream", r"\s*[-\u2013|]\s*Twitch.*$", 3, 3, "media"),
            "reddit.exe": ("Reddit", "Browsing Reddit", "Reading Posts", r"\s*[:\-\u2013|]\s*Reddit.*$", 0, 3, "default"),
            "pinterest.exe": ("Pinterest", "Browsing Pinterest", "Exploring Pins", r"\s*[-\u2013|]\s*Pinterest.*$", 0, 3, "default"),
            "instagram.exe": ("Instagram", "Browsing Instagram", "Instagram Feed", r"\s*[•\-\u2013|]\s*Instagram.*$", 0, 3, "default"),
            "x.exe": ("X (Twitter)", "Browsing X", "Timeline", r"\s*/\s*X\s*$", 0, 3, "default"),
            "figma.exe": ("Figma", "Designing in Figma", "Design Canvas", r"\s*[-\u2013]\s*Figma.*$", 0, 5, "default"),
            "notion.exe": ("Notion", "Organizing in Notion", "Workspace", r"\s*[-\u2013|]\s*Notion.*$", 0, 5, "default"),
            "slack.exe": ("Slack", "Chatting in Slack", "Slack Workspace", r"\s*[-\u2013|]\s*Slack.*$", 0, 2, "default"),
            "trello.exe": ("Trello", "Organizing Boards", "Trello Board", r"\s*[-\u2013|]\s*Trello.*$", 0, 3, "default"),
            "dropbox.exe": ("Dropbox", "Managing Files", "Cloud Files", r"\s*[-\u2013|]\s*Dropbox.*$", 0, 3, "default"),
            "olk.exe": ("Outlook", "Checking Email", "Inbox", r"\s*[-\u2013|]\s*Outlook.*$", 0, 3, "default"),
            "whatsapp.exe": ("WhatsApp", "Chatting on WhatsApp", "Messages", r"\s*[-\u2013|]\s*WhatsApp.*$", 0, 2, "default"),
            "office.exe": ("Microsoft Office", "Working in Office", "Document Workspace", r"\s*[-\u2013|]\s*Microsoft\s*(?:365|Office).*$", 0, 5, "default"),
        }
        label, state, fallback, strip_re, rpc_t, stack_t, prof = web_specs[web_exe]
        return await self.parse_named_app(
            title=title,
            exe=web_exe,
            app_label=label,
            state=state,
            fallback_details=fallback,
            strip_re=strip_re,
            rpc_type=rpc_t,
            stack_type=stack_t,
            profile=prof,
        )

    async def parse_discord(self, title: str, exe: str) -> dict:
        clean = re.sub(r"^\(\d+\)\s*", "", title or "")
        clean = re.sub(r"\s*-\s*(Discord|Vesktop)$", "", clean, flags=re.IGNORECASE).strip()
        if clean.startswith("@"):
            details = f"Talking with {clean}"
            state = "Voice / DM Call" if "call" in clean.lower() else "Chatting in Discord"
        elif clean.startswith("#"):
            details = f"Channel: {clean}"
            state = "Chatting in Discord"
        elif "voice" in clean.lower() or "call" in clean.lower():
            details = clean[:115]
            state = "In Voice Call"
        elif clean and clean.lower() not in {"discord", "vesktop", "friends"}:
            details = clean[:115]
            state = "Chatting in Discord"
        else:
            details = "Hanging Out"
            state = "Chatting in Discord"

        return {
            "profile": "default",
            "app_name": "Discord",
            "rpc_type": 0,
            "stack_type": 2,
            "details": details[:120],
            "state": state,
            "large_image": await self.icons.get_icon(exe),
            "large_text": "Discord",
            "session_key": "app:discord",
        }

    async def parse_youtube(self, title: str, url: str) -> dict:
        vid_match = YOUTUBE_ID_RE.search(url or "")
        clean_title = _strip_zw(title)
        clean_title = re.sub(r"^\(\d+\)\s*", "", clean_title)
        clean_title = re.sub(r"\s*-\s*YouTube.*$", "", clean_title, flags=re.IGNORECASE).strip() or "YouTube Video"
        if vid_match:
            vid_id = vid_match.group(1)
            banner = f"https://i.ytimg.com/vi/{vid_id}/hqdefault.jpg"
        else:
            banner = await self.icons.get_icon("youtube.exe")

        return {
            "profile": "media",
            "app_name": "YouTube",
            "rpc_type": 3,
            "stack_type": 3,
            "details": clean_title[:120],
            "state": "Watching YouTube",
            "large_image": banner,
            "large_text": "YouTube",
            "small_image": f"{SELFHST_CDN}/youtube.png",
            "small_text": "YouTube",
            "session_key": f"yt:{clean_title}",
        }

    async def parse_browser(self, title: str, exe: str) -> dict:
        browser_names = {
            "chrome.exe": "Chrome",
            "msedge.exe": "Edge",
            "brave.exe": "Brave",
            "firefox.exe": "Firefox",
            "opera.exe": "Opera",
        }
        b_name = browser_names.get(exe, "Browser")
        clean_tab = BROWSER_SUFFIX_RE.sub("", _strip_zw(title)).strip()
        return {
            "profile": "default",
            "app_name": b_name,
            "rpc_type": 0,
            "stack_type": 3,
            "details": (clean_tab[:120] if clean_tab else "New Tab"),
            "state": f"Browsing in {b_name}",
            "large_image": await self.icons.get_icon(exe),
            "large_text": b_name,
            "session_key": f"browser:{b_name}",
        }

    @staticmethod
    async def get_gsmtc_details(prefer: str = "music", target_exe: str = "") -> dict | None:
        """Inspect Windows GSMTC sessions without mixing browser videos into Spotify/Music.

        prefer='music'   -> returns genuine music playback (never browser tabs).
        prefer='browser' -> returns active browser media session matching target_exe.
        """
        try:
            mgr = await MediaManager.request_async()
            if not mgr:
                return None
            sessions = []
            try:
                raw_list = mgr.get_sessions()
                if raw_list:
                    sessions = list(raw_list)
            except Exception:
                pass
            if not sessions:
                cur = mgr.get_current_session()
                if cur:
                    sessions = [cur]

            target_tok = (target_exe or "").replace(".exe", "").lower()
            candidates: list[dict] = []
            for sess in sessions:
                try:
                    playback = sess.get_playback_info()
                    if not playback or playback.playback_status != 4:
                        continue
                    info = await sess.try_get_media_properties_async()
                    if not info or not info.title:
                        continue
                    source_app = str(getattr(sess, "source_app_user_model_id", "") or "")
                    if is_native_discord_gsmtc_source(source_app):
                        continue
                    is_browser_src = is_browser_gsmtc_source(source_app)
                    if prefer == "music" and is_browser_src:
                        continue
                    if prefer == "browser" and not is_browser_src:
                        continue

                    pos_sec = None
                    dur_sec = None
                    try:
                        tl = sess.get_timeline_properties()
                        if tl:
                            end_s = tl.end_time.total_seconds()
                            start_s = tl.start_time.total_seconds()
                            pos_s = tl.position.total_seconds()
                            span = end_s - start_s
                            if span > 0 and 0 <= (pos_s - start_s) <= span + 2.0:
                                pos_sec = pos_s - start_s
                                dur_sec = span
                    except Exception:
                        pass

                    candidates.append({
                        "title": str(info.title),
                        "artist": (str(info.artist) if info.artist else None),
                        "source_app": source_app,
                        "is_spotify": is_spotify_gsmtc_source(source_app),
                        "position_sec": pos_sec,
                        "duration_sec": dur_sec,
                        "updated_wall": time.time(),
                    })
                except Exception:
                    continue

            if not candidates:
                return None
            if prefer == "music":
                for c in candidates:
                    if c["is_spotify"]:
                        return c
                return candidates[0]
            if target_tok:
                for c in candidates:
                    if target_tok in c["source_app"].lower():
                        return c
            return candidates[0]
        except Exception:
            pass
        return None

    @staticmethod
    async def get_gsmtc_media() -> tuple[str | None, str | None]:
        """Return (track, artist) strictly for non-browser music sessions."""
        det = await ActivityDetector.get_gsmtc_details(prefer="music")
        if det:
            return det["title"], det["artist"]
        return None, None

    def is_native_rpc_game(self, exe: str | None, title: str) -> bool:
        if exe and exe in self.native_apps:
            return True
        t = (title or "").lower()
        return any(k in t for k in self.native_keywords)

    def _is_any_native_game_running_sync(self) -> bool:
        now = time.monotonic()
        if now - self._native_game_cache[1] < self.config.native_game_cache_ttl:
            return self._native_game_cache[0]

        found = False
        try:
            for proc in psutil.process_iter(["name"]):
                name = (proc.info.get("name") or "").lower()
                if name in self.native_apps:
                    found = True
                    break
        except Exception:
            pass

        if not found:
            def _check(hwnd, _):
                nonlocal found
                if not win32gui.IsWindowVisible(hwnd):
                    return True
                title = (win32gui.GetWindowText(hwnd) or "").lower()
                if any(k in title for k in self.native_keywords):
                    found = True
                    return False
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                if pid > 0 and self._pid_to_exe(pid) in self.native_apps:
                    found = True
                    return False
                return True

            try:
                win32gui.EnumWindows(_check, None)
            except Exception:
                pass

        self._native_game_cache = (found, now)
        return found

    async def is_any_native_game_running(self) -> bool:
        if time.monotonic() - self._native_game_cache[1] < self.config.native_game_cache_ttl:
            return self._native_game_cache[0]
        return await asyncio.to_thread(self._is_any_native_game_running_sync)

    @staticmethod
    def is_desktop_or_shell(exe: str | None, title: str) -> bool:
        if exe is None or not exe or exe in IGNORED_SHELL_EXES:
            return True
        if exe == "explorer.exe" and (not title or title.lower() in {"program manager", "task switching"}):
            return True
        return False

    def check_sensitive_block(self, exe: str | None, title: str, url: str = "") -> str | None:
        """Return matched keyword if Sensitive Mode blocks this task, else None."""
        if not self.config.sensitive_mode:
            return None
        if self.config.is_task_allowed_explicit(exe, title):
            return None
        haystack = f"{title or ''} {url or ''}".lower()
        if not haystack.strip():
            return None
        for word in self.blacklist:
            if word and word in haystack:
                return word
        return None

    async def detect(self) -> tuple[dict, int, dict]:
        """Detect current effective RPC payload, sticky start timestamp, and detection metadata."""
        now_mono = time.monotonic()
        if self.last_work_data:
            src_exe = self.last_work_data.get("_source_exe", "")
            if (now_mono - self.last_work_ts) >= self.config.work_pin_timeout or (
                src_exe and src_exe in self.ignored_apps
            ):
                self.last_work_data = None

        exe, title, hwnd = await asyncio.to_thread(self.get_active_window)
        browser_url = ""
        fresh_bridge = None
        recent_bridge = None
        browser_gsmtc = None
        if exe in BROWSERS:
            if self.browser_store and self.config.enable_browser_bridge:
                fresh_bridge = self.browser_store.get_fresh_state(self.config.browser_bridge_ttl)
                if not fresh_bridge:
                    recent_bridge = self.browser_store.find_recent_by_title(title)
            browser_gsmtc = await self.get_gsmtc_details(prefer="browser", target_exe=exe)
            if fresh_bridge:
                title = fresh_bridge.get("title") or title
                browser_url = fresh_bridge.get("url") or ""
            elif recent_bridge and recent_bridge.get("url"):
                browser_url = recent_bridge.get("url") or ""
            else:
                t_low = (title or "").lower()
                if (
                    self.config.sensitive_mode
                    or browser_gsmtc is not None
                    or any(
                        k in t_low
                        for k in (
                            "youtube",
                            "twitch",
                            "netflix",
                            "reddit",
                            "pinterest",
                            "instagram",
                            "midjourney",
                            "runway",
                            "chatgpt",
                            "copilot",
                            "spotify",
                            "figma",
                            "notion",
                            "slack",
                            "trello",
                            "dropbox",
                            "outlook",
                            "whatsapp",
                            "office",
                            "claude",
                            "/ x",
                        )
                    )
                ):
                    browser_url = await self.get_browser_url(hwnd, title)

        web_exe = self.detect_browser_webapp(title, browser_url) if exe in BROWSERS else None
        effective_exe = web_exe or (exe or "").lower()

        data = None
        is_game_fg = self.is_native_rpc_game(exe, title)
        is_discord_fg = exe in {"discord.exe", "vesktop.exe"}
        is_shell_fg = self.is_desktop_or_shell(exe, title)
        is_user_ignored = bool(
            (exe and exe.lower() in self.ignored_apps) or (web_exe and web_exe in self.ignored_apps)
        )
        is_native_domain = bool(
            exe in BROWSERS
            and (
                (fresh_bridge and is_native_discord_domain(fresh_bridge.get("domain"), fresh_bridge.get("url")))
                or is_native_discord_domain("", browser_url)
            )
        )
        is_native_integrated = bool(
            is_game_fg
            or (exe and exe.lower() in NATIVE_DISCORD_INTEGRATED_APPS)
            or (web_exe and web_exe in NATIVE_DISCORD_BROWSER_WEB_APPS)
            or is_native_domain
        )

        blocked_info = None
        matched_kw = self.check_sensitive_block(exe, title, browser_url)
        if matched_kw:
            task_key = self.config.make_task_key(exe, title)
            blocked_info = {
                "exe": exe or "unknown",
                "title": title or "Untitled Window",
                "matched_keyword": matched_kw,
                "task_key": task_key,
            }
            data = {
                "profile": "default",
                "app_name": "Desktop",
                "rpc_type": 0,
                "stack_type": 3,
                "details": "Idle",
                "state": "On Desktop",
                "large_image": DEFAULT_ICON_URL,
                "large_text": "Windows",
                "session_key": "private:idle",
            }

        if not data and is_native_integrated:
            # Yield cleanly so Discord's native game / Spotify / Crunchyroll integration handles it
            self.pinned_announced_for = None
            meta = {
                "exe": effective_exe if web_exe else (exe or ""),
                "raw_exe": exe or "",
                "web_exe": web_exe,
                "is_game_fg": is_game_fg,
                "title": title or "",
                "blocked": None,
                "ignored_exe": None,
                "is_shell": is_shell_fg,
                "browser_bridge_active": bool(fresh_bridge),
                "yielded_native_discord": True,
            }
            return None, int(time.time()), meta

        if not data and (
            is_user_ignored
            or (self.config.ignore_discord_focus and is_discord_fg)
            or is_shell_fg
        ):
            self.pinned_announced_for = None

            if self.last_work_data:
                data = self.last_work_data.copy()
            else:
                music_gsmtc = await self.get_gsmtc_details(prefer="music")
                if music_gsmtc:
                    data = await self.build_media_payload(
                        music_gsmtc["title"], music_gsmtc["artist"], music_gsmtc["source_app"]
                    )
                else:
                    data = {
                        "profile": "default",
                        "app_name": "Desktop",
                        "rpc_type": 0,
                        "stack_type": 3,
                        "details": "Idle",
                        "state": "On Desktop",
                        "large_image": DEFAULT_ICON_URL,
                        "large_text": "Windows",
                        "session_key": "app:desktop",
                    }
        else:
            self.pinned_announced_for = None

        if not data:
            if exe == "claude.exe":
                data = await self.parse_claude(title, mode="desktop")
            elif exe in TERMINALS and "claude" in (title or "").lower():
                data = await self.parse_claude(title, mode="cli")
            elif exe == "blender.exe":
                data = await self.parse_blender(title)
            elif exe in {"code.exe", "antigravity ide.exe", "antigravity.exe", "idea64.exe", "idea.exe"}:
                data = await self.parse_ide(title, exe)
            elif exe == "photoshop.exe":
                data = await self.parse_creative_app(
                    title, exe, "Adobe Photoshop", "Editing in Photoshop", r"\s*-\s*Adobe Photoshop.*$"
                )
            elif exe == "adobe premiere pro.exe":
                data = await self.parse_creative_app(
                    title, exe, "Adobe Premiere Pro", "Editing Video", r"\s*-\s*Adobe Premiere Pro.*$"
                )
            elif exe in {"lightroom.exe", "adobe lightroom classic.exe", "lightroom classic.exe"}:
                data = await self.parse_creative_app(
                    title, exe, "Adobe Lightroom", "Editing Photos", r"\s*-\s*Adobe(?: Photoshop)? Lightroom.*$"
                )
            elif exe in {"resolve.exe", "davinci resolve.exe"}:
                data = await self.parse_creative_app(
                    title, exe, "DaVinci Resolve", "Editing Video", r"\s*-\s*DaVinci Resolve.*$"
                )
            elif exe in {"acrobat.exe", "acrord32.exe"}:
                data = await self.parse_creative_app(
                    title, exe, "Adobe Acrobat", "Reading PDF", r"\s*-\s*Adobe Acrobat.*$"
                )
            elif exe == "fusion360.exe":
                data = await self.parse_creative_app(
                    title, exe, "Fusion 360", "Designing in 3D CAD", r"\s*-\s*Autodesk Fusion.*$"
                )
            elif exe == "obsidian.exe":
                data = await self.parse_obsidian(title)
            elif exe in {"obs64.exe", "obs32.exe"}:
                data = await self.parse_obs(title)
            elif exe == "vlc.exe":
                data = await self.parse_vlc(title)
            elif exe == "spotify.exe":
                data = await self.parse_spotify(title)
            elif exe == "netflix.exe":
                data = await self.parse_named_app(
                    title, exe, "Netflix", "Watching Netflix", "Streaming on Netflix", rpc_type=3, profile="media"
                )
            elif exe == "twitch.exe":
                data = await self.parse_named_app(
                    title, exe, "Twitch", "Watching Twitch", "Live Stream", rpc_type=3, profile="media"
                )
            elif exe == "telegram.exe":
                data = await self.parse_named_app(
                    title, exe, "Telegram", "Chatting on Telegram", "Messages", r"\s*[-\u2013]\s*Telegram.*$", stack_type=2
                )
            elif exe in {"whatsapp.exe", "whatsapp.root.exe"}:
                data = await self.parse_named_app(
                    title, exe, "WhatsApp", "Chatting on WhatsApp", "Messages", r"\s*[-\u2013]\s*WhatsApp.*$", stack_type=2
                )
            elif exe == "slack.exe":
                data = await self.parse_named_app(
                    title, exe, "Slack", "Chatting in Slack", "Slack Workspace", r"\s*[-\u2013|]\s*Slack.*$", stack_type=2
                )
            elif exe in {"zoom.exe", "cpthost.exe"}:
                data = await self.parse_named_app(
                    title, exe, "Zoom", "In a Zoom Meeting", "Zoom Call", r"\s*[-\u2013]\s*Zoom.*$", stack_type=2
                )
            elif exe in {"olk.exe", "outlook.exe"}:
                data = await self.parse_named_app(
                    title, exe, "Outlook", "Checking Email", "Inbox", r"\s*[-\u2013]\s*Outlook.*$"
                )
            elif exe == "winword.exe":
                data = await self.parse_named_app(
                    title, exe, "Microsoft Word", "Editing Document", "Word Document", r"\s*[-\u2013]\s*Word.*$", stack_type=5
                )
            elif exe == "excel.exe":
                data = await self.parse_named_app(
                    title, exe, "Microsoft Excel", "Working in Spreadsheet", "Excel Workbook", r"\s*[-\u2013]\s*Excel.*$", stack_type=5
                )
            elif exe == "powerpnt.exe":
                data = await self.parse_named_app(
                    title, exe, "Microsoft PowerPoint", "Creating Presentation", "PowerPoint Deck", r"\s*[-\u2013]\s*PowerPoint.*$", stack_type=5
                )
            elif exe == "onenote.exe":
                data = await self.parse_named_app(
                    title, exe, "Microsoft OneNote", "Taking Notes", "Notebook", r"\s*[-\u2013]\s*OneNote.*$", stack_type=5
                )
            elif exe == "office.exe":
                data = await self.parse_named_app(
                    title, exe, "Microsoft Office", "Working in Office", "Office Workspace", stack_type=5
                )
            elif exe == "notion.exe":
                data = await self.parse_named_app(
                    title, exe, "Notion", "Organizing in Notion", "Workspace", r"\s*[-\u2013]\s*Notion.*$", stack_type=5
                )
            elif exe == "figma.exe":
                data = await self.parse_named_app(
                    title, exe, "Figma", "Designing in Figma", "Design Canvas", r"\s*[-\u2013]\s*Figma.*$", stack_type=5
                )
            elif exe == "trello.exe":
                data = await self.parse_named_app(
                    title, exe, "Trello", "Organizing Boards", "Trello Board", r"\s*[-\u2013|]\s*Trello.*$"
                )
            elif exe == "dropbox.exe":
                data = await self.parse_named_app(
                    title, exe, "Dropbox", "Managing Files", "Cloud Files", r"\s*[-\u2013|]\s*Dropbox.*$"
                )
            elif exe == "chatgpt.exe":
                data = await self.parse_named_app(
                    title, exe, "ChatGPT", "Chatting with ChatGPT", "AI Conversation", r"\s*[-\u2013]\s*ChatGPT.*$"
                )
            elif exe == "copilot.exe":
                data = await self.parse_named_app(
                    title, exe, "Microsoft Copilot", "Working with Copilot", "AI Assistant", r"\s*[-\u2013]\s*(?:Microsoft\s*)?Copilot.*$"
                )
            elif exe in {"powertoys.exe", "powertoys.settings.exe"}:
                data = await self.parse_named_app(
                    title, exe, "PowerToys", "Using Windows PowerToys", "Utilities"
                )
            elif is_discord_fg:
                data = await self.parse_discord(title, exe)
            elif exe == "explorer.exe" and not is_shell_fg:
                data = {
                    "profile": "default",
                    "app_name": "File Explorer",
                    "rpc_type": 0,
                    "stack_type": 3,
                    "details": title[:115],
                    "state": "Browsing Files",
                    "large_image": await self.icons.get_icon(exe),
                    "large_text": "File Explorer",
                    "session_key": "app:explorer",
                }
            elif exe in BROWSERS:
                fallback_icon = await self.icons.get_icon(exe)
                curated_icon = ""
                if web_exe:
                    raw_curated = await self.icons.get_icon(web_exe)
                    if raw_curated and raw_curated != DEFAULT_ICON_URL and raw_curated != fallback_icon:
                        curated_icon = raw_curated

                async def _build_validated_browser(state_dict: dict) -> dict | None:
                    candidates: list[str] = []
                    for c_key in ("thumbnail_url", "favicon_url"):
                        val = str(state_dict.get(c_key) or "").strip()
                        if val.startswith(("http://", "https://")) and len(val) <= 256:
                            candidates.append(val)
                    dom = normalize_domain(state_dict.get("domain"), state_dict.get("url"))
                    if dom and "." in dom and not curated_icon:
                        s2 = f"https://www.google.com/s2/favicons?domain={urllib.parse.quote(dom, safe='')}&sz=128"
                        candidates.append(s2)

                    to_check = [u for u in dict.fromkeys(candidates) if self.media_image_cache.get(u) is None]
                    if to_check:
                        def _batch_check(urls: list[str]) -> None:
                            sess = self.http_pool.get_session()
                            for u in urls:
                                validate_discord_image_url(u, sess, self.media_image_cache)
                        await asyncio.to_thread(_batch_check, to_check)

                    def _sync_validate(u: str) -> str:
                        return validate_discord_image_url(u, self.http_pool.get_session(), self.media_image_cache)

                    return build_browser_rpc_payload(
                        state_dict,
                        fallback_icon_url=fallback_icon,
                        gsmtc_media=browser_gsmtc,
                        curated_site_icon=curated_icon,
                        image_validator=_sync_validate,
                    )

                if fresh_bridge:
                    data = await _build_validated_browser(fresh_bridge)
                elif browser_gsmtc and browser_gsmtc_matches_tab(
                    browser_gsmtc.get("title"),
                    browser_gsmtc.get("artist"),
                    title,
                    (recent_bridge or {}).get("domain") or browser_url,
                ):
                    merged_state = {
                        **(recent_bridge or {}),
                        "title": title,
                        "url": browser_url or (recent_bridge or {}).get("url") or "",
                        "domain": (recent_bridge or {}).get("domain") or "",
                        "is_playing": True,
                    }
                    data = await _build_validated_browser(merged_state)
                elif web_exe:
                    data = await self.parse_browser_webapp(web_exe, title, browser_url)
                elif recent_bridge:
                    data = await _build_validated_browser(
                        {
                            **recent_bridge,
                            "title": title,
                            "is_playing": False,
                        }
                    )
                else:
                    data = await self.parse_browser(title, exe)

        if not data:
            music_gsmtc = await self.get_gsmtc_details(prefer="music")
            if music_gsmtc:
                data = await self.build_media_payload(
                    music_gsmtc["title"], music_gsmtc["artist"], music_gsmtc["source_app"]
                )

        if not data:
            clean_app = exe.replace(".exe", "").replace("_", " ").title() if exe else "Windows"
            data = {
                "profile": "default",
                "app_name": clean_app,
                "rpc_type": 0,
                "stack_type": 3,
                "details": (title[:115] if title else "Active"),
                "state": f"Using {clean_app}",
                "large_image": await self.icons.get_icon(exe),
                "large_text": clean_app,
                "session_key": f"app:{clean_app}",
            }

        if (
            not is_game_fg
            and not is_shell_fg
            and not is_user_ignored
            and data.get("session_key") != "private:idle"
        ):
            work_copy = data.copy()
            work_copy["_source_exe"] = effective_exe
            self.last_work_data = work_copy
            self.last_work_ts = now_mono

        effective_data = data.copy()
        effective_data.pop("_source_exe", None)
        if await self.is_any_native_game_running():
            effective_data["rpc_type"] = effective_data.get("stack_type", 3)

        if effective_data.get("start_ts_override") is not None:
            start_ts = int(effective_data.pop("start_ts_override"))
        else:
            start_ts = self.get_sticky_start(effective_data["session_key"])
        meta = {
            "exe": effective_exe if web_exe else (exe or ""),
            "raw_exe": exe or "",
            "web_exe": web_exe,
            "is_game_fg": is_game_fg,
            "title": title or "",
            "blocked": blocked_info,
            "ignored_exe": effective_exe if is_user_ignored else None,
            "is_shell": is_shell_fg,
            "browser_bridge_active": bool(fresh_bridge),
        }
        return effective_data, start_ts, meta


class PresenceManager:
    """Orchestrates activity detection, dual-bridge transport, and live GUI callbacks."""

    VERB_MAP = {0: "Playing", 2: "Listening to", 3: "Watching", 5: "Competing in"}

    def __init__(
        self,
        config: AppConfig,
        dry_run: bool = False,
        once: bool = False,
        on_state: Callable[[dict], None] | None = None,
        on_blocked: Callable[[dict], None] | None = None,
        on_app_seen: Callable[[str, str, str], None] | None = None,
        on_habitly_sync_changed: Callable[[bool], None] | None = None,
        habitly_bridge: HabitlyTelemetryBridge | None = None,
        enable_browser_bridge: bool | None = None,
        yield_discord_ipc_when: Callable[[], bool] | None = None,
    ):
        self.config = config
        self.dry_run = dry_run
        self.once = once
        self.on_state = on_state
        self.on_blocked = on_blocked
        self.on_app_seen = on_app_seen
        self.on_habitly_sync_changed = on_habitly_sync_changed
        self._yield_discord_ipc_when = yield_discord_ipc_when

        self.http_pool = HttpPool()
        self.icons = IconResolver(config.icon_cache_file, self.http_pool)
        self.browser_store = BrowserBridgeStateStore(ttl_seconds=config.browser_bridge_ttl)
        self.detector = ActivityDetector(config, self.icons, self.http_pool, browser_store=self.browser_store)
        bridge_enabled = (
            config.enable_browser_bridge if enable_browser_bridge is None else bool(enable_browser_bridge)
        )
        self.browser_bridge = (
            BrowserBridgeServer(store=self.browser_store, port=config.browser_bridge_port)
            if bridge_enabled
            else None
        )
        self.habitly_bridge = habitly_bridge or HabitlyTelemetryBridge(
            uid=config.habitly_uid,
            service_account_path=config.habitly_service_account_path,
            flush_interval=config.habitly_flush_interval,
            sync_poll_interval=config.habitly_sync_poll_interval,
        )
        self.bridge = (
            VesktopVencordBridge(config.client_ids, self.http_pool, port=config.vencord_port)
            if config.enable_vencord
            else None
        )
        self.ipc: DirectDiscordIPC | None = None
        self.active_profile = "default"
        self.last_payload = None
        self.last_push_time = 0.0
        self.ipc_backoff = 1.5
        self.next_ipc_attempt = 0.0
        self.stop_event = asyncio.Event()
        self._wake_event = asyncio.Event()
        self._was_enabled = config.discord_rpc_enabled
        self._was_habitly_enabled = config.habitly_telemetry_enabled
        self._last_blocked_notify: tuple[str, float] = ("", 0.0)
        self._seen_exes_session: dict[str, str] = {}
        self._competing_rpc_process: str | None = None
        self._last_conflict_check: float = 0.0
        self._conflict_warned: bool = False
        self._yielded_external_active: bool = False

        self.start_time = time.monotonic()
        self.updates_sent = 0
        self.errors_count = 0

    def request_stop(self) -> None:
        self.stop_event.set()
        self._wake_event.set()

    def trigger_refresh(self) -> None:
        """Wake loop immediately after a GUI setting change."""
        self.last_payload = None
        self.browser_store.ttl_seconds = max(5.0, float(self.config.browser_bridge_ttl or 25.0))
        self.habitly_bridge.reconfigure(
            uid=self.config.habitly_uid,
            service_account_path=self.config.habitly_service_account_path,
            flush_interval=self.config.habitly_flush_interval,
            sync_poll_interval=self.config.habitly_sync_poll_interval,
        )
        if not self.config.sync_remote_setting:
            self.habitly_bridge.stop_sync_listener()
        elif self.habitly_bridge.is_configured and self.habitly_bridge._on_remote_sync_change is None:
            self._start_remote_sync_listener()
        if (
            self.config.habitly_telemetry_enabled
            and self.habitly_bridge.is_configured
            and not self.habitly_bridge._connected
        ):
            threading.Thread(
                target=self.habitly_bridge.send_heartbeat,
                daemon=True,
                name="HabitlyHeartbeat",
            ).start()
        self._wake_event.set()

    def push_habitly_sync_state(self, enabled: bool) -> None:
        """Sync local Habitly telemetry toggle change to Firestore asynchronously."""
        if not self.habitly_bridge.is_configured:
            return
        if self.config.sync_remote_setting:
            threading.Thread(
                target=self.habitly_bridge.push_sync_enabled,
                args=(bool(enabled),),
                daemon=True,
                name="HabitlyPushSync",
            ).start()
        else:
            threading.Thread(
                target=self.habitly_bridge.send_heartbeat,
                args=("online" if enabled else "paused",),
                daemon=True,
                name="HabitlyStatusUpdate",
            ).start()

    def flush_habitly_now(self) -> None:
        """Flush buffered Habitly telemetry immediately in background."""
        threading.Thread(
            target=self.habitly_bridge.flush,
            daemon=True,
            name="HabitlyManualFlush",
        ).start()

    def _log_activity(self, effective_data: dict) -> None:
        verb = self.VERB_MAP.get(effective_data["rpc_type"], "Playing")
        logger.info(
            "[%s %s] %s (%s)",
            verb,
            effective_data["app_name"],
            effective_data["details"],
            effective_data["state"],
        )

    def _should_yield_discord_ipc(self) -> bool:
        if not self._yield_discord_ipc_when:
            return False
        try:
            return bool(self._yield_discord_ipc_when())
        except Exception:
            return False

    def _transport_status(self) -> tuple[str, str]:
        if not self.config.discord_rpc_enabled:
            return "paused", "Discord RPC Off (Detector active)"
        if self._yielded_external_active:
            return "yielded", "Managed by SmartRPC v2.0.0"
        if self.dry_run:
            return "dry_run", "Dry-Run Mode"
        if self.bridge and self.bridge.is_connected:
            return "vencord", f"Vesktop Vencord (CDP :{self.config.vencord_port})"
        if self.ipc and self.ipc.is_connected:
            return "ipc", f"Discord IPC ({self.ipc.pipe_name})"
        return "waiting", "Waiting for Discord / Vesktop..."

    def _emit_state(self, effective_data: dict | None, start_ts: int, meta: dict) -> None:
        if self.on_state is None:
            return
        transport, detail = self._transport_status()
        try:
            self.on_state(
                {
                    "enabled": self.config.discord_rpc_enabled,
                    "discord_rpc_enabled": self.config.discord_rpc_enabled,
                    "habitly_telemetry_enabled": self.config.habitly_telemetry_enabled,
                    "sync_remote_setting": self.config.sync_remote_setting,
                    "habitly_status": self.habitly_bridge.get_status(),
                    "browser_bridge": {
                        **self.browser_store.get_status(),
                        "listening": bool(self.browser_bridge and self.browser_bridge.is_running),
                        "port": int(self.browser_bridge.port if self.browser_bridge else self.config.browser_bridge_port),
                    },
                    "sensitive_mode": self.config.sensitive_mode,
                    "transport": transport,
                    "transport_detail": detail,
                    "activity": effective_data,
                    "start_ts": start_ts,
                    "foreground_exe": meta.get("exe", ""),
                    "foreground_title": meta.get("title", ""),
                    "blocked": meta.get("blocked"),
                    "yielded_native_discord": bool(meta.get("yielded_native_discord")),
                    "yielded_to_smartrpc": self._yielded_external_active,
                    "competing_rpc_process": self._competing_rpc_process,
                    "ignored_exe": meta.get("ignored_exe"),
                    "updates_sent": self.updates_sent,
                    "errors_count": self.errors_count,
                    "uptime_sec": time.monotonic() - self.start_time,
                }
            )
        except Exception:
            pass

    async def _clear_transports(self) -> None:
        if self.dry_run:
            return
        if self.bridge and self.bridge.is_connected:
            try:
                await self.bridge.clear_activity()
            except Exception:
                pass
        if self.ipc and self.ipc.is_connected:
            try:
                await self.ipc.clear_activity()
            except Exception:
                pass

    async def _initial_connect(self) -> None:
        if self.dry_run or not self.config.enabled:
            return
        if self._should_yield_discord_ipc():
            self._yielded_external_active = True
            logger.info("Standalone SmartRPC active; yielding Discord Rich Presence while keeping Habitly telemetry live.")
            return
        if self.bridge and await self.bridge.connect():
            logger.info("Connected directly to Vesktop Vencord engine.")
            return
        self.ipc = DirectDiscordIPC(self.config.client_ids[self.active_profile])
        if await self.ipc.connect():
            logger.info("Connected to IPC pipe (%s).", self.ipc.pipe_name)
        else:
            logger.info("Waiting for Discord / Vesktop...")
            self.next_ipc_attempt = time.monotonic() + self.ipc_backoff

    async def _push_activity(self, effective_data: dict, start_ts: int, fingerprint: tuple) -> None:
        now_mono = time.monotonic()
        if self.dry_run:
            if fingerprint != self.last_payload:
                self._log_activity(effective_data)
                self.updates_sent += 1
            self.last_payload = fingerprint
            self.last_push_time = now_mono
            return

        sent = await self.bridge.set_activity(effective_data, start_ts) if self.bridge else False
        if sent:
            if self.ipc:
                try:
                    await self.ipc.clear_activity()
                except Exception:
                    pass
                self.ipc.close()
                self.ipc = None
            self.ipc_backoff = 1.5
            if fingerprint != self.last_payload:
                self._log_activity(effective_data)
                self.updates_sent += 1
            self.last_payload = fingerprint
            self.last_push_time = now_mono
            return

        need_new_ipc = (
            not self.ipc
            or not self.ipc.is_connected
            or effective_data["profile"] != self.active_profile
        )
        if need_new_ipc and (
            effective_data["profile"] != self.active_profile or now_mono >= self.next_ipc_attempt
        ):
            switching_profile = bool(self.ipc and effective_data["profile"] != self.active_profile)
            if self.ipc:
                try:
                    await self.ipc.clear_activity()
                except Exception:
                    pass
                self.ipc.close()
                if switching_profile:
                    await asyncio.sleep(0.05)
            self.active_profile = effective_data["profile"]
            self.ipc = DirectDiscordIPC(self.config.client_ids[self.active_profile])
            if await self.ipc.connect():
                logger.info("Connected IPC on %s (%s)", self.ipc.pipe_name, self.active_profile)
                self.ipc_backoff = 1.5
                self.next_ipc_attempt = 0.0
            else:
                self.next_ipc_attempt = now_mono + self.ipc_backoff
                self.ipc_backoff = min(self.ipc_backoff * 2.0, 15.0)

        if self.ipc and self.ipc.is_connected:
            try:
                ok = await self.ipc.set_activity(effective_data, start_ts)
                if ok:
                    if fingerprint != self.last_payload:
                        self._log_activity(effective_data)
                        self.updates_sent += 1
                    self.last_payload = fingerprint
                    self.last_push_time = now_mono
                else:
                    self.ipc.close()
                    self.last_payload = None
            except Exception as exc:
                logger.debug("IPC set_activity failed: %s", exc)
                self.ipc.close()
                self.last_payload = None

    def _start_remote_sync_listener(self) -> None:
        def _on_remote_change(new_val: bool) -> None:
            if not self.config.sync_remote_setting or new_val == self.config.habitly_telemetry_enabled:
                return
            self.config.habitly_telemetry_enabled = new_val
            self.config.save()
            logger.info("Remote Habitly rpcSyncEnabled changed -> %s", new_val)
            if self.on_habitly_sync_changed:
                self.on_habitly_sync_changed(new_val)
            self._wake_event.set()

        self.habitly_bridge.start_sync_listener(_on_remote_change)

    async def _sync_habitly_startup(self) -> None:
        if not self.habitly_bridge.is_configured:
            return
        if self.config.habitly_telemetry_enabled:
            await self.habitly_bridge.send_heartbeat_async()
        if not self.config.sync_remote_setting:
            return
        remote_val = await asyncio.to_thread(self.habitly_bridge.fetch_remote_sync_enabled)
        if isinstance(remote_val, bool):
            self.habitly_bridge._last_remote_sync = remote_val
            if remote_val != self.config.habitly_telemetry_enabled:
                self.config.habitly_telemetry_enabled = remote_val
                self._was_habitly_enabled = remote_val
                self.config.save()
                logger.info("Synced habitly_telemetry_enabled=%s from Firestore.", remote_val)
                if self.on_habitly_sync_changed:
                    self.on_habitly_sync_changed(remote_val)

        self._start_remote_sync_listener()

    def _detect_competing_rpc_process(self) -> str | None:
        now = time.monotonic()
        if (now - self._last_conflict_check) < 30.0:
            return self._competing_rpc_process
        self._last_conflict_check = now
        found = None
        try:
            my_pid = os.getpid()
            for proc in psutil.process_iter(["pid", "name"]):
                if proc.info.get("pid") == my_pid:
                    continue
                pname = str(proc.info.get("name") or "")
                low = pname.lower()
                if low in {"habitlypro.exe", "habitly-pro.exe"} or low.startswith("habitly-pro-"):
                    found = pname
                    break
        except Exception:
            found = self._competing_rpc_process
        if found and not self._conflict_warned:
            self._conflict_warned = True
            logger.info(
                "HabitlyPro (%s) detected running alongside SmartRPC v%s; HabitlyPro yields Discord IPC when SmartRPC is active.",
                found,
                VERSION,
            )
        elif not found:
            self._conflict_warned = False
        self._competing_rpc_process = found
        return found

    async def run(self) -> None:
        try:
            if self.browser_bridge and not self.once:
                self.browser_bridge.start()
            await self._initial_connect()
            await self._sync_habitly_startup()
            last_tick_mono = time.monotonic()

            while not self.stop_event.is_set():
                self._wake_event.clear()
                self._detect_competing_rpc_process()
                now_tick = time.monotonic()
                dt_sec = min(
                    max(now_tick - last_tick_mono, 0.0),
                    max(self.config.poll_interval * 3.0, 10.0),
                )
                last_tick_mono = now_tick
                try:
                    # Keep the active window/process detector loop running even if Discord RPC is disabled
                    effective_data, start_ts, meta = await self.detector.detect()
                    exe = meta.get("exe", "")
                    title = meta.get("title", "")

                    if exe and not meta.get("is_shell") and not meta.get("blocked"):
                        if self._seen_exes_session.get(exe) != title:
                            self._seen_exes_session[exe] = title
                            icon_url = await self.icons.get_icon(exe)
                            if self.on_app_seen:
                                self.on_app_seen(exe, title, icon_url)

                    # Habitly telemetry accumulation & 30s flush (independent of Discord RPC)
                    if self.config.habitly_telemetry_enabled:
                        if not self._was_habitly_enabled:
                            self._was_habitly_enabled = True
                            if self.habitly_bridge.is_configured:
                                await self.habitly_bridge.send_heartbeat_async("online")
                        self.habitly_bridge.record_activity(meta, effective_data, dt_sec)
                        if self.habitly_bridge.should_flush():
                            await self.habitly_bridge.flush_async()
                    else:
                        if self._was_habitly_enabled:
                            self._was_habitly_enabled = False
                            if self.habitly_bridge.is_configured:
                                await self.habitly_bridge.flush_async()
                                await self.habitly_bridge.send_heartbeat_async("paused")

                    # Discord Rich Presence transport (independent of Habitly telemetry)
                    if not self.config.discord_rpc_enabled:
                        self._yielded_external_active = False
                        if self._was_enabled:
                            logger.info("Show Activity on Discord turned off; clearing Discord activity.")
                            await self._clear_transports()
                            self.last_payload = None
                            self._was_enabled = False
                        self._emit_state(None, start_ts, meta)
                    elif self._should_yield_discord_ipc():
                        if not self._yielded_external_active:
                            logger.info(
                                "Standalone SmartRPC detected; yielding Discord Rich Presence while keeping Habitly telemetry live."
                            )
                            self._yielded_external_active = True
                        if self.ipc and self.ipc.is_connected:
                            try:
                                await self.ipc.clear_activity()
                            except Exception:
                                pass
                            self.ipc.close()
                            self.ipc = None
                        if self.bridge and self.bridge.is_connected:
                            if self.last_payload is not None:
                                try:
                                    await self.bridge.clear_activity()
                                except Exception:
                                    pass
                            try:
                                await self.bridge.close()
                            except Exception:
                                pass
                        self.last_payload = None
                        self._was_enabled = False
                        self._emit_state(None, start_ts, meta)
                    elif effective_data is None:
                        self._yielded_external_active = False
                        if self._was_enabled and self.last_payload is not None:
                            logger.info("Yielding Discord presence to native Discord integration.")
                            await self._clear_transports()
                            self.last_payload = None
                        self._emit_state(None, start_ts, meta)
                    else:
                        if self._yielded_external_active:
                            logger.info("Standalone SmartRPC exited; resuming embedded Discord Rich Presence.")
                            self._yielded_external_active = False
                        if not self._was_enabled:
                            logger.info("Show Activity on Discord resumed.")
                            self._was_enabled = True
                            self.last_payload = None

                        blocked = meta.get("blocked")
                        if blocked:
                            task_key = blocked["task_key"]
                            now_m = time.monotonic()
                            if (
                                task_key != self._last_blocked_notify[0]
                                or (now_m - self._last_blocked_notify[1]) >= 20.0
                            ):
                                self._last_blocked_notify = (task_key, now_m)
                                logger.warning(
                                    "Blocked explicit/sensitive task [%s] %r (matched %r)",
                                    blocked["exe"],
                                    blocked["title"],
                                    blocked["matched_keyword"],
                                )
                                if self.on_blocked:
                                    self.on_blocked(
                                        {
                                            **blocked,
                                            "id": str(uuid.uuid4())[:8],
                                            "timestamp": time.time(),
                                        }
                                    )

                        fingerprint = (
                            effective_data["app_name"],
                            effective_data["rpc_type"],
                            effective_data["details"],
                            effective_data["state"],
                            effective_data["large_image"],
                            effective_data.get("small_image", ""),
                            start_ts,
                            int(effective_data.get("end_ts") or 0),
                        )
                        now_mono = time.monotonic()
                        heartbeat_due = (now_mono - self.last_push_time) >= self.config.heartbeat_interval
                        transport_down = (
                            not self.dry_run
                            and not (self.bridge and self.bridge.is_connected)
                            and not (self.ipc and self.ipc.is_connected)
                        )
                        if (fingerprint != self.last_payload) or heartbeat_due or transport_down:
                            await self._push_activity(effective_data, start_ts, fingerprint)

                        self._emit_state(effective_data, start_ts, meta)
                except Exception as exc:
                    self.errors_count += 1
                    logger.warning("Loop error: %s", exc)

                if self.once:
                    break

                try:
                    await asyncio.wait_for(self._wake_event.wait(), timeout=self.config.poll_interval)
                except asyncio.TimeoutError:
                    pass
        finally:
            await self.shutdown()

    async def shutdown(self) -> None:
        if self.browser_bridge:
            self.browser_bridge.stop()
        self.habitly_bridge.stop_sync_listener()
        try:
            await self.habitly_bridge.flush_async()
        except Exception as exc:
            logger.warning("Error flushing Habitly telemetry on exit: %s", exc)
        if not self.dry_run:
            if self.bridge:
                try:
                    await self.bridge.clear_activity()
                except Exception:
                    pass
                await self.bridge.close()
            if self.ipc:
                try:
                    await self.ipc.clear_activity()
                except Exception:
                    pass
                self.ipc.close()
        self.detector.close()
        self.http_pool.close_all()
        uptime = time.monotonic() - self.start_time
        logger.info(
            "Stopped %s v%s (uptime=%.1fs, updates=%d, errors=%d).",
            APP_NAME,
            VERSION,
            uptime,
            self.updates_sent,
            self.errors_count,
        )


async def run_self_test(config: AppConfig) -> int:
    logger.info("Running %s v%s self-test...", APP_NAME, VERSION)
    pool = HttpPool()
    icons = IconResolver(os.path.join(tempfile.gettempdir(), "smartrpc_selftest_icons.json"), pool)
    det = ActivityDetector(config, icons, pool)
    try:
        assert DirectDiscordIPC.PIPE_ORDER == [1, 2, 3, 4, 5, 6, 7, 8, 9, 0]
        assert fit_rpc_text("X", "Active") == "Active"
        assert len(fit_rpc_text("A" * 200)) == 128

        ide = await det.parse_ide("● rpc.py - Project Luna - Antigravity IDE", "antigravity.exe")
        assert ide["stack_type"] == 5 and "rpc.py" in ide["details"]
        bl = await det.parse_blender("Blender [character_rig.blend*]")
        assert bl["details"] == "character_rig.blend (Unsaved)" and bl["stack_type"] == 5
        cli = await det.parse_claude("✳ Refactoring rpc.py", mode="cli")
        assert cli["details"] == "Refactoring rpc.py" and cli["stack_type"] == 5
        yt = await det.parse_youtube("(2) Demo - YouTube", "https://youtube.com/shorts/dQw4w9WgXcQ")
        assert "dQw4w9WgXcQ" in yt["large_image"] and yt["stack_type"] == 3
        disc = await det.parse_discord("(2) @Bl4ze - Discord", "discord.exe")
        assert disc["details"] == "Talking with @Bl4ze" and disc["stack_type"] == 2
        assert det.is_desktop_or_shell(None, "") is True
        assert det.is_desktop_or_shell("searchhost.exe", "") is True
        assert det.is_desktop_or_shell("explorer.exe", "Program Manager") is True

        # Verify Sensitive Mode & un-explicit whitelist
        assert config.sensitive_mode is True
        assert det.check_sensitive_block("chrome.exe", "My Bank Account - Google Chrome") == "bank"
        config.allow_explicit_task("chrome.exe", "My Bank Account - Google Chrome")
        assert det.check_sensitive_block("chrome.exe", "My Bank Account - Google Chrome") is None
        config.revoke_explicit_task(config.make_task_key("chrome.exe", "My Bank Account - Google Chrome"))
        assert det.check_sensitive_block("chrome.exe", "My Bank Account - Google Chrome") == "bank"

        logger.info("Self-test passed (all assertions green).")
        return 0
    finally:
        det.close()
        pool.close_all()
