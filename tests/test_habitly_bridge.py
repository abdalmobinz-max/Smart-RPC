"""Stdlib unit tests for SmartRPC dual-toggle config and Habitly telemetry bridge."""

import json
import os
import tempfile
import time
import unittest
from unittest.mock import patch

from smartrpc.config import AppConfig
from smartrpc.habitly_bridge import HabitlyTelemetryBridge, classify_activity, sanitize_app_name


class TestHabitlyBridge(unittest.TestCase):
    def test_config_dual_toggles_and_legacy_migration(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = os.path.join(tmp, "rpc_config.json")
            # Auto-creates if missing
            cfg = AppConfig.load(cfg_path)
            self.assertTrue(os.path.exists(cfg_path))
            self.assertTrue(cfg.discord_rpc_enabled)
            self.assertTrue(cfg.habitly_telemetry_enabled)
            self.assertTrue(cfg.sync_remote_setting)

            # Independent toggling
            cfg.discord_rpc_enabled = False
            cfg.habitly_telemetry_enabled = True
            cfg.sync_remote_setting = False
            cfg.save(cfg_path)
            reloaded = AppConfig.load(cfg_path)
            self.assertFalse(reloaded.discord_rpc_enabled)
            self.assertFalse(reloaded.enabled)
            self.assertTrue(reloaded.habitly_telemetry_enabled)
            self.assertFalse(reloaded.sync_remote_setting)

            # Legacy "enabled": false migration when "discord_rpc_enabled" absent
            with open(cfg_path, "w", encoding="utf-8") as f:
                json.dump({"enabled": False, "habitly_telemetry_enabled": True}, f)
            migrated = AppConfig.load(cfg_path)
            self.assertFalse(migrated.discord_rpc_enabled)
            self.assertTrue(migrated.habitly_telemetry_enabled)

    def test_activity_classification(self):
        self.assertEqual(
            classify_activity("javaw.exe", "Minecraft 1.21.4 - Singleplayer", "Antigravity", is_game_fg=True),
            ("gaming", "Minecraft"),
        )
        self.assertEqual(
            classify_activity("sklauncher.exe", "SKlauncher 3.2", "Desktop", is_game_fg=True),
            ("gaming", "SKlauncher"),
        )
        self.assertEqual(
            classify_activity("cyberpunk2077.exe", "Cyberpunk 2077", "", is_game_fg=True),
            ("gaming", "Cyberpunk 2077"),
        )
        self.assertEqual(
            classify_activity("b1-win64-shipping.exe", "Black Myth: Wukong", "", is_game_fg=True),
            ("gaming", "Black Myth: Wukong"),
        )
        self.assertEqual(
            classify_activity("rdr2.exe", "Red Dead Redemption 2", "", is_game_fg=True),
            ("gaming", "Red Dead Redemption 2"),
        )
        self.assertEqual(
            classify_activity("sekiro.exe", "Sekiro", "", is_game_fg=True),
            ("gaming", "Sekiro"),
        )
        self.assertEqual(
            classify_activity("genshinimpact.exe", "Genshin Impact", "", is_game_fg=True),
            ("gaming", "Genshin Impact"),
        )
        self.assertEqual(
            classify_activity("antigravity.exe", "main.py - Antigravity", "Antigravity"),
            ("focus", "Antigravity"),
        )
        self.assertEqual(
            classify_activity("code.exe", "index.js - VS Code", "VS Code"),
            ("focus", "VS Code"),
        )
        self.assertEqual(
            classify_activity("blender.exe", "Blender [scene.blend]", "Blender"),
            ("focus", "Blender"),
        )
        self.assertEqual(
            classify_activity("adobe premiere pro.exe", "edit.prproj", "Adobe Premiere Pro"),
            ("focus", "Adobe Premiere Pro"),
        )
        self.assertEqual(
            classify_activity("python.exe", "python", "Python"),
            ("focus", "Python"),
        )
        self.assertEqual(
            classify_activity("chrome.exe", "YouTube", "YouTube", web_exe="youtube"),
            ("other", "YouTube"),
        )
        self.assertEqual(
            classify_activity("chrome.exe", "Figma", "Figma", web_exe="figma"),
            ("focus", "Figma"),
        )
        self.assertEqual(
            classify_activity("spotify.exe", "Lo-Fi Beats", "Spotify"),
            ("other", "Spotify"),
        )
        self.assertEqual(
            classify_activity("msedge.exe", "Chill Mix - Mood Player", "Mood Player"),
            ("other", "Mood Player"),
        )
        self.assertEqual(sanitize_app_name("my.app/v2"), "my app v2")

    def test_buffer_and_atomic_rest_flush(self):
        with tempfile.TemporaryDirectory() as tmp:
            sa_path = os.path.join(tmp, "sa.json")
            with open(sa_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "project_id": "habitly-test",
                        "client_email": "test@habitly-test.iam.gserviceaccount.com",
                        "private_key": "-----BEGIN PRIVATE KEY-----\nTEST\n-----END PRIVATE KEY-----\n",
                    },
                    f,
                )

            unconfigured = HabitlyTelemetryBridge(
                uid="",
                service_account_path="",
                flush_interval=30.0,
                history_file=os.path.join(tmp, "unconfigured_history.json"),
                session_file=os.path.join(tmp, "missing_session.json"),
            )
            self.assertFalse(unconfigured.is_configured)
            unconfigured.record_activity(
                {"raw_exe": "code.exe", "title": "VS Code"},
                {"app_name": "VS Code"},
                120.0,
            )
            self.assertFalse(unconfigured.flush())
            # Must NOT drain pending buffer or reset whole-day cumulative snapshot when unconfigured
            self.assertAlmostEqual(unconfigured.get_status()["buffered_seconds"], 120.0)
            self.assertAlmostEqual(unconfigured.get_daily_snapshot()["focusMinutes"], 2.0)
            self.assertEqual(len(unconfigured.get_daily_snapshot()["logs"]), 1)

            history_path = os.path.join(tmp, "history.json")
            bridge = HabitlyTelemetryBridge(
                uid="user-123",
                service_account_path=sa_path,
                flush_interval=300.0,
                history_file=history_path,
            )
            self.assertTrue(bridge.is_configured)

            # Shell & blocked windows must not accumulate
            bridge.record_activity({"raw_exe": "explorer.exe", "is_shell": True}, {}, 60.0)
            bridge.record_activity({"raw_exe": "chrome.exe", "blocked": {"matched_keyword": "bank"}}, {}, 60.0)
            self.assertEqual(bridge.get_status()["buffered_seconds"], 0.0)

            # Accumulate gaming + focus
            bridge.record_activity(
                {"raw_exe": "javaw.exe", "title": "Minecraft 1.21", "is_game_fg": True},
                {"app_name": "Antigravity"},
                2730.0,  # 45.5 mins
            )
            bridge.record_activity(
                {"raw_exe": "blender.exe", "title": "Blender [rig.blend]"},
                {"app_name": "Blender"},
                3900.0,  # 65.0 mins
            )

            captured = []

            def _fake_rest(method, url, payload=None):
                captured.append((method, url, payload))
                return {}

            with patch.object(bridge, "_rest_request", side_effect=_fake_rest):
                hb_ok = bridge.send_heartbeat()
                self.assertTrue(hb_ok)
                self.assertTrue(bridge.get_status()["connected"])
                ok = bridge.flush()
            self.assertTrue(ok)
            self.assertEqual(len(captured), 2)
            method, url, body = captured[1]
            self.assertEqual(method, "POST")
            self.assertIn("documents:commit", url)
            transforms = body["writes"][1]["transform"]["fieldTransforms"]
            by_path = {t["fieldPath"]: t for t in transforms}
            self.assertAlmostEqual(by_path["gamingMinutes"]["increment"]["doubleValue"], 45.5)
            self.assertAlmostEqual(by_path["focusMinutes"]["increment"]["doubleValue"], 65.0)
            self.assertAlmostEqual(by_path["apps.`Minecraft`"]["increment"]["doubleValue"], 45.5)
            self.assertAlmostEqual(by_path["apps.`Blender`"]["increment"]["doubleValue"], 65.0)
            self.assertEqual(by_path["updatedAt"]["setToServerValue"], "REQUEST_TIME")
            # Pending delta is drained, but whole-day snapshot and history persistence stay intact!
            self.assertEqual(bridge.get_status()["buffered_seconds"], 0.0)
            daily = bridge.get_daily_snapshot()
            self.assertAlmostEqual(daily["gamingMinutes"], 45.5)
            self.assertAlmostEqual(daily["focusMinutes"], 65.0)
            self.assertAlmostEqual(daily["apps"]["Minecraft"], 45.5)
            self.assertAlmostEqual(daily["apps"]["Blender"], 65.0)
            self.assertEqual(daily["appCategories"].get("Minecraft"), "gaming")
            self.assertEqual(daily["appCategories"].get("Blender"), "focus")
            self.assertEqual(len(daily["logs"]), 2)

            # Reloading from disk preserves full day totals across restarts
            reloaded = HabitlyTelemetryBridge(
                uid="user-123",
                service_account_path=sa_path,
                history_file=history_path,
                session_file=os.path.join(tmp, "missing_session.json"),
            )
            reloaded_daily = reloaded.get_daily_snapshot()
            self.assertAlmostEqual(reloaded_daily["gamingMinutes"], 45.5)
            self.assertAlmostEqual(reloaded_daily["focusMinutes"], 65.0)

    def test_google_session_fallback_without_service_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            sess_path = os.path.join(tmp, "session.json")
            missing_sa = os.path.join(tmp, "habitly-service-account.json")

            # Initially no session.json -> unconfigured
            bridge = HabitlyTelemetryBridge(
                uid="google-uid-42",
                service_account_path=missing_sa,
                history_file=os.path.join(tmp, "history.json"),
                session_file=sess_path,
            )
            self.assertFalse(bridge.is_configured)

            # Once Habitly Pro writes Google session.json, reconfigure auto-connects without SA file
            with open(sess_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "uid": "google-uid-42",
                        "idToken": "id-tok-abc",
                        "refreshToken": "ref-tok-xyz",
                        "expiresAt": time.time() + 3600,
                        "authMode": "google",
                    },
                    f,
                )
            bridge.reconfigure("google-uid-42", missing_sa)
            self.assertTrue(bridge.is_configured)
            self.assertEqual(bridge._backend, "habitly-google-oauth")
            self.assertEqual(bridge._get_rest_token(), "id-tok-abc")

            # Auto-detects UID too even when rpc_config uid is blank
            auto_uid_bridge = HabitlyTelemetryBridge(
                uid="",
                service_account_path=missing_sa,
                history_file=os.path.join(tmp, "history2.json"),
                session_file=sess_path,
            )
            self.assertTrue(auto_uid_bridge.is_configured)
            self.assertEqual(auto_uid_bridge.uid, "google-uid-42")
            auto_uid_bridge.reconfigure("", missing_sa)
            self.assertTrue(auto_uid_bridge.is_configured)

    def test_shared_ecosystem_session_save_load_clear(self):
        from smartrpc.habitly_auth import (
            clear_shared_session,
            get_legacy_session_path,
            get_shared_session_path,
            load_shared_session,
            save_shared_session,
        )

        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"APPDATA": tmp}):
                save_shared_session(
                    {
                        "uid": "eco-uid-99",
                        "email": "user@example.com",
                        "displayName": "Eco User",
                        "idToken": "tok-eco",
                        "refreshToken": "ref-eco",
                        "expiresAt": time.time() + 3600,
                    }
                )
                self.assertTrue(os.path.exists(get_shared_session_path()))
                self.assertTrue(os.path.exists(get_legacy_session_path()))
                loaded = load_shared_session()
                self.assertEqual(loaded["uid"], "eco-uid-99")
                clear_shared_session()
                self.assertEqual(load_shared_session(), {})
                self.assertFalse(os.path.exists(get_shared_session_path()))
                self.assertFalse(os.path.exists(get_legacy_session_path()))


if __name__ == "__main__":
    unittest.main()
