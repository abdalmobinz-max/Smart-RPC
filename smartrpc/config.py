"""Persistent application configuration for SmartRPC."""

from dataclasses import asdict, dataclass, field
import json
import logging
import os
import tempfile

from smartrpc import APP_NAME
from smartrpc.paths import get_app_data_dir, get_exe_dir, is_frozen, migrate_legacy_files

logger = logging.getLogger(APP_NAME)

DEFAULT_BLACKLIST_KEYWORDS: list[str] = [
    "incognito",
    "inprivate",
    "password",
    "bank",
    "authenticator",
    "bitwarden",
    "1password",
    "nsfw",
    "porn",
    "xxx",
    "hentai",
    "rule34",
    "onlyfans",
    "xvideos",
    "pornhub",
    "erotic",
    "explicit",
]

DEFAULT_NATIVE_RPC_APPS: list[str] = [
    "sklauncher.exe",
    "javaw.exe",
    "minecraft.exe",
    "minecraftlauncher.exe",
    "curseforge.exe",
    "modrinth app.exe",
    "prism launcher.exe",
    "prismlauncher.exe",
    "rdr2.exe",
    "cyberpunk2077.exe",
    "valorant.exe",
    "valorant-win64-shipping.exe",
    "cs2.exe",
    "gta5.exe",
    "eldenring.exe",
]

DEFAULT_NATIVE_GAME_KEYWORDS: list[str] = [
    "minecraft",
    "sklauncher",
    "red dead redemption",
]


@dataclass
class AppConfig:
    """Full configuration persisted to rpc_config.json."""

    discord_rpc_enabled: bool = True
    habitly_telemetry_enabled: bool = True
    sync_remote_setting: bool = True
    habitly_uid: str = ""
    habitly_service_account_path: str = "habitly-service-account.json"
    habitly_flush_interval: float = 30.0
    habitly_sync_poll_interval: float = 30.0

    start_with_windows: bool = True
    start_minimized: bool = True
    minimize_to_tray: bool = True

    sensitive_mode: bool = True
    show_blocked_notifications: bool = True
    blacklist_keywords: list[str] = field(default_factory=lambda: list(DEFAULT_BLACKLIST_KEYWORDS))
    allowed_explicit_tasks: list[str] = field(default_factory=list)

    ignored_apps: list[str] = field(default_factory=list)
    seen_apps: dict[str, dict] = field(default_factory=dict)

    client_ids: dict[str, str] = field(
        default_factory=lambda: {
            "blender": "1574796606849425418",
            "media": "1574798526855119010",
            "default": "1574800112159301734",
        }
    )
    poll_interval: float = 1.5
    heartbeat_interval: float = 30.0
    work_pin_timeout: float = 1800.0
    session_timeout: int = 1800
    native_game_cache_ttl: float = 5.0
    vencord_port: int = 9222
    enable_vencord: bool = True
    enable_browser_bridge: bool = True
    browser_bridge_port: int = 6465
    browser_bridge_ttl: float = 25.0
    ignore_discord_focus: bool = False
    icon_cache_file: str = ""
    native_rpc_apps: list[str] = field(default_factory=lambda: list(DEFAULT_NATIVE_RPC_APPS))
    native_game_title_keywords: list[str] = field(
        default_factory=lambda: list(DEFAULT_NATIVE_GAME_KEYWORDS)
    )

    def __post_init__(self) -> None:
        if not self.icon_cache_file:
            self.icon_cache_file = os.path.join(get_app_data_dir(), "versioned_icon_cache.json")
        self.ignored_apps = sorted({a.strip().lower() for a in self.ignored_apps if a and a.strip()})
        self.blacklist_keywords = [k.strip().lower() for k in self.blacklist_keywords if k and k.strip()]

    @property
    def enabled(self) -> bool:
        """Backward-compatible alias for discord_rpc_enabled."""
        return self.discord_rpc_enabled

    @enabled.setter
    def enabled(self, value: bool) -> None:
        self.discord_rpc_enabled = bool(value)

    @staticmethod
    def default_config_path() -> str:
        data_dir = get_app_data_dir()
        migrate_legacy_files(data_dir)
        data_cfg = os.path.join(data_dir, "rpc_config.json")
        if os.path.exists(data_cfg):
            return data_cfg
        exe_cfg = os.path.join(get_exe_dir(), "rpc_config.json")
        if os.path.exists(exe_cfg):
            return exe_cfg
        return data_cfg

    @classmethod
    def load(cls, path: str | None = None) -> "AppConfig":
        target = path or cls.default_config_path()
        cfg = cls()
        if os.path.exists(target):
            try:
                with open(target, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    if "discord_rpc_enabled" not in raw and "enabled" in raw:
                        cfg.discord_rpc_enabled = bool(raw["enabled"])
                    for key, val in raw.items():
                        if key == "enabled":
                            continue
                        if hasattr(cfg, key):
                            setattr(cfg, key, val)
                cfg.__post_init__()
                logger.debug("Loaded configuration from %s", target)
            except Exception as exc:
                logger.warning("Failed to load config %s (%s); using defaults", target, exc)
        else:
            cfg.save(target)
        return cfg

    def save(self, path: str | None = None) -> bool:
        target = path or self.default_config_path()
        try:
            cfg_dir = os.path.dirname(os.path.abspath(target)) or "."
            os.makedirs(cfg_dir, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(prefix=".rpc_cfg_", suffix=".tmp", dir=cfg_dir)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(asdict(self), f, indent=2)
                os.replace(tmp_path, target)
            except Exception:
                if os.path.exists(tmp_path):
                    os.unlink(tmp_path)
                raise
            return True
        except Exception as exc:
            logger.warning("Failed to save config %s: %s", target, exc)
            return False

    @staticmethod
    def make_task_key(exe: str | None, title: str | None) -> str:
        """Build a stable, normalized key for un-explicit task whitelisting."""
        clean_exe = (exe or "").strip().lower()
        clean_title = " ".join((title or "").split()).strip()
        return f"{clean_exe}::{clean_title}"

    def is_task_allowed_explicit(self, exe: str | None, title: str | None) -> bool:
        if not title:
            return False
        key = self.make_task_key(exe, title)
        clean_title = " ".join(title.split()).strip()
        return key in self.allowed_explicit_tasks or clean_title in self.allowed_explicit_tasks

    def allow_explicit_task(self, exe: str | None, title: str | None) -> str:
        key = self.make_task_key(exe, title)
        if key not in self.allowed_explicit_tasks:
            self.allowed_explicit_tasks.append(key)
        return key

    def revoke_explicit_task(self, key: str) -> None:
        self.allowed_explicit_tasks = [k for k in self.allowed_explicit_tasks if k != key]
