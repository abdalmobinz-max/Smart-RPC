"""Automated tests for SmartRPC config, sensitive mode, app visibility, and PySide6 UI."""

import asyncio
import os
import tempfile
import unittest
from unittest.mock import patch

from smartrpc.config import AppConfig
from smartrpc.core import ActivityDetector, HttpPool, IconResolver


class TestSmartRPCCoreAndUI(unittest.TestCase):
    def test_defaults_and_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = os.path.join(tmp, "rpc_config.json")
            cfg = AppConfig.load(cfg_path)
            self.assertTrue(cfg.enabled)
            self.assertTrue(cfg.discord_rpc_enabled)
            self.assertTrue(cfg.habitly_telemetry_enabled)
            self.assertTrue(cfg.start_with_windows)
            self.assertTrue(cfg.sensitive_mode)
            self.assertIn("nsfw", cfg.blacklist_keywords)
            self.assertIn("bank", cfg.blacklist_keywords)

            cfg.ignored_apps = ["Notepad.exe", "calc.exe"]
            cfg.__post_init__()
            cfg.save(cfg_path)

            reloaded = AppConfig.load(cfg_path)
            self.assertEqual(reloaded.ignored_apps, ["calc.exe", "notepad.exe"])

    def test_sensitive_block_and_unexplicit_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig(icon_cache_file=os.path.join(tmp, "icons.json"))
            pool = HttpPool()
            icons = IconResolver(cfg.icon_cache_file, pool)
            det = ActivityDetector(cfg, icons, pool)
            try:
                self.assertEqual(
                    det.check_sensitive_block("chrome.exe", "NSFW Art - Google Chrome"),
                    "nsfw",
                )
                self.assertEqual(
                    det.check_sensitive_block("chrome.exe", "Watch", "https://pornhub.com/view"),
                    "porn",
                )
                cfg.allow_explicit_task("chrome.exe", "NSFW Art - Google Chrome")
                self.assertIsNone(
                    det.check_sensitive_block("chrome.exe", "NSFW Art - Google Chrome")
                )
                cfg.sensitive_mode = False
                self.assertIsNone(
                    det.check_sensitive_block("chrome.exe", "Bank Portal - Edge")
                )
            finally:
                det.close()
                pool.close_all()

    def test_ignored_app_detection_fallback(self):
        async def _run():
            with tempfile.TemporaryDirectory() as tmp:
                cfg = AppConfig(
                    icon_cache_file=os.path.join(tmp, "icons.json"),
                    ignored_apps=["notepad.exe"],
                )
                pool = HttpPool()
                icons = IconResolver(cfg.icon_cache_file, pool)
                det = ActivityDetector(cfg, icons, pool)
                try:
                    with (
                        patch.object(det, "get_active_window", return_value=("notepad.exe", "secret.txt - Notepad", 1234)),
                        patch.object(det, "get_gsmtc_media", return_value=(None, None)),
                        patch.object(det, "is_any_native_game_running", return_value=False),
                    ):
                        data, _, meta = await det.detect()
                        self.assertEqual(meta["ignored_exe"], "notepad.exe")
                        self.assertEqual(data["app_name"], "Desktop")
                finally:
                    det.close()
                    pool.close_all()

        asyncio.run(_run())

    def test_gui_blocked_banner_and_unexplicit(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from smartrpc.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = os.path.join(tmp, "rpc_config.json")
            cfg = AppConfig.load(cfg_path)
            cfg.icon_cache_file = os.path.join(tmp, "icons.json")

            with (
                patch("smartrpc.ui.main_window.set_startup_enabled", return_value=(True, "ok")),
                patch.object(AppConfig, "default_config_path", return_value=cfg_path),
            ):
                win = MainWindow(cfg, dry_run=True, start_minimized=True)
                try:
                    self.assertTrue(win._dash_sens_toggle.isChecked())
                    self.assertTrue(win._dash_startup_toggle.isChecked())
                    self.assertTrue(win._dash_rpc_toggle.isChecked())
                    self.assertTrue(win._dash_habitly_toggle.isChecked())

                    win._dash_rpc_toggle.setChecked(False)
                    self.assertFalse(cfg.discord_rpc_enabled)
                    self.assertTrue(cfg.habitly_telemetry_enabled)
                    win._dash_rpc_toggle.setChecked(True)

                    event = {
                        "id": "abc12345",
                        "exe": "chrome.exe",
                        "title": "Explicit Example - Google Chrome",
                        "matched_keyword": "explicit",
                        "task_key": AppConfig.make_task_key("chrome.exe", "Explicit Example - Google Chrome"),
                        "timestamp": 1700000000.0,
                    }
                    win.show()
                    win._on_task_blocked(event)
                    self.assertFalse(win._blocked_banner.isHidden())
                    self.assertTrue(win._blocked_banner.isVisible())
                    self.assertIn("Explicit Example", win._bn_desc.text())

                    win._bn_allow_btn.click()
                    self.assertTrue(win._blocked_banner.isHidden())
                    self.assertTrue(
                        cfg.is_task_allowed_explicit("chrome.exe", "Explicit Example - Google Chrome")
                    )

                    win._set_app_shown("notepad.exe", False)
                    self.assertIn("notepad.exe", cfg.ignored_apps)
                    win._set_app_shown("notepad.exe", True)
                    self.assertNotIn("notepad.exe", cfg.ignored_apps)
                finally:
                    win._quitting = True
                    win._shutdown_workers()
                    win._tray.hide()
                    win.close()
        app.processEvents()

    def test_uncropped_pixmap_keeps_aspect_ratio(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtGui import QColor, QPixmap
        from PySide6.QtWidgets import QApplication
        from smartrpc.ui.main_window import _rounded_pixmap

        _ = QApplication.instance() or QApplication([])
        wide = QPixmap(160, 90)
        wide.fill(QColor("#ff0000"))
        fitted = _rounded_pixmap(wide, 72, 12, pad=2)
        self.assertEqual(fitted.width(), 72)
        self.assertEqual(fitted.height(), 72)
        # Top row should be transparent padding because 16:9 image fits vertically without cropping
        self.assertEqual(fitted.toImage().pixelColor(36, 2).alpha(), 0)
        self.assertGreater(fitted.toImage().pixelColor(36, 36).alpha(), 0)

    def test_expanded_app_parsers_and_webapps(self):
        async def _run():
            with tempfile.TemporaryDirectory() as tmp:
                cfg = AppConfig(icon_cache_file=os.path.join(tmp, "icons.json"))
                pool = HttpPool()
                icons = IconResolver(cfg.icon_cache_file, pool)
                det = ActivityDetector(cfg, icons, pool)
                try:
                    with (
                        patch.object(icons, "get_icon", return_value="https://cdn.example/icon.png"),
                        patch.object(det, "get_gsmtc_media", return_value=(None, None)),
                        patch.object(det, "is_any_native_game_running", return_value=False),
                    ):
                        cases = [
                            ("idea64.exe", "Main.java - MyApp - IntelliJ IDEA", "", "IntelliJ IDEA"),
                            ("resolve.exe", "Trailer_Cut - DaVinci Resolve", "", "DaVinci Resolve"),
                            ("lightroom.exe", "Portrait.dng - Adobe Lightroom Classic", "", "Adobe Lightroom"),
                            ("photoshop.exe", "banner.psd - Adobe Photoshop", "", "Adobe Photoshop"),
                            ("adobe premiere pro.exe", "vlog.prproj - Adobe Premiere Pro", "", "Adobe Premiere Pro"),
                            ("acrobat.exe", "paper.pdf - Adobe Acrobat", "", "Adobe Acrobat"),
                            ("fusion360.exe", "Bracket v4 - Autodesk Fusion", "", "Fusion 360"),
                            ("obsidian.exe", "Daily Note - MyVault - Obsidian", "", "Obsidian"),
                            ("obs64.exe", "OBS 30.2 - Profile: Stream", "", "OBS Studio"),
                            ("vlc.exe", "movie.mkv - VLC media player", "", "VLC Media Player"),
                            ("winword.exe", "Report.docx - Word", "", "Microsoft Word"),
                            ("telegram.exe", "Saved Messages - Telegram", "", "Telegram"),
                            ("zoom.exe", "Weekly Sync - Zoom", "", "Zoom"),
                            ("powertoys.exe", "PowerToys Settings", "", "PowerToys"),
                            ("chrome.exe", "Imagine - Midjourney - Google Chrome", "https://www.midjourney.com/imagine", "Midjourney"),
                            ("chrome.exe", "Gen-3 Alpha - Runway - Google Chrome", "https://app.runwayml.com/", "Runway"),
                            ("chrome.exe", "Stranger Things - Netflix - Google Chrome", "https://www.netflix.com/watch/1", "Netflix"),
                            ("msedge.exe", "shroud - Twitch - Microsoft Edge", "https://www.twitch.tv/shroud", "Twitch"),
                            ("firefox.exe", "r/python - Reddit - Mozilla Firefox", "https://www.reddit.com/r/python/", "Reddit"),
                            ("chrome.exe", "Home / X - Google Chrome", "https://x.com/home", "X (Twitter)"),
                            ("chrome.exe", "Instagram - Google Chrome", "https://www.instagram.com/", "Instagram"),
                            ("chrome.exe", "Design Ideas - Pinterest - Google Chrome", "https://www.pinterest.com/", "Pinterest"),
                            ("chrome.exe", "Brainstorm - ChatGPT - Google Chrome", "https://chatgpt.com/", "ChatGPT"),
                            ("msedge.exe", "Microsoft Copilot - Microsoft Edge", "https://copilot.microsoft.com/", "Microsoft Copilot"),
                            ("chrome.exe", "Dashboard - Figma - Google Chrome", "https://www.figma.com/file/123", "Figma"),
                            ("chrome.exe", "Roadmap - Notion - Google Chrome", "https://www.notion.so/Roadmap", "Notion"),
                        ]
                        for exe, title, url, expected_app in cases:
                            with (
                                patch.object(det, "get_active_window", return_value=(exe, title, 1001)),
                                patch.object(det, "get_browser_url", return_value=url),
                            ):
                                data, _, _ = await det.detect()
                                self.assertEqual(data["app_name"], expected_app, f"Failed for {exe} / {title}")
                finally:
                    det.close()
                    pool.close_all()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
