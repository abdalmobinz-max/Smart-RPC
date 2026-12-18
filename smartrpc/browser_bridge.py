"""Local HTTP bridge and Discord RPC formatter for the SmartRPC v2.0.0 browser extension."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import logging
import math
import re
import threading
import time
from typing import Any, Callable
import urllib.parse

from smartrpc import APP_NAME, VERSION

logger = logging.getLogger(APP_NAME)

DEFAULT_BROWSER_BRIDGE_PORT = 6465
DEFAULT_BROWSER_BRIDGE_TTL = 25.0
MAX_BROWSER_BODY_BYTES = 64 * 1024
MAX_DISCORD_ASSET_URL_LEN = 256

SITE_NAME_OVERRIDES: dict[str, str] = {
    "youtube.com": "YouTube",
    "music.youtube.com": "YouTube Music",
    "youtu.be": "YouTube",
    "twitch.tv": "Twitch",
    "netflix.com": "Netflix",
    "github.com": "GitHub",
    "reddit.com": "Reddit",
    "stackoverflow.com": "Stack Overflow",
    "claude.ai": "Claude",
    "chatgpt.com": "ChatGPT",
    "chat.openai.com": "ChatGPT",
    "copilot.microsoft.com": "Microsoft Copilot",
    "figma.com": "Figma",
    "notion.so": "Notion",
    "open.spotify.com": "Spotify",
    "x.com": "X",
    "twitter.com": "X (Twitter)",
    "instagram.com": "Instagram",
    "pinterest.com": "Pinterest",
    "discord.com": "Discord",
    "linkedin.com": "LinkedIn",
    "docs.google.com": "Google Docs",
    "drive.google.com": "Google Drive",
    "mail.google.com": "Gmail",
    "crunchyroll.com": "Crunchyroll",
    "primevideo.com": "Prime Video",
    "disneyplus.com": "Disney+",
    "kick.com": "Kick",
    "vimeo.com": "Vimeo",
}

NATIVE_DISCORD_INTEGRATED_DOMAINS: tuple[str, ...] = (
    "spotify.com",
    "open.spotify.com",
    "crunchyroll.com",
    "plex.tv",
)


def is_native_discord_domain(domain: str | None, url: str | None = None) -> bool:
    """Return True for web domains Discord already integrates natively."""
    clean = normalize_domain(domain, url)
    if not clean:
        return False
    for native in NATIVE_DISCORD_INTEGRATED_DOMAINS:
        if clean == native or clean.endswith(f".{native}"):
            return True
    return False


def truncate_rpc_text(text: str | None, max_len: int = 128, fallback: str = "") -> str:
    """Normalize whitespace and clamp text to <= max_len (128 chars for Discord RPC)."""
    cleaned = " ".join((text or "").replace("\u200b", "").replace("\ufeff", "").split()).strip()
    if not cleaned:
        cleaned = fallback
    if len(cleaned) <= max_len:
        return cleaned
    if max_len <= 1:
        return cleaned[:max_len]
    return cleaned[: max_len - 1].rstrip() + "…"


def normalize_domain(domain: str | None, url: str | None = None) -> str:
    """Extract a clean hostname (without leading www. or port)."""
    host = (domain or "").strip().lower()
    if not host and url:
        try:
            host = (urllib.parse.urlparse(url).hostname or "").strip().lower()
        except Exception:
            host = ""
    if ":" in host and not host.startswith("["):
        host = host.split(":", 1)[0]
    if host.startswith("www."):
        host = host[4:]
    return host


def _is_local_host(host: str) -> bool:
    clean = (host or "").strip().lower().strip("[]")
    if not clean or clean in {"localhost", "localhost.localdomain"} or clean.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(clean)
        return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
    except ValueError:
        return False


_BROWSER_TITLE_SUFFIX_RE = re.compile(
    r"\s*[-\u2013\u2014|]\s*(?:Brave|Google Chrome|Chrome|Microsoft\s*Edge|Edge|Mozilla Firefox|Firefox|Opera(?:\s*GX)?|Vivaldi)\s*$",
    re.IGNORECASE,
)


def _strip_browser_suffix(title: str | None) -> str:
    return _BROWSER_TITLE_SUFFIX_RE.sub("", " ".join(str(title or "").split())).strip()


def normalize_title_key(title: str | None) -> str:
    return _strip_browser_suffix(title).lower()


def infer_site_from_title(tab_title: str | None) -> str:
    """Best-effort site name from a stripped tab title like 'Dark - Vivarium'."""
    cleaned = _strip_browser_suffix(tab_title)
    if not cleaned:
        return ""
    for sep in (" | ", " - ", " \u2014 ", " \u2013 "):
        if sep in cleaned:
            tail = cleaned.rsplit(sep, 1)[-1].strip()
            if (
                2 <= len(tail) <= 32
                and not re.match(r"^(?:S\d+[:E]\d+|Season\s+\d+|Episode\s+\d+)$", tail, re.I)
                and not tail.isdigit()
            ):
                return tail
    return ""


def _is_basic_raster_image_url(raw: str, *, require_png_ext: bool = False, reject_favicon: bool = False) -> bool:
    if not raw or len(raw) > MAX_DISCORD_ASSET_URL_LEN:
        return False
    if not (raw.startswith("https://") or raw.startswith("http://")):
        return False
    try:
        parsed = urllib.parse.urlparse(raw)
        host = (parsed.hostname or "").lower()
        path_l = (parsed.path or "").lower()
        if not host or _is_local_host(host):
            return False
        if path_l.endswith(".ico") or path_l.endswith(".svg"):
            return False
        if reject_favicon and ("favicon" in path_l or "s2/favicons" in raw.lower()):
            return False
        if require_png_ext and not path_l.endswith((".png", ".webp", ".jpg", ".jpeg")):
            return False
        return True
    except Exception:
        return False


def validate_discord_image_url(url: str | None, session: Any = None, cache: Any = None) -> str:
    """Ensure an external image URL returns HTTP 200 raster image/* within Discord's 256-char limit."""
    raw = (url or "").strip()
    if not _is_basic_raster_image_url(raw, require_png_ext=False, reject_favicon=False):
        return ""
    if session is None:
        return raw
    if cache is not None:
        cached = cache.get(raw)
        if cached is not None:
            return raw if cached else ""

    ok = False
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "image/avif,image/webp,image/png,image/jpeg,image/*;q=0.8,*/*;q=0.1",
    }
    try:
        res = session.head(raw, timeout=2.0, allow_redirects=True, headers=headers)
        ctype = (res.headers.get("Content-Type") or "").lower()
        if res.status_code == 200 and ctype.startswith("image/") and "svg" not in ctype and "icon" not in ctype:
            ok = True
        elif res.status_code in {403, 405, 501} or (res.status_code == 200 and not ctype):
            res_get = session.get(raw, timeout=2.0, allow_redirects=True, stream=True, headers=headers)
            try:
                ctype_g = (res_get.headers.get("Content-Type") or "").lower()
                if (
                    res_get.status_code == 200
                    and ctype_g.startswith("image/")
                    and "svg" not in ctype_g
                    and "icon" not in ctype_g
                ):
                    ok = True
            finally:
                res_get.close()
    except Exception:
        ok = False

    if cache is not None:
        cache.set(raw, ok)
    return raw if ok else ""


def resolve_browser_png_icon(
    favicon_url: str | None,
    domain: str | None,
    url: str | None = None,
    fallback_url: str = "",
    curated_icon: str = "",
    image_validator: Callable[[str], str] | None = None,
) -> str:
    """Resolve a Discord-compatible external PNG favicon URL.

    Preference order:
    1. Curated high-res studio icon (selfh.st/icons PNG for known web apps)
    2. Direct public PNG/WebP/JPG icon from page <link> (validated if possible)
    3. Google s2/favicons PNG endpoint (validated when online)
    4. Curated / browser fallback icon
    """
    if curated_icon and _is_basic_raster_image_url(curated_icon, require_png_ext=True):
        return curated_icon

    raw = (favicon_url or "").strip()
    if raw:
        has_raster_ext = _is_basic_raster_image_url(raw, require_png_ext=True)
        can_validate_any = image_validator is not None and _is_basic_raster_image_url(raw, require_png_ext=False)
        if has_raster_ext or can_validate_any:
            checked = image_validator(raw) if image_validator is not None else raw
            if checked:
                return checked

    clean_domain = normalize_domain(domain, url)
    if clean_domain and not _is_local_host(clean_domain) and "." in clean_domain:
        quoted = urllib.parse.quote(clean_domain, safe="")
        s2_url = f"https://www.google.com/s2/favicons?domain={quoted}&sz=128"
        if image_validator is not None:
            checked_s2 = image_validator(s2_url)
            if checked_s2:
                return checked_s2
        else:
            return s2_url
    return fallback_url


def resolve_browser_thumbnail_url(
    thumbnail_url: str | None,
    url: str | None = None,
    image_validator: Callable[[str], str] | None = None,
) -> str:
    """Validate/resolve an external Discord-safe video thumbnail URL (.png/.jpg/.jpeg/.webp)."""
    raw = (thumbnail_url or "").strip()
    if _is_basic_raster_image_url(raw, require_png_ext=False, reject_favicon=True):
        checked = image_validator(raw) if image_validator is not None else raw
        if checked:
            return checked

    if url:
        m = re.search(
            r"(?:youtube\.com/(?:watch\?.*v=|shorts/|live/|embed/)|youtu\.be/)([a-zA-Z0-9_-]{11})",
            url,
        )
        if m:
            yt_url = f"https://i.ytimg.com/vi/{m.group(1)}/hqdefault.jpg"
            return image_validator(yt_url) if image_validator is not None else yt_url
    return ""


def extract_site_label(
    domain: str | None,
    site_name: str | None = "",
    url: str | None = "",
    fallback_title: str | None = "",
) -> str:
    """Return a readable site name (e.g. 'YouTube'), title hint, or clean domain fallback."""
    clean_domain = normalize_domain(domain, url)
    if clean_domain:
        if clean_domain in SITE_NAME_OVERRIDES:
            return SITE_NAME_OVERRIDES[clean_domain]
        for known, label in SITE_NAME_OVERRIDES.items():
            if clean_domain.endswith(f".{known}"):
                return label
    clean_site = " ".join((site_name or "").split()).strip()
    if clean_site and len(clean_site) <= 40:
        return clean_site
    if clean_domain:
        return clean_domain
    hint = infer_site_from_title(fallback_title)
    return hint or "Web Browser"


def _safe_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    return num


class BrowserBridgeStateStore:
    """Thread-safe container storing the latest browser tab & video playback payload."""

    def __init__(self, ttl_seconds: float = DEFAULT_BROWSER_BRIDGE_TTL):
        self.ttl_seconds = max(5.0, float(ttl_seconds or DEFAULT_BROWSER_BRIDGE_TTL))
        self._lock = threading.Lock()
        self._state: dict[str, Any] | None = None
        self._title_cache: dict[str, dict[str, Any]] = {}
        self._updates_received = 0

    def update(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("Payload must be a JSON object")

        url = str(payload.get("url") or "").strip()
        domain = normalize_domain(str(payload.get("domain") or ""), url)
        title = truncate_rpc_text(str(payload.get("title") or ""), 256)
        site_name = truncate_rpc_text(str(payload.get("site_name") or ""), 80)
        favicon_url = str(payload.get("favicon_url") or "").strip()
        thumbnail_url = str(payload.get("thumbnail_url") or "").strip()
        is_playing = bool(payload.get("is_playing", False))

        cur_time = _safe_float(payload.get("currentTime"))
        if cur_time is not None and cur_time < 0:
            cur_time = 0.0
        dur = _safe_float(payload.get("duration"))
        if dur is not None and dur <= 0:
            dur = None

        now_mono = time.monotonic()
        now_wall = time.time()
        entry = {
            "title": title,
            "url": url,
            "domain": domain,
            "site_name": site_name,
            "favicon_url": favicon_url,
            "thumbnail_url": thumbnail_url,
            "is_playing": is_playing,
            "currentTime": cur_time if is_playing else None,
            "duration": dur if is_playing else None,
            "received_mono": now_mono,
            "received_wall": now_wall,
        }
        with self._lock:
            self._state = entry
            title_key = normalize_title_key(title)
            if title_key:
                self._title_cache[title_key] = dict(entry)
                if len(self._title_cache) > 64:
                    oldest_key = min(
                        self._title_cache,
                        key=lambda k: float(self._title_cache[k].get("received_mono", 0.0)),
                    )
                    self._title_cache.pop(oldest_key, None)
            self._updates_received += 1
            return dict(entry)

    def clear(self) -> None:
        with self._lock:
            self._state = None
            self._title_cache.clear()

    def find_recent_by_title(self, tab_title: str | None, max_age: float = 1800.0) -> dict[str, Any] | None:
        """Recover recent domain/favicon/thumbnail metadata when the active heartbeat exceeds TTL."""
        needle = normalize_title_key(tab_title)
        if not needle or len(needle) < 3:
            return None
        now_mono = time.monotonic()
        with self._lock:
            if needle in self._title_cache:
                cand = self._title_cache[needle]
                if (now_mono - float(cand["received_mono"])) <= max_age:
                    return dict(cand)
            best: dict[str, Any] | None = None
            best_mono = -1.0
            for key, cand in list(self._title_cache.items()):
                age = now_mono - float(cand["received_mono"])
                if age > max_age:
                    self._title_cache.pop(key, None)
                    continue
                if len(key) >= 4 and (key in needle or needle in key):
                    if float(cand["received_mono"]) > best_mono:
                        best_mono = float(cand["received_mono"])
                        best = cand
            return dict(best) if best else None

    def get_fresh_state(self, max_age: float | None = None) -> dict[str, Any] | None:
        limit = self.ttl_seconds if max_age is None else max(1.0, float(max_age))
        now_mono = time.monotonic()
        with self._lock:
            if not self._state:
                return None
            age = now_mono - float(self._state["received_mono"])
            if age > limit:
                return None
            return dict(self._state)

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            fresh = False
            age = None
            cur = dict(self._state) if self._state else None
            if cur is not None:
                age = time.monotonic() - float(cur["received_mono"])
                fresh = age <= self.ttl_seconds
            return {
                "connected": fresh,
                "updates_received": self._updates_received,
                "age_sec": round(age, 1) if age is not None else None,
                "domain": cur.get("domain") if cur else None,
                "is_playing": bool(cur.get("is_playing")) if cur else False,
            }


def browser_gsmtc_matches_tab(
    gsmtc_title: str | None,
    gsmtc_artist: str | None,
    tab_title: str | None,
    domain: str | None = "",
) -> bool:
    """Return True only when a Windows GSMTC browser session plausibly matches the active tab."""
    g_raw = f"{gsmtc_title or ''} {gsmtc_artist or ''}".lower()
    t_raw = f"{tab_title or ''} {normalize_domain(domain)}".lower()
    if not g_raw.strip() or not t_raw.strip():
        return False

    stop_words = {
        "watch", "online", "free", "video", "player", "stream", "streaming",
        "episode", "season", "full", "brave", "chrome", "edge", "firefox",
        "opera", "home", "index", "page", "com", "net", "org", "www", "http", "https",
    }
    g_words = {w for w in re.findall(r"[a-z0-9]{3,}", g_raw) if w not in stop_words}
    t_words = {w for w in re.findall(r"[a-z0-9]{3,}", t_raw) if w not in stop_words}
    return bool(g_words & t_words)


def build_browser_rpc_payload(
    state: dict[str, Any],
    fallback_icon_url: str = "",
    gsmtc_media: dict[str, Any] | None = None,
    curated_site_icon: str = "",
    image_validator: Callable[[str], str] | None = None,
) -> dict[str, Any] | None:
    """Convert a BrowserBridgeStateStore snapshot into RPC, or None for Discord-native sites."""
    domain = normalize_domain(state.get("domain"), state.get("url"))
    if is_native_discord_domain(domain, state.get("url")):
        return None
    raw_title = str(state.get("title") or "").strip()
    site_label = extract_site_label(
        domain,
        state.get("site_name"),
        state.get("url"),
        fallback_title=raw_title,
    )
    icon_url = resolve_browser_png_icon(
        state.get("favicon_url"),
        domain,
        state.get("url"),
        fallback_url=fallback_icon_url,
        curated_icon=curated_site_icon,
        image_validator=image_validator,
    )

    state_playing = bool(state.get("is_playing", False))
    gsmtc_title = str((gsmtc_media or {}).get("title") or "").strip()
    gsmtc_artist = str((gsmtc_media or {}).get("artist") or "").strip()
    gsmtc_matches = bool(
        gsmtc_title
        and browser_gsmtc_matches_tab(gsmtc_title, gsmtc_artist, raw_title, domain or site_label)
    )
    is_playing = state_playing or gsmtc_matches

    if is_playing:
        chosen_title = raw_title
        if gsmtc_matches and gsmtc_title:
            clean_artist = (
                gsmtc_artist
                if (
                    gsmtc_artist
                    and gsmtc_artist.lower() not in gsmtc_title.lower()
                    and normalize_domain(gsmtc_artist) != domain
                    and gsmtc_artist.lower() != site_label.lower()
                )
                else ""
            )
            gsmtc_full = f"{gsmtc_title} — {clean_artist}" if clean_artist else gsmtc_title
            # Prefer GSMTC episode/media title if richer than the generic site tab title
            if len(gsmtc_full) >= len(raw_title) or " - " in raw_title or not state_playing:
                chosen_title = gsmtc_full

        video_title = truncate_rpc_text(chosen_title, 128, fallback=f"Watching on {site_label}")
        site_state = truncate_rpc_text(site_label, 128, fallback="Browser Video")
        thumb_url = resolve_browser_thumbnail_url(
            state.get("thumbnail_url"),
            state.get("url"),
            image_validator=image_validator,
        )
        large_img = thumb_url or icon_url
        payload: dict[str, Any] = {
            "profile": "media",
            "app_name": truncate_rpc_text(site_label, 128, fallback="Browser"),
            "rpc_type": 3,
            "stack_type": 3,
            "details": video_title,
            "state": site_state,
            "large_image": large_img,
            "large_text": video_title if thumb_url else site_state,
            "session_key": f"browser-video:{domain}:{video_title[:48]}",
        }
        # Only show corner small favicon badge when large_image is an actual video thumbnail
        if thumb_url and icon_url and thumb_url != icon_url:
            payload["small_image"] = icon_url
            payload["small_text"] = site_state

        cur_t = _safe_float(state.get("currentTime"))
        dur_t = _safe_float(state.get("duration"))
        recv_wall = _safe_float(state.get("received_wall")) or time.time()
        if (dur_t is None or dur_t <= 0) and gsmtc_matches and gsmtc_media:
            g_pos = _safe_float(gsmtc_media.get("position_sec"))
            g_dur = _safe_float(gsmtc_media.get("duration_sec"))
            if g_dur is not None and g_dur > 0:
                cur_t = g_pos if g_pos is not None else 0.0
                dur_t = g_dur
                recv_wall = _safe_float(gsmtc_media.get("updated_wall")) or time.time()

        if cur_t is not None and dur_t is not None and dur_t > 0 and cur_t <= dur_t + 2.0:
            start_ts = max(0, int(round(recv_wall - cur_t)))
            end_ts = start_ts + int(round(dur_t))
            payload["start_ts_override"] = start_ts
            payload["end_ts"] = end_ts
        return payload

    page_title = truncate_rpc_text(raw_title, 128, fallback="Browsing the Web")
    site_details = truncate_rpc_text(site_label, 128, fallback="Web Browser")
    return {
        "profile": "default",
        "app_name": site_details,
        "rpc_type": 0,
        "stack_type": 3,
        "details": site_details,
        "state": page_title,
        "large_image": icon_url,
        "large_text": site_details,
        "session_key": f"browser-site:{domain or 'browser'}",
    }


class BrowserBridgeServer:
    """Non-blocking daemon HTTP server on 127.0.0.1 receiving /browser-update POSTs."""

    def __init__(
        self,
        store: BrowserBridgeStateStore | None = None,
        host: str = "127.0.0.1",
        port: int = DEFAULT_BROWSER_BRIDGE_PORT,
    ):
        self.store = store or BrowserBridgeStateStore()
        self.host = host
        self.port = int(DEFAULT_BROWSER_BRIDGE_PORT if port is None else port)
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        return self._server is not None and self._thread is not None and self._thread.is_alive()

    def start(self) -> bool:
        if self.is_running:
            return True

        store = self.store
        server_ref = self

        class _BrowserBridgeHandler(BaseHTTPRequestHandler):
            def _send_json(self, status_code: int, body: dict[str, Any]) -> None:
                raw = json.dumps(body).encode("utf-8")
                self.send_response(status_code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Access-Control-Allow-Private-Network", "true")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_OPTIONS(self) -> None:  # noqa: N802
                self.send_response(204)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Access-Control-Allow-Private-Network", "true")
                self.end_headers()

            def do_GET(self) -> None:  # noqa: N802
                path = urllib.parse.urlparse(self.path).path
                if path in {"/health", "/status"}:
                    self._send_json(200, {"ok": True, "version": VERSION, **store.get_status()})
                    return
                self._send_json(404, {"ok": False, "error": "not found"})

            def do_POST(self) -> None:  # noqa: N802
                path = urllib.parse.urlparse(self.path).path
                if path != "/browser-update":
                    self._send_json(404, {"ok": False, "error": "not found"})
                    return
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    self._send_json(400, {"ok": False, "error": "invalid content-length"})
                    return
                if length <= 0 or length > MAX_BROWSER_BODY_BYTES:
                    self._send_json(400, {"ok": False, "error": "invalid body size"})
                    return
                try:
                    raw = self.rfile.read(length)
                    payload = json.loads(raw.decode("utf-8"))
                    stored = store.update(payload)
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "domain": stored.get("domain", ""),
                            "is_playing": bool(stored.get("is_playing")),
                        },
                    )
                except Exception as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})

            def log_message(self, format: str, *args) -> None:  # noqa: A003
                logger.debug("BrowserBridge HTTP: " + format, *args)

        try:
            ThreadingHTTPServer.allow_reuse_address = True
            srv = ThreadingHTTPServer((self.host, self.port), _BrowserBridgeHandler)
            srv.daemon_threads = True
            self.port = int(srv.server_address[1])
        except OSError as exc:
            logger.warning("Could not start Browser Bridge on %s:%s (%s)", self.host, self.port, exc)
            return False

        self._server = srv
        t = threading.Thread(target=srv.serve_forever, daemon=True, name="SmartRPCBrowserBridge")
        self._thread = t
        t.start()
        logger.info("Browser Bridge listening on http://%s:%d/browser-update", self.host, self.port)
        return True

    def stop(self) -> None:
        srv = self._server
        self._server = None
        if srv is not None:
            try:
                srv.shutdown()
            except Exception:
                pass
            try:
                srv.server_close()
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None
