"""SmartRPC Desktop Application entry point."""

import argparse
import asyncio
import ctypes
import signal
import sys

from smartrpc import APP_ID, APP_NAME, VERSION
from smartrpc.config import AppConfig
from smartrpc.core import (
    PresenceManager,
    SingleInstanceMutex,
    run_self_test,
    signal_existing_instance,
)
from smartrpc.logging_setup import configure_console_encoding, setup_logging


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} v{VERSION} — Smart Discord Rich Presence")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {VERSION}")
    parser.add_argument("--config", help="Optional path to rpc_config.json")
    parser.add_argument("--minimized", action="store_true", help="Start minimized to system tray")
    parser.add_argument("--dry-run", action="store_true", help="Detect activity without connecting to Discord")
    parser.add_argument("--headless", action="store_true", help="Run without GUI (console daemon mode)")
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

    await manager.run()
    return 0


def main(argv: list[str] | None = None) -> int:
    configure_console_encoding()
    args = parse_args(argv)
    setup_logging(args.log_level, args.log_file)
    config = AppConfig.load(args.config)

    if args.self_test:
        return asyncio.run(run_self_test(config))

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
