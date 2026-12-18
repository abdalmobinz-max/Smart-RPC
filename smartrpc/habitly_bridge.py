"""Habitly Pro Firestore Telemetry Bridge for SmartRPC."""

from __future__ import annotations

import asyncio
import atexit
import base64
from datetime import datetime
import hashlib
import json
import logging
import os
import re
import threading
import time
from typing import Any, Callable
import urllib.error
import urllib.parse
import urllib.request
import weakref

from smartrpc import APP_NAME
from smartrpc.habitly_auth import (
    HABITLY_FIREBASE_PROJECT_ID,
    HABITLY_FIREBASE_WEB_API_KEY,
    get_shared_session_path,
    load_shared_session,
    refresh_session_token,
)
from smartrpc.paths import get_app_data_dir, get_exe_dir, is_frozen

logger = logging.getLogger(APP_NAME)

# ---------------------------------------------------------------------------
# Process & App Category Classification
# ---------------------------------------------------------------------------

GAME_EXE_MAP: dict[str, str] = {
    "minecraft.exe": "Minecraft",
    "minecraftlauncher.exe": "Minecraft Launcher",
    "javaw.exe": "Minecraft",
    "sklauncher.exe": "SKlauncher",
    "curseforge.exe": "CurseForge",
    "modrinth app.exe": "Modrinth App",
    "prism launcher.exe": "Prism Launcher",
    "prismlauncher.exe": "Prism Launcher",
    "cyberpunk2077.exe": "Cyberpunk 2077",
    "b1.exe": "Black Myth: Wukong",
    "b1-win64-shipping.exe": "Black Myth: Wukong",
    "rdr2.exe": "Red Dead Redemption 2",
    "playrdr2.exe": "Red Dead Redemption 2",
    "sekiro.exe": "Sekiro",
    "genshinimpact.exe": "Genshin Impact",
    "yuanshen.exe": "Genshin Impact",
    "valorant.exe": "Valorant",
    "valorant-win64-shipping.exe": "Valorant",
    "cs2.exe": "Counter-Strike 2",
    "eldenring.exe": "Elden Ring",
    "gta5.exe": "GTA V",
    "gtav.exe": "GTA V",
    "fortniteclient-win64-shipping.exe": "Fortnite",
    "rocketleague.exe": "Rocket League",
    "witcher3.exe": "The Witcher 3",
    "baldursgate3.exe": "Baldur's Gate 3",
    "bg3.exe": "Baldur's Gate 3",
    "bg3_dx11.exe": "Baldur's Gate 3",
    "hollow_knight.exe": "Hollow Knight",
    "stardew valley.exe": "Stardew Valley",
    "terraria.exe": "Terraria",
    "robloxplayerbeta.exe": "Roblox",
    "osu!.exe": "osu!",
}

GAME_TITLE_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("minecraft", "Minecraft"),
    ("sklauncher", "SKlauncher"),
    ("cyberpunk 2077", "Cyberpunk 2077"),
    ("black myth: wukong", "Black Myth: Wukong"),
    ("red dead redemption 2", "Red Dead Redemption 2"),
    ("red dead redemption", "Red Dead Redemption 2"),
    ("sekiro", "Sekiro"),
    ("genshin impact", "Genshin Impact"),
    ("elden ring", "Elden Ring"),
)

FOCUS_EXE_MAP: dict[str, str] = {
    "antigravity.exe": "Antigravity",
    "antigravity ide.exe": "Antigravity",
    "code.exe": "VS Code",
    "code - insiders.exe": "VS Code",
    "cursor.exe": "Cursor",
    "idea64.exe": "IntelliJ IDEA",
    "idea.exe": "IntelliJ IDEA",
    "pycharm64.exe": "PyCharm",
    "webstorm64.exe": "WebStorm",
    "clion64.exe": "CLion",
    "devenv.exe": "Visual Studio",
    "blender.exe": "Blender",
    "adobe premiere pro.exe": "Adobe Premiere Pro",
    "resolve.exe": "DaVinci Resolve",
    "davinci resolve.exe": "DaVinci Resolve",
    "photoshop.exe": "Adobe Photoshop",
    "lightroom.exe": "Adobe Lightroom",
    "adobe lightroom classic.exe": "Adobe Lightroom",
    "lightroom classic.exe": "Adobe Lightroom",
    "afterfx.exe": "After Effects",
    "illustrator.exe": "Adobe Illustrator",
    "acrobat.exe": "Adobe Acrobat",
    "acrord32.exe": "Adobe Acrobat",
    "fusion360.exe": "Fusion 360",
    "python.exe": "Python",
    "pythonw.exe": "Python",
    "py.exe": "Python",
    "node.exe": "Node.js",
    "windowsterminal.exe": "Terminal",
    "wt.exe": "Terminal",
    "powershell.exe": "PowerShell",
    "pwsh.exe": "PowerShell",
    "cmd.exe": "Terminal",
    "wezterm-gui.exe": "Terminal",
    "obsidian.exe": "Obsidian",
    "notion.exe": "Notion",
    "figma.exe": "Figma",
    "winword.exe": "Microsoft Word",
    "excel.exe": "Microsoft Excel",
    "powerpnt.exe": "Microsoft PowerPoint",
    "onenote.exe": "Microsoft OneNote",
    "office.exe": "Microsoft Office",
    "claude.exe": "Claude",
    "anki.exe": "Anki",
}

FOCUS_WEB_EXES: set[str] = {"figma", "notion", "office", "claude", "chatgpt", "copilot"}

FOCUS_APP_NAMES: set[str] = {
    "Antigravity",
    "VS Code",
    "Cursor",
    "IntelliJ IDEA",
    "Blender",
    "Adobe Premiere Pro",
    "DaVinci Resolve",
    "Adobe Photoshop",
    "Adobe Lightroom",
    "Adobe Acrobat",
    "Fusion 360",
    "Python",
    "Obsidian",
    "Notion",
    "Figma",
    "Microsoft Word",
    "Microsoft Excel",
    "Microsoft PowerPoint",
    "Microsoft OneNote",
    "Microsoft Office",
    "Claude",
    "Claude Code",
}


def sanitize_app_name(name: str) -> str:
    """Normalize app name so it is safe as a Firestore map key."""
    cleaned = re.sub(r"[./~*\[\]`\\]+", " ", (name or "").strip())
    cleaned = " ".join(cleaned.split())
    return (cleaned or "Desktop")[:80]


def classify_activity(
    exe: str | None,
    title: str | None = "",
    app_name: str | None = "",
    is_game_fg: bool = False,
    web_exe: str | None = None,
) -> tuple[str, str]:
    """Classify a detected window/app into (category, display_app_name).

    Categories: 'gaming', 'focus', 'other'.
    """
    exe_l = (exe or "").strip().lower()
    title_l = (title or "").strip().lower()
    web_l = (web_exe or "").strip().lower()
    candidate_name = (app_name or "").strip()

    # 1. Explicit gaming checks (must precede pinned-work-app check because SmartRPC pins work apps over games)
    if exe_l in GAME_EXE_MAP:
        mapped = GAME_EXE_MAP[exe_l]
        if exe_l == "javaw.exe" and "minecraft" not in title_l:
            mapped = "Java Game"
        return "gaming", sanitize_app_name(mapped)

    for kw, game_label in GAME_TITLE_KEYWORDS:
        if kw in title_l:
            return "gaming", sanitize_app_name(game_label)

    if is_game_fg:
        fallback = exe_l.replace(".exe", "").replace("_", " ").title() if exe_l else (candidate_name or "Game")
        return "gaming", sanitize_app_name(fallback)

    # 2. Focus / productivity / creative apps
    if exe_l in FOCUS_EXE_MAP:
        return "focus", sanitize_app_name(FOCUS_EXE_MAP[exe_l])

    if web_l in FOCUS_WEB_EXES:
        return "focus", sanitize_app_name(candidate_name or web_l.title())

    if candidate_name in FOCUS_APP_NAMES:
        return "focus", sanitize_app_name(candidate_name)

    if "claude" in title_l and exe_l in {"windowsterminal.exe", "wt.exe", "cmd.exe", "powershell.exe", "pwsh.exe"}:
        return "focus", "Claude Code"

    # 3. Ecosystem apps, media players (Spotify / Mood Player) & everything else
    if exe_l in {"habitlypro.exe", "habitly-pro-v1.0.0.exe"} or candidate_name.lower() in {"habitlypro", "habitly pro"}:
        return "other", "Habitly Pro"
    if exe_l.startswith("smartrpc"):
        return "other", "SmartRPC"
    if exe_l == "spotify.exe" or candidate_name.lower() == "spotify":
        return "other", "Spotify"
    if "mood player" in title_l or "mood player" in candidate_name.lower():
        return "other", "Mood Player"
    if candidate_name and candidate_name not in {"Desktop", "Windows"}:
        return "other", sanitize_app_name(candidate_name)
    if exe_l:
        clean = exe_l.replace(".exe", "").replace("_", " ").title()
        return "other", sanitize_app_name(clean)
    return "other", "Desktop"


# ---------------------------------------------------------------------------
# Pure-Python RS256 JWT Signer (zero-dependency fallback for Firestore REST)
# ---------------------------------------------------------------------------

def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _read_asn1_len(buf: bytes, pos: int) -> tuple[int, int]:
    first = buf[pos]
    pos += 1
    if first < 0x80:
        return first, pos
    n_bytes = first & 0x7F
    val = int.from_bytes(buf[pos : pos + n_bytes], "big")
    return val, pos + n_bytes


def _read_asn1_tlv(buf: bytes, pos: int) -> tuple[int, bytes, int]:
    tag = buf[pos]
    length, start = _read_asn1_len(buf, pos + 1)
    end = start + length
    return tag, buf[start:end], end


def _parse_pkcs8_rsa_key(pem_text: str) -> tuple[int, int]:
    """Parse an unencrypted PKCS#8 or PKCS#1 RSA private key PEM into (modulus_n, private_exp_d)."""
    lines = [ln.strip() for ln in pem_text.strip().splitlines() if ln.strip() and not ln.startswith("-----")]
    der = base64.b64decode("".join(lines))
    tag, seq_body, _ = _read_asn1_tlv(der, 0)
    if tag != 0x30:
        raise ValueError("Invalid RSA private key DER sequence")

    pos = 0
    _, _, pos = _read_asn1_tlv(seq_body, pos)  # version
    next_tag, next_val, next_pos = _read_asn1_tlv(seq_body, pos)
    if next_tag == 0x30:
        # PKCS#8 PrivateKeyInfo -> AlgorithmIdentifier then OCTET STRING wrapping PKCS#1 RSAPrivateKey
        oct_tag, pkcs1_der, _ = _read_asn1_tlv(seq_body, next_pos)
        if oct_tag != 0x04:
            raise ValueError("Expected PKCS#8 OCTET STRING")
        _, rsa_body, _ = _read_asn1_tlv(pkcs1_der, 0)
        rpos = 0
        _, _, rpos = _read_asn1_tlv(rsa_body, rpos)  # version
        _, n_bytes, rpos = _read_asn1_tlv(rsa_body, rpos)
        _, _e_bytes, rpos = _read_asn1_tlv(rsa_body, rpos)
        _, d_bytes, rpos = _read_asn1_tlv(rsa_body, rpos)
    else:
        # PKCS#1 RSAPrivateKey directly
        n_bytes = next_val
        _, _e_bytes, rpos = _read_asn1_tlv(seq_body, next_pos)
        _, d_bytes, rpos = _read_asn1_tlv(seq_body, rpos)

    return int.from_bytes(n_bytes, "big"), int.from_bytes(d_bytes, "big")


def _sign_rs256_pure_python(signing_input: bytes, pem_key: str) -> bytes:
    """Sign bytes with RSASSA-PKCS1-v1_5 using SHA-256 without external crypto libs."""
    n, d = _parse_pkcs8_rsa_key(pem_key)
    k = (n.bit_length() + 7) // 8
    digest = hashlib.sha256(signing_input).digest()
    # DER DigestInfo prefix for SHA-256
    digest_info = (
        b"\x30\x31\x30\x0d\x06\x09\x60\x86\x48\x01\x65\x03\x04\x02\x01\x05\x00\x04\x20" + digest
    )
    ps_len = k - len(digest_info) - 3
    if ps_len < 8:
        raise ValueError("RSA key too short for SHA-256 signature")
    em = b"\x00\x01" + (b"\xff" * ps_len) + b"\x00" + digest_info
    sig_int = pow(int.from_bytes(em, "big"), d, n)
    return sig_int.to_bytes(k, "big")


def _sign_rs256(signing_input: bytes, pem_key: str) -> bytes:
    """Sign JWT input using cryptography if available, else pure-Python RSA."""
    try:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding

        key = serialization.load_pem_private_key(pem_key.encode("utf-8"), password=None)
        return key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    except ImportError:
        return _sign_rs256_pure_python(signing_input, pem_key)


def resolve_habitly_session_path(session_file: str | None = None) -> str:
    """Return path to the common Habitly Ecosystem Google OAuth session.json."""
    return get_shared_session_path(session_file)


def has_valid_habitly_session(uid: str = "", session_file: str | None = None) -> tuple[bool, str]:
    """Check whether Habitly Ecosystem has an active shared Google OAuth session."""
    data = load_shared_session(session_file)
    if not data:
        return False, ""
    sess_uid = str(data.get("uid") or "").strip()
    clean_uid = (uid or "").strip()
    if clean_uid and clean_uid != sess_uid:
        return False, sess_uid
    return True, sess_uid


# ---------------------------------------------------------------------------
# Habitly Telemetry Bridge
# ---------------------------------------------------------------------------

class HabitlyTelemetryBridge:
    """Buffers active window durations and atomically flushes telemetry to Firestore."""

    FIRESTORE_SCOPE = "https://www.googleapis.com/auth/datastore"

    def __init__(
        self,
        uid: str = "",
        service_account_path: str = "habitly-service-account.json",
        flush_interval: float = 30.0,
        sync_poll_interval: float = 30.0,
        history_file: str | None = None,
        session_file: str | None = None,
    ):
        self.uid = (uid or "").strip()
        self.service_account_path = (service_account_path or "").strip()
        self.flush_interval = max(10.0, float(flush_interval or 30.0))
        self.sync_poll_interval = max(10.0, float(sync_poll_interval or 30.0))
        self.history_file = history_file or os.path.join(get_app_data_dir(), "telemetry_history.json")
        self.session_file = session_file

        self._lock = threading.Lock()
        self._current_date = datetime.now().strftime("%Y-%m-%d")
        # Pending delta waiting to be flushed to Firestore
        self._category_seconds: dict[str, float] = {"gaming": 0.0, "focus": 0.0, "other": 0.0}
        self._app_seconds: dict[str, float] = {}
        # Persistent whole-day cumulative totals & session logs (never cleared on flush)
        self._daily_history: dict[str, dict[str, Any]] = self._load_history()
        self._last_history_save_mono = time.monotonic()
        self._last_flush_mono = time.monotonic()
        self._last_flush_utc: str | None = None
        self._last_error: str | None = None
        self._connected: bool = False
        self._current_category = "other"
        self._current_app = "Idle"

        # Backend state
        self._backend: str = "unconfigured"
        self._project_id: str = ""
        self._sa_data: dict[str, Any] | None = None
        self._firestore_client: Any = None
        self._firestore_mod: Any = None
        self._access_token: str | None = None
        self._token_expiry: float = 0.0

        # Remote sync listener state
        self._snapshot_watch: Any = None
        self._poll_stop = threading.Event()
        self._poll_thread: threading.Thread | None = None
        self._on_remote_sync_change: Callable[[bool], None] | None = None
        self._last_remote_sync: bool | None = None

        self._init_backend()
        bridge_ref = weakref.ref(self)

        def _atexit_flush() -> None:
            inst = bridge_ref()
            if inst is not None and inst.is_configured:
                try:
                    inst.flush()
                except Exception:
                    pass

        atexit.register(_atexit_flush)

    @staticmethod
    def resolve_service_account_path(path: str) -> str:
        if not path:
            return ""
        expanded = os.path.expanduser(path)
        if os.path.isabs(expanded):
            return expanded
        # Check %APPDATA%\SmartRPC first, then executable dir, then current working dir
        for base in (get_app_data_dir(), get_exe_dir(), os.getcwd()):
            candidate = os.path.join(base, expanded)
            if os.path.exists(candidate):
                return candidate
        return os.path.join(get_app_data_dir(), expanded)

    def _load_habitly_session(self) -> dict[str, Any] | None:
        data = load_shared_session(self.session_file)
        return data if data else None

    def _init_backend(self) -> None:
        sess = self._load_habitly_session()
        sess_uid = str(sess.get("uid") or "").strip() if sess else ""
        if not self.uid and sess_uid:
            self.uid = sess_uid

        resolved = self.resolve_service_account_path(self.service_account_path)
        self._resolved_sa_path = resolved
        if self.uid and resolved and os.path.exists(resolved):
            try:
                with open(resolved, "r", encoding="utf-8") as f:
                    sa = json.load(f)
                if not isinstance(sa, dict) or not sa.get("project_id") or not sa.get("private_key"):
                    raise ValueError("Service account JSON missing project_id or private_key")
                self._sa_data = sa
                self._project_id = str(sa["project_id"])
            except Exception as exc:
                self._last_error = f"Invalid service account file: {exc}"
                self._backend = "error"
                logger.warning("Habitly bridge disabled: %s", self._last_error)
                return

            # Try firebase-admin / google-cloud-firestore first
            try:
                import firebase_admin
                from firebase_admin import credentials, firestore

                app_name = f"habitly_telemetry_{id(self)}"
                cred = credentials.Certificate(resolved)
                fb_app = firebase_admin.initialize_app(cred, name=app_name)
                self._firestore_client = firestore.client(app=fb_app)
                self._firestore_mod = firestore
                self._backend = "firebase-admin"
                self._last_error = None
                logger.info("Habitly telemetry bridge ready (firebase-admin SDK, project=%s).", self._project_id)
                return
            except ImportError:
                pass
            except Exception as exc:
                logger.debug("firebase-admin init failed (%s), trying google-cloud-firestore", exc)

            try:
                from google.cloud import firestore

                self._firestore_client = firestore.Client.from_service_account_json(resolved)
                self._firestore_mod = firestore
                self._backend = "google-cloud-firestore"
                self._last_error = None
                logger.info("Habitly telemetry bridge ready (google-cloud-firestore, project=%s).", self._project_id)
                return
            except ImportError:
                pass
            except Exception as exc:
                logger.debug("google-cloud-firestore init failed (%s), falling back to REST API", exc)

            # Fallback: Firestore REST API via Service Account JWT
            self._backend = "rest"
            self._last_error = None
            logger.info("Habitly telemetry bridge ready (Firestore REST fallback, project=%s).", self._project_id)
            return

        # Priority 2: Reuse Habitly Pro Desktop Google OAuth session (%APPDATA%\HabitlyPro\session.json)
        if sess and self.uid and sess_uid == self.uid:
            self._sa_data = None
            self._project_id = str(sess.get("projectId") or HABITLY_FIREBASE_PROJECT_ID)
            self._backend = "habitly-google-oauth"
            self._last_error = None
            logger.info(
                "Habitly telemetry bridge ready (Habitly Pro Google session, uid=%s).",
                self.uid,
            )
            return

        if self.uid and sess_uid and sess_uid != self.uid:
            self._last_error = (
                f"UID mismatch: SmartRPC has {self.uid[:8]}…, Habitly Pro is signed in as {sess_uid[:8]}…"
            )
        self._backend = "unconfigured"

    def reconfigure(
        self,
        uid: str,
        service_account_path: str,
        flush_interval: float = 30.0,
        sync_poll_interval: float = 30.0,
    ) -> None:
        raw_uid = (uid or "").strip()
        new_path = (service_account_path or "").strip()
        self.flush_interval = max(10.0, float(flush_interval or 30.0))
        self.sync_poll_interval = max(10.0, float(sync_poll_interval or 30.0))
        if not raw_uid:
            _, sess_uid = has_valid_habitly_session(session_file=self.session_file)
            new_uid = sess_uid
        else:
            new_uid = raw_uid
        if (
            new_uid != self.uid
            or new_path != self.service_account_path
            or self._backend in {"unconfigured", "error"}
        ):
            self.stop_sync_listener()
            self.uid = new_uid
            self.service_account_path = new_path
            self._connected = False
            self._access_token = None
            self._token_expiry = 0.0
            self._firestore_client = None
            self._init_backend()

    def send_heartbeat(self, status: str = "online") -> bool:
        """Write an immediate telemetry status heartbeat ('online' or 'paused') to Firestore."""
        if not self.is_configured:
            self._connected = False
            return False
        clean_status = status if status in {"online", "paused", "offline"} else "online"
        date_str = datetime.now().strftime("%Y-%m-%d")
        try:
            if self._backend in {"firebase-admin", "google-cloud-firestore"}:
                fs = self._firestore_mod
                doc_ref = (
                    self._firestore_client.collection("users")
                    .document(self.uid)
                    .collection("telemetry")
                    .document(date_str)
                )
                doc_ref.set(
                    {
                        "source": "smart-rpc",
                        "status": clean_status,
                        "updatedAt": fs.SERVER_TIMESTAMP,
                    },
                    merge=True,
                )
            elif self._backend in {"rest", "habitly-google-oauth"}:
                doc_name = self._doc_resource_name("users", self.uid, "telemetry", date_str)
                commit_url = (
                    f"https://firestore.googleapis.com/v1/projects/{self._project_id}"
                    f"/databases/(default)/documents:commit"
                )
                body = {
                    "writes": [
                        {
                            "update": {
                                "name": doc_name,
                                "fields": {
                                    "source": {"stringValue": "smart-rpc"},
                                    "status": {"stringValue": clean_status},
                                },
                            },
                            "updateMask": {"fieldPaths": ["source", "status"]},
                        },
                        {
                            "transform": {
                                "document": doc_name,
                                "fieldTransforms": [
                                    {"fieldPath": "updatedAt", "setToServerValue": "REQUEST_TIME"}
                                ],
                            }
                        },
                    ]
                }
                self._rest_request("POST", commit_url, body)
            self._connected = clean_status == "online"
            self._last_error = None
            logger.info("Sent Habitly telemetry heartbeat [%s] (status=%s).", date_str, clean_status)
            return True
        except Exception as exc:
            self._connected = False
            self._last_error = str(exc)
            logger.warning("Habitly heartbeat failed: %s", exc)
            return False

    async def send_heartbeat_async(self, status: str = "online") -> bool:
        return await asyncio.to_thread(self.send_heartbeat, status)

    @property
    def is_configured(self) -> bool:
        return (
            self._backend in {"firebase-admin", "google-cloud-firestore", "rest", "habitly-google-oauth"}
            and bool(self.uid)
        )

    def _load_history(self) -> dict[str, dict[str, Any]]:
        try:
            if self.history_file and os.path.exists(self.history_file):
                with open(self.history_file, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    return raw
        except Exception:
            pass
        return {}

    def _save_history_locked(self) -> None:
        if not self.history_file:
            return
        try:
            parent = os.path.dirname(os.path.abspath(self.history_file))
            os.makedirs(parent, exist_ok=True)
            tmp_path = f"{self.history_file}.tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(self._daily_history, f, indent=2)
            os.replace(tmp_path, self.history_file)
        except Exception as exc:
            logger.debug("Could not persist telemetry_history.json: %s", exc)

    def _ensure_day_bucket_locked(self, date_str: str) -> dict[str, Any]:
        bucket = self._daily_history.get(date_str)
        if not isinstance(bucket, dict):
            bucket = {
                "gaming": 0.0,
                "focus": 0.0,
                "other": 0.0,
                "apps": {},
                "appCategories": {},
                "logs": [],
            }
            self._daily_history[date_str] = bucket
        bucket.setdefault("gaming", 0.0)
        bucket.setdefault("focus", 0.0)
        bucket.setdefault("other", 0.0)
        bucket.setdefault("apps", {})
        bucket.setdefault("appCategories", {})
        bucket.setdefault("logs", [])
        return bucket

    def record_activity(self, meta: dict[str, Any], effective_data: dict[str, Any] | None, elapsed_sec: float) -> None:
        """Accumulate elapsed seconds for the current foreground activity."""
        if elapsed_sec <= 0:
            return
        if meta.get("is_shell") or meta.get("blocked"):
            return

        exe = meta.get("raw_exe") or meta.get("exe") or ""
        title = meta.get("title") or ""
        app_name = (effective_data or {}).get("app_name", "")
        is_game_fg = bool(meta.get("is_game_fg", False))
        web_exe = meta.get("web_exe")
        category, display_app = classify_activity(exe, title, app_name, is_game_fg=is_game_fg, web_exe=web_exe)

        now_dt = datetime.now()
        today = now_dt.strftime("%Y-%m-%d")
        now_hms = now_dt.strftime("%H:%M:%S")
        rollover_payload = None
        with self._lock:
            if today != self._current_date:
                rollover_payload = self._drain_buffer_locked()
                self._current_date = today
                self._save_history_locked()

            # 1. Pending delta for Firestore Increment
            self._category_seconds[category] = self._category_seconds.get(category, 0.0) + elapsed_sec
            self._app_seconds[display_app] = self._app_seconds.get(display_app, 0.0) + elapsed_sec
            self._current_category = category
            self._current_app = display_app

            # 2. Cumulative whole-day record (never cleared on flush)
            bucket = self._ensure_day_bucket_locked(today)
            bucket[category] = float(bucket.get(category, 0.0)) + elapsed_sec
            bucket["apps"][display_app] = float(bucket["apps"].get(display_app, 0.0)) + elapsed_sec
            bucket["appCategories"][display_app] = category

            logs: list[dict[str, Any]] = bucket["logs"]
            if logs and logs[-1].get("app") == display_app and logs[-1].get("category") == category:
                logs[-1]["end"] = now_hms
                logs[-1]["seconds"] = round(float(logs[-1].get("seconds", 0.0)) + elapsed_sec, 1)
                if title:
                    logs[-1]["title"] = title[:100]
            else:
                logs.append(
                    {
                        "app": display_app,
                        "category": category,
                        "title": title[:100] if title else display_app,
                        "start": now_hms,
                        "end": now_hms,
                        "seconds": round(elapsed_sec, 1),
                    }
                )
                if len(logs) > 400:
                    del logs[: len(logs) - 400]

            if (time.monotonic() - self._last_history_save_mono) >= 15.0:
                self._last_history_save_mono = time.monotonic()
                self._save_history_locked()

        if rollover_payload:
            self._write_payload(*rollover_payload)

    def _drain_buffer_locked(self) -> tuple[str, dict[str, float], dict[str, float]] | None:
        total = sum(self._category_seconds.values())
        if total < 1.0:
            return None
        date_str = self._current_date
        cats = dict(self._category_seconds)
        apps = dict(self._app_seconds)
        self._category_seconds = {"gaming": 0.0, "focus": 0.0, "other": 0.0}
        self._app_seconds = {}
        return date_str, cats, apps

    def should_flush(self) -> bool:
        return (time.monotonic() - self._last_flush_mono) >= self.flush_interval

    def flush(self) -> bool:
        """Persist whole-day ledger locally and flush pending delta to Firestore."""
        with self._lock:
            self._last_flush_mono = time.monotonic()
            self._save_history_locked()
            if not self.is_configured:
                # Keep pending delta intact when Firestore bridge isn't configured yet
                return False
            payload = self._drain_buffer_locked()
        if payload is None:
            return True
        ok = self._write_payload(*payload)
        if not ok:
            # Restore buffered seconds on transient network failure so no data is lost
            date_str, cats, apps = payload
            with self._lock:
                if date_str == self._current_date:
                    for k, v in cats.items():
                        self._category_seconds[k] = self._category_seconds.get(k, 0.0) + v
                    for k, v in apps.items():
                        self._app_seconds[k] = self._app_seconds.get(k, 0.0) + v
        return ok

    def get_daily_snapshot(self, date_str: str | None = None) -> dict[str, Any]:
        """Return cumulative whole-day totals (in minutes) and logs for date_str."""
        target = date_str or datetime.now().strftime("%Y-%m-%d")
        with self._lock:
            bucket = self._daily_history.get(target)
            if not isinstance(bucket, dict):
                return {
                    "date": target,
                    "gamingMinutes": 0.0,
                    "focusMinutes": 0.0,
                    "otherMinutes": 0.0,
                    "apps": {},
                    "appCategories": {},
                    "logs": [],
                    "source": "smart-rpc",
                }
            return {
                "date": target,
                "gamingMinutes": round(float(bucket.get("gaming", 0.0)) / 60.0, 2),
                "focusMinutes": round(float(bucket.get("focus", 0.0)) / 60.0, 2),
                "otherMinutes": round(float(bucket.get("other", 0.0)) / 60.0, 2),
                "apps": {
                    k: round(float(v) / 60.0, 2)
                    for k, v in (bucket.get("apps") or {}).items()
                    if float(v) > 0
                },
                "appCategories": dict(bucket.get("appCategories") or {}),
                "logs": [dict(entry) for entry in (bucket.get("logs") or [])],
                "source": "smart-rpc",
            }

    def get_all_history_snapshots(self) -> dict[str, dict[str, Any]]:
        """Return cumulative snapshots for every locally recorded date."""
        with self._lock:
            dates = list(self._daily_history.keys())
        return {d: self.get_daily_snapshot(d) for d in dates}

    async def flush_async(self) -> bool:
        return await asyncio.to_thread(self.flush)

    def _write_payload(self, date_str: str, cats: dict[str, float], apps: dict[str, float]) -> bool:
        gaming_mins = round(cats.get("gaming", 0.0) / 60.0, 2)
        focus_mins = round(cats.get("focus", 0.0) / 60.0, 2)
        other_mins = round(cats.get("other", 0.0) / 60.0, 2)
        app_mins = {
            sanitize_app_name(k): round(v / 60.0, 2)
            for k, v in apps.items()
            if round(v / 60.0, 2) > 0
        }
        if gaming_mins <= 0 and focus_mins <= 0 and other_mins <= 0 and not app_mins:
            return True

        try:
            if self._backend in {"firebase-admin", "google-cloud-firestore"}:
                self._write_sdk(date_str, gaming_mins, focus_mins, other_mins, app_mins)
            elif self._backend in {"rest", "habitly-google-oauth"}:
                self._write_rest(date_str, gaming_mins, focus_mins, other_mins, app_mins)
            else:
                return False
            self._last_flush_utc = datetime.now().strftime("%H:%M:%S")
            self._connected = True
            self._last_error = None
            logger.info(
                "Flushed Habitly telemetry [%s]: gaming=%.2fm, focus=%.2fm, other=%.2fm (%d apps)",
                date_str,
                gaming_mins,
                focus_mins,
                other_mins,
                len(app_mins),
            )
            return True
        except Exception as exc:
            self._last_error = str(exc)
            logger.warning("Failed to flush Habitly telemetry [%s]: %s", date_str, exc)
            return False

    def _write_sdk(
        self,
        date_str: str,
        gaming_mins: float,
        focus_mins: float,
        other_mins: float,
        app_mins: dict[str, float],
    ) -> None:
        fs = self._firestore_mod
        doc_ref = (
            self._firestore_client.collection("users")
            .document(self.uid)
            .collection("telemetry")
            .document(date_str)
        )
        payload: dict[str, Any] = {
            "source": "smart-rpc",
            "status": "online",
            "updatedAt": fs.SERVER_TIMESTAMP,
        }
        if gaming_mins > 0:
            payload["gamingMinutes"] = fs.Increment(gaming_mins)
        if focus_mins > 0:
            payload["focusMinutes"] = fs.Increment(focus_mins)
        if other_mins > 0:
            payload["otherMinutes"] = fs.Increment(other_mins)
        if app_mins:
            payload["apps"] = {name: fs.Increment(mins) for name, mins in app_mins.items()}
        doc_ref.set(payload, merge=True)

    # ------------------------------------------------------------------ REST API
    def _get_user_session_token(self) -> str:
        now = time.time()
        if self._access_token and now < (self._token_expiry - 60):
            return self._access_token

        sess = self._load_habitly_session()
        if not sess:
            raise RuntimeError("No active Google session; sign in with Google in SmartRPC or Habitly Pro.")

        id_token = refresh_session_token(sess, session_file=self.session_file)
        reloaded = self._load_habitly_session() or sess
        self._access_token = id_token
        self._token_expiry = float(reloaded.get("expiresAt") or (now + 3600))
        return id_token

    def _get_rest_token(self) -> str:
        if self._backend == "habitly-google-oauth":
            return self._get_user_session_token()

        now = time.time()
        if self._access_token and now < (self._token_expiry - 60):
            return self._access_token

        try:
            import google.auth.transport.requests
            from google.oauth2 import service_account

            creds = service_account.Credentials.from_service_account_file(
                self._resolved_sa_path, scopes=[self.FIRESTORE_SCOPE]
            )
            creds.refresh(google.auth.transport.requests.Request())
            self._access_token = creds.token
            self._token_expiry = now + 3300
            return self._access_token
        except ImportError:
            pass

        sa = self._sa_data or {}
        token_uri = sa.get("token_uri") or "https://oauth2.googleapis.com/token"
        iat = int(now)
        exp = iat + 3600
        header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
        claims = _b64url(
            json.dumps(
                {
                    "iss": sa["client_email"],
                    "scope": self.FIRESTORE_SCOPE,
                    "aud": token_uri,
                    "iat": iat,
                    "exp": exp,
                },
                separators=(",", ":"),
            ).encode("utf-8")
        )
        signing_input = f"{header}.{claims}".encode("ascii")
        sig = _b64url(_sign_rs256(signing_input, sa["private_key"]))
        assertion = f"{header}.{claims}.{sig}"
        body = urllib.parse.urlencode(
            {
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": assertion,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            token_uri,
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        self._access_token = data["access_token"]
        self._token_expiry = now + float(data.get("expires_in", 3600))
        return self._access_token

    def _rest_request(self, method: str, url: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        token = self._get_rest_token()
        raw = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Authorization": f"Bearer {token}"}
        if raw is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=raw, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                text = resp.read().decode("utf-8")
                return json.loads(text) if text else {}
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            if exc.code == 401:
                self._access_token = None
                self._token_expiry = 0.0
            if exc.code == 404:
                return {}
            raise RuntimeError(f"HTTP {exc.code}: {detail[:240]}") from exc

    def _doc_resource_name(self, *segments: str) -> str:
        quoted = "/".join(urllib.parse.quote(seg, safe="") for seg in segments)
        return f"projects/{self._project_id}/databases/(default)/documents/{quoted}"

    def _write_rest(
        self,
        date_str: str,
        gaming_mins: float,
        focus_mins: float,
        other_mins: float,
        app_mins: dict[str, float],
    ) -> None:
        doc_name = self._doc_resource_name("users", self.uid, "telemetry", date_str)
        transforms: list[dict[str, Any]] = [
            {"fieldPath": "updatedAt", "setToServerValue": "REQUEST_TIME"}
        ]
        if gaming_mins > 0:
            transforms.append({"fieldPath": "gamingMinutes", "increment": {"doubleValue": gaming_mins}})
        if focus_mins > 0:
            transforms.append({"fieldPath": "focusMinutes", "increment": {"doubleValue": focus_mins}})
        if other_mins > 0:
            transforms.append({"fieldPath": "otherMinutes", "increment": {"doubleValue": other_mins}})
        for app_name, mins in app_mins.items():
            escaped = app_name.replace("\\", "\\\\").replace("`", "\\`")
            transforms.append({"fieldPath": f"apps.`{escaped}`", "increment": {"doubleValue": mins}})

        commit_url = (
            f"https://firestore.googleapis.com/v1/projects/{self._project_id}"
            f"/databases/(default)/documents:commit"
        )
        body = {
            "writes": [
                {
                    "update": {
                        "name": doc_name,
                        "fields": {
                            "source": {"stringValue": "smart-rpc"},
                            "status": {"stringValue": "online"},
                        },
                    },
                    "updateMask": {"fieldPaths": ["source", "status"]},
                },
                {
                    "transform": {
                        "document": doc_name,
                        "fieldTransforms": transforms,
                    }
                },
            ]
        }
        self._rest_request("POST", commit_url, body)

    # ------------------------------------------------------------------ Two-way rpcSyncEnabled Sync
    def fetch_remote_sync_enabled(self) -> bool | None:
        """Read users/{uid}.settings.rpcSyncEnabled from Firestore."""
        if not self.is_configured:
            return None
        try:
            if self._backend in {"firebase-admin", "google-cloud-firestore"}:
                snap = self._firestore_client.collection("users").document(self.uid).get()
                if not snap.exists:
                    return None
                data = snap.to_dict() or {}
                val = (data.get("settings") or {}).get("rpcSyncEnabled")
                return bool(val) if isinstance(val, bool) else None

            url = f"https://firestore.googleapis.com/v1/{self._doc_resource_name('users', self.uid)}"
            doc_json = self._rest_request("GET", url)
            settings_fields = (
                ((doc_json.get("fields") or {}).get("settings") or {})
                .get("mapValue", {})
                .get("fields", {})
            )
            if "rpcSyncEnabled" in settings_fields and "booleanValue" in settings_fields["rpcSyncEnabled"]:
                return bool(settings_fields["rpcSyncEnabled"]["booleanValue"])
            return None
        except Exception as exc:
            logger.debug("Could not fetch remote rpcSyncEnabled: %s", exc)
            return None

    def push_sync_enabled(self, enabled: bool) -> bool:
        """Write users/{uid}.settings.rpcSyncEnabled and telemetry status to Firestore."""
        if not self.is_configured:
            return False
        self._last_remote_sync = bool(enabled)
        ok = False
        try:
            if self._backend in {"firebase-admin", "google-cloud-firestore"}:
                fs = self._firestore_mod
                self._firestore_client.collection("users").document(self.uid).set(
                    {
                        "settings": {"rpcSyncEnabled": bool(enabled)},
                        "updatedAt": fs.SERVER_TIMESTAMP,
                    },
                    merge=True,
                )
                ok = True
            else:
                doc_name = self._doc_resource_name("users", self.uid)
                url = (
                    f"https://firestore.googleapis.com/v1/{doc_name}"
                    "?updateMask.fieldPaths=settings.rpcSyncEnabled"
                )
                self._rest_request(
                    "PATCH",
                    url,
                    {
                        "fields": {
                            "settings": {
                                "mapValue": {
                                    "fields": {
                                        "rpcSyncEnabled": {"booleanValue": bool(enabled)}
                                    }
                                }
                            }
                        }
                    },
                )
                ok = True
        except Exception as exc:
            logger.warning("Failed to push rpcSyncEnabled to Firestore: %s", exc)
        self.send_heartbeat("online" if enabled else "paused")
        return ok

    def start_sync_listener(self, on_change: Callable[[bool], None]) -> None:
        """Listen for remote changes to users/{uid}.settings.rpcSyncEnabled."""
        self.stop_sync_listener()
        self._on_remote_sync_change = on_change
        if not self.is_configured:
            return

        if self._backend in {"firebase-admin", "google-cloud-firestore"}:
            try:
                doc_ref = self._firestore_client.collection("users").document(self.uid)

                def _on_snapshot(doc_snaps, _changes, _read_time):
                    for snap in doc_snaps:
                        if not snap.exists:
                            continue
                        data = snap.to_dict() or {}
                        val = (data.get("settings") or {}).get("rpcSyncEnabled")
                        if isinstance(val, bool) and val != self._last_remote_sync:
                            self._last_remote_sync = val
                            if self._on_remote_sync_change:
                                self._on_remote_sync_change(val)

                self._snapshot_watch = doc_ref.on_snapshot(_on_snapshot)
                return
            except Exception as exc:
                logger.debug("Snapshot listener unavailable (%s); falling back to polling", exc)

        self._poll_stop.clear()

        def _poll_loop() -> None:
            while not self._poll_stop.wait(self.sync_poll_interval):
                try:
                    val = self.fetch_remote_sync_enabled()
                    if isinstance(val, bool) and val != self._last_remote_sync:
                        self._last_remote_sync = val
                        if self._on_remote_sync_change:
                            self._on_remote_sync_change(val)
                except Exception as exc:
                    logger.debug("Remote sync poll error (retrying): %s", exc)

        self._poll_thread = threading.Thread(target=_poll_loop, daemon=True, name="HabitlySyncPoller")
        self._poll_thread.start()

    def stop_sync_listener(self) -> None:
        if self._snapshot_watch is not None:
            try:
                self._snapshot_watch.unsubscribe()
            except Exception:
                pass
            self._snapshot_watch = None
        self._poll_stop.set()
        if self._poll_thread and self._poll_thread.is_alive():
            self._poll_thread.join(timeout=1.5)
        self._poll_thread = None

    def get_status(self) -> dict[str, Any]:
        snap = self.get_daily_snapshot()
        with self._lock:
            buffered_secs = sum(self._category_seconds.values())
            cats = {
                "gaming": snap["gamingMinutes"],
                "focus": snap["focusMinutes"],
                "other": snap["otherMinutes"],
            }
            apps_count = len(snap["apps"])
            cur_cat = self._current_category
            cur_app = self._current_app
        return {
            "configured": self.is_configured,
            "connected": self._connected,
            "backend": self._backend,
            "resolved_sa_path": getattr(self, "_resolved_sa_path", ""),
            "buffered_seconds": round(buffered_secs, 1),
            "buffered_minutes": cats,
            "buffered_apps_count": apps_count,
            "current_category": cur_cat,
            "current_app": cur_app,
            "last_flush": self._last_flush_utc,
            "last_error": self._last_error,
        }
