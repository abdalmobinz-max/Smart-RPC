"""Windows startup registry, shortcuts, and single-instance wake guard."""

import logging
import os
import sys
import winreg

import win32api
import win32event
import winerror

from smartrpc import APP_NAME, MUTEX_NAME, STARTUP_REG_NAME
from smartrpc.paths import get_asset_path, is_frozen

logger = logging.getLogger(APP_NAME)

RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
WAKE_EVENT_NAME = "Local\\SmartRPC_ProjectLuna_v2_WakeEvent"


def get_launch_command(minimized: bool = True, target_override: str | None = None) -> str:
    """Build the command string stored in the Windows Run registry key."""
    flag = " --minimized" if minimized else ""
    if target_override:
        return f'"{os.path.abspath(target_override)}"{flag}'
    if is_frozen():
        return f'"{os.path.abspath(sys.executable)}"{flag}'

    python_exe = sys.executable
    if python_exe.lower().endswith("python.exe"):
        pythonw = python_exe[:-10] + "pythonw.exe"
        if os.path.exists(pythonw):
            python_exe = pythonw
    entry = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "source_code.py")
    return f'"{python_exe}" "{entry}"{flag}'


def is_startup_enabled() -> bool:
    """Return True if SmartRPC is registered to launch on Windows sign-in."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, STARTUP_REG_NAME)
            return bool(val)
    except FileNotFoundError:
        return False
    except OSError:
        return False


def set_startup_enabled(
    enabled: bool,
    minimized: bool = True,
    target_override: str | None = None,
) -> tuple[bool, str]:
    """Enable or disable automatic startup via HKCU Run registry key."""
    try:
        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE
        ) as key:
            if enabled:
                cmd = get_launch_command(minimized=minimized, target_override=target_override)
                winreg.SetValueEx(key, STARTUP_REG_NAME, 0, winreg.REG_SZ, cmd)
                return True, f"Enabled startup: {cmd}"
            try:
                winreg.DeleteValue(key, STARTUP_REG_NAME)
            except FileNotFoundError:
                pass
            return True, "Disabled Windows startup"
    except OSError as exc:
        return False, f"Registry error: {exc}"


def create_windows_shortcuts(
    desktop: bool = True,
    start_menu: bool = True,
    target_override: str | None = None,
) -> tuple[bool, str]:
    """Create Start Menu and/or Desktop .lnk shortcuts for SmartRPC."""
    try:
        import win32com.client  # type: ignore
    except Exception as exc:
        return False, f"win32com unavailable: {exc}"

    shell = win32com.client.Dispatch("WScript.Shell")
    ico_path = get_asset_path("smartrpc.ico")
    if target_override:
        target = os.path.abspath(target_override)
        args = ""
        workdir = os.path.dirname(target)
    elif is_frozen():
        target = os.path.abspath(sys.executable)
        args = ""
        workdir = os.path.dirname(target)
    else:
        python_exe = sys.executable
        if python_exe.lower().endswith("python.exe"):
            pythonw = python_exe[:-10] + "pythonw.exe"
            if os.path.exists(pythonw):
                python_exe = pythonw
        target = python_exe
        entry = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "source_code.py")
        args = f'"{entry}"'
        workdir = os.path.dirname(entry)

    created = []
    locations = []
    if desktop:
        locations.append(os.path.join(os.path.expanduser("~"), "Desktop", f"{APP_NAME}.lnk"))
    if start_menu:
        appdata = os.environ.get("APPDATA", os.path.expanduser("~"))
        sm_dir = os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs", APP_NAME)
        os.makedirs(sm_dir, exist_ok=True)
        locations.append(os.path.join(sm_dir, f"{APP_NAME}.lnk"))

    try:
        for lnk_path in locations:
            sc = shell.CreateShortcut(lnk_path)
            sc.TargetPath = target
            sc.Arguments = args
            sc.WorkingDirectory = workdir
            sc.Description = "Smart Discord Rich Presence Manager"
            if os.path.exists(ico_path):
                sc.IconLocation = ico_path
            sc.Save()
            created.append(lnk_path)
        return True, f"Created shortcuts: {', '.join(created)}"
    except Exception as exc:
        return False, f"Failed to create shortcuts: {exc}"


class SingleInstanceGuard:
    """Windows named mutex + wake-up event to focus an already-running instance."""

    def __init__(self, mutex_name: str = MUTEX_NAME, event_name: str = WAKE_EVENT_NAME):
        self.mutex_name = mutex_name
        self.event_name = event_name
        self.mutex_handle = None
        self.event_handle = None

    def acquire(self) -> bool:
        try:
            self.mutex_handle = win32event.CreateMutex(None, False, self.mutex_name)
            if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
                self.release()
                return False
            self.event_handle = win32event.CreateEvent(None, False, False, self.event_name)
            return True
        except Exception as exc:
            logger.debug("Mutex check skipped: %s", exc)
            return True

    def signal_existing_instance(self) -> bool:
        try:
            evt = win32event.OpenEvent(win32event.EVENT_MODIFY_STATE, False, self.event_name)
            if evt:
                win32event.SetEvent(evt)
                win32api.CloseHandle(evt)
                return True
        except Exception:
            pass
        return False

    def poll_wake_event(self, timeout_ms: int = 0) -> bool:
        if not self.event_handle:
            return False
        try:
            rc = win32event.WaitForSingleObject(self.event_handle, timeout_ms)
            return rc == win32event.WAIT_OBJECT_0
        except Exception:
            return False

    def release(self):
        if self.event_handle is not None:
            try:
                win32api.CloseHandle(self.event_handle)
            except Exception:
                pass
            self.event_handle = None
        if self.mutex_handle is not None:
            try:
                win32api.CloseHandle(self.mutex_handle)
            except Exception:
                pass
            self.mutex_handle = None
