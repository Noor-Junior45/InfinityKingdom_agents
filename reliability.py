from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
import json
import logging
import os
import random
import re
import subprocess
import time
import urllib.error
import urllib.request
from typing import Any, Callable
from zoneinfo import ZoneInfo

try:
    import psutil
except ImportError:  # pragma: no cover - optional in minimal test envs
    psutil = None

from brain_lock import get_data_dir

_DEFAULT_DATA_DIR = get_data_dir()
DATA_DIR = _DEFAULT_DATA_DIR
_DEFAULT_CONFIG_FILE = os.path.join(_DEFAULT_DATA_DIR, "launcher_config.json")
_DEFAULT_DAILY_STATE_FILE = os.path.join(_DEFAULT_DATA_DIR, "daily_schedule_state.json")

_logger = logging.getLogger("IKAgent")

OPERATION_MODES: tuple[str, ...] = ("away", "together", "watch")
USER_ACTIVITY_SWITCH_SECONDS = 600.0
DEFAULT_HOURLY_ACTION_CAP = 60
DEFAULT_MAX_FAILED_RECOVERIES = 5
DEFAULT_SERVER_RESET_HOUR = 0
DEFAULT_SERVER_TIMEZONE = "UTC"
DEFAULT_STUCK_ALERT_SECONDS = 1800.0
DEFAULT_PLANNER_LOW_CONF_THRESHOLD = 0.65
DEFAULT_HUMAN_DELAY_MIN = 0.35
DEFAULT_HUMAN_DELAY_MAX = 1.15
DEFAULT_BS_RETRY_LIMIT = 3
DEFAULT_BS_BACKOFF_BASE = 15.0

DEFAULT_DAILY_TASKS: tuple[str, ...] = (
    "daily_reset_claims",
    "alliance_help_and_donations",
    "free_vip_daily",
    "harbor_and_mail_gifts",
)

DEFAULT_RELIABILITY_CONFIG: dict[str, Any] = {
    "mode": "away",
    "auto_restore_mode": "",
    "auto_mode_switch": True,
    "bluestacks_path": "",
    "server_timezone": DEFAULT_SERVER_TIMEZONE,
    "server_reset_hour": DEFAULT_SERVER_RESET_HOUR,
    "hourly_action_cap": DEFAULT_HOURLY_ACTION_CAP,
    "human_delay_enabled": True,
    "human_delay_min": DEFAULT_HUMAN_DELAY_MIN,
    "human_delay_max": DEFAULT_HUMAN_DELAY_MAX,
    "stop_on_repeated_failure": True,
    "max_failed_recoveries": DEFAULT_MAX_FAILED_RECOVERIES,
    "stuck_alert_minutes": 30,
    "planner_low_confidence_threshold": DEFAULT_PLANNER_LOW_CONF_THRESHOLD,
    "telegram_enabled": False,
    "telegram_bot_token": "",
    "telegram_chat_id": "",
    "discord_enabled": False,
    "discord_webhook_url": "",
}

_PREMIUM_CURRENCY_PATTERN = re.compile(
    r"\b(?:"
    r"gems?|diamonds?|rub(?:y|ies)|"
    r"spend\s+gems?|use\s+gems?|buy\s+with\s+gems?|pay\s+with\s+gems?|"
    r"speed\s*up\s+with\s+gems?|instant\s+finish|complete\s+now|"
    r"recharge|top\s*up|gem\s+shop|vip\s+shop|purchase\s+gems?|voucher|"
    r"premium\s+currency|buy\s+bundle|starter\s+pack"
    r")\b|"
    r"(?:\$\s*\d+(?:\.\d{2})?)",
    re.IGNORECASE,
)

_SAFE_NON_GEM_CONTEXT_PATTERN = re.compile(
    r"\b(?:upgrade\s+condition|gatherer|resource\s+pack|hospital)\b",
    re.IGNORECASE,
)

_LOGGED_OUT_PATTERN = re.compile(
    r"\b(?:"
    r"logged\s*out|session\s+expired|login\s+failed|re-?login|"
    r"account\s+logged\s+in\s+elsewhere|disconnected\s+from\s+server|"
    r"connection\s+lost|tap\s+to\s+reconnect|sign\s+in\s+again|"
    r"network\s+timeout|server\s+connection\s+closed"
    r")\b",
    re.IGNORECASE,
)


def _resolve_config_path(config_path: str | None = None) -> str:
    if config_path:
        return str(config_path)
    if DATA_DIR != _DEFAULT_DATA_DIR:
        return os.path.join(DATA_DIR, "launcher_config.json")
    return os.path.join(get_data_dir(), "launcher_config.json")


def _resolve_daily_state_path(state_path: str | None = None) -> str:
    if state_path:
        return str(state_path)
    if DATA_DIR != _DEFAULT_DATA_DIR:
        return os.path.join(DATA_DIR, "daily_schedule_state.json")
    return os.path.join(get_data_dir(), "daily_schedule_state.json")


def sanitize_operation_mode(raw: Any, default: str = "away") -> str:
    cleaned = str(raw or "").strip().lower()
    if cleaned in OPERATION_MODES:
        return cleaned
    return default if default in OPERATION_MODES else "away"


def sanitize_reset_hour(raw: Any, default: int = 0) -> int:
    try:
        hour = int(raw)
        if 0 <= hour <= 23:
            return hour
    except (TypeError, ValueError):
        pass
    return int(default) % 24


def sanitize_server_timezone(raw: Any, default: str = "UTC") -> str:
    cleaned = str(raw or "").strip()
    if not cleaned:
        return default
    if parse_timezone(cleaned, fallback=None) is not None:
        return cleaned
    return default


def parse_timezone(tz_str: Any, fallback: tzinfo | None = timezone.utc) -> tzinfo | None:
    """Parses UTC offsets ('UTC', 'UTC+2', 'UTC-05:30', '+02:00') or IANA ZoneInfo names."""
    cleaned = str(tz_str or "").strip()
    if not cleaned or cleaned.upper() in ("UTC", "GMT", "Z"):
        return timezone.utc
    m = re.fullmatch(
        r"(?:UTC|GMT)?\s*([+-])\s*(\d{1,2})(?::?(\d{2}))?",
        cleaned,
        re.IGNORECASE,
    )
    if m:
        sign = 1 if m.group(1) == "+" else -1
        hrs = int(m.group(2))
        mins = int(m.group(3) or 0)
        if 0 <= hrs <= 14 and 0 <= mins < 60:
            return timezone(sign * timedelta(hours=hrs, minutes=mins))
    try:
        return ZoneInfo(cleaned)
    except Exception:
        return fallback


def read_reliability_config(config_path: str | None = None) -> dict[str, Any]:
    """Reads always-on reliability settings merged with safe defaults."""
    cfg = dict(DEFAULT_RELIABILITY_CONFIG)
    path = _resolve_config_path(config_path)
    raw: dict[str, Any] = {}
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                raw = loaded
        except Exception:
            raw = {}

    cfg["mode"] = sanitize_operation_mode(raw.get("mode", cfg["mode"]))
    auto_restore = str(raw.get("auto_restore_mode") or "").strip().lower()
    cfg["auto_restore_mode"] = auto_restore if auto_restore in OPERATION_MODES else ""
    cfg["auto_mode_switch"] = bool(raw.get("auto_mode_switch", raw.get("pause_on_user_active", True)))
    cfg["pause_on_user_active"] = bool(raw.get("pause_on_user_active", cfg["auto_mode_switch"]))
    cfg["bluestacks_path"] = str(raw.get("bluestacks_path") or "").strip()
    cfg["server_timezone"] = sanitize_server_timezone(raw.get("server_timezone", cfg["server_timezone"]))
    cfg["server_reset_hour"] = sanitize_reset_hour(raw.get("server_reset_hour", cfg["server_reset_hour"]))

    try:
        cap = int(raw.get("hourly_action_cap", DEFAULT_HOURLY_ACTION_CAP))
        cfg["hourly_action_cap"] = max(1, min(1000, cap))
    except (TypeError, ValueError):
        cfg["hourly_action_cap"] = DEFAULT_HOURLY_ACTION_CAP

    cfg["human_delay_enabled"] = bool(raw.get("human_delay_enabled", True))
    try:
        dmin = max(0.0, float(raw.get("human_delay_min", DEFAULT_HUMAN_DELAY_MIN)))
    except (TypeError, ValueError):
        dmin = DEFAULT_HUMAN_DELAY_MIN
    try:
        dmax = max(dmin, float(raw.get("human_delay_max", DEFAULT_HUMAN_DELAY_MAX)))
    except (TypeError, ValueError):
        dmax = max(dmin, DEFAULT_HUMAN_DELAY_MAX)
    cfg["human_delay_min"] = round(dmin, 3)
    cfg["human_delay_max"] = round(min(10.0, dmax), 3)

    cfg["stop_on_repeated_failure"] = bool(raw.get("stop_on_repeated_failure", True))
    try:
        n_fail = int(raw.get("max_failed_recoveries", DEFAULT_MAX_FAILED_RECOVERIES))
        cfg["max_failed_recoveries"] = max(1, min(50, n_fail))
    except (TypeError, ValueError):
        cfg["max_failed_recoveries"] = DEFAULT_MAX_FAILED_RECOVERIES

    try:
        stuck_m = int(raw.get("stuck_alert_minutes", 30))
        cfg["stuck_alert_minutes"] = max(5, min(720, stuck_m))
    except (TypeError, ValueError):
        cfg["stuck_alert_minutes"] = 30

    try:
        low_c = float(raw.get("planner_low_confidence_threshold", DEFAULT_PLANNER_LOW_CONF_THRESHOLD))
        cfg["planner_low_confidence_threshold"] = max(0.1, min(0.95, low_c))
    except (TypeError, ValueError):
        cfg["planner_low_confidence_threshold"] = DEFAULT_PLANNER_LOW_CONF_THRESHOLD

    cfg["telegram_enabled"] = bool(raw.get("telegram_enabled", False))
    cfg["telegram_bot_token"] = str(raw.get("telegram_bot_token") or "").strip()
    cfg["telegram_chat_id"] = str(raw.get("telegram_chat_id") or "").strip()
    cfg["discord_enabled"] = bool(raw.get("discord_enabled", False))
    cfg["discord_webhook_url"] = str(raw.get("discord_webhook_url") or "").strip()
    cfg["adb_port"] = str(raw.get("adb_port") or "5555").strip() or "5555"
    return cfg


def update_reliability_config(updates: dict[str, Any], config_path: str | None = None) -> bool:
    """Atomically merges reliability fields into launcher_config.json."""
    path = _resolve_config_path(config_path)
    existing: dict[str, Any] = {}
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                existing = loaded
        except Exception:
            existing = {}

    merged = dict(existing)
    merged.update(updates or {})
    try:
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(merged, f, indent=2)
        os.replace(tmp, path)
        return True
    except Exception:
        return False


# --- 1. Operation Modes & Automatic 'away' <-> 'together' Switching ---


def resolve_operation_mode(
    config_path: str | None = None,
    idle_seconds: float | None = None,
    paused_for_activity: bool | None = None,
    persist: bool = True,
    threshold_seconds: float = USER_ACTIVITY_SWITCH_SECONDS,
) -> dict[str, Any]:
    """
    Resolves active mode ('away' | 'together' | 'watch') and automatically switches
    between 'away' and 'together' on 10-minute user activity/idle boundaries.
    """
    cfg = read_reliability_config(config_path)
    configured_mode = sanitize_operation_mode(cfg.get("mode"), default="away")
    auto_restore = str(cfg.get("auto_restore_mode") or "").strip().lower()
    auto_switch = bool(cfg.get("auto_mode_switch", True)) and bool(cfg.get("pause_on_user_active", True))

    if paused_for_activity is not None:
        user_active = bool(paused_for_activity)
    elif idle_seconds is not None and auto_switch:
        user_active = float(idle_seconds) < float(threshold_seconds)
    else:
        user_active = False

    effective_mode = configured_mode
    switched = False
    reason = "configured"
    updates: dict[str, Any] = {}

    if auto_switch:
        if configured_mode == "away" and user_active:
            effective_mode = "together"
            switched = True
            reason = "user_active_auto_together"
            updates = {"mode": "together", "auto_restore_mode": "away"}
        elif configured_mode == "together" and auto_restore == "away" and not user_active:
            effective_mode = "away"
            switched = True
            reason = "user_idle_restored_away"
            updates = {"mode": "away", "auto_restore_mode": ""}

    if switched and persist:
        update_reliability_config(updates, config_path=config_path)

    return {
        "mode": effective_mode,
        "previous_mode": configured_mode,
        "switched": switched,
        "reason": reason,
        "user_active": user_active,
        "allow_taps": effective_mode == "away",
        "suggest_only": effective_mode == "together",
        "learn_only": effective_mode == "watch",
    }


# --- 2. Watchdogs: BlueStacks Install Discovery, Process, ADB & Game Foreground ---


def _default_registry_reader(key_path: str, value_name: str) -> str | None:
    if os.name != "nt":
        return None
    try:
        import winreg

        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(hive, key_path) as key:
                    val, _ = winreg.QueryValueEx(key, value_name)
                    if val:
                        return str(val)
            except OSError:
                continue
    except Exception:
        return None
    return None


def find_bluestacks_exe(
    custom_path: str | None = None,
    registry_reader: Callable[[str, str], str | None] | None = None,
    path_exists: Callable[[str], bool] = os.path.exists,
    os_name: str | None = None,
) -> str | None:
    """Detects BlueStacks player executable via custom path, Windows Registry, or known folders."""
    if custom_path:
        cp = str(custom_path).strip()
        if cp and path_exists(cp):
            return cp

    active_os = os.name if os_name is None else os_name
    if active_os != "nt":
        return None

    reg_fn = registry_reader or _default_registry_reader
    for reg_key in (
        r"SOFTWARE\BlueStacks_nxt",
        r"SOFTWARE\BlueStacks_msi5",
        r"SOFTWARE\BlueStacks",
    ):
        for val_name in ("InstallDir", "DataDir"):
            try:
                root_dir = reg_fn(reg_key, val_name)
            except Exception:
                root_dir = None
            if root_dir:
                for exe_name in ("HD-Player.exe", "BlueStacks.exe"):
                    candidate = os.path.join(str(root_dir), exe_name)
                    if path_exists(candidate):
                        return candidate

    known_subpaths = (
        r"\Program Files\BlueStacks_nxt\HD-Player.exe",
        r"\Program Files (x86)\BlueStacks_nxt\HD-Player.exe",
        r"\Program Files\BlueStacks_msi5\HD-Player.exe",
        r"\Program Files (x86)\BlueStacks_msi5\HD-Player.exe",
        r"\Program Files\BlueStacks\HD-Player.exe",
        r"\ProgramData\BlueStacks_nxt\Client\HD-Player.exe",
    )
    for drive in ("C:", "D:", "E:", "F:", "G:"):
        for sub in known_subpaths:
            candidate = drive + sub
            if path_exists(candidate):
                return candidate
    return None


def find_bluestacks_adb_exe(
    custom_bs_path: str | None = None,
    registry_reader: Callable[[str, str], str | None] | None = None,
    path_exists: Callable[[str], bool] = os.path.exists,
    os_name: str | None = None,
) -> str:
    """Resolves BlueStacks HD-Adb.exe (or adb fallback) using Registry or known folders."""
    active_os = os.name if os_name is None else os_name
    if custom_bs_path:
        parent = os.path.dirname(str(custom_bs_path).strip())
        for name in ("HD-Adb.exe", "adb.exe"):
            cand = os.path.join(parent, name)
            if path_exists(cand):
                return cand

    if active_os == "nt":
        reg_fn = registry_reader or _default_registry_reader
        for reg_key in (r"SOFTWARE\BlueStacks_nxt", r"SOFTWARE\BlueStacks_msi5"):
            try:
                inst = reg_fn(reg_key, "InstallDir")
            except Exception:
                inst = None
            if inst:
                cand = os.path.join(str(inst), "HD-Adb.exe")
                if path_exists(cand):
                    return cand

        for drive in ("C:", "D:", "E:", "F:", "G:"):
            for sub in (
                r"\Program Files\BlueStacks_nxt\HD-Adb.exe",
                r"\Program Files (x86)\BlueStacks_nxt\HD-Adb.exe",
                r"\Program Files\BlueStacks_msi5\HD-Adb.exe",
                r"\Program Files (x86)\BlueStacks_msi5\HD-Adb.exe",
            ):
                cand = drive + sub
                if path_exists(cand):
                    return cand
    return "adb"


def is_bluestacks_running(
    process_names: tuple[str, ...] = ("hd-player.exe", "bluestacks.exe", "hd-player"),
    proc_iter_fn: Callable[..., Any] | None = None,
) -> bool:
    """Checks whether a BlueStacks player process is currently active."""
    iterator = proc_iter_fn
    if iterator is None:
        if psutil is None:
            return False
        iterator = lambda: psutil.process_iter(["name"])
    targets = {p.lower() for p in process_names}
    try:
        for proc in iterator():
            info = getattr(proc, "info", None)
            name = str((info.get("name") if isinstance(info, dict) else getattr(proc, "name", lambda: "")()) or "")
            if name.strip().lower() in targets:
                return True
    except Exception:
        return False
    return False


class WatchdogManager:
    """Monitors BlueStacks process, ADB connectivity, and Infinity Kingdom foreground state."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        adb_server_port: int = 5037,
        adb_connect_port: str = "5555",
        package_name: str = "com.gtarcade.ioe.global",
        custom_bluestacks_path: str | None = None,
        max_bs_retries: int = DEFAULT_BS_RETRY_LIMIT,
        bs_backoff_base: float = DEFAULT_BS_BACKOFF_BASE,
        max_adb_retries: int = 2,
    ):
        self.host = host
        self.adb_server_port = int(adb_server_port)
        self.adb_connect_port = str(adb_connect_port or "5555").strip() or "5555"
        self.package_name = package_name
        self.custom_bluestacks_path = custom_bluestacks_path
        self.max_bs_retries = max(1, int(max_bs_retries))
        self.bs_backoff_base = max(1.0, float(bs_backoff_base))
        self.max_adb_retries = max(1, int(max_adb_retries))
        self.bs_retry_count = 0
        self.next_bs_retry_at = 0.0
        self.adb_reconnect_failures = 0

    def ensure_bluestacks_running(
        self,
        is_running_fn: Callable[[], bool] | None = None,
        find_exe_fn: Callable[[], str | None] | None = None,
        popen_fn: Callable[..., Any] = subprocess.Popen,
        sleep_fn: Callable[[float], None] = time.sleep,
        now_fn: Callable[[], float] = time.time,
        wait_ready_seconds: float = 20.0,
    ) -> tuple[bool, str]:
        running_check = is_running_fn or is_bluestacks_running
        if running_check():
            self.bs_retry_count = 0
            self.next_bs_retry_at = 0.0
            return True, "running"

        now = float(now_fn())
        if self.bs_retry_count >= self.max_bs_retries:
            return False, "bluestacks_retry_limit_reached"
        if now < self.next_bs_retry_at:
            return False, "bluestacks_backoff_wait"

        locate_exe = find_exe_fn or (lambda: find_bluestacks_exe(self.custom_bluestacks_path))
        exe_path = locate_exe()
        self.bs_retry_count += 1
        backoff = self.bs_backoff_base * (2 ** max(0, self.bs_retry_count - 1))
        self.next_bs_retry_at = now + backoff

        if not exe_path:
            _logger.error(
                f"[WATCHDOG] BlueStacks executable not found (attempt {self.bs_retry_count}/{self.max_bs_retries}, "
                f"next retry in {int(backoff)}s)."
            )
            return False, "bluestacks_exe_not_found"

        try:
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            _logger.warning(
                f"[WATCHDOG] BlueStacks not running — launching '{exe_path}' "
                f"(attempt {self.bs_retry_count}/{self.max_bs_retries}, backoff={int(backoff)}s)..."
            )
            if os.name == "nt":
                popen_fn([exe_path], creationflags=flags)
            else:
                popen_fn([exe_path])
            if wait_ready_seconds > 0:
                sleep_fn(float(wait_ready_seconds))
            return True, "bluestacks_launched"
        except Exception as exc:
            _logger.error(f"[WATCHDOG] Failed to start BlueStacks: {exc}")
            return False, f"bluestacks_launch_error:{exc}"

    def _get_live_device(self, adb_client_cls: Any = None) -> Any | None:
        cls = adb_client_cls
        if cls is None:
            from ppadb.client import Client as AdbClient

            cls = AdbClient
        try:
            client = cls(host=self.host, port=self.adb_server_port)
            devices = client.devices()
            if devices:
                return devices[0]
        except Exception:
            return None
        return None

    @staticmethod
    def _probe_device(device: Any) -> bool:
        if device is None:
            return False
        try:
            out = str(device.shell("echo ik_ok") or "")
            return "ik_ok" in out or out != ""
        except Exception:
            return False

    def reconnect_adb(
        self,
        current_device: Any = None,
        adb_client_cls: Any = None,
        run_cmd: Callable[..., Any] = subprocess.run,
        adb_exe: str | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        retry_delay: float = 2.0,
    ) -> tuple[Any | None, str]:
        if current_device is not None and self._probe_device(current_device):
            self.adb_reconnect_failures = 0
            return current_device, "adb_ok"

        existing = self._get_live_device(adb_client_cls=adb_client_cls)
        if existing is not None and self._probe_device(existing):
            self.adb_reconnect_failures = 0
            return existing, "adb_ok"

        adb_bin = adb_exe or find_bluestacks_adb_exe(self.custom_bluestacks_path)
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        target = f"127.0.0.1:{self.adb_connect_port}"

        for attempt in range(self.max_adb_retries):
            _logger.warning(
                f"[WATCHDOG] ADB disconnected — running '{adb_bin} connect {target}' "
                f"(attempt {attempt + 1}/{self.max_adb_retries})..."
            )
            try:
                if os.name == "nt":
                    run_cmd([adb_bin, "connect", target], capture_output=True, text=True, timeout=12, creationflags=flags)
                else:
                    run_cmd([adb_bin, "connect", target], capture_output=True, text=True, timeout=12)
            except Exception as exc:
                _logger.warning(f"[WATCHDOG] ADB connect command failed: {exc}")

            reconnected = self._get_live_device(adb_client_cls=adb_client_cls)
            if reconnected is not None and self._probe_device(reconnected):
                self.adb_reconnect_failures = 0
                _logger.info(f"[WATCHDOG] Reconnected ADB device {getattr(reconnected, 'serial', target)}.")
                return reconnected, "adb_reconnected"
            if retry_delay > 0 and attempt + 1 < self.max_adb_retries:
                sleep_fn(float(retry_delay))

        self.adb_reconnect_failures += 1
        return None, "adb_disconnected"

    def ensure_game_foreground(
        self,
        device: Any,
        sleep_fn: Callable[[float], None] = time.sleep,
        relaunch_wait: float = 12.0,
    ) -> tuple[bool, str]:
        if device is None:
            return False, "no_adb_device"
        try:
            focus_out = str(device.shell("dumpsys window | grep mCurrentFocus") or "")
        except Exception as exc:
            _logger.warning(f"[WATCHDOG] Focus probe failed (ADB error): {exc}")
            return False, "adb_shell_error"

        if self.package_name in focus_out:
            return True, "foreground_ok"

        _logger.warning(
            f"[WATCHDOG] {self.package_name} not in foreground ({focus_out.strip() or 'none'}). Relaunching..."
        )
        try:
            device.shell(f"monkey -p {self.package_name} -c android.intent.category.LAUNCHER 1")
        except Exception as exc:
            _logger.error(f"[WATCHDOG] Failed to launch {self.package_name}: {exc}")
            return False, "relaunch_error"

        if relaunch_wait > 0:
            sleep_fn(float(relaunch_wait))
        try:
            focus_after = str(device.shell("dumpsys window | grep mCurrentFocus") or "")
        except Exception:
            return False, "adb_shell_error"

        if self.package_name in focus_after:
            _logger.info(f"[WATCHDOG] Relaunched {self.package_name} into foreground.")
            return True, "relaunched"

        _logger.error(f"[WATCHDOG] Failed to bring {self.package_name} to foreground.")
        return False, "relaunch_failed"


# --- 3. Daily Scheduler for Server Resets & Daily Tasks ---


def current_server_reset_key(
    now: float | None = None,
    server_tz: str = DEFAULT_SERVER_TIMEZONE,
    reset_hour: int = DEFAULT_SERVER_RESET_HOUR,
) -> str:
    """Returns logical YYYY-MM-DD server day adjusted for configured server timezone and reset hour."""
    ts = float(now if now is not None else time.time())
    tz = parse_timezone(server_tz, fallback=timezone.utc) or timezone.utc
    hour = sanitize_reset_hour(reset_hour, default=0)
    local_dt = datetime.fromtimestamp(ts, tz=tz) - timedelta(hours=hour)
    return local_dt.strftime("%Y-%m-%d")


class DailyScheduler:
    """Tracks server reset rollovers and due daily tasks in a configurable server timezone."""

    def __init__(
        self,
        server_tz: str = DEFAULT_SERVER_TIMEZONE,
        reset_hour: int = DEFAULT_SERVER_RESET_HOUR,
        daily_tasks: tuple[str, ...] = DEFAULT_DAILY_TASKS,
        state_path: str | None = None,
    ):
        self.server_tz = sanitize_server_timezone(server_tz)
        self.reset_hour = sanitize_reset_hour(reset_hour)
        self.daily_tasks = tuple(daily_tasks)
        self.state_path = _resolve_daily_state_path(state_path)

    def _load_state(self) -> dict[str, Any]:
        if os.path.exists(self.state_path):
            try:
                with open(self.state_path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    return raw
            except Exception:
                pass
        return {"last_reset_key": "", "completed_by_day": {}}

    def _save_state(self, state: dict[str, Any]) -> None:
        try:
            parent = os.path.dirname(os.path.abspath(self.state_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
            tmp = f"{self.state_path}.{os.getpid()}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(state, f, indent=2)
            os.replace(tmp, self.state_path)
        except Exception:
            pass

    def refresh_schedule(self, now: float | None = None) -> dict[str, Any]:
        key = current_server_reset_key(now=now, server_tz=self.server_tz, reset_hour=self.reset_hour)
        state = self._load_state()
        last_key = str(state.get("last_reset_key") or "")
        reset_occurred = last_key != key
        if reset_occurred:
            state["last_reset_key"] = key
            completed = state.get("completed_by_day") if isinstance(state.get("completed_by_day"), dict) else {}
            trimmed_keys = sorted(completed.keys())[-14:]
            state["completed_by_day"] = {k: completed[k] for k in trimmed_keys if k in completed}
            state["completed_by_day"].setdefault(key, [])
            self._save_state(state)

        done_today = set(state.get("completed_by_day", {}).get(key, []))
        due_tasks = [t for t in self.daily_tasks if t not in done_today]
        return {
            "reset_key": key,
            "reset_occurred": reset_occurred,
            "due_tasks": due_tasks,
            "completed_tasks": sorted(done_today),
        }

    def mark_task_completed(self, task_name: str, now: float | None = None) -> str:
        key = current_server_reset_key(now=now, server_tz=self.server_tz, reset_hour=self.reset_hour)
        state = self._load_state()
        completed = state.setdefault("completed_by_day", {})
        day_list = list(completed.get(key) or [])
        if task_name not in day_list:
            day_list.append(task_name)
        completed[key] = day_list
        state["last_reset_key"] = key
        self._save_state(state)
        return key

    def mark_all_completed(self, now: float | None = None) -> str:
        key = current_server_reset_key(now=now, server_tz=self.server_tz, reset_hour=self.reset_hour)
        state = self._load_state()
        completed = state.setdefault("completed_by_day", {})
        day_list = list(completed.get(key) or [])
        for task_name in self.daily_tasks:
            if task_name not in day_list:
                day_list.append(task_name)
        completed[key] = day_list
        state["last_reset_key"] = key
        self._save_state(state)
        return key


# --- 4. Safety Guardrails: Hourly Cap, Human-Like Delays & Hard No-Gems Rule ---


def is_premium_currency_tap(
    ocr_items: list[tuple[str, str, int, int]] | None,
    tap_x: int | None = None,
    tap_y: int | None = None,
    screen_w: int = 1920,
    screen_h: int = 1080,
    target_words: list[str] | tuple[str, ...] | None = None,
) -> tuple[bool, str]:
    """
    Hard rule check: returns (True, reason) if a tap targets or confirms a gem / premium currency spend.
    """
    for word in target_words or ():
        w_str = str(word or "").strip()
        if w_str and _PREMIUM_CURRENCY_PATTERN.search(w_str):
            return True, f"target_word_premium:{w_str}"

    if not ocr_items:
        return False, ""

    x_rad = int(0.11 * screen_w)
    y_rad = int(0.08 * screen_h)

    if tap_x is not None and tap_y is not None:
        for clean, raw, cx, cy in ocr_items:
            if abs(int(cx) - int(tap_x)) <= x_rad and abs(int(cy) - int(tap_y)) <= y_rad:
                combined = f"{clean} {raw}".strip()
                if _SAFE_NON_GEM_CONTEXT_PATTERN.search(combined):
                    continue
                if _PREMIUM_CURRENCY_PATTERN.search(combined):
                    return True, f"nearby_ocr_premium:{raw}"

        in_confirm = (
            int(0.30 * screen_w) <= int(tap_x) <= int(0.70 * screen_w)
            and int(0.45 * screen_h) <= int(tap_y) <= int(0.85 * screen_h)
        )
        if in_confirm:
            confirm_texts = [
                f"{clean} {raw}".strip()
                for clean, raw, cx, cy in ocr_items
                if int(0.25 * screen_w) <= int(cx) <= int(0.75 * screen_w)
                and int(0.25 * screen_h) <= int(cy) <= int(0.85 * screen_h)
            ]
            joined = " | ".join(confirm_texts)
            if _PREMIUM_CURRENCY_PATTERN.search(joined) and re.search(
                r"\b(confirm|buy|purchase|spend|speed\s*up|instant)\b", joined, re.IGNORECASE
            ):
                return True, "confirm_dialog_premium_currency"

    return False, ""


def detect_logged_out_screen(ocr_items: list[tuple[str, str, int, int]] | None) -> tuple[bool, str]:
    """Detects logged-out, session-expired, or disconnected-account modals from OCR."""
    if not ocr_items:
        return False, ""
    for clean, raw, _, _ in ocr_items:
        combined = f"{clean} {raw}".strip()
        m = _LOGGED_OUT_PATTERN.search(combined)
        if m:
            return True, f"{m.group(0)} ({raw})"
    return False, ""


class SafetyGuard:
    """Enforces hourly action cap, randomized human-like delays, and zero gem spending."""

    def __init__(
        self,
        hourly_action_cap: int = DEFAULT_HOURLY_ACTION_CAP,
        delay_enabled: bool = True,
        delay_min: float = DEFAULT_HUMAN_DELAY_MIN,
        delay_max: float = DEFAULT_HUMAN_DELAY_MAX,
        rng: random.Random | None = None,
    ):
        self.hourly_action_cap = max(1, int(hourly_action_cap))
        self.delay_enabled = bool(delay_enabled)
        self.delay_min = max(0.0, float(delay_min))
        self.delay_max = max(self.delay_min, float(delay_max))
        self._rng = rng or random.Random()
        self._action_timestamps: deque[float] = deque()

    def _prune(self, cur_now: float) -> None:
        cutoff = cur_now - 3600.0
        while self._action_timestamps and self._action_timestamps[0] < cutoff:
            self._action_timestamps.popleft()

    def actions_in_last_hour(self, now: float | None = None) -> int:
        cur_now = float(now if now is not None else time.time())
        self._prune(cur_now)
        return len(self._action_timestamps)

    def can_perform_action(self, now: float | None = None) -> tuple[bool, int, int]:
        count = self.actions_in_last_hour(now=now)
        return (count < self.hourly_action_cap), count, self.hourly_action_cap

    def record_action(self, now: float | None = None) -> bool:
        cur_now = float(now if now is not None else time.time())
        allowed, _, _ = self.can_perform_action(now=cur_now)
        if not allowed:
            return False
        self._action_timestamps.append(cur_now)
        return True

    def human_delay(
        self,
        min_s: float | None = None,
        max_s: float | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> float:
        if not self.delay_enabled:
            return 0.0
        lo = self.delay_min if min_s is None else max(0.0, float(min_s))
        hi = self.delay_max if max_s is None else max(lo, float(max_s))
        delay = round(self._rng.uniform(lo, hi), 3)
        if delay > 0:
            sleep_fn(delay)
        return delay

    @staticmethod
    def check_tap_safe(
        ocr_items: list[tuple[str, str, int, int]] | None,
        x: int | None = None,
        y: int | None = None,
        screen_w: int = 1920,
        screen_h: int = 1080,
        target_words: list[str] | tuple[str, ...] | None = None,
    ) -> tuple[bool, str]:
        blocked, reason = is_premium_currency_tap(
            ocr_items,
            tap_x=x,
            tap_y=y,
            screen_w=screen_w,
            screen_h=screen_h,
            target_words=target_words,
        )
        return (not blocked), reason


# --- 5. Alerts (Optional Telegram Bot & Discord Webhook) ---


def resolve_alert_credentials(config_path: str | None = None) -> dict[str, Any]:
    """Resolves Telegram & Discord alert config, preferring environment variables."""
    cfg = read_reliability_config(config_path)
    tg_token = (os.environ.get("IK_TELEGRAM_BOT_TOKEN") or cfg.get("telegram_bot_token") or "").strip()
    tg_chat = (os.environ.get("IK_TELEGRAM_CHAT_ID") or cfg.get("telegram_chat_id") or "").strip()
    dc_webhook = (os.environ.get("IK_DISCORD_WEBHOOK_URL") or cfg.get("discord_webhook_url") or "").strip()

    tg_enabled = bool(cfg.get("telegram_enabled", False) or (os.environ.get("IK_TELEGRAM_BOT_TOKEN") and tg_chat))
    dc_enabled = bool(cfg.get("discord_enabled", False) or os.environ.get("IK_DISCORD_WEBHOOK_URL"))

    return {
        "telegram_enabled": tg_enabled and bool(tg_token) and bool(tg_chat),
        "telegram_bot_token": tg_token,
        "telegram_chat_id": tg_chat,
        "discord_enabled": dc_enabled and bool(dc_webhook),
        "discord_webhook_url": dc_webhook,
        "telegram_token_from_env": bool(os.environ.get("IK_TELEGRAM_BOT_TOKEN")),
        "discord_webhook_from_env": bool(os.environ.get("IK_DISCORD_WEBHOOK_URL")),
    }


def _http_post_json(url: str, payload: dict[str, Any], timeout: float = 10.0) -> tuple[int, str]:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "User-Agent": "IK-Agent/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        status = int(getattr(resp, "status", 200))
        raw = resp.read().decode("utf-8", errors="replace")
        return status, raw


def send_telegram_alert(
    bot_token: str,
    chat_id: str,
    message: str,
    timeout: float = 10.0,
    post_fn: Callable[[str, dict[str, Any], float], tuple[int, str]] = _http_post_json,
) -> tuple[bool, str]:
    token = str(bot_token or "").strip()
    cid = str(chat_id or "").strip()
    if not token or not cid:
        return False, "telegram_missing_credentials"
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        status, _ = post_fn(url, {"chat_id": cid, "text": str(message)[:3800]}, timeout)
        return (200 <= status < 300), f"telegram_status_{status}"
    except Exception as exc:
        return False, f"telegram_error:{exc}"


def send_discord_alert(
    webhook_url: str,
    message: str,
    timeout: float = 10.0,
    post_fn: Callable[[str, dict[str, Any], float], tuple[int, str]] = _http_post_json,
) -> tuple[bool, str]:
    url = str(webhook_url or "").strip()
    if not url or not (url.startswith("https://") or url.startswith("http://")):
        return False, "discord_invalid_webhook_url"
    try:
        status, _ = post_fn(url, {"content": str(message)[:1900]}, timeout)
        return (200 <= status < 300), f"discord_status_{status}"
    except Exception as exc:
        return False, f"discord_error:{exc}"


class AlertManager:
    """Dispatches deduplicated alerts to optional Telegram/Discord channels."""

    def __init__(
        self,
        config_path: str | None = None,
        cooldown_seconds: float = 300.0,
        post_fn: Callable[[str, dict[str, Any], float], tuple[int, str]] = _http_post_json,
    ):
        self.config_path = config_path
        self.cooldown_seconds = max(0.0, float(cooldown_seconds))
        self.post_fn = post_fn
        self._last_sent_at: dict[str, float] = {}
        self.sent_history: list[dict[str, Any]] = []

    def send_alert(
        self,
        event_key: str,
        title: str,
        details: str = "",
        force: bool = False,
        now: float | None = None,
    ) -> dict[str, Any]:
        cur_now = float(now if now is not None else time.time())
        prev = self._last_sent_at.get(event_key)
        if not force and prev is not None and (cur_now - prev) < self.cooldown_seconds:
            return {"sent": False, "reason": "cooldown_suppressed", "channels": {}}

        creds = resolve_alert_credentials(self.config_path)
        text = f"[IK-Agent ALERT: {title}] {details}".strip()
        channels: dict[str, str] = {}
        any_ok = False

        if creds["telegram_enabled"]:
            ok_tg, msg_tg = send_telegram_alert(
                creds["telegram_bot_token"],
                creds["telegram_chat_id"],
                text,
                post_fn=self.post_fn,
            )
            channels["telegram"] = msg_tg
            any_ok = any_ok or ok_tg

        if creds["discord_enabled"]:
            ok_dc, msg_dc = send_discord_alert(
                creds["discord_webhook_url"],
                text,
                post_fn=self.post_fn,
            )
            channels["discord"] = msg_dc
            any_ok = any_ok or ok_dc

        self._last_sent_at[event_key] = cur_now
        self.sent_history.append(
            {
                "timestamp": cur_now,
                "event_key": event_key,
                "title": title,
                "details": details,
                "channels": channels,
                "delivered": any_ok,
            }
        )
        if any_ok:
            _logger.warning(f"[ALERT SENT] {event_key}: {title} ({channels})")
        elif channels:
            _logger.warning(f"[ALERT FAILED] {event_key}: {title} ({channels})")
        else:
            _logger.debug(f"[ALERT NO CHANNEL] {event_key}: {title}")

        return {
            "sent": any_ok,
            "reason": "sent" if any_ok else ("no_channels_configured" if not channels else "delivery_failed"),
            "channels": channels,
            "message": text,
        }


# --- 6. 'Stop on Repeated Failure' Circuit Breaker ---


@dataclass
class CircuitBreaker:
    """Stops the bot and raises an alert after N failed recoveries instead of looping."""

    enabled: bool = True
    max_failed_recoveries: int = DEFAULT_MAX_FAILED_RECOVERIES
    failed_recoveries: int = 0
    consecutive_recoveries: int = 0
    tripped: bool = False

    def record_healthy_cycle(self) -> None:
        self.failed_recoveries = 0
        self.consecutive_recoveries = 0
        self.tripped = False

    def record_recovery(self, recovered: bool) -> dict[str, Any]:
        self.consecutive_recoveries += 1
        if recovered:
            self.failed_recoveries = 0
        else:
            self.failed_recoveries += 1

        if self.enabled and self.failed_recoveries >= max(1, int(self.max_failed_recoveries)):
            self.tripped = True

        return {
            "tripped": self.tripped,
            "failed_recoveries": self.failed_recoveries,
            "consecutive_recoveries": self.consecutive_recoveries,
            "consecutive_3_alert": self.consecutive_recoveries >= 3,
        }
