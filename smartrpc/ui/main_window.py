"""Main Desktop Dashboard and System Tray for SmartRPC."""

from collections import deque
from datetime import datetime
import os
import subprocess
import time

from PySide6.QtCore import Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPainterPath, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from smartrpc import APP_DISPLAY_NAME, APP_NAME, VERSION
from smartrpc.config import AppConfig, DEFAULT_BLACKLIST_KEYWORDS
from smartrpc.core import EXE_ICON_SLUGS, PresenceManager, run_self_test
from smartrpc.habitly_auth import (
    clear_shared_session,
    get_session_mtime,
    load_shared_session,
    sign_in_with_google as _shared_google_signin,
)
from smartrpc.habitly_bridge import HabitlyTelemetryBridge, has_valid_habitly_session
from smartrpc.paths import get_app_data_dir, get_asset_path, resolve_extension_dir
from smartrpc.startup import create_windows_shortcuts, set_startup_enabled
from smartrpc.ui.theme import DARK_QSS, ToggleSwitch
from smartrpc.ui.worker import EngineWorker, ShowWindowWatcher


def _rounded_pixmap(src: QPixmap, size: int, radius: int, pad: int = 2) -> QPixmap:
    """Scale icon cleanly with KeepAspectRatio so no edges or artwork ever get cropped."""
    if src.isNull():
        return QPixmap()
    inner = max(1, size - 2 * pad)
    scaled = src.scaled(inner, inner, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    out = QPixmap(size, size)
    out.fill(Qt.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    path = QPainterPath()
    path.addRoundedRect(0, 0, size, size, radius, radius)
    painter.setClipPath(path)
    x_off = (size - scaled.width()) // 2
    y_off = (size - scaled.height()) // 2
    painter.drawPixmap(x_off, y_off, scaled)
    painter.end()
    return out


class _GoogleAuthThread(QThread):
    """Runs Firebase Google OAuth callback flow off the UI thread."""

    finished_auth = Signal(object, str)

    def run(self) -> None:
        try:
            sess = _shared_google_signin(app_label="SmartRPC")
            self.finished_auth.emit(sess, "")
        except Exception as exc:
            self.finished_auth.emit(None, str(exc))


class MainWindow(QMainWindow):
    """SmartRPC Desktop Window + System Tray Controller."""

    log_signal = Signal(str, str)

    def __init__(self, config: AppConfig, dry_run: bool = False, start_minimized: bool = False):
        super().__init__()
        self.config = config
        self.dry_run = dry_run
        self._quitting = False
        self._tray_hint_shown = False
        self._google_thread: _GoogleAuthThread | None = None
        self._session_mtime: float = get_session_mtime()

        # Auto-link UID from common Habitly Ecosystem Google session on launch
        shared_sess = load_shared_session()
        if shared_sess and shared_sess.get("uid") and not (self.config.habitly_uid or "").strip():
            self.config.habitly_uid = str(shared_sess["uid"]).strip()
            self.config.save()

        self._latest_state: dict = {}
        self._blocked_history: deque[dict] = deque(maxlen=50)
        self._current_banner_event: dict | None = None
        self._pixmap_cache: dict[str, QPixmap] = {}
        self._pending_urls: set[str] = set()
        self._last_large_url = ""
        self._last_small_url = ""
        self._apps_dirty = False
        self._last_apps_save = time.monotonic()

        self.net = QNetworkAccessManager(self)
        self.net.finished.connect(self._on_image_downloaded)

        self.setWindowTitle(f"{APP_NAME} v{VERSION}")
        self.resize(980, 680)
        self.setMinimumSize(820, 560)
        self.setStyleSheet(DARK_QSS)

        ico_path = get_asset_path("smartrpc.ico")
        png_path = get_asset_path("smartrpc.png")
        self._app_icon = QIcon(ico_path if os.path.exists(ico_path) else png_path)
        self.setWindowIcon(self._app_icon)

        # Sync Windows startup registry on launch so default True takes effect immediately
        set_startup_enabled(self.config.start_with_windows, minimized=self.config.start_minimized)

        self._build_ui()
        self._setup_tray()
        self.log_signal.connect(self._append_log_line)

        self.worker = EngineWorker(self.config, dry_run=self.dry_run)
        self.worker.state_updated.connect(self._on_state_updated)
        self.worker.task_blocked.connect(self._on_task_blocked)
        self.worker.app_seen.connect(self._on_app_seen)
        self.worker.habitly_sync_changed.connect(self._on_remote_habitly_sync_changed)
        self.worker.start()

        self.show_watcher = ShowWindowWatcher()
        self.show_watcher.show_requested.connect(self.bring_to_front)
        self.show_watcher.start()

        self._elapsed_timer = QTimer(self)
        self._elapsed_timer.timeout.connect(self._tick_elapsed_timer)
        self._elapsed_timer.start(1000)

        self._auth_watch_timer = QTimer(self)
        self._auth_watch_timer.timeout.connect(self._poll_shared_auth)
        self._auth_watch_timer.start(2500)

        self._refresh_apps_list()
        self._refresh_privacy_lists()
        self._sync_controls_from_config()
        self._refresh_habitly_setup_prompt()

        if start_minimized:
            QTimer.singleShot(0, self.hide)

    # ------------------------------------------------------------------ UI Setup
    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("RootWindow")
        self.setCentralWidget(root)
        main_layout = QHBoxLayout(root)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # Sidebar
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(256)
        sb_layout = QVBoxLayout(sidebar)
        sb_layout.setContentsMargins(16, 20, 16, 16)
        sb_layout.setSpacing(6)

        brand_row = QHBoxLayout()
        logo_lbl = QLabel()
        logo_px = self._app_icon.pixmap(34, 34)
        logo_lbl.setPixmap(logo_px)
        brand_text = QVBoxLayout()
        brand_text.setSpacing(0)
        title_lbl = QLabel(APP_NAME)
        title_lbl.setObjectName("BrandTitle")
        ver_lbl = QLabel(f"v{VERSION} • Project Luna")
        ver_lbl.setObjectName("BrandSubtitle")
        brand_text.addWidget(title_lbl)
        brand_text.addWidget(ver_lbl)
        brand_row.addWidget(logo_lbl)
        brand_row.addSpacing(10)
        brand_row.addLayout(brand_text)
        brand_row.addStretch()
        sb_layout.addLayout(brand_row)
        sb_layout.addSpacing(18)

        self._nav_buttons: list[QPushButton] = []
        nav_items = [
            ("Dashboard", 0),
            ("Apps && Visibility", 1),
            ("Privacy && Sensitive", 2),
            ("Settings", 3),
            ("Activity Logs", 4),
        ]
        for label, idx in nav_items:
            btn = QPushButton(label)
            btn.setObjectName("NavButton")
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _=False, i=idx: self._switch_page(i))
            sb_layout.addWidget(btn)
            self._nav_buttons.append(btn)

        sb_layout.addStretch()

        # Sidebar quick status card
        sb_status = QFrame()
        sb_status.setObjectName("Card")
        sb_st_layout = QVBoxLayout(sb_status)
        sb_st_layout.setContentsMargins(12, 12, 12, 12)
        sb_st_layout.setSpacing(8)
        self._sb_pill = QLabel("Starting...")
        self._sb_pill.setObjectName("StatusPill")
        self._sb_pill.setAlignment(Qt.AlignCenter)
        sb_st_layout.addWidget(self._sb_pill)

        self._sb_hab_pill = QLabel("Habitly • Syncing")
        self._sb_hab_pill.setObjectName("StatusPill")
        self._sb_hab_pill.setAlignment(Qt.AlignCenter)
        sb_st_layout.addWidget(self._sb_hab_pill)

        sb_toggle_row = QHBoxLayout()
        sb_toggle_row.setSpacing(8)
        sb_toggle_lbl = QLabel("Show Activity on Discord")
        sb_toggle_lbl.setWordWrap(True)
        sb_toggle_lbl.setStyleSheet("font-weight: 600; color: #f2f3f5; font-size: 11px;")
        self._sb_rpc_toggle = ToggleSwitch()
        self._sb_rpc_toggle.toggled.connect(self._on_toggle_rpc)
        sb_toggle_row.addWidget(sb_toggle_lbl, stretch=1)
        sb_toggle_row.addWidget(self._sb_rpc_toggle)
        sb_st_layout.addLayout(sb_toggle_row)

        sb_hab_row = QHBoxLayout()
        sb_hab_row.setSpacing(8)
        sb_hab_lbl = QLabel("Sync Telemetry to Habitly")
        sb_hab_lbl.setWordWrap(True)
        sb_hab_lbl.setStyleSheet("font-weight: 600; color: #f2f3f5; font-size: 11px;")
        self._sb_habitly_toggle = ToggleSwitch(active_color="#23a55a")
        self._sb_habitly_toggle.toggled.connect(self._on_toggle_habitly)
        sb_hab_row.addWidget(sb_hab_lbl, stretch=1)
        sb_hab_row.addWidget(self._sb_habitly_toggle)
        sb_st_layout.addLayout(sb_hab_row)

        sb_layout.addWidget(sb_status)
        main_layout.addWidget(sidebar)

        # Right content area
        right_col = QWidget()
        right_layout = QVBoxLayout(right_col)
        right_layout.setContentsMargins(22, 18, 22, 18)
        right_layout.setSpacing(14)

        # Blocked Content GUI Notification Banner (hidden until triggered)
        self._blocked_banner = QFrame()
        self._blocked_banner.setObjectName("BlockedBanner")
        self._blocked_banner.setVisible(False)
        bn_layout = QHBoxLayout(self._blocked_banner)
        bn_layout.setContentsMargins(14, 12, 14, 12)
        bn_layout.setSpacing(12)

        bn_text_col = QVBoxLayout()
        bn_text_col.setSpacing(2)
        self._bn_title = QLabel("Blocked Explicit / Sensitive Task")
        self._bn_title.setStyleSheet("color: #ffffff; font-weight: 700; font-size: 13px;")
        self._bn_desc = QLabel("")
        self._bn_desc.setWordWrap(True)
        self._bn_desc.setStyleSheet("color: #f2d5d6; font-size: 12px;")
        bn_text_col.addWidget(self._bn_title)
        bn_text_col.addWidget(self._bn_desc)
        bn_layout.addLayout(bn_text_col, stretch=1)

        self._bn_allow_btn = QPushButton("Allow This Task (Un-explicit)")
        self._bn_allow_btn.setObjectName("SuccessBtn")
        self._bn_allow_btn.setCursor(Qt.PointingHandCursor)
        self._bn_allow_btn.clicked.connect(self._allow_banner_task)

        self._bn_ignore_btn = QPushButton("Ignore App")
        self._bn_ignore_btn.setCursor(Qt.PointingHandCursor)
        self._bn_ignore_btn.clicked.connect(self._ignore_banner_app)

        self._bn_dismiss_btn = QPushButton("Dismiss")
        self._bn_dismiss_btn.setCursor(Qt.PointingHandCursor)
        self._bn_dismiss_btn.clicked.connect(lambda: self._blocked_banner.setVisible(False))

        bn_layout.addWidget(self._bn_allow_btn)
        bn_layout.addWidget(self._bn_ignore_btn)
        bn_layout.addWidget(self._bn_dismiss_btn)
        right_layout.addWidget(self._blocked_banner)

        # Pages stack
        self._pages = QStackedWidget()
        self._pages.addWidget(self._build_dashboard_page())
        self._pages.addWidget(self._build_apps_page())
        self._pages.addWidget(self._build_privacy_page())
        self._pages.addWidget(self._build_settings_page())
        self._pages.addWidget(self._build_logs_page())
        right_layout.addWidget(self._pages, stretch=1)

        main_layout.addWidget(right_col, stretch=1)
        self._switch_page(0)

    def _switch_page(self, index: int) -> None:
        self._pages.setCurrentIndex(index)
        for i, btn in enumerate(self._nav_buttons):
            btn.setProperty("active", "true" if i == index else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _build_dashboard_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        header = QLabel("Live Dashboard")
        header.setObjectName("SectionTitle")
        layout.addWidget(header)

        # Quick Controls Card (2x2 Grid so all toggle labels render cleanly without clipping)
        controls_card = QFrame()
        controls_card.setObjectName("Card")
        cc_layout = QGridLayout(controls_card)
        cc_layout.setContentsMargins(16, 14, 16, 14)
        cc_layout.setHorizontalSpacing(24)
        cc_layout.setVerticalSpacing(12)

        self._dash_rpc_toggle = ToggleSwitch()
        self._dash_rpc_toggle.toggled.connect(self._on_toggle_rpc)
        cc_layout.addLayout(
            self._make_toggle_block(
                "Show Activity on Discord", "Broadcast SET_ACTIVITY to Discord", self._dash_rpc_toggle
            ),
            0,
            0,
        )

        self._dash_habitly_toggle = ToggleSwitch(active_color="#23a55a")
        self._dash_habitly_toggle.toggled.connect(self._on_toggle_habitly)
        cc_layout.addLayout(
            self._make_toggle_block(
                "Sync Telemetry to Habitly", "Log desktop & gaming time privately", self._dash_habitly_toggle
            ),
            0,
            1,
        )

        self._dash_sens_toggle = ToggleSwitch(active_color="#5865f2")
        self._dash_sens_toggle.toggled.connect(self._on_toggle_sensitive)
        cc_layout.addLayout(
            self._make_toggle_block(
                "Sensitive Mode", "Block explicit/private tasks", self._dash_sens_toggle
            ),
            1,
            0,
        )

        self._dash_startup_toggle = ToggleSwitch(active_color="#5865f2")
        self._dash_startup_toggle.toggled.connect(self._on_toggle_startup)
        cc_layout.addLayout(
            self._make_toggle_block(
                "Start with Windows", "Auto-launch minimized on sign-in", self._dash_startup_toggle
            ),
            1,
            1,
        )
        layout.addWidget(controls_card)

        # Live Discord Rich Presence Preview Card
        preview_wrap = QFrame()
        preview_wrap.setObjectName("Card")
        pw_layout = QVBoxLayout(preview_wrap)
        pw_layout.setContentsMargins(16, 14, 16, 16)
        pw_layout.setSpacing(10)

        pw_top = QHBoxLayout()
        pw_title = QLabel("Discord Rich Presence Preview")
        pw_title.setObjectName("CardTitle")
        self._conn_badge = QLabel("Waiting for Discord...")
        self._conn_badge.setObjectName("StatusPill")
        pw_top.addWidget(pw_title)
        pw_top.addStretch()
        pw_top.addWidget(self._conn_badge)
        pw_layout.addLayout(pw_top)

        rpc_card = QFrame()
        rpc_card.setObjectName("PreviewCard")
        rc_layout = QVBoxLayout(rpc_card)
        rc_layout.setContentsMargins(16, 14, 16, 14)
        rc_layout.setSpacing(10)

        self._rpc_verb_lbl = QLabel("PLAYING A GAME")
        self._rpc_verb_lbl.setStyleSheet("color: #b5bac1; font-size: 11px; font-weight: 800;")
        rc_layout.addWidget(self._rpc_verb_lbl)

        body_row = QHBoxLayout()
        body_row.setSpacing(14)

        # Large + Small overlapping icons container
        icon_box = QWidget()
        icon_box.setFixedSize(78, 78)
        self._large_icon_lbl = QLabel(icon_box)
        self._large_icon_lbl.setGeometry(0, 0, 72, 72)
        self._large_icon_lbl.setStyleSheet("background-color: #2b2d31; border-radius: 12px;")
        self._large_icon_lbl.setAlignment(Qt.AlignCenter)

        self._small_icon_lbl = QLabel(icon_box)
        self._small_icon_lbl.setGeometry(48, 48, 28, 28)
        self._small_icon_lbl.setAlignment(Qt.AlignCenter)
        self._small_icon_lbl.setStyleSheet(
            "background-color: #111214; border: 2px solid #111214; border-radius: 14px;"
        )
        self._small_icon_lbl.setVisible(False)
        body_row.addWidget(icon_box)

        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        self._rpc_app_lbl = QLabel("Waiting for activity...")
        self._rpc_app_lbl.setStyleSheet("color: #ffffff; font-size: 15px; font-weight: 700;")
        self._rpc_details_lbl = QLabel("—")
        self._rpc_details_lbl.setStyleSheet("color: #dbdee1; font-size: 13px;")
        self._rpc_details_lbl.setWordWrap(True)
        self._rpc_state_lbl = QLabel("—")
        self._rpc_state_lbl.setStyleSheet("color: #b5bac1; font-size: 13px;")
        self._rpc_elapsed_lbl = QLabel("00:00 elapsed")
        self._rpc_elapsed_lbl.setStyleSheet("color: #23a55a; font-size: 12px; font-weight: 600;")

        text_col.addWidget(self._rpc_app_lbl)
        text_col.addWidget(self._rpc_details_lbl)
        text_col.addWidget(self._rpc_state_lbl)
        text_col.addWidget(self._rpc_elapsed_lbl)
        body_row.addLayout(text_col, stretch=1)
        rc_layout.addLayout(body_row)
        pw_layout.addWidget(rpc_card)
        layout.addWidget(preview_wrap)

        # Foreground & Stats Card
        info_card = QFrame()
        info_card.setObjectName("Card")
        ic_layout = QVBoxLayout(info_card)
        ic_layout.setContentsMargins(16, 14, 16, 14)
        ic_layout.setSpacing(8)

        ic_title = QLabel("Current Window & Session Telemetry")
        ic_title.setObjectName("CardTitle")
        ic_layout.addWidget(ic_title)

        self._fg_lbl = QLabel("Foreground: —")
        self._fg_lbl.setWordWrap(True)
        self._fg_lbl.setStyleSheet("color: #dbdee1;")
        self._stats_lbl = QLabel("Transport: — • Updates: 0 • Uptime: 0s")
        self._stats_lbl.setObjectName("MutedText")
        self._habitly_telemetry_lbl = QLabel("Habitly Telemetry: Checking configuration…")
        self._habitly_telemetry_lbl.setObjectName("MutedText")
        self._habitly_telemetry_lbl.setWordWrap(True)
        self._habitly_setup_btn = QPushButton("Continue with Google to Sync →")
        self._habitly_setup_btn.setObjectName("PrimaryBtn")
        self._habitly_setup_btn.setCursor(Qt.PointingHandCursor)
        self._habitly_setup_btn.setVisible(False)
        self._habitly_setup_btn.clicked.connect(self._on_habitly_google_signin)
        ic_layout.addWidget(self._fg_lbl)
        ic_layout.addWidget(self._stats_lbl)

        ext_row = QHBoxLayout()
        ext_row.setSpacing(8)
        self._install_ext_btn = QPushButton("Install Browser Extension")
        self._install_ext_btn.setObjectName("PrimaryBtn")
        self._install_ext_btn.setCursor(Qt.PointingHandCursor)
        self._install_ext_btn.clicked.connect(self._on_install_browser_extension)
        self._open_ext_folder_btn = QPushButton("Open Extension Folder")
        self._open_ext_folder_btn.setCursor(Qt.PointingHandCursor)
        self._open_ext_folder_btn.clicked.connect(self._on_open_extension_folder)
        ext_row.addWidget(self._install_ext_btn)
        ext_row.addWidget(self._open_ext_folder_btn)
        ext_row.addStretch()
        ic_layout.addLayout(ext_row)

        ic_layout.addWidget(self._habitly_telemetry_lbl)
        ic_layout.addWidget(self._habitly_setup_btn, alignment=Qt.AlignLeft)
        layout.addWidget(info_card)

        layout.addStretch()
        return page

    def _make_toggle_block(self, title: str, subtitle: str, toggle: ToggleSwitch) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(12)
        col = QVBoxLayout()
        col.setSpacing(2)
        t = QLabel(title)
        t.setWordWrap(True)
        t.setStyleSheet("color: #ffffff; font-weight: 700; font-size: 13px;")
        s = QLabel(subtitle)
        s.setWordWrap(True)
        s.setObjectName("MutedText")
        col.addWidget(t)
        col.addWidget(s)
        row.addLayout(col, stretch=1)
        row.addWidget(toggle)
        return row

    # ------------------------------------------------------------------ Apps Page
    def _build_apps_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        header = QLabel("Apps & Visibility Manager")
        header.setObjectName("SectionTitle")
        sub = QLabel(
            "Choose which applications SmartRPC displays on Discord and which ones to ignore. "
            "New apps appear automatically as you use them."
        )
        sub.setObjectName("MutedText")
        sub.setWordWrap(True)
        layout.addWidget(header)
        layout.addWidget(sub)

        # Toolbar: search + filter + add custom
        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        self._app_search = QLineEdit()
        self._app_search.setPlaceholderText("Search apps (e.g. chrome.exe, blender.exe)...")
        self._app_search.textChanged.connect(self._refresh_apps_list)

        self._app_filter = QComboBox()
        self._app_filter.addItems(["All Apps", "Showing Only", "Ignored Only"])
        self._app_filter.currentIndexChanged.connect(self._refresh_apps_list)

        self._add_app_input = QLineEdit()
        self._add_app_input.setPlaceholderText("Add .exe to ignore (e.g. notepad.exe)")
        add_ignore_btn = QPushButton("Ignore App")
        add_ignore_btn.setObjectName("DangerBtn")
        add_ignore_btn.clicked.connect(self._on_add_custom_ignored_app)

        toolbar.addWidget(self._app_search, stretch=2)
        toolbar.addWidget(self._app_filter)
        toolbar.addWidget(self._add_app_input, stretch=2)
        toolbar.addWidget(add_ignore_btn)
        layout.addLayout(toolbar)

        # Scrollable apps list
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self._apps_container = QWidget()
        self._apps_list_layout = QVBoxLayout(self._apps_container)
        self._apps_list_layout.setContentsMargins(0, 0, 6, 0)
        self._apps_list_layout.setSpacing(8)
        scroll.setWidget(self._apps_container)
        layout.addWidget(scroll, stretch=1)

        # Footer Discord focus option
        foot_card = QFrame()
        foot_card.setObjectName("Card")
        fc_layout = QHBoxLayout(foot_card)
        fc_layout.setContentsMargins(14, 10, 14, 10)
        self._ignore_discord_toggle = ToggleSwitch(active_color="#5865f2")
        self._ignore_discord_toggle.toggled.connect(self._on_toggle_ignore_discord)
        fc_layout.addLayout(
            self._make_toggle_block(
                "Keep previous task pinned when Discord/Vesktop is focused",
                "Prevents your Rich Presence from switching to 'Chatting in Discord' while checking messages",
                self._ignore_discord_toggle,
            )
        )
        layout.addWidget(foot_card)
        return page

    # ------------------------------------------------------------------ Privacy Page
    def _build_privacy_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        header = QLabel("Privacy & Sensitive Mode")
        header.setObjectName("SectionTitle")
        layout.addWidget(header)

        # Top toggle card
        top_card = QFrame()
        top_card.setObjectName("Card")
        tc_layout = QHBoxLayout(top_card)
        tc_layout.setContentsMargins(16, 12, 16, 12)
        tc_layout.setSpacing(20)

        self._priv_sens_toggle = ToggleSwitch(active_color="#5865f2")
        self._priv_sens_toggle.toggled.connect(self._on_toggle_sensitive)
        tc_layout.addLayout(
            self._make_toggle_block(
                "Sensitive Mode (Default ON)",
                "Blocks windows/tabs matching blacklisted explicit or private keywords",
                self._priv_sens_toggle,
            )
        )

        self._priv_notify_toggle = ToggleSwitch(active_color="#5865f2")
        self._priv_notify_toggle.toggled.connect(self._on_toggle_blocked_notify)
        tc_layout.addLayout(
            self._make_toggle_block(
                "GUI & Tray Block Alerts",
                "Show notification banner with one-click 'Allow (Un-explicit)' option",
                self._priv_notify_toggle,
            )
        )
        layout.addWidget(top_card)

        # Two columns: Left = Blacklist Keywords, Right = Blocked History & Allowed (Un-explicit) Tasks
        cols = QHBoxLayout()
        cols.setSpacing(12)

        # Left: Blacklist keywords
        kw_card = QFrame()
        kw_card.setObjectName("Card")
        kw_layout = QVBoxLayout(kw_card)
        kw_layout.setContentsMargins(14, 12, 14, 12)
        kw_layout.setSpacing(8)

        kw_title = QLabel("Explicit / Sensitive Blacklist Words")
        kw_title.setObjectName("CardTitle")
        kw_layout.addWidget(kw_title)

        kw_add_row = QHBoxLayout()
        self._kw_input = QLineEdit()
        self._kw_input.setPlaceholderText("Add keyword (e.g. confidential)...")
        self._kw_input.returnPressed.connect(self._on_add_keyword)
        kw_add_btn = QPushButton("Add")
        kw_add_btn.setObjectName("PrimaryBtn")
        kw_add_btn.clicked.connect(self._on_add_keyword)
        kw_add_row.addWidget(self._kw_input, stretch=1)
        kw_add_row.addWidget(kw_add_btn)
        kw_layout.addLayout(kw_add_row)

        self._kw_list = QListWidget()
        kw_layout.addWidget(self._kw_list, stretch=1)

        kw_btn_row = QHBoxLayout()
        rm_kw_btn = QPushButton("Remove Selected")
        rm_kw_btn.clicked.connect(self._on_remove_keyword)
        reset_kw_btn = QPushButton("Reset Defaults")
        reset_kw_btn.clicked.connect(self._on_reset_keywords)
        kw_btn_row.addWidget(rm_kw_btn)
        kw_btn_row.addWidget(reset_kw_btn)
        kw_layout.addLayout(kw_btn_row)
        cols.addWidget(kw_card, stretch=1)

        # Right: Blocked history + Un-explicit whitelist
        right_col = QVBoxLayout()
        right_col.setSpacing(12)

        # Blocked history
        bh_card = QFrame()
        bh_card.setObjectName("Card")
        bh_layout = QVBoxLayout(bh_card)
        bh_layout.setContentsMargins(14, 12, 14, 12)
        bh_layout.setSpacing(8)
        bh_title = QLabel("Recently Blocked Tasks")
        bh_title.setObjectName("CardTitle")
        bh_layout.addWidget(bh_title)
        self._blocked_list = QListWidget()
        bh_layout.addWidget(self._blocked_list, stretch=1)
        allow_sel_btn = QPushButton("Allow Selected Task (Un-explicit)")
        allow_sel_btn.setObjectName("SuccessBtn")
        allow_sel_btn.clicked.connect(self._on_allow_selected_blocked)
        bh_layout.addWidget(allow_sel_btn)
        right_col.addWidget(bh_card, stretch=1)

        # Allowed (un-explicit) whitelist
        al_card = QFrame()
        al_card.setObjectName("Card")
        al_layout = QVBoxLayout(al_card)
        al_layout.setContentsMargins(14, 12, 14, 12)
        al_layout.setSpacing(8)
        al_title = QLabel("Allowed (Un-explicit) Tasks Whitelist")
        al_title.setObjectName("CardTitle")
        al_layout.addWidget(al_title)
        self._allowed_list = QListWidget()
        al_layout.addWidget(self._allowed_list, stretch=1)
        reblock_btn = QPushButton("Re-block Selected Task")
        reblock_btn.setObjectName("DangerBtn")
        reblock_btn.clicked.connect(self._on_reblock_selected)
        al_layout.addWidget(reblock_btn)
        right_col.addWidget(al_card, stretch=1)

        cols.addLayout(right_col, stretch=1)
        layout.addLayout(cols, stretch=1)
        return page

    # ------------------------------------------------------------------ Settings Page
    def _build_settings_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        header = QLabel("Settings & Windows Integration")
        header.setObjectName("SectionTitle")
        layout.addWidget(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        b_layout = QVBoxLayout(body)
        b_layout.setContentsMargins(0, 0, 6, 0)
        b_layout.setSpacing(12)

        # Startup & Tray Card
        st_card = QFrame()
        st_card.setObjectName("Card")
        st_layout = QVBoxLayout(st_card)
        st_layout.setContentsMargins(16, 14, 16, 14)
        st_layout.setSpacing(12)
        st_title = QLabel("Windows Startup & Tray")
        st_title.setObjectName("CardTitle")
        st_layout.addWidget(st_title)

        self._set_startup_toggle = ToggleSwitch(active_color="#5865f2")
        self._set_startup_toggle.toggled.connect(self._on_toggle_startup)
        st_layout.addLayout(
            self._make_toggle_block(
                "Start automatically with Windows",
                "Adds SmartRPC to HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run",
                self._set_startup_toggle,
            )
        )

        self._set_start_min_toggle = ToggleSwitch(active_color="#5865f2")
        self._set_start_min_toggle.toggled.connect(self._on_toggle_start_minimized)
        st_layout.addLayout(
            self._make_toggle_block(
                "Start minimized to System Tray on auto-start",
                "Runs quietly in the background without opening the dashboard on boot",
                self._set_start_min_toggle,
            )
        )

        self._set_min_tray_toggle = ToggleSwitch(active_color="#5865f2")
        self._set_min_tray_toggle.toggled.connect(self._on_toggle_minimize_to_tray)
        st_layout.addLayout(
            self._make_toggle_block(
                "Minimize to Tray when closing window",
                "Keep SmartRPC running when you click X (use Tray -> Quit to exit completely)",
                self._set_min_tray_toggle,
            )
        )

        sc_btn_row = QHBoxLayout()
        shortcut_btn = QPushButton("Create Desktop & Start Menu Shortcuts")
        shortcut_btn.setObjectName("PrimaryBtn")
        shortcut_btn.clicked.connect(self._on_create_shortcuts)
        open_data_btn = QPushButton("Open Config / Logs Folder")
        open_data_btn.clicked.connect(lambda: os.startfile(get_app_data_dir()))
        sc_btn_row.addWidget(shortcut_btn)
        sc_btn_row.addWidget(open_data_btn)
        sc_btn_row.addStretch()
        st_layout.addLayout(sc_btn_row)
        b_layout.addWidget(st_card)

        # Discord Bridges & Timings Card
        br_card = QFrame()
        br_card.setObjectName("Card")
        br_layout = QVBoxLayout(br_card)
        br_layout.setContentsMargins(16, 14, 16, 14)
        br_layout.setSpacing(10)
        br_title = QLabel("Discord Transport & Polling")
        br_title.setObjectName("CardTitle")
        br_layout.addWidget(br_title)

        self._set_vencord_toggle = ToggleSwitch(active_color="#5865f2")
        br_layout.addLayout(
            self._make_toggle_block(
                "Enable Vesktop Vencord CDP Bridge",
                "Connects to Vesktop DevTools port for zero-flicker LOCAL_ACTIVITY_UPDATE",
                self._set_vencord_toggle,
            )
        )

        grid_row = QHBoxLayout()
        grid_row.setSpacing(12)
        self._spin_vencord_port = QSpinBox()
        self._spin_vencord_port.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self._spin_vencord_port.setRange(1024, 65535)
        self._spin_poll = QDoubleSpinBox()
        self._spin_poll.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self._spin_poll.setRange(0.5, 30.0)
        self._spin_poll.setSingleStep(0.5)
        self._spin_poll.setSuffix(" s")
        self._spin_heartbeat = QDoubleSpinBox()
        self._spin_heartbeat.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self._spin_heartbeat.setRange(5.0, 300.0)
        self._spin_heartbeat.setSingleStep(5.0)
        self._spin_heartbeat.setSuffix(" s")

        grid_row.addWidget(QLabel("Vencord Port:"))
        grid_row.addWidget(self._spin_vencord_port)
        grid_row.addWidget(QLabel("Poll Interval:"))
        grid_row.addWidget(self._spin_poll)
        grid_row.addWidget(QLabel("Heartbeat:"))
        grid_row.addWidget(self._spin_heartbeat)
        grid_row.addStretch()
        br_layout.addLayout(grid_row)

        # Client IDs
        cid_row1 = QHBoxLayout()
        cid_row1.addWidget(QLabel("Default Client ID:"))
        self._cid_default = QLineEdit()
        cid_row1.addWidget(self._cid_default)
        cid_row1.addWidget(QLabel("Media Client ID:"))
        self._cid_media = QLineEdit()
        cid_row1.addWidget(self._cid_media)
        cid_row1.addWidget(QLabel("Blender Client ID:"))
        self._cid_blender = QLineEdit()
        cid_row1.addWidget(self._cid_blender)
        br_layout.addLayout(cid_row1)

        save_row = QHBoxLayout()
        save_btn = QPushButton("Save Bridge & Timing Settings")
        save_btn.setObjectName("PrimaryBtn")
        save_btn.clicked.connect(self._on_save_advanced_settings)
        selftest_btn = QPushButton("Run Self-Test")
        selftest_btn.clicked.connect(self._on_run_selftest)
        save_row.addWidget(save_btn)
        save_row.addWidget(selftest_btn)
        save_row.addStretch()
        br_layout.addLayout(save_row)
        b_layout.addWidget(br_card)

        # Habitly Firestore Telemetry Bridge Card
        hab_card = QFrame()
        hab_card.setObjectName("Card")
        hab_layout = QVBoxLayout(hab_card)
        hab_layout.setContentsMargins(16, 14, 16, 14)
        hab_layout.setSpacing(10)
        hab_title = QLabel("Habitly Pro Firestore Telemetry Bridge")
        hab_title.setObjectName("CardTitle")
        hab_layout.addWidget(hab_title)

        self._set_habitly_toggle = ToggleSwitch(active_color="#23a55a")
        self._set_habitly_toggle.toggled.connect(self._on_toggle_habitly)
        hab_layout.addLayout(
            self._make_toggle_block(
                "Sync Telemetry to Habitly",
                "Buffer gaming & focus minutes locally and flush to Firestore every 5 minutes",
                self._set_habitly_toggle,
            )
        )

        self._set_remote_sync_toggle = ToggleSwitch(active_color="#5865f2")
        self._set_remote_sync_toggle.toggled.connect(self._on_toggle_remote_sync)
        hab_layout.addLayout(
            self._make_toggle_block(
                "Two-Way Remote Toggle Sync",
                "Mirror users/{uid}.settings.rpcSyncEnabled from Habitly Pro in Firestore",
                self._set_remote_sync_toggle,
            )
        )

        # Shared Habitly Ecosystem Google Account Row
        auth_box = QFrame()
        auth_box.setStyleSheet(
            "background-color: #1a1b1f; border: 1px solid #35373e; border-radius: 10px;"
        )
        auth_lay = QVBoxLayout(auth_box)
        auth_lay.setContentsMargins(12, 10, 12, 10)
        auth_lay.setSpacing(8)
        self._habitly_auth_status_lbl = QLabel(
            "Not signed in — sign in once with Google to connect both SmartRPC and Habitly Pro automatically."
        )
        self._habitly_auth_status_lbl.setObjectName("MutedText")
        self._habitly_auth_status_lbl.setWordWrap(True)
        auth_lay.addWidget(self._habitly_auth_status_lbl)

        auth_btn_row = QHBoxLayout()
        auth_btn_row.setSpacing(8)
        self._habitly_google_btn = QPushButton("Continue with Google")
        self._habitly_google_btn.setObjectName("PrimaryBtn")
        self._habitly_google_btn.setCursor(Qt.PointingHandCursor)
        self._habitly_google_btn.clicked.connect(self._on_habitly_google_signin)
        self._habitly_signout_btn = QPushButton("Sign out")
        self._habitly_signout_btn.setCursor(Qt.PointingHandCursor)
        self._habitly_signout_btn.clicked.connect(self._on_habitly_google_logout)
        self._habitly_signout_btn.setVisible(False)
        auth_btn_row.addWidget(self._habitly_google_btn)
        auth_btn_row.addWidget(self._habitly_signout_btn)
        auth_btn_row.addStretch()
        auth_lay.addLayout(auth_btn_row)
        hab_layout.addWidget(auth_box)

        self._hab_adv_btn = QPushButton("▸ Advanced: Manual UID / Service Account")
        self._hab_adv_btn.setFlat(True)
        self._hab_adv_btn.setCursor(Qt.PointingHandCursor)
        self._hab_adv_btn.setStyleSheet("color: #949ba4; text-align: left; font-size: 12px; padding: 2px 0;")
        self._hab_adv_btn.clicked.connect(self._toggle_hab_advanced)
        hab_layout.addWidget(self._hab_adv_btn, alignment=Qt.AlignLeft)

        self._hab_adv_box = QWidget()
        self._hab_adv_box.setVisible(False)
        adv_lay = QVBoxLayout(self._hab_adv_box)
        adv_lay.setContentsMargins(0, 4, 0, 4)
        adv_lay.setSpacing(8)

        uid_row = QHBoxLayout()
        uid_row.addWidget(QLabel("Habitly User UID:"))
        self._habitly_uid_edit = QLineEdit()
        self._habitly_uid_edit.setPlaceholderText("Auto-filled when signed in with Google")
        uid_row.addWidget(self._habitly_uid_edit, stretch=1)
        adv_lay.addLayout(uid_row)

        sa_row = QHBoxLayout()
        sa_row.addWidget(QLabel("Service Account JSON (optional):"))
        self._habitly_sa_edit = QLineEdit()
        self._habitly_sa_edit.setPlaceholderText("Optional headless service account JSON")
        browse_sa_btn = QPushButton("Browse...")
        browse_sa_btn.clicked.connect(self._on_browse_service_account)
        sa_row.addWidget(self._habitly_sa_edit, stretch=1)
        sa_row.addWidget(browse_sa_btn)
        adv_lay.addLayout(sa_row)
        hab_layout.addWidget(self._hab_adv_box)

        hab_btn_row = QHBoxLayout()
        hab_btn_row.addWidget(QLabel("Flush Interval:"))
        self._spin_habitly_flush = QDoubleSpinBox()
        self._spin_habitly_flush.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self._spin_habitly_flush.setRange(15.0, 1800.0)
        self._spin_habitly_flush.setSingleStep(30.0)
        self._spin_habitly_flush.setSuffix(" s")
        hab_btn_row.addWidget(self._spin_habitly_flush)

        save_hab_btn = QPushButton("Save Habitly Settings")
        save_hab_btn.setObjectName("PrimaryBtn")
        save_hab_btn.clicked.connect(self._on_save_habitly_settings)
        flush_now_btn = QPushButton("Flush Telemetry Now")
        flush_now_btn.clicked.connect(self._on_flush_habitly_now)
        hab_btn_row.addWidget(save_hab_btn)
        hab_btn_row.addWidget(flush_now_btn)
        hab_btn_row.addStretch()
        hab_layout.addLayout(hab_btn_row)
        b_layout.addWidget(hab_card)

        b_layout.addStretch()
        scroll.setWidget(body)
        layout.addWidget(scroll, stretch=1)
        return page

    # ------------------------------------------------------------------ Logs Page
    def _build_logs_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        top = QHBoxLayout()
        header = QLabel("Activity & Audit Logs")
        header.setObjectName("SectionTitle")
        self._auto_scroll_cb = QCheckBox("Auto-scroll")
        self._auto_scroll_cb.setChecked(True)
        clear_btn = QPushButton("Clear")
        open_log_btn = QPushButton("Open rpc_audit.log")
        open_log_btn.clicked.connect(
            lambda: os.startfile(os.path.join(get_app_data_dir(), "rpc_audit.log"))
        )
        top.addWidget(header)
        top.addStretch()
        top.addWidget(self._auto_scroll_cb)
        top.addWidget(clear_btn)
        top.addWidget(open_log_btn)
        layout.addLayout(top)

        self._log_view = QPlainTextEdit()
        self._log_view.setReadOnly(True)
        self._log_view.setMaximumBlockCount(1000)
        self._log_view.setStyleSheet(
            "font-family: 'Cascadia Code', 'Consolas', monospace; font-size: 12px;"
        )
        clear_btn.clicked.connect(self._log_view.clear)
        layout.addWidget(self._log_view, stretch=1)
        return page

    # ------------------------------------------------------------------ System Tray
    def _setup_tray(self) -> None:
        self._tray = QSystemTrayIcon(self._app_icon, self)
        self._tray.setToolTip(APP_DISPLAY_NAME)
        self._tray.activated.connect(self._on_tray_activated)
        self._tray.messageClicked.connect(self.bring_to_front)

        menu = QMenu()
        self._tray_status_act = QAction("Status: Starting...", self)
        self._tray_status_act.setEnabled(False)
        menu.addAction(self._tray_status_act)
        menu.addSeparator()

        self._tray_rpc_act = QAction("Show Activity on Discord", self)
        self._tray_rpc_act.setCheckable(True)
        self._tray_rpc_act.toggled.connect(self._on_toggle_rpc)
        menu.addAction(self._tray_rpc_act)

        self._tray_habitly_act = QAction("Sync Telemetry to Habitly", self)
        self._tray_habitly_act.setCheckable(True)
        self._tray_habitly_act.toggled.connect(self._on_toggle_habitly)
        menu.addAction(self._tray_habitly_act)

        self._tray_remote_sync_act = QAction("Two-Way Remote Toggle Sync", self)
        self._tray_remote_sync_act.setCheckable(True)
        self._tray_remote_sync_act.toggled.connect(self._on_toggle_remote_sync)
        menu.addAction(self._tray_remote_sync_act)

        self._tray_sens_act = QAction("Sensitive Mode", self)
        self._tray_sens_act.setCheckable(True)
        self._tray_sens_act.toggled.connect(self._on_toggle_sensitive)
        menu.addAction(self._tray_sens_act)

        self._tray_startup_act = QAction("Start with Windows", self)
        self._tray_startup_act.setCheckable(True)
        self._tray_startup_act.toggled.connect(self._on_toggle_startup)
        menu.addAction(self._tray_startup_act)

        menu.addSeparator()
        open_act = QAction("Open Dashboard", self)
        open_act.triggered.connect(self.bring_to_front)
        quit_act = QAction(f"Quit {APP_NAME}", self)
        quit_act.triggered.connect(self.quit_app)
        menu.addAction(open_act)
        menu.addAction(quit_act)

        self._tray.setContextMenu(menu)
        self._tray.show()

    def _on_tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.bring_to_front()

    def bring_to_front(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event) -> None:
        if not self._quitting and self.config.minimize_to_tray:
            event.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self._tray.showMessage(
                    APP_NAME,
                    "SmartRPC is running in the background. Right-click the tray icon to quit.",
                    QSystemTrayIcon.Information,
                    3000,
                )
            return
        self._shutdown_workers()
        event.accept()

    def quit_app(self) -> None:
        self._quitting = True
        self._shutdown_workers()
        self._tray.hide()
        QApplication.quit()

    def _shutdown_workers(self) -> None:
        if self._apps_dirty:
            self.config.save()
            self._apps_dirty = False
        self.show_watcher.stop()
        self.worker.stop()

    # ------------------------------------------------------------------ Config & Toggle Handlers
    def _sync_controls_from_config(self) -> None:
        widgets_vals = [
            (self._sb_rpc_toggle, self.config.discord_rpc_enabled),
            (self._dash_rpc_toggle, self.config.discord_rpc_enabled),
            (self._tray_rpc_act, self.config.discord_rpc_enabled),
            (self._sb_habitly_toggle, self.config.habitly_telemetry_enabled),
            (self._dash_habitly_toggle, self.config.habitly_telemetry_enabled),
            (self._set_habitly_toggle, self.config.habitly_telemetry_enabled),
            (self._tray_habitly_act, self.config.habitly_telemetry_enabled),
            (self._set_remote_sync_toggle, self.config.sync_remote_setting),
            (self._tray_remote_sync_act, self.config.sync_remote_setting),
            (self._dash_sens_toggle, self.config.sensitive_mode),
            (self._priv_sens_toggle, self.config.sensitive_mode),
            (self._tray_sens_act, self.config.sensitive_mode),
            (self._dash_startup_toggle, self.config.start_with_windows),
            (self._set_startup_toggle, self.config.start_with_windows),
            (self._tray_startup_act, self.config.start_with_windows),
            (self._priv_notify_toggle, self.config.show_blocked_notifications),
            (self._ignore_discord_toggle, self.config.ignore_discord_focus),
            (self._set_start_min_toggle, self.config.start_minimized),
            (self._set_min_tray_toggle, self.config.minimize_to_tray),
            (self._set_vencord_toggle, self.config.enable_vencord),
        ]
        for w, val in widgets_vals:
            w.blockSignals(True)
            w.setChecked(bool(val))
            w.blockSignals(False)

        self._spin_vencord_port.setValue(int(self.config.vencord_port))
        self._spin_poll.setValue(float(self.config.poll_interval))
        self._spin_heartbeat.setValue(float(self.config.heartbeat_interval))
        self._cid_default.setText(self.config.client_ids.get("default", ""))
        self._cid_media.setText(self.config.client_ids.get("media", ""))
        self._cid_blender.setText(self.config.client_ids.get("blender", ""))
        self._habitly_uid_edit.setText(self.config.habitly_uid)
        self._habitly_sa_edit.setText(self.config.habitly_service_account_path)
        self._spin_habitly_flush.setValue(float(self.config.habitly_flush_interval))
        self._refresh_google_auth_card()

    def _on_toggle_rpc(self, checked: bool) -> None:
        self.config.discord_rpc_enabled = bool(checked)
        self.config.save()
        self._sync_controls_from_config()
        self.worker.refresh()

    def _on_toggle_habitly(self, checked: bool) -> None:
        self.config.habitly_telemetry_enabled = bool(checked)
        self.config.save()
        if not checked:
            self._sb_hab_pill.setText("Telemetry Disconnected")
            self._sb_hab_pill.setStyleSheet(
                "background-color: #3b2326; color: #f23f43; border: 1px solid #f23f43;"
            )
            self._habitly_telemetry_lbl.setText("Telemetry disconnected — sync to Habitly is paused.")
            self._habitly_telemetry_lbl.setStyleSheet("color: #f23f43; font-weight: 700;")
        self._sync_controls_from_config()
        self.worker.push_habitly_sync(bool(checked))
        self.worker.refresh()

    def _on_toggle_remote_sync(self, checked: bool) -> None:
        self.config.sync_remote_setting = bool(checked)
        self.config.save()
        self._sync_controls_from_config()
        self.worker.refresh()

    def _on_remote_habitly_sync_changed(self, enabled: bool) -> None:
        self.config.habitly_telemetry_enabled = bool(enabled)
        self._sync_controls_from_config()

    def _on_browse_service_account(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Habitly Service Account JSON",
            os.getcwd(),
            "JSON Files (*.json);;All Files (*)",
        )
        if path:
            self._habitly_sa_edit.setText(path)

    def _toggle_hab_advanced(self) -> None:
        vis = not self._hab_adv_box.isVisible()
        self._hab_adv_box.setVisible(vis)
        self._hab_adv_btn.setText(
            ("▾ " if vis else "▸ ") + "Advanced: Manual UID / Service Account"
        )

    def _refresh_google_auth_card(self) -> None:
        sess = load_shared_session()
        if sess and sess.get("uid"):
            name = sess.get("displayName") or sess.get("email") or "Habitly User"
            email = sess.get("email") or ""
            suffix = f" ({email})" if email and email not in str(name) else ""
            self._habitly_auth_status_lbl.setStyleSheet("color: #23a55a; font-weight: 600;")
            self._habitly_auth_status_lbl.setText(
                f"Signed in with Google as {name}{suffix} — linked across SmartRPC & Habitly Pro."
            )
            self._habitly_google_btn.setText("Switch Google Account")
            self._habitly_signout_btn.setVisible(True)
        else:
            self._habitly_auth_status_lbl.setStyleSheet("color: #949ba4;")
            self._habitly_auth_status_lbl.setText(
                "Not signed in — sign in once with Google to connect SmartRPC & Habitly Pro automatically."
            )
            self._habitly_google_btn.setText("Continue with Google")
            self._habitly_signout_btn.setVisible(False)

    def _on_habitly_google_signin(self) -> None:
        if self._google_thread is not None and self._google_thread.isRunning():
            return
        self._habitly_google_btn.setEnabled(False)
        self._habitly_google_btn.setText("Waiting for Google…")
        self._habitly_telemetry_lbl.setText("Habitly Telemetry: Complete Google sign-in in your browser…")
        t = _GoogleAuthThread()
        t.finished_auth.connect(self._on_habitly_google_done)
        self._google_thread = t
        t.start()

    def _on_habitly_google_done(self, sess, err: str) -> None:
        self._habitly_google_btn.setEnabled(True)
        if not sess:
            self._refresh_google_auth_card()
            self._refresh_habitly_setup_prompt()
            QMessageBox.warning(self, APP_NAME, f"Google sign-in failed:\n{err}")
            return
        self._session_mtime = get_session_mtime()
        self.config.habitly_uid = str(sess["uid"]).strip()
        self.config.save()
        self._sync_controls_from_config()
        self._refresh_habitly_setup_prompt()
        self.worker.refresh()
        if self.config.habitly_telemetry_enabled:
            self.worker.push_habitly_sync(True)
        name = sess.get("displayName") or sess.get("email") or "Google user"
        QMessageBox.information(
            self,
            APP_NAME,
            f"Signed in with Google as {name}.\nSmartRPC & Habitly Pro are now connected!",
        )

    def _on_habitly_google_logout(self) -> None:
        clear_shared_session()
        self._session_mtime = get_session_mtime()
        self.config.habitly_uid = ""
        self.config.save()
        self._sync_controls_from_config()
        self._refresh_habitly_setup_prompt()
        self.worker.refresh()

    def _poll_shared_auth(self) -> None:
        cur_mtime = get_session_mtime()
        if cur_mtime == self._session_mtime:
            return
        self._session_mtime = cur_mtime
        sess = load_shared_session()
        new_uid = str(sess.get("uid") or "").strip() if sess else ""
        if new_uid != (self.config.habitly_uid or "").strip():
            self.config.habitly_uid = new_uid
            self.config.save()
        self._sync_controls_from_config()
        self._refresh_habitly_setup_prompt()
        self.worker.refresh()

    def _find_chromium_browser(self) -> tuple[str | None, str]:
        """Return (executable_path, extensions_url) for Brave, Chrome, or Edge."""
        candidates = [
            ("brave.exe", "brave://extensions", [
                os.path.join(os.environ.get("PROGRAMFILES", ""), "BraveSoftware", "Brave-Browser", "Application", "brave.exe"),
                os.path.join(os.environ.get("PROGRAMFILES(X86)", ""), "BraveSoftware", "Brave-Browser", "Application", "brave.exe"),
                os.path.join(os.environ.get("LOCALAPPDATA", ""), "BraveSoftware", "Brave-Browser", "Application", "brave.exe"),
            ]),
            ("chrome.exe", "chrome://extensions", [
                os.path.join(os.environ.get("PROGRAMFILES", ""), "Google", "Chrome", "Application", "chrome.exe"),
                os.path.join(os.environ.get("PROGRAMFILES(X86)", ""), "Google", "Chrome", "Application", "chrome.exe"),
                os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "Application", "chrome.exe"),
            ]),
            ("msedge.exe", "edge://extensions", [
                os.path.join(os.environ.get("PROGRAMFILES(X86)", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
                os.path.join(os.environ.get("PROGRAMFILES", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
            ]),
        ]
        # Prefer Windows default browser if it's Chromium-based
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice",
            ) as k:
                prog_id, _ = winreg.QueryValueEx(k, "ProgId")
                pid_l = str(prog_id or "").lower()
                if "chrome" in pid_l:
                    candidates.insert(0, candidates.pop(1))
                elif "edge" in pid_l:
                    candidates.insert(0, candidates.pop(2))
        except Exception:
            pass

        for exe_name, ext_url, paths in candidates:
            for p in paths:
                if p and os.path.isfile(p):
                    return p, ext_url
            try:
                import winreg

                for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                    try:
                        with winreg.OpenKey(root, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}") as ak:
                            val, _ = winreg.QueryValueEx(ak, None)
                            if val and os.path.isfile(str(val).strip('"')):
                                return str(val).strip('"'), ext_url
                    except OSError:
                        continue
            except Exception:
                pass
        return None, "brave://extensions"

    def _on_open_extension_folder(self) -> None:
        ext_dir = resolve_extension_dir()
        if not os.path.isdir(ext_dir):
            QMessageBox.warning(self, APP_NAME, f"Extension folder not found:\n{ext_dir}")
            return
        try:
            os.startfile(ext_dir)
        except Exception:
            subprocess.Popen(["explorer.exe", ext_dir])

    def _on_install_browser_extension(self) -> None:
        ext_dir = resolve_extension_dir()
        if not os.path.isfile(os.path.join(ext_dir, "manifest.json")):
            QMessageBox.warning(
                self,
                APP_NAME,
                f"Extension files not found in:\n{ext_dir}\n\nPlease reinstall SmartRPC Setup or extract smart_rpc_extension.",
            )
            return

        QApplication.clipboard().setText(ext_dir)
        browser_exe, ext_url = self._find_chromium_browser()
        opened_browser = False
        if browser_exe:
            try:
                subprocess.Popen([browser_exe, ext_url])
                opened_browser = True
            except Exception:
                opened_browser = False

        note_hdr = (
            f"Opened {ext_url} — path copied to clipboard!"
            if opened_browser
            else f"Path copied to clipboard! Open {ext_url} in Brave/Chrome:"
        )
        msg_text = (
            f"{note_hdr}\n\n"
            f"{ext_dir}\n\n"
            "1. Turn ON Developer mode (top-right)\n"
            "2. Click Load unpacked (top-left)\n"
            "3. Paste the path & select the folder"
        )

        # Show non-blocking tray toast + non-modal guide window
        self._tray.showMessage(
            f"{APP_NAME} — Extension Path Copied",
            "1. Turn ON Developer mode  2. Click Load unpacked  3. Paste path & select folder",
            QSystemTrayIcon.Information,
            6000,
        )
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Information)
        box.setWindowTitle(f"{APP_NAME} — Install Browser Extension")
        box.setText(msg_text)
        box.setStandardButtons(QMessageBox.Ok)
        box.setModal(False)
        self._ext_guide_box = box
        box.show()

    def _open_habitly_setup_tab(self) -> None:
        self._switch_page(3)
        self._habitly_google_btn.setFocus()

    def _refresh_habitly_setup_prompt(self) -> None:
        uid = (self.config.habitly_uid or "").strip()
        sa_path = HabitlyTelemetryBridge.resolve_service_account_path(
            self.config.habitly_service_account_path
        )
        sa_exists = bool(sa_path and os.path.exists(sa_path))
        sess_ok, sess_uid = has_valid_habitly_session(uid)
        effective_uid = uid or sess_uid
        if not self.config.habitly_telemetry_enabled:
            self._habitly_telemetry_lbl.setText("Telemetry disconnected — sync to Habitly is paused.")
            self._habitly_setup_btn.setVisible(False)
        elif sa_exists and effective_uid:
            self._habitly_telemetry_lbl.setText("Habitly Telemetry: Connecting to Firestore…")
            self._habitly_setup_btn.setVisible(False)
        elif sess_ok and effective_uid:
            self._habitly_telemetry_lbl.setText("Habitly Telemetry: Connecting via shared Google account…")
            self._habitly_setup_btn.setVisible(False)
        elif uid and sess_uid and uid != sess_uid:
            self._habitly_telemetry_lbl.setText(
                f"Habitly Telemetry: Signed in as another Google account — click Continue with Google to align."
            )
            self._habitly_setup_btn.setVisible(True)
        else:
            self._habitly_telemetry_lbl.setText(
                "Habitly Telemetry: Sign in with Google to link SmartRPC & Habitly Pro automatically."
            )
            self._habitly_setup_btn.setVisible(True)

    def _on_save_habitly_settings(self) -> None:
        self.config.habitly_uid = self._habitly_uid_edit.text().strip()
        self.config.habitly_service_account_path = (
            self._habitly_sa_edit.text().strip() or "habitly-service-account.json"
        )
        self.config.habitly_flush_interval = float(self._spin_habitly_flush.value())
        self.config.save()
        self._refresh_habitly_setup_prompt()
        self.worker.refresh()
        QMessageBox.information(self, APP_NAME, "Habitly telemetry settings saved and applied.")

    def _on_flush_habitly_now(self) -> None:
        self.worker.flush_habitly()
        QMessageBox.information(self, APP_NAME, "Requested immediate Habitly telemetry flush.")

    def _on_toggle_sensitive(self, checked: bool) -> None:
        self.config.sensitive_mode = bool(checked)
        if not checked:
            self._blocked_banner.setVisible(False)
        self.config.save()
        self._sync_controls_from_config()
        self.worker.refresh()

    def _on_toggle_startup(self, checked: bool) -> None:
        self.config.start_with_windows = bool(checked)
        ok, msg = set_startup_enabled(
            self.config.start_with_windows, minimized=self.config.start_minimized
        )
        if not ok:
            QMessageBox.warning(self, APP_NAME, msg)
        self.config.save()
        self._sync_controls_from_config()

    def _on_toggle_start_minimized(self, checked: bool) -> None:
        self.config.start_minimized = bool(checked)
        if self.config.start_with_windows:
            set_startup_enabled(True, minimized=self.config.start_minimized)
        self.config.save()

    def _on_toggle_minimize_to_tray(self, checked: bool) -> None:
        self.config.minimize_to_tray = bool(checked)
        self.config.save()

    def _on_toggle_blocked_notify(self, checked: bool) -> None:
        self.config.show_blocked_notifications = bool(checked)
        self.config.save()

    def _on_toggle_ignore_discord(self, checked: bool) -> None:
        self.config.ignore_discord_focus = bool(checked)
        self.config.save()
        self.worker.refresh()

    def _on_create_shortcuts(self) -> None:
        ok, msg = create_windows_shortcuts(desktop=True, start_menu=True)
        if ok:
            QMessageBox.information(self, APP_NAME, msg)
        else:
            QMessageBox.warning(self, APP_NAME, msg)

    def _on_save_advanced_settings(self) -> None:
        self.config.enable_vencord = self._set_vencord_toggle.isChecked()
        self.config.vencord_port = int(self._spin_vencord_port.value())
        self.config.poll_interval = float(self._spin_poll.value())
        self.config.heartbeat_interval = float(self._spin_heartbeat.value())
        self.config.client_ids["default"] = self._cid_default.text().strip() or self.config.client_ids["default"]
        self.config.client_ids["media"] = self._cid_media.text().strip() or self.config.client_ids["media"]
        self.config.client_ids["blender"] = self._cid_blender.text().strip() or self.config.client_ids["blender"]
        self.config.save()
        self.worker.refresh()
        QMessageBox.information(
            self,
            APP_NAME,
            "Settings saved. Note: Client ID or Vencord port changes take full effect on next restart.",
        )

    def _on_run_selftest(self) -> None:
        import asyncio

        rc = asyncio.run(run_self_test(self.config))
        if rc == 0:
            QMessageBox.information(self, APP_NAME, "Self-test passed (all assertions green).")
        else:
            QMessageBox.warning(self, APP_NAME, "Self-test reported issues; check Activity Logs.")

    # ------------------------------------------------------------------ Apps Visibility
    def _on_app_seen(self, exe: str, title: str, icon_url: str) -> None:
        exe_l = exe.lower()
        existing = self.config.seen_apps.get(exe_l)
        if existing is None or existing.get("last_title") != title:
            self.config.seen_apps[exe_l] = {
                "last_title": title[:100],
                "icon_url": icon_url,
                "last_seen": time.time(),
            }
            self._apps_dirty = True
            if (time.monotonic() - self._last_apps_save) > 15.0:
                self.config.save()
                self._apps_dirty = False
                self._last_apps_save = time.monotonic()
            if self._pages.currentIndex() == 1:
                self._refresh_apps_list()

    def _set_app_shown(self, exe: str, shown: bool) -> None:
        exe_l = exe.lower()
        ignored = set(self.config.ignored_apps)
        if shown:
            ignored.discard(exe_l)
        else:
            ignored.add(exe_l)
        self.config.ignored_apps = sorted(ignored)
        self.config.save()
        self.worker.refresh()
        self._refresh_apps_list()

    def _on_add_custom_ignored_app(self) -> None:
        raw = self._add_app_input.text().strip().lower()
        if not raw:
            return
        if not raw.endswith(".exe"):
            raw = f"{raw}.exe"
        self._add_app_input.clear()
        self._set_app_shown(raw, shown=False)

    def _refresh_apps_list(self) -> None:
        while self._apps_list_layout.count():
            item = self._apps_list_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        query = self._app_search.text().strip().lower() if hasattr(self, "_app_search") else ""
        mode = self._app_filter.currentIndex() if hasattr(self, "_app_filter") else 0

        all_exes = set(EXE_ICON_SLUGS.keys()) | set(self.config.seen_apps.keys()) | set(
            self.config.ignored_apps
        )
        ignored_set = set(self.config.ignored_apps)

        sorted_exes = sorted(
            all_exes,
            key=lambda e: (e not in self.config.seen_apps, e in ignored_set, e),
        )

        for exe in sorted_exes:
            is_shown = exe not in ignored_set
            if mode == 1 and not is_shown:
                continue
            if mode == 2 and is_shown:
                continue
            seen_meta = self.config.seen_apps.get(exe, {})
            last_title = seen_meta.get("last_title", "")
            if query and query not in exe and query not in last_title.lower():
                continue

            row_card = QFrame()
            row_card.setObjectName("Card")
            rl = QHBoxLayout(row_card)
            rl.setContentsMargins(14, 10, 14, 10)
            rl.setSpacing(12)

            nice_name = exe.replace(".exe", "").replace("_", " ").title()
            info_col = QVBoxLayout()
            info_col.setSpacing(2)
            name_lbl = QLabel(f"{nice_name}  ({exe})")
            name_lbl.setStyleSheet("color: #ffffff; font-weight: 700; font-size: 13px;")
            sub_txt = f"Last seen: {last_title}" if last_title else "Known app rule"
            sub_lbl = QLabel(sub_txt)
            sub_lbl.setObjectName("MutedText")
            info_col.addWidget(name_lbl)
            info_col.addWidget(sub_lbl)
            rl.addLayout(info_col, stretch=1)

            badge = QLabel("SHOWING" if is_shown else "IGNORED")
            badge.setStyleSheet(
                "color: #23a55a; font-weight: 700; font-size: 11px;"
                if is_shown
                else "color: #f23f43; font-weight: 700; font-size: 11px;"
            )
            rl.addWidget(badge)

            sw = ToggleSwitch(active_color="#23a55a")
            sw.blockSignals(True)
            sw.setChecked(is_shown)
            sw.blockSignals(False)
            sw.toggled.connect(lambda checked, app_exe=exe: self._set_app_shown(app_exe, checked))
            rl.addWidget(sw)

            self._apps_list_layout.addWidget(row_card)

        self._apps_list_layout.addStretch()

    # ------------------------------------------------------------------ Privacy & Un-explicit
    def _on_task_blocked(self, event: dict) -> None:
        self._blocked_history.appendleft(event)
        self._refresh_privacy_lists()

        if not self.config.show_blocked_notifications:
            return

        self._current_banner_event = event
        self._bn_desc.setText(
            f"App: {event['exe']}  •  Task: \"{event['title']}\"  •  Matched keyword: \"{event['matched_keyword']}\""
        )
        self._blocked_banner.setVisible(True)

        if not self.isVisible():
            self._tray.showMessage(
                f"{APP_NAME} — Blocked Explicit/Sensitive Task",
                f"Hidden: {event['title'][:80]} (matched '{event['matched_keyword']}'). Click to allow.",
                QSystemTrayIcon.Warning,
                5000,
            )

    def _allow_specific_event(self, event: dict) -> None:
        self.config.allow_explicit_task(event["exe"], event["title"])
        self.config.save()
        if self._current_banner_event and self._current_banner_event.get("task_key") == event.get("task_key"):
            self._blocked_banner.setVisible(False)
            self._current_banner_event = None
        self._refresh_privacy_lists()
        self.worker.refresh()

    def _allow_banner_task(self) -> None:
        if self._current_banner_event:
            self._allow_specific_event(self._current_banner_event)

    def _ignore_banner_app(self) -> None:
        if self._current_banner_event:
            exe = self._current_banner_event.get("exe", "")
            self._blocked_banner.setVisible(False)
            if exe and exe != "unknown":
                self._set_app_shown(exe, shown=False)

    def _on_allow_selected_blocked(self) -> None:
        item = self._blocked_list.currentItem()
        if not item:
            return
        ev = item.data(Qt.UserRole)
        if isinstance(ev, dict):
            self._allow_specific_event(ev)

    def _on_reblock_selected(self) -> None:
        item = self._allowed_list.currentItem()
        if not item:
            return
        key = item.data(Qt.UserRole)
        if key:
            self.config.revoke_explicit_task(str(key))
            self.config.save()
            self._refresh_privacy_lists()
            self.worker.refresh()

    def _on_add_keyword(self) -> None:
        kw = self._kw_input.text().strip().lower()
        if not kw:
            return
        if kw not in self.config.blacklist_keywords:
            self.config.blacklist_keywords.append(kw)
            self.config.save()
            self._refresh_privacy_lists()
            self.worker.refresh()
        self._kw_input.clear()

    def _on_remove_keyword(self) -> None:
        item = self._kw_list.currentItem()
        if not item:
            return
        kw = item.text().strip().lower()
        self.config.blacklist_keywords = [k for k in self.config.blacklist_keywords if k != kw]
        self.config.save()
        self._refresh_privacy_lists()
        self.worker.refresh()

    def _on_reset_keywords(self) -> None:
        self.config.blacklist_keywords = list(DEFAULT_BLACKLIST_KEYWORDS)
        self.config.save()
        self._refresh_privacy_lists()
        self.worker.refresh()

    def _refresh_privacy_lists(self) -> None:
        if not hasattr(self, "_kw_list"):
            return
        self._kw_list.clear()
        for kw in self.config.blacklist_keywords:
            self._kw_list.addItem(kw)

        self._blocked_list.clear()
        for ev in self._blocked_history:
            ts_str = datetime.fromtimestamp(ev["timestamp"]).strftime("%H:%M:%S")
            is_allowed = self.config.is_task_allowed_explicit(ev["exe"], ev["title"])
            tag = " [ALLOWED]" if is_allowed else ""
            item = QListWidgetItem(
                f"[{ts_str}] {ev['exe']} — {ev['title']} (matched '{ev['matched_keyword']}'){tag}"
            )
            item.setData(Qt.UserRole, ev)
            if is_allowed:
                item.setForeground(QColor("#23a55a"))
            self._blocked_list.addItem(item)

        self._allowed_list.clear()
        for key in self.config.allowed_explicit_tasks:
            display = key.replace("::", "  —  ", 1)
            item = QListWidgetItem(display)
            item.setData(Qt.UserRole, key)
            self._allowed_list.addItem(item)

    # ------------------------------------------------------------------ Live State & Images
    def _on_state_updated(self, state: dict) -> None:
        self._latest_state = state
        transport = state.get("transport", "waiting")
        detail = state.get("transport_detail", "")

        pill_styles = {
            "vencord": ("Connected • Vencord", "#1c3b2a", "#23a55a"),
            "ipc": ("Connected • IPC", "#1c3b2a", "#23a55a"),
            "dry_run": ("Dry-Run Mode", "#3a311c", "#f0b232"),
            "paused": ("RPC Paused", "#3b2326", "#f23f43"),
            "waiting": ("Waiting for Discord", "#3a311c", "#f0b232"),
        }
        label, bg, fg = pill_styles.get(transport, ("Unknown", "#2b2d31", "#949ba4"))
        style = f"background-color: {bg}; color: {fg}; border: 1px solid {fg};"
        self._sb_pill.setText(label)
        self._sb_pill.setStyleSheet(style)
        self._conn_badge.setText(detail or label)
        self._conn_badge.setStyleSheet(style)

        self._tray_status_act.setText(f"Status: {label}")
        self._tray.setToolTip(f"{APP_NAME} — {label}")

        fg_exe = state.get("foreground_exe") or "None"
        fg_title = state.get("foreground_title") or "—"
        suffix = ""
        if state.get("ignored_exe"):
            suffix = "  [IGNORED BY USER]"
        elif state.get("blocked"):
            suffix = f"  [BLOCKED: {state['blocked']['matched_keyword']}]"
        self._fg_lbl.setText(f"Foreground: {fg_exe} — {fg_title}{suffix}")

        uptime = int(state.get("uptime_sec", 0))
        bb = state.get("browser_bridge") or {}
        if bb.get("listening"):
            bb_state = f"Ext Active ({bb.get('domain')})" if bb.get("connected") else f"Listening :{bb.get('port', 6465)}"
        else:
            bb_state = "Off"
        self._stats_lbl.setText(
            f"Transport: {detail}  •  Browser Bridge: {bb_state}  •  Updates sent: {state.get('updates_sent', 0)}  •  Uptime: {uptime}s"
        )

        hab = state.get("habitly_status") or {}
        if not state.get("habitly_telemetry_enabled", True):
            self._sb_hab_pill.setText("Telemetry Disconnected")
            self._sb_hab_pill.setStyleSheet(
                "background-color: #3b2326; color: #f23f43; border: 1px solid #f23f43;"
            )
            self._habitly_telemetry_lbl.setText("Telemetry disconnected — sync to Habitly is paused.")
            self._habitly_telemetry_lbl.setStyleSheet("color: #f23f43; font-weight: 700;")
            self._habitly_setup_btn.setVisible(False)
        elif not hab.get("configured"):
            self._sb_hab_pill.setText("Telemetry • Setup Needed")
            self._sb_hab_pill.setStyleSheet(
                "background-color: #3a311c; color: #f0b232; border: 1px solid #f0b232;"
            )
            self._habitly_telemetry_lbl.setStyleSheet("color: #949ba4;")
            err_msg = hab.get("last_error")
            self._habitly_telemetry_lbl.setText(
                f"Habitly Telemetry: {err_msg}"
                if err_msg
                else "Habitly Telemetry: Sign in with Google to connect SmartRPC & Habitly Pro"
            )
            self._habitly_setup_btn.setVisible(True)
        else:
            self._habitly_setup_btn.setVisible(False)
            mins = hab.get("buffered_minutes") or {}
            last_flush = hab.get("last_flush") or "live"
            conn_lbl = "Connected" if hab.get("connected") else "Connecting…"
            if hab.get("connected"):
                self._sb_hab_pill.setText("Habitly • Live Synced")
                self._sb_hab_pill.setStyleSheet(
                    "background-color: #1c3b2a; color: #23a55a; border: 1px solid #23a55a;"
                )
            else:
                self._sb_hab_pill.setText("Habitly • Connecting…")
                self._sb_hab_pill.setStyleSheet(
                    "background-color: #3a311c; color: #f0b232; border: 1px solid #f0b232;"
                )
            self._habitly_telemetry_lbl.setStyleSheet("color: #949ba4;")
            err = f"  •  Error: {hab['last_error']}" if hab.get("last_error") else ""
            self._habitly_telemetry_lbl.setText(
                f"Habitly Telemetry: {conn_lbl} ({hab.get('backend')})  •  "
                f"{hab.get('current_app')} [{hab.get('current_category')}]  •  "
                f"Buffered: G {mins.get('gaming', 0):.1f}m / F {mins.get('focus', 0):.1f}m  •  "
                f"Last sync: {last_flush}{err}"
            )

        act = state.get("activity")
        if not act:
            if not state.get("discord_rpc_enabled", True):
                self._rpc_verb_lbl.setText("DISCORD RPC OFF")
                self._rpc_app_lbl.setText("Show Activity on Discord is off")
                self._rpc_details_lbl.setText(
                    "Detector loop remains active for Habitly telemetry. Toggle Discord ON to resume."
                )
            else:
                self._rpc_verb_lbl.setText("NATIVE DISCORD")
                self._rpc_app_lbl.setText("Yielded to Discord Native Activity")
                self._rpc_details_lbl.setText(
                    "Discord handles Spotify, Crunchyroll, Plex, and native games directly without duplicate cards."
                )
            self._rpc_state_lbl.setText("—")
            self._rpc_elapsed_lbl.setText("00:00 elapsed")
            self._large_icon_lbl.setPixmap(_rounded_pixmap(self._app_icon.pixmap(72, 72), 72, 12))
            self._small_icon_lbl.setVisible(False)
            return

        verb_map = PresenceManager.VERB_MAP
        verb_str = verb_map.get(act.get("rpc_type", 0), "Playing").upper()
        self._rpc_verb_lbl.setText(verb_str)
        self._rpc_app_lbl.setText(act.get("app_name", "Desktop"))
        self._rpc_details_lbl.setText(act.get("details", "Active"))
        self._rpc_state_lbl.setText(act.get("state", ""))
        self._tick_elapsed_timer()

        large_url = act.get("large_image") or ""
        small_url = act.get("small_image") or ""
        if large_url != self._last_large_url:
            self._last_large_url = large_url
            self._apply_remote_image(large_url, self._large_icon_lbl, 72, 12)
        if small_url != self._last_small_url:
            self._last_small_url = small_url
            if small_url:
                self._small_icon_lbl.setVisible(True)
                self._apply_remote_image(small_url, self._small_icon_lbl, 22, 11)
            else:
                self._small_icon_lbl.setVisible(False)

    def _tick_elapsed_timer(self) -> None:
        act = self._latest_state.get("activity")
        if not act:
            return
        start_ts = int(self._latest_state.get("start_ts", time.time()))
        end_ts = int(act.get("end_ts") or 0)
        elapsed = max(0, int(time.time()) - start_ts)

        def _fmt(sec: int) -> str:
            h, rem = divmod(max(0, sec), 3600)
            m, s = divmod(rem, 60)
            return f"{h:02d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"

        if end_ts > start_ts:
            total = end_ts - start_ts
            self._rpc_elapsed_lbl.setText(f"{_fmt(min(elapsed, total))} / {_fmt(total)}")
        else:
            self._rpc_elapsed_lbl.setText(f"{_fmt(elapsed)} elapsed")

    def _apply_remote_image(self, url: str, target_lbl: QLabel, size: int, radius: int) -> None:
        if not url:
            return
        if url in self._pixmap_cache:
            target_lbl.setPixmap(_rounded_pixmap(self._pixmap_cache[url], size, radius))
            return
        if url not in self._pending_urls:
            self._pending_urls.add(url)
            req = QNetworkRequest(QUrl(url))
            req.setAttribute(QNetworkRequest.RedirectPolicyAttribute, QNetworkRequest.NoLessSafeRedirectPolicy)
            self.net.get(req)

    def _on_image_downloaded(self, reply: QNetworkReply) -> None:
        url = reply.request().url().toString()
        self._pending_urls.discard(url)
        try:
            if reply.error() == QNetworkReply.NoError:
                px = QPixmap()
                if px.loadFromData(bytes(reply.readAll())):
                    self._pixmap_cache[url] = px
                    if url == self._last_large_url:
                        self._large_icon_lbl.setPixmap(_rounded_pixmap(px, 72, 12))
                    if url == self._last_small_url:
                        self._small_icon_lbl.setPixmap(_rounded_pixmap(px, 22, 11))
        finally:
            reply.deleteLater()

    def _append_log_line(self, _level: str, line: str) -> None:
        self._log_view.appendPlainText(line)
        if self._auto_scroll_cb.isChecked():
            sb = self._log_view.verticalScrollBar()
            sb.setValue(sb.maximum())
