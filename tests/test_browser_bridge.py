"""Unit and integration tests for SmartRPC v2.0.0 Browser Favicon & Video Status Bridge."""

import asyncio
import json
import os
import tempfile
import time
import unittest
from unittest.mock import patch
import urllib.request

from smartrpc.browser_bridge import (
    BrowserBridgeServer,
    BrowserBridgeStateStore,
    build_browser_rpc_payload,
    resolve_browser_png_icon,
    truncate_rpc_text,
    validate_discord_image_url,
)
from smartrpc.config import AppConfig
from smartrpc.core import ActivityDetector, HttpPool, IconResolver, PresenceManager
from smartrpc.paths import resolve_extension_dir


class TestBrowserBridge(unittest.TestCase):
    def test_png_favicon_resolution_and_truncation(self):
        # .ico, .svg, base64 data URI, and localhost must fall back to Google PNG favicon
        self.assertEqual(
            resolve_browser_png_icon("https://example.com/favicon.ico", "example.com"),
            "https://www.google.com/s2/favicons?domain=example.com&sz=128",
        )
        self.assertEqual(
            resolve_browser_png_icon("https://example.com/logo.svg?v=2", "www.example.com"),
            "https://www.google.com/s2/favicons?domain=example.com&sz=128",
        )
        self.assertEqual(
            resolve_browser_png_icon("data:image/png;base64,AAA", "docs.python.org"),
            "https://www.google.com/s2/favicons?domain=docs.python.org&sz=128",
        )
        self.assertEqual(
            resolve_browser_png_icon("http://127.0.0.1:8080/icon.png", "github.com"),
            "https://www.google.com/s2/favicons?domain=github.com&sz=128",
        )
        # Clean external HTTPS .png passes through directly
        self.assertEqual(
            resolve_browser_png_icon("https://cdn.example.com/assets/icon.png", "example.com"),
            "https://cdn.example.com/assets/icon.png",
        )

        # 128-char Discord RPC clamping
        long_title = "Very Long Video Title " * 10
        clamped = truncate_rpc_text(long_title, 128)
        self.assertLessEqual(len(clamped), 128)
        self.assertEqual(len(clamped), 128)
        self.assertTrue(clamped.endswith("…"))

    def test_http_endpoint_browsing_and_video_payloads(self):
        store = BrowserBridgeStateStore(ttl_seconds=25.0)
        srv = BrowserBridgeServer(store=store, host="127.0.0.1", port=0)
        self.assertTrue(srv.start())
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            base = f"http://127.0.0.1:{srv.port}"

            # 1. Browsing payload (.svg favicon triggers PNG endpoint + CORS check)
            browsing_body = json.dumps(
                {
                    "title": "Pull requests · abdalmobinz-max/Smart-RPC",
                    "url": "https://github.com/abdalmobinz-max/Smart-RPC/pulls",
                    "domain": "github.com",
                    "favicon_url": "https://github.githubassets.com/favicons/favicon.svg",
                    "is_playing": False,
                }
            ).encode("utf-8")
            req = urllib.request.Request(
                f"{base}/browser-update",
                data=browsing_body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with opener.open(req, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.headers.get("Access-Control-Allow-Origin"), "*")
                self.assertEqual(resp.headers.get("Access-Control-Allow-Private-Network"), "true")
                res = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(res["ok"])
                self.assertFalse(res["is_playing"])

            # Verify CORS / PNA preflight OPTIONS header
            opt_req = urllib.request.Request(f"{base}/browser-update", method="OPTIONS")
            with opener.open(opt_req, timeout=5) as opt_resp:
                self.assertEqual(opt_resp.status, 204)
                self.assertEqual(opt_resp.headers.get("Access-Control-Allow-Private-Network"), "true")

            fresh = store.get_fresh_state()
            self.assertIsNotNone(fresh)
            rpc_browse = build_browser_rpc_payload(fresh)
            self.assertEqual(rpc_browse["rpc_type"], 0)
            self.assertEqual(rpc_browse["details"], "GitHub")
            self.assertEqual(rpc_browse["state"], "Pull requests · abdalmobinz-max/Smart-RPC")
            self.assertEqual(
                rpc_browse["large_image"],
                "https://www.google.com/s2/favicons?domain=github.com&sz=128",
            )
            self.assertNotIn("end_ts", rpc_browse)

            # 2. Video playing payload (>128 char title truncation + valid timestamps)
            very_long_vid = "Exploring Procedural Shaders in Blender 4.3 " * 5
            video_body = json.dumps(
                {
                    "title": very_long_vid,
                    "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                    "domain": "www.youtube.com",
                    "favicon_url": "https://www.youtube.com/s/desktop/f6820/img/favicon.ico",
                    "is_playing": True,
                    "currentTime": 45.0,
                    "duration": 300.0,
                }
            ).encode("utf-8")
            req2 = urllib.request.Request(
                f"{base}/browser-update",
                data=video_body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with opener.open(req2, timeout=5) as resp2:
                self.assertEqual(resp2.status, 200)
                res2 = json.loads(resp2.read().decode("utf-8"))
                self.assertTrue(res2["is_playing"])

            fresh_vid = store.get_fresh_state()
            rpc_vid = build_browser_rpc_payload(fresh_vid)
            self.assertEqual(rpc_vid["rpc_type"], 3)
            self.assertEqual(rpc_vid["state"], "YouTube")
            self.assertLessEqual(len(rpc_vid["details"]), 128)
            self.assertEqual(
                rpc_vid["large_image"],
                "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
            )
            self.assertEqual(
                rpc_vid["small_image"],
                "https://www.google.com/s2/favicons?domain=youtube.com&sz=128",
            )
            self.assertIn("start_ts_override", rpc_vid)
            self.assertIn("end_ts", rpc_vid)
            self.assertEqual(rpc_vid["end_ts"] - rpc_vid["start_ts_override"], 300)

            # 3. Live stream (duration=None -> no end_ts)
            store.update(
                {
                    "title": "Lo-Fi Live Radio",
                    "url": "https://www.twitch.tv/lofi",
                    "domain": "www.twitch.tv",
                    "favicon_url": "https://www.twitch.tv/favicon.ico",
                    "is_playing": True,
                    "currentTime": 120.0,
                    "duration": None,
                }
            )
            rpc_live = build_browser_rpc_payload(store.get_fresh_state())
            self.assertEqual(rpc_live["state"], "Twitch")
            self.assertNotIn("end_ts", rpc_live)

            # 4. Staleness expiry (>25s returns None)
            with store._lock:
                store._state["received_mono"] = time.monotonic() - 30.0
            self.assertIsNone(store.get_fresh_state())
        finally:
            srv.stop()

    def test_detector_integration_and_habitly_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig()
            cfg.browser_bridge_port = 0
            store = BrowserBridgeStateStore(ttl_seconds=25.0)
            store.update(
                {
                    "title": "Python 3.12 Docs",
                    "url": "https://docs.python.org/3/",
                    "domain": "docs.python.org",
                    "favicon_url": "https://docs.python.org/3/_static/py.png",
                    "is_playing": False,
                }
            )

            pool = HttpPool()
            icons = IconResolver(os.path.join(tmp, "icons.json"), pool)
            det = ActivityDetector(cfg, icons, pool, browser_store=store)
            try:
                async def _run():
                    with patch.object(det, "get_active_window", return_value=("brave.exe", "Brave", 1)):
                        with patch.object(det, "is_any_native_game_running", return_value=False):
                            data, start_ts, meta = await det.detect()
                            self.assertTrue(meta["browser_bridge_active"])
                            self.assertEqual(data["details"], "docs.python.org")
                            self.assertEqual(data["state"], "Python 3.12 Docs")
                            self.assertEqual(data["large_image"], "https://docs.python.org/3/_static/py.png")

                            # Fallback to v1.x parser when bridge expires
                            with store._lock:
                                store._state["received_mono"] = time.monotonic() - 30.0
                            with patch.object(det, "get_browser_url", return_value=""):
                                data_fb, _, meta_fb = await det.detect()
                                self.assertFalse(meta_fb["browser_bridge_active"])
                                self.assertEqual(data_fb["app_name"], "Brave")

                asyncio.run(_run())
            finally:
                det.close()
                pool.close_all()

            # Habitly sync & bridge remain intact in PresenceManager
            mgr = PresenceManager(cfg, dry_run=True)
            self.assertIsNotNone(mgr.habitly_bridge)
            self.assertTrue(mgr.config.habitly_telemetry_enabled)
            self.assertIsNotNone(mgr.browser_bridge)

            # Extension path resolver finds manifest.json with all_frames=true
            ext_dir = resolve_extension_dir()
            manifest_path = os.path.join(ext_dir, "manifest.json")
            self.assertTrue(os.path.isfile(manifest_path))
            with open(manifest_path, "r", encoding="utf-8") as mf:
                manifest = json.load(mf)
            self.assertTrue(manifest["content_scripts"][0]["all_frames"])

    def test_vivarium_gsmtc_enrichment_and_native_discord_ignore(self):
        from smartrpc.browser_bridge import is_native_discord_domain
        from smartrpc.core import (
            is_browser_gsmtc_source,
            is_native_discord_gsmtc_source,
            is_spotify_gsmtc_source,
        )

        self.assertTrue(is_browser_gsmtc_source("Brave"))
        self.assertTrue(is_browser_gsmtc_source("Chrome.exe"))
        self.assertFalse(is_browser_gsmtc_source("SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify"))
        self.assertTrue(is_spotify_gsmtc_source("SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify"))
        self.assertTrue(is_native_discord_gsmtc_source("SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify"))
        self.assertTrue(is_native_discord_gsmtc_source("Crunchyroll"))
        self.assertTrue(is_native_discord_domain("open.spotify.com"))
        self.assertTrue(is_native_discord_domain("www.crunchyroll.com"))

        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig()
            cfg.browser_bridge_port = 0
            store = BrowserBridgeStateStore(ttl_seconds=25.0)
            pool = HttpPool()
            icons = IconResolver(os.path.join(tmp, "icons.json"), pool)
            det = ActivityDetector(cfg, icons, pool, browser_store=store)
            try:
                async def _scenario():
                    vivarium_gsmtc = {
                        "title": "Dark S1E1 Secrets — Dark",
                        "artist": None,
                        "source_app": "Brave",
                        "is_spotify": False,
                        "position_sec": 310.0,
                        "duration_sec": 3060.0,
                        "updated_wall": time.time(),
                    }

                    async def _mock_gsmtc(prefer="music", target_exe=""):
                        if prefer == "browser":
                            return vivarium_gsmtc
                        return None

                    with patch.object(ActivityDetector, "get_gsmtc_details", side_effect=_mock_gsmtc):
                        with patch.object(det, "is_any_native_game_running", return_value=False):
                            # 1. Watching Dark on vivarium.st -> WATCHING card with thumbnail, small PNG favicon & timestamps
                            store.update(
                                {
                                    "title": "Dark - Vivarium",
                                    "url": "https://vivarium.st/watch/dark",
                                    "domain": "vivarium.st",
                                    "favicon_url": "https://vivarium.st/favicon.ico",
                                    "thumbnail_url": "https://cdn.vivarium.st/posters/dark.jpg",
                                    "is_playing": True,
                                    "currentTime": None,
                                    "duration": None,
                                }
                            )
                            with patch.object(det, "get_active_window", return_value=("brave.exe", "Dark - Vivarium - Brave", 1)):
                                data, start_ts, _ = await det.detect()
                                self.assertEqual(data["rpc_type"], 3)
                                self.assertEqual(data["details"], "Dark S1E1 Secrets — Dark")
                                self.assertEqual(data["state"], "vivarium.st")
                                self.assertEqual(data["large_image"], "https://cdn.vivarium.st/posters/dark.jpg")
                                self.assertEqual(
                                    data["small_image"],
                                    "https://www.google.com/s2/favicons?domain=vivarium.st&sz=128",
                                )
                                self.assertNotIn("spotify", data["app_name"].lower())
                                self.assertNotIn("music", data["app_name"].lower())
                                self.assertIn("end_ts", data)
                                self.assertEqual(data["end_ts"] - start_ts, 3060)

                            # 1b. If no thumbnail exists, large_image uses favicon PNG and small_image is NOT duplicated
                            fallback_payload = build_browser_rpc_payload(
                                {
                                    "title": "Dark - Vivarium",
                                    "url": "https://vivarium.st/watch/dark",
                                    "domain": "vivarium.st",
                                    "favicon_url": "https://vivarium.st/favicon.ico",
                                    "thumbnail_url": "",
                                    "is_playing": True,
                                }
                            )
                            self.assertEqual(
                                fallback_payload["large_image"],
                                "https://www.google.com/s2/favicons?domain=vivarium.st&sz=128",
                            )
                            self.assertNotIn("small_image", fallback_payload)

                            # 2. Switch to Gemini tab while Vivarium GSMTC is still playing in background -> NOT hijacked
                            store.update(
                                {
                                    "title": "Favicon Client-Side Loading - Google Gemini",
                                    "url": "https://gemini.google.com/app",
                                    "domain": "gemini.google.com",
                                    "favicon_url": "https://www.gstatic.com/lamda/images/gemini_favicon_f069958c85030456e93de.png",
                                    "is_playing": False,
                                }
                            )
                            with patch.object(det, "get_active_window", return_value=("brave.exe", "Google Gemini - Brave", 1)):
                                gem_data, _, _ = await det.detect()
                                self.assertEqual(gem_data["rpc_type"], 0)
                                self.assertEqual(gem_data["details"], "gemini.google.com")
                                self.assertIn("Gemini", gem_data["state"])
                                self.assertNotIn("small_image", gem_data)

                            # 3. Switch to Desktop/Shell -> background Brave GSMTC never hijacks as Music/Spotify
                            det.last_work_data = None
                            with patch.object(det, "get_active_window", return_value=("explorer.exe", "Program Manager", 2)):
                                desk_data, _, _ = await det.detect()
                                self.assertEqual(desk_data["app_name"], "Desktop")
                                self.assertEqual(desk_data["details"], "Idle")

                            # 4. Native Discord-integrated apps & domains yield completely (data=None, yielded_native_discord=True)
                            with patch.object(det, "get_active_window", return_value=("spotify.exe", "Spotify Free", 3)):
                                sp_data, _, sp_meta = await det.detect()
                                self.assertIsNone(sp_data)
                                self.assertTrue(sp_meta["yielded_native_discord"])

                            store.update(
                                {
                                    "title": "Spotify — Web Player",
                                    "url": "https://open.spotify.com/track/123",
                                    "domain": "open.spotify.com",
                                    "is_playing": True,
                                }
                            )
                            with patch.object(det, "get_active_window", return_value=("brave.exe", "Spotify - Brave", 4)):
                                sp_web, _, sp_web_meta = await det.detect()
                                self.assertIsNone(sp_web)
                                self.assertTrue(sp_web_meta["yielded_native_discord"])

                            store.update(
                                {
                                    "title": "Solo Leveling - Crunchyroll",
                                    "url": "https://www.crunchyroll.com/watch/123",
                                    "domain": "crunchyroll.com",
                                    "is_playing": True,
                                }
                            )
                            with patch.object(det, "get_active_window", return_value=("brave.exe", "Crunchyroll - Brave", 5)):
                                cr_web, _, cr_meta = await det.detect()
                                self.assertIsNone(cr_web)
                                self.assertTrue(cr_meta["yielded_native_discord"])

                asyncio.run(_scenario())
            finally:
                det.close()
                pool.close_all()

    def test_title_cache_recovers_site_after_ttl_expiry(self):
        store = BrowserBridgeStateStore(ttl_seconds=10.0)
        store.update(
            {
                "title": "Dark - Vivarium",
                "url": "https://vivarium.st/watch/dark",
                "domain": "vivarium.st",
                "favicon_url": "https://vivarium.st/apple-touch-icon.png",
                "thumbnail_url": "https://vivarium.st/poster.jpg",
                "is_playing": True,
                "currentTime": 420.0,
                "duration": 3090.0,
            }
        )
        # Simulate heartbeat pausing beyond 10s TTL while user is still on the same tab
        store._state["received_mono"] -= 30.0
        self.assertIsNone(store.get_fresh_state())

        pool = HttpPool()
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                cfg = AppConfig(
                    icon_cache_file=os.path.join(tmpdir, "icons.json"),
                    sensitive_mode=False,
                    enable_browser_bridge=True,
                )
                icons = IconResolver(cfg.icon_cache_file, pool)
                det = ActivityDetector(cfg, icons, pool, browser_store=store)
                try:
                    # Pre-seed image validator cache so offline unit test does zero network calls
                    det.media_image_cache.set("https://vivarium.st/apple-touch-icon.png", True)
                    det.media_image_cache.set("https://vivarium.st/poster.jpg", True)

                    async def _run():
                        gsmtc = {
                            "title": "Dark S1E1 Secrets",
                            "artist": "",
                            "source_app": "brave.exe",
                            "position_sec": 600.0,
                            "duration_sec": 3090.0,
                            "updated_wall": time.time(),
                        }
                        with patch.object(det, "get_active_window", return_value=("brave.exe", "Dark - Vivarium - Brave", 11)), \
                             patch.object(det, "get_browser_url", return_value=""), \
                             patch.object(det, "get_gsmtc_details", return_value=gsmtc), \
                             patch.object(icons, "get_icon", return_value="https://cdn.jsdelivr.net/gh/selfhst/icons/png/brave.png"):
                            data, _, _ = await det.detect()
                            self.assertEqual(data["rpc_type"], 3)
                            self.assertEqual(data["app_name"], "vivarium.st")
                            self.assertEqual(data["state"], "vivarium.st")
                            self.assertEqual(data["large_image"], "https://vivarium.st/poster.jpg")
                            self.assertEqual(data["small_image"], "https://vivarium.st/apple-touch-icon.png")

                    asyncio.run(_run())
                finally:
                    det.close()
        finally:
            pool.close_all()

    def test_title_hint_and_image_validation_prevent_broken_cards(self):
        # Empty bridge URL/domain still infers 'Vivarium' instead of 'Web Browser'
        inferred = build_browser_rpc_payload(
            {"title": "Dark - Vivarium - Brave", "url": "", "domain": "", "is_playing": True},
            fallback_icon_url="https://cdn.jsdelivr.net/gh/selfhst/icons/png/brave.png",
            gsmtc_media={"title": "Dark S1E1 Secrets", "artist": ""},
        )
        self.assertEqual(inferred["app_name"], "Vivarium")
        self.assertEqual(inferred["state"], "Vivarium")

        # Curated studio PNG icon is preserved over .ico/missing page favicons
        curated = resolve_browser_png_icon(
            "https://github.com/favicon.ico",
            "github.com",
            curated_icon="https://cdn.jsdelivr.net/gh/selfhst/icons/png/github.png",
        )
        self.assertEqual(curated, "https://cdn.jsdelivr.net/gh/selfhst/icons/png/github.png")

        # Blocked CineLite-style thumbnail (fails validator) falls back cleanly without '?' small_image badge
        blocked = build_browser_rpc_payload(
            {
                "title": "Dark - S1:E1 | CineLite",
                "url": "https://cinelite.app/tv/70523",
                "domain": "cinelite.app",
                "favicon_url": "https://cinelite.app/apple-icon.png",
                "thumbnail_url": "https://blocked.cdn.example/thumb.jpg",
                "is_playing": True,
                "currentTime": 100.0,
                "duration": 3000.0,
            },
            fallback_icon_url="https://cdn.jsdelivr.net/gh/selfhst/icons/png/brave.png",
            image_validator=lambda u: "" if "blocked" in u else u,
        )
        self.assertEqual(blocked["large_image"], "https://cinelite.app/apple-icon.png")
        self.assertNotIn("small_image", blocked)

        # Oversized URL (>256 chars) and HTTP 403/SVG responses fail validate_discord_image_url
        long_url = "https://example.com/" + ("a" * 260) + ".png"
        self.assertEqual(validate_discord_image_url(long_url), "")

    def test_presence_manager_yields_discord_when_smartrpc_active(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig(
                discord_rpc_enabled=True,
                habitly_telemetry_enabled=True,
                enable_browser_bridge=True,
                enable_vencord=False,
                icon_cache_file=os.path.join(tmp, "icons.json"),
                poll_interval=0.05,
            )
            emitted: list[dict] = []
            mgr = PresenceManager(
                cfg,
                dry_run=False,
                once=False,
                enable_browser_bridge=False,
                yield_discord_ipc_when=lambda: True,
                on_state=emitted.append,
            )
            self.assertIsNone(mgr.browser_bridge)

            async def _run_yield():
                async def _fake_detect():
                    return (
                        {
                            "profile": "default",
                            "app_name": "Brave",
                            "rpc_type": 0,
                            "stack_type": 3,
                            "details": "Browsing in Brave",
                            "state": "Habitly",
                            "large_image": "https://cdn.jsdelivr.net/gh/selfhst/icons/png/brave.png",
                            "large_text": "Brave",
                            "session_key": "browser:brave",
                        },
                        int(time.time()),
                        {"exe": "brave.exe", "title": "Habitly - Brave", "is_shell": False},
                    )

                with patch.object(mgr.detector, "detect", side_effect=_fake_detect):
                    task = asyncio.create_task(mgr.run())
                    try:
                        for _ in range(50):
                            if len(emitted) >= 8:
                                mgr.request_stop()
                                break
                            await asyncio.sleep(0.05)
                        await asyncio.wait_for(task, timeout=2.0)
                    finally:
                        if not task.done():
                            mgr.request_stop()
                            await task

            asyncio.run(_run_yield())
            self.assertTrue(emitted)
            self.assertTrue(emitted[0]["yielded_to_smartrpc"])
            self.assertEqual(emitted[0]["transport"], "yielded")
            self.assertIsNone(emitted[0]["activity"])
            self.assertIsNone(mgr.ipc)
            # Habitly telemetry still recorded the foreground activity while Discord yielded
            snap = mgr.habitly_bridge.get_daily_snapshot()
            self.assertIn("Brave", snap["apps"])


if __name__ == "__main__":
    unittest.main()
