"""Filesystem path resolution for source and PyInstaller-bundled execution."""

import os
import shutil
import sys

from smartrpc import APP_NAME


def is_frozen() -> bool:
    """Return True when running from a PyInstaller/frozen executable."""
    return bool(getattr(sys, "frozen", False))


def get_bundle_dir() -> str:
    """Return directory containing bundled read-only assets."""
    if is_frozen() and hasattr(sys, "_MEIPASS"):
        return str(sys._MEIPASS)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def get_exe_dir() -> str:
    """Return directory of the running executable or entry script."""
    if is_frozen():
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def get_asset_path(*parts: str) -> str:
    """Resolve a path inside smartrpc/assets for both dev and frozen builds."""
    return os.path.join(get_bundle_dir(), "smartrpc", "assets", *parts)


def get_app_data_dir() -> str:
    """Return writable per-user AppData directory for config, cache, and logs."""
    exe_dir = get_exe_dir()
    if os.path.exists(os.path.join(exe_dir, "portable.flag")):
        data_dir = exe_dir
    else:
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        data_dir = os.path.join(base, APP_NAME)
    try:
        os.makedirs(data_dir, exist_ok=True)
    except OSError:
        import tempfile

        data_dir = os.path.join(tempfile.gettempdir(), APP_NAME)
        os.makedirs(data_dir, exist_ok=True)
    return data_dir


def migrate_legacy_files(data_dir: str) -> None:
    """Copy existing icon cache or config from the exe/project folder on first run."""
    exe_dir = get_exe_dir()
    if os.path.abspath(exe_dir) == os.path.abspath(data_dir):
        return
    for filename in ("versioned_icon_cache.json", "rpc_config.json"):
        src = os.path.join(exe_dir, filename)
        dst = os.path.join(data_dir, filename)
        if os.path.exists(src) and not os.path.exists(dst):
            try:
                shutil.copy2(src, dst)
            except OSError:
                pass
