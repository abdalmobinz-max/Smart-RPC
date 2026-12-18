"""SmartRPC Desktop Application entry point."""

import argparse
import asyncio
import ctypes
import logging
import os
import shutil
import signal
import subprocess
import sys
import threading

from smartrpc import APP_ID, APP_NAME, VERSION
from smartrpc.config import AppConfig
from smartrpc.core import (
    PresenceManager,
    SingleInstanceMutex,
    run_self_test,
    signal_existing_instance,
    terminate_older_smartrpc_processes,
)
from smartrpc.logging_setup import configure_console_encoding, setup_logging
from smartrpc.paths import is_frozen
from smartrpc.startup import create_windows_shortcuts, set_startup_enabled


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} v{VERSION} — Smart Discord Rich Presence")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {VERSION}")
    parser.add_argument("--config", help="Optional path to rpc_config.json")
    parser.add_argument("--minimized", action="store_true", help="Start minimized to system tray")
    parser.add_argument("--dry-run", action="store_true", help="Detect activity without connecting to Discord")
    parser.add_argument("--headless", action="store_true", help="Run without GUI (console daemon mode)")
    parser.add_argument("--no-discord-rpc", action="store_true", help="Start with Discord Rich Presence disabled")
    parser.add_argument("--no-habitly-telemetry", action="store_true", help="Start with Habitly telemetry disabled")
    parser.add_argument("--no-remote-sync", action="store_true", help="Disable two-way Firestore rpcSyncEnabled sync")
    parser.add_argument("--install", action="store_true", help="Install/update SmartRPC in-place under %LocalAppData%\\Programs\\SmartRPC")
    parser.add_argument("--no-install", action="store_true", help="Run from current directory without installing in-place")
    parser.add_argument("--self-test", action="store_true", help="Run built-in self-tests and exit")
    parser.add_argument("--allow-multiple", action="store_true", help="Allow multiple concurrent instances")
    parser.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    parser.add_argument("--log-file", help="Optional rotating log file path")
    return parser.parse_args(argv)


def _set_windows_app_id() -> None:
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass


def run_gui(args: argparse.Namespace, config: AppConfig) -> int:
    from PySide6.QtWidgets import QApplication
    from smartrpc.ui.main_window import MainWindow

    _set_windows_app_id()
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(VERSION)
    app.setQuitOnLastWindowClosed(False)

    window = MainWindow(
        config=config,
        dry_run=args.dry_run,
        start_minimized=args.minimized,
    )

    def _log_bridge(level: str, msg: str) -> None:
        window.log_signal.emit(level, msg)

    setup_logging(args.log_level, args.log_file, gui_callback=_log_bridge)
    if not args.minimized:
        window.show()

    return app.exec()


def _start_console_controller(
    loop: asyncio.AbstractEventLoop,
    manager: PresenceManager,
    config: AppConfig,
    config_path: str | None,
) -> None:
    """Allow runtime toggling of Discord RPC and Habitly telemetry in headless mode."""
    if not sys.stdin or not sys.stdin.isatty():
        return
    logger = logging.getLogger(APP_NAME)
    print(
        "\n[SmartRPC Console Controls]\n"
        "  d / discord  -> Toggle 'Show Activity on Discord'\n"
        "  h / habitly  -> Toggle 'Sync Telemetry to Habitly'\n"
        "  r / remote   -> Toggle 'Two-Way Remote Toggle Sync'\n"
        "  f / flush    -> Flush Habitly telemetry now\n"
        "  s / status   -> Show current toggle & telemetry status\n"
        "  q / quit     -> Flush telemetry and exit\n",
        flush=True,
    )

    def _reader() -> None:
        while not manager.stop_event.is_set():
            try:
                line = sys.stdin.readline()
            except Exception:
                break
            if not line:
                break
            cmd = line.strip().lower()
            if cmd in {"d", "discord"}:
                config.discord_rpc_enabled = not config.discord_rpc_enabled
                config.save(config_path)
                logger.info("Show Activity on Discord -> %s", config.discord_rpc_enabled)
                loop.call_soon_threadsafe(manager.trigger_refresh)
            elif cmd in {"h", "habitly"}:
                config.habitly_telemetry_enabled = not config.habitly_telemetry_enabled
                config.save(config_path)
                logger.info("Sync Telemetry to Habitly -> %s", config.habitly_telemetry_enabled)
                loop.call_soon_threadsafe(manager.push_habitly_sync_state, config.habitly_telemetry_enabled)
                loop.call_soon_threadsafe(manager.trigger_refresh)
            elif cmd in {"r", "remote"}:
                config.sync_remote_setting = not config.sync_remote_setting
                config.save(config_path)
                logger.info("Two-Way Remote Toggle Sync -> %s", config.sync_remote_setting)
                loop.call_soon_threadsafe(manager.trigger_refresh)
            elif cmd in {"f", "flush"}:
                loop.call_soon_threadsafe(manager.flush_habitly_now)
            elif cmd in {"s", "status"}:
                st = manager.habitly_bridge.get_status()
                print(
                    f"Discord RPC: {config.discord_rpc_enabled} | "
                    f"Habitly Telemetry: {config.habitly_telemetry_enabled} | "
                    f"Remote Sync: {config.sync_remote_setting} | "
                    f"Backend: {st['backend']} | Buffered: {st['buffered_minutes']} | "
                    f"Current: {st['current_app']} [{st['current_category']}]",
                    flush=True,
                )
            elif cmd in {"q", "quit", "exit"}:
                loop.call_soon_threadsafe(manager.request_stop)
                break

    threading.Thread(target=_reader, daemon=True, name="SmartRPCConsoleCtl").start()


async def run_headless(args: argparse.Namespace, config: AppConfig) -> int:
    manager = PresenceManager(config, dry_run=args.dry_run, once=False)
    loop = asyncio.get_running_loop()

    def _on_signal(*_):
        manager.request_stop()

    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                loop.add_signal_handler(sig, _on_signal)
            except (NotImplementedError, RuntimeError):
                signal.signal(sig, _on_signal)

    _start_console_controller(loop, manager, config, args.config)
    await manager.run()
    return 0


def get_installed_exe_path() -> str:
    local_app = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(local_app, "Programs", APP_NAME, f"{APP_NAME}.exe")


def install_in_place_and_relaunch(argv: list[str] | None, config: AppConfig, force: bool = False) -> bool:
    """Copy frozen SmartRPC-v1.2.1.exe into %LocalAppData%\\Programs\\SmartRPC\\SmartRPC.exe, update shortcuts, and relaunch."""
    if not is_frozen():
        return False
    exe_path = os.path.abspath(sys.executable)
    exe_dir = os.path.dirname(exe_path)
    if not force and os.path.exists(os.path.join(exe_dir, "portable.flag")):
        return False
    target_exe = os.path.abspath(get_installed_exe_path())
    if os.path.normcase(exe_path) == os.path.normcase(target_exe):
        return False

    try:
        terminate_older_smartrpc_processes(only_different_exe=True)
        os.makedirs(os.path.dirname(target_exe), exist_ok=True)
        shutil.copy2(exe_path, target_exe)
        create_windows_shortcuts(desktop=False, start_menu=True, target_override=target_exe)
        if config.start_with_windows:
            set_startup_enabled(True, minimized=config.start_minimized, target_override=target_exe)
        forward_args = [a for a in (argv if argv is not None else sys.argv[1:]) if a != "--install"]
        subprocess.Popen([target_exe, *forward_args], close_fds=True)
        return True
    except Exception as exc:
        logging.getLogger(APP_NAME).warning("In-place install skipped (%s); running from current path.", exc)
        return False


def main(argv: list[str] | None = None) -> int:
    configure_console_encoding()
    args = parse_args(argv)
    setup_logging(args.log_level, args.log_file)
    config = AppConfig.load(args.config)
    if args.no_discord_rpc:
        config.discord_rpc_enabled = False
    if args.no_habitly_telemetry:
        config.habitly_telemetry_enabled = False
    if args.no_remote_sync:
        config.sync_remote_setting = False

    if args.self_test:
        return asyncio.run(run_self_test(config))

    should_auto_install = args.install or (
        is_frozen() and not args.no_install and not args.dry_run and not args.headless
    )
    if should_auto_install and install_in_place_and_relaunch(argv, config, force=args.install):
        return 0

    mutex = None
    if not args.allow_multiple and not args.dry_run:
        mutex = SingleInstanceMutex()
        if not mutex.acquire():
            signal_existing_instance()
            return 0

    try:
        if args.headless:
            return asyncio.run(run_headless(args, config))
        return run_gui(args, config)
    except KeyboardInterrupt:
        return 0
    finally:
        if mutex:
            mutex.release()


if __name__ == "__main__":
    raise SystemExit(main())
