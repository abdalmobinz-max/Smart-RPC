"""Logging configuration with rotating file output and optional GUI stream callback."""

import logging
from logging.handlers import RotatingFileHandler
import os
import sys
from typing import Callable

from smartrpc import APP_NAME
from smartrpc.paths import get_app_data_dir

logger = logging.getLogger(APP_NAME)


class CallbackLogHandler(logging.Handler):
    """Forwards formatted log records to a GUI callback."""

    def __init__(self, callback: Callable[[str, str], None]):
        super().__init__()
        self._callback = callback

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            self._callback(record.levelname, msg)
        except Exception:
            pass


def configure_console_encoding() -> None:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def setup_logging(
    level_name: str = "INFO",
    log_file: str | None = None,
    gui_callback: Callable[[str, str], None] | None = None,
) -> str:
    """Configure logger with rotating file handler, optional stdout, and optional GUI sink."""
    level = getattr(logging, level_name.upper(), logging.INFO)
    logger.setLevel(level)
    logger.handlers.clear()

    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
    if sys.stdout is not None:
        console = logging.StreamHandler(sys.stdout)
        console.setLevel(level)
        console.setFormatter(fmt)
        logger.addHandler(console)

    target_log = log_file or os.path.join(get_app_data_dir(), "rpc_audit.log")
    log_dir = os.path.dirname(os.path.abspath(target_log))
    os.makedirs(log_dir, exist_ok=True)
    fh = RotatingFileHandler(target_log, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8")
    fh.setLevel(level)
    fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
    logger.addHandler(fh)

    if gui_callback is not None:
        cb_handler = CallbackLogHandler(gui_callback)
        cb_handler.setLevel(level)
        cb_handler.setFormatter(fmt)
        logger.addHandler(cb_handler)

    return target_log
