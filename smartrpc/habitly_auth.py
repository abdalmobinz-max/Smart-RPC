"""Shared Google Sign-In & Firebase Auth session storage for Habitly Pro and SmartRPC.

Signing into Google in either Habitly Pro or SmartRPC persists a common Firebase Auth
session under %APPDATA%\\HabitlyEcosystem\\session.json (and mirrors to HabitlyPro)
so both apps are connected automatically without manual UID or service account setup.
"""

from __future__ import annotations

import base64
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import logging
import os
import secrets
import tempfile
import threading
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

logger = logging.getLogger("HabitlyAuth")

HABITLY_FIREBASE_PROJECT_ID = "habitly-5c746"
HABITLY_FIREBASE_WEB_API_KEY = "AIzaSyA3EJO54Yt-Umf2DOg1CpaqHba1zyafIOY"


def _appdata_base() -> str:
    return os.environ.get("APPDATA") or os.path.expanduser("~")


def get_ecosystem_dir() -> str:
    return os.path.join(_appdata_base(), "HabitlyEcosystem")


def get_shared_session_path(session_file: str | None = None) -> str:
    """Return path to the common Habitly Ecosystem Google OAuth session.json."""
    if session_file is not None:
        return session_file
    return os.path.join(get_ecosystem_dir(), "session.json")


def get_legacy_session_path() -> str:
    """Return legacy Habitly Pro Desktop session.json path for seamless migration."""
    return os.path.join(_appdata_base(), "HabitlyPro", "session.json")


def _atomic_write_json(path: str, data: Any) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".habitly_auth_", suffix=".tmp", dir=parent or None)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        raise


def _read_session_file(path: str) -> dict[str, Any]:
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            return {}
        uid = str(raw.get("uid") or "").strip()
        if not uid or not (raw.get("idToken") or raw.get("refreshToken")):
            return {}
        return raw
    except Exception:
        return {}


def load_shared_session(session_file: str | None = None) -> dict[str, Any]:
    """Load the active shared Google OAuth session from HabitlyEcosystem or HabitlyPro."""
    if session_file is not None:
        return _read_session_file(session_file)

    primary = _read_session_file(get_shared_session_path())
    legacy = _read_session_file(get_legacy_session_path())
    if primary and legacy:
        p_ts = float(primary.get("updatedAt") or primary.get("expiresAt") or 0.0)
        l_ts = float(legacy.get("updatedAt") or legacy.get("expiresAt") or 0.0)
        return primary if p_ts >= l_ts else legacy
    return primary or legacy


def _sync_uid_into_rpc_configs(uid: str) -> None:
    base = _appdata_base()
    for folder in ("SmartRPC", "HabitlyPro"):
        cfg_path = os.path.join(base, folder, "rpc_config.json")
        if not os.path.exists(cfg_path):
            continue
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if not isinstance(raw, dict):
                continue
            if str(raw.get("habitly_uid") or "").strip() != uid:
                raw["habitly_uid"] = uid
                _atomic_write_json(cfg_path, raw)
        except Exception:
            pass


def save_shared_session(session_data: dict[str, Any], session_file: str | None = None) -> dict[str, Any]:
    """Persist the shared Google session atomically across HabitlyEcosystem & HabitlyPro."""
    payload = dict(session_data)
    payload.setdefault("projectId", HABITLY_FIREBASE_PROJECT_ID)
    payload.setdefault("authMode", "google")
    payload["updatedAt"] = time.time()

    target = get_shared_session_path(session_file)
    try:
        _atomic_write_json(target, payload)
    except Exception as exc:
        logger.warning("Could not save shared session (%s): %s", target, exc)

    if session_file is None:
        legacy = get_legacy_session_path()
        try:
            _atomic_write_json(legacy, payload)
        except Exception as exc:
            logger.debug("Could not mirror legacy session (%s): %s", legacy, exc)
        uid = str(payload.get("uid") or "").strip()
        if uid:
            _sync_uid_into_rpc_configs(uid)
    return payload


def clear_shared_session(session_file: str | None = None) -> None:
    """Remove shared Google sessions so signing out disconnects both apps cleanly."""
    targets = [get_shared_session_path(session_file)]
    if session_file is None:
        targets.append(get_legacy_session_path())
    for target in targets:
        try:
            if target and os.path.exists(target):
                os.unlink(target)
        except OSError:
            pass
    if session_file is None:
        _sync_uid_into_rpc_configs("")


def get_session_mtime(session_file: str | None = None) -> float:
    """Return latest mtime across shared & legacy session files (0.0 if absent)."""
    if session_file is not None:
        try:
            return float(os.path.getmtime(session_file))
        except OSError:
            return 0.0
    mtimes = []
    for cand in (get_shared_session_path(), get_legacy_session_path()):
        try:
            if os.path.exists(cand):
                mtimes.append(float(os.path.getmtime(cand)))
        except OSError:
            pass
    return max(mtimes) if mtimes else 0.0


def _http_json(
    method: str,
    url: str,
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    raw = json.dumps(payload).encode("utf-8") if payload is not None else None
    req_headers = dict(headers or {})
    if raw is not None and "Content-Type" not in req_headers:
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=raw, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            text = resp.read().decode("utf-8")
            return json.loads(text) if text else {}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            err_json = json.loads(body)
            msg = err_json.get("error", {}).get("message") or body[:220]
        except Exception:
            msg = body[:220]
        raise RuntimeError(f"Firebase HTTP {exc.code}: {msg}") from exc


def refresh_session_token(
    session_data: dict[str, Any] | None = None,
    session_file: str | None = None,
    api_key: str = HABITLY_FIREBASE_WEB_API_KEY,
    force: bool = False,
) -> str:
    """Return a valid Firebase ID token, refreshing via refreshToken when needed."""
    sess = dict(session_data) if isinstance(session_data, dict) and session_data else load_shared_session(session_file)
    if not sess:
        raise RuntimeError("No active Google session; please sign in with Google first.")

    now = time.time()
    id_token = str(sess.get("idToken") or "")
    expires_at = float(sess.get("expiresAt") or 0.0)
    if not force and id_token and now < (expires_at - 60):
        return id_token

    refresh_tok = str(sess.get("refreshToken") or "")
    if not refresh_tok:
        raise RuntimeError("Google session missing refreshToken; please sign in again.")

    body = urllib.parse.urlencode(
        {"grant_type": "refresh_token", "refresh_token": refresh_tok}
    ).encode("utf-8")
    req = urllib.request.Request(
        f"https://securetoken.googleapis.com/v1/token?key={urllib.parse.quote(api_key)}",
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    id_token = str(data["id_token"])
    expires_in = float(data.get("expires_in", 3600))
    sess["idToken"] = id_token
    sess["refreshToken"] = str(data.get("refresh_token") or refresh_tok)
    sess["expiresAt"] = now + expires_in
    save_shared_session(sess, session_file=session_file)
    return id_token


def sign_in_with_google(
    api_key: str = HABITLY_FIREBASE_WEB_API_KEY,
    project_id: str = HABITLY_FIREBASE_PROJECT_ID,
    client_id: str = "",
    client_secret: str = "",
    app_label: str = "Habitly Ecosystem",
    session_file: str | None = None,
    timeout_sec: int = 120,
) -> dict[str, Any]:
    """Authenticate with Google via Firebase Auth and persist to the shared ecosystem session."""
    cid = (client_id or "").strip()
    csec = (client_secret or "").strip()
    result_box: dict[str, str] = {}
    done_evt = threading.Event()

    class _OAuthCallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/callback":
                self.send_response(404)
                self.end_headers()
                return
            qs = urllib.parse.parse_qs(parsed.query)
            result_box["full_path"] = self.path
            if "error" in qs:
                result_box["error"] = qs["error"][0]
            elif "code" in qs:
                result_box["code"] = qs["code"][0]
                result_box["state"] = (qs.get("state") or [""])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            html = (
                "<html><body style='font-family:Segoe UI,sans-serif;background:#173e2f;color:#dff2b4;"
                "display:grid;place-items:center;height:100vh;margin:0'>"
                f"<div style='text-align:center'><h2>Signed in to {app_label}</h2>"
                "<p style='color:#c7ded0'>Both Habitly Pro and SmartRPC are now linked. You can close this tab.</p>"
                "</div></body></html>"
            )
            self.wfile.write(html.encode("utf-8"))
            done_evt.set()

        def log_message(self, format: str, *args) -> None:  # noqa: A003
            return

    server = None
    bound_port = None
    for port in (48921, 48922, 48923, 0):
        try:
            server = HTTPServer(("127.0.0.1", port), _OAuthCallbackHandler)
            bound_port = server.server_address[1]
            break
        except OSError:
            continue
    if server is None or bound_port is None:
        raise RuntimeError("Could not bind local OAuth callback port.")

    redirect_uri = f"http://127.0.0.1:{bound_port}/callback"
    use_firebase_relay = not bool(cid)
    session_id = ""
    code_verifier = ""
    expected_state = ""

    if use_firebase_relay:
        create_url = f"https://identitytoolkit.googleapis.com/v1/accounts:createAuthUri?key={urllib.parse.quote(api_key)}"
        auth_info = _http_json(
            "POST",
            create_url,
            {
                "continueUri": redirect_uri,
                "providerId": "google.com",
                "authFlowType": "CODE_FLOW",
            },
        )
        auth_url = auth_info.get("authUri")
        session_id = str(auth_info.get("sessionId") or "")
        if not auth_url:
            raise RuntimeError(
                "Google Sign-In is not enabled in Firebase Console (Authentication -> Sign-in method -> Google)."
            )
    else:
        code_verifier = secrets.token_urlsafe(64)
        digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
        code_challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        expected_state = secrets.token_urlsafe(24)
        auth_url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(
            {
                "client_id": cid,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": "openid email profile",
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
                "state": expected_state,
                "prompt": "select_account",
            }
        )

    def _serve() -> None:
        while not done_evt.is_set():
            server.handle_request()

    server.timeout = 1.0
    srv_thread = threading.Thread(target=_serve, daemon=True)
    srv_thread.start()
    try:
        webbrowser.open(auth_url)
        if not done_evt.wait(timeout=timeout_sec):
            raise RuntimeError("Google sign-in timed out. Please try again.")
    finally:
        done_evt.set()
        try:
            server.server_close()
        except Exception:
            pass

    if "error" in result_box:
        raise RuntimeError(f"Google OAuth error: {result_box['error']}")

    idp_url = f"https://identitytoolkit.googleapis.com/v1/accounts:signInWithIdp?key={urllib.parse.quote(api_key)}"
    if use_firebase_relay:
        full_callback_url = f"http://127.0.0.1:{bound_port}{result_box.get('full_path', '/callback')}"
        fb_resp = _http_json(
            "POST",
            idp_url,
            {
                "requestUri": full_callback_url,
                "sessionId": session_id,
                "returnIdpCredential": True,
                "returnSecureToken": True,
            },
        )
    else:
        if result_box.get("state") != expected_state or not result_box.get("code"):
            raise RuntimeError("Invalid OAuth state or missing authorization code.")
        token_params = {
            "client_id": cid,
            "code": result_box["code"],
            "code_verifier": code_verifier,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        }
        if csec:
            token_params["client_secret"] = csec
        tok_req = urllib.request.Request(
            "https://oauth2.googleapis.com/token",
            data=urllib.parse.urlencode(token_params).encode("utf-8"),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(tok_req, timeout=15) as resp:
                tok_data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Google token exchange failed ({exc.code}): {detail[:240]}") from exc
        google_id_token = tok_data.get("id_token")
        if not google_id_token:
            raise RuntimeError("Google OAuth response missing id_token.")
        fb_resp = _http_json(
            "POST",
            idp_url,
            {
                "postBody": f"id_token={urllib.parse.quote(google_id_token)}&providerId=google.com",
                "requestUri": redirect_uri,
                "returnIdpCredential": True,
                "returnSecureToken": True,
            },
        )

    expires_in = float(fb_resp.get("expiresIn") or 3600)
    session = {
        "uid": fb_resp["localId"],
        "email": fb_resp.get("email", ""),
        "displayName": fb_resp.get("displayName") or fb_resp.get("fullName") or fb_resp.get("email", "Habitly user"),
        "photoUrl": fb_resp.get("photoUrl", ""),
        "idToken": fb_resp["idToken"],
        "refreshToken": fb_resp["refreshToken"],
        "expiresAt": time.time() + expires_in,
        "projectId": project_id,
        "authMode": "google",
    }
    return save_shared_session(session, session_file=session_file)
