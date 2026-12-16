"""Background worker thread running the asyncio PresenceManager and Win32 show listener."""

import asyncio
import threading

from PySide6.QtCore import QThread, Signal
import win32api
import win32event

from smartrpc.config import AppConfig
from smartrpc.core import PresenceManager, SHOW_EVENT_NAME


class EngineWorker(QThread):
    """Runs PresenceManager in a dedicated asyncio thread and emits Qt signals."""

    state_updated = Signal(dict)
    task_blocked = Signal(dict)
    app_seen = Signal(str, str, str)
    habitly_sync_changed = Signal(bool)

    def __init__(self, config: AppConfig, dry_run: bool = False):
        super().__init__()
        self.config = config
        self.dry_run = dry_run
        self._loop: asyncio.AbstractEventLoop | None = None
        self.manager: PresenceManager | None = None
        self._ready = threading.Event()

    def run(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self.manager = PresenceManager(
            config=self.config,
            dry_run=self.dry_run,
            once=False,
            on_state=self.state_updated.emit,
            on_blocked=self.task_blocked.emit,
            on_app_seen=self.app_seen.emit,
            on_habitly_sync_changed=self.habitly_sync_changed.emit,
        )
        self._ready.set()
        try:
            self._loop.run_until_complete(self.manager.run())
        finally:
            self._loop.close()

    def refresh(self) -> None:
        if self._ready.is_set() and self._loop and self.manager and not self._loop.is_closed():
            try:
                self._loop.call_soon_threadsafe(self.manager.trigger_refresh)
            except RuntimeError:
                pass

    def push_habitly_sync(self, enabled: bool) -> None:
        if self._ready.is_set() and self._loop and self.manager and not self._loop.is_closed():
            try:
                self._loop.call_soon_threadsafe(self.manager.push_habitly_sync_state, bool(enabled))
            except RuntimeError:
                pass

    def flush_habitly(self) -> None:
        if self._ready.is_set() and self._loop and self.manager and not self._loop.is_closed():
            try:
                self._loop.call_soon_threadsafe(self.manager.flush_habitly_now)
            except RuntimeError:
                pass

    def stop(self) -> None:
        if self._ready.is_set() and self._loop and self.manager and not self._loop.is_closed():
            try:
                self._loop.call_soon_threadsafe(self.manager.request_stop)
            except RuntimeError:
                pass
        self.wait(5000)


class ShowWindowWatcher(QThread):
    """Listens on a Win32 named event so a second launch activates the existing window."""

    show_requested = Signal()

    def __init__(self):
        super().__init__()
        self._stop = False
        self._event_handle = None

    def run(self) -> None:
        try:
            self._event_handle = win32event.CreateEvent(None, False, False, SHOW_EVENT_NAME)
        except Exception:
            return
        try:
            while not self._stop:
                rc = win32event.WaitForSingleObject(self._event_handle, 500)
                if rc == win32event.WAIT_OBJECT_0 and not self._stop:
                    self.show_requested.emit()
        finally:
            if self._event_handle is not None:
                try:
                    win32api.CloseHandle(self._event_handle)
                except Exception:
                    pass
                self._event_handle = None

    def stop(self) -> None:
        self._stop = True
        if self._event_handle is not None:
            try:
                win32event.SetEvent(self._event_handle)
            except Exception:
                pass
        self.wait(1500)
