import collections
import json
import os
from pathlib import Path
import re
import runpy
import stat
import subprocess
import sys
import threading
import time
import urllib.request
from typing import Any, Callable

try:
    import tkinter as tk
    from tkinter import font as tkfont, messagebox, ttk
except ImportError:  # Allows pure-logic tests in headless environments without Tk
    tk = None  # type: ignore[assignment]
    tkfont = None  # type: ignore[assignment]
    messagebox = None  # type: ignore[assignment]
    ttk = None  # type: ignore[assignment]


def _resolve_base_dir() -> str:
    """Resolves bundled read-only resource root (sys._MEIPASS when frozen, repo root otherwise)."""
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(sys.executable)))
    return os.path.dirname(os.path.abspath(__file__))


def _resolve_install_dir() -> str:
    """Resolves directory containing app.py or the frozen IK-Agent.exe executable."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def _resolve_data_dir() -> str:
    """Resolves writable user data directory (%APPDATA%\\IK-Agent when frozen, repo root otherwise)."""
    if getattr(sys, "frozen", False):
        if os.name == "nt":
            root = os.environ.get("APPDATA") or os.path.expanduser("~")
            data_dir = os.path.join(root, "IK-Agent")
        else:
            data_dir = os.path.join(os.path.expanduser("~"), ".ik-agent")
        os.makedirs(data_dir, exist_ok=True)
        return data_dir
    return os.path.dirname(os.path.abspath(__file__))


SUPPORTED_PYTHON_MIN = (3, 10)
SUPPORTED_PYTHON_MAX = (3, 12)

BASE_DIR = _resolve_base_dir()
INSTALL_DIR = _resolve_install_dir()
DATA_DIR = _resolve_data_dir()
ASSETS_DIR = os.path.join(BASE_DIR, "assets")
ICON_ICO = os.path.join(ASSETS_DIR, "ik_agent.ico")
ICON_PNG = os.path.join(ASSETS_DIR, "ik_agent.png")
ICON_HEADER_PNG = os.path.join(ASSETS_DIR, "ik_agent_sm.png")
LAUNCHER_CONFIG = os.path.join(DATA_DIR, "launcher_config.json")
VENV_DIR = os.path.join(INSTALL_DIR, "venv")
VENV_PYTHON = (
    os.path.join(VENV_DIR, "Scripts", "python.exe")
    if os.name == "nt"
    else os.path.join(VENV_DIR, "bin", "python")
)
VENV_PYTHONW = (
    os.path.join(VENV_DIR, "Scripts", "pythonw.exe")
    if os.name == "nt"
    else VENV_PYTHON
)
REQ_FILE = (
    os.path.join(BASE_DIR, "requirements.txt")
    if os.path.exists(os.path.join(BASE_DIR, "requirements.txt"))
    else os.path.join(BASE_DIR, "config", "requirements.txt")
)
BOT_SCRIPT = os.path.join(BASE_DIR, "bot.py")
TEACH_SCRIPT = os.path.join(BASE_DIR, "teach_agent.py")
LEARN_VIDEO_SCRIPT = os.path.join(BASE_DIR, "learn_from_video.py")
TEST_AGENT_SCRIPT = os.path.join(BASE_DIR, "test_agent.py")
IK_LOG = os.path.join(DATA_DIR, "ik_agent.log")
TEACH_LOG = os.path.join(DATA_DIR, "teach_agent.log")
BRAIN_FILE_PATH = os.path.join(DATA_DIR, "agent_brain.json")

MAX_LOG_LINES = 2000
POLL_INTERVAL_MS = 1500
BRAIN_POLL_EVERY_TICKS = 2  # Refresh brain via lock every ~3s (or immediately on mtime change)

# Refined dark obsidian palette aligned with IK-Agent control panel
THEME = {
    "bg_canvas": "#111319",
    "bg_header": "#181C25",
    "bg_surface": "#161A23",
    "bg_recessed": "#0B0D13",
    "bg_input": "#1D2230",
    "bg_hover": "#232A3B",
    "bg_selected": "#1E3150",
    "border": "#232938",
    "border_strong": "#333D52",
    "text_primary": "#F8FAFC",
    "text_secondary": "#CBD5E1",
    "text_muted": "#7C8BA1",
    # High-craft button palette
    "green": "#16A34A",
    "green_hover": "#1BB855",
    "green_press": "#12853C",
    "green_border": "#22C55E",
    "red": "#DC2626",
    "red_hover": "#EF4444",
    "red_press": "#B91C1C",
    "red_border": "#F87171",
    "blue": "#2563EB",
    "blue_hover": "#3B82F6",
    "blue_press": "#1D4ED8",
    "blue_border": "#60A5FA",
    "sky": "#0284C7",
    "sky_hover": "#0EA5E9",
    "sky_press": "#0369A1",
    "sky_border": "#38BDF8",
    "slate": "#283244",
    "slate_hover": "#334155",
    "slate_press": "#1E293B",
    "slate_border": "#475569",
    "disabled_bg": "#1A1F2B",
    "disabled_border": "#262D3D",
    "disabled_fg": "#556278",
    # Semantic badge tones
    "success": "#22C55E",
    "success_soft": "#11291D",
    "warning": "#F59E0B",
    "warning_soft": "#2B2213",
    "danger": "#EF4444",
    "danger_soft": "#2C161A",
    "accent": "#3B82F6",
}

STAT_DEFINITIONS = [
    ("cycles", "Cycles"),
    ("upgrades_started", "Upgrades"),
    ("troops_trained", "Troops"),
    ("research_started", "Research"),
    ("healing_cycles", "Heals"),
    ("resources_farmed", "Farmed"),
    ("gnomes_hunted", "Gnomes"),
]

BUILDING_FIXED_ORDER = [
    "Castle",
    "Wall",
    "Academy",
    "Spearmen Barracks",
    "Cavalry Barracks",
    "Bowmen Barracks",
    "Shieldmen Barracks",
    "Hospital",
    "Training Ground",
    "Dragon Cave",
    "Warehouse",
    "Farm",
    "Sawmill",
    "Quarry",
    "Iron Mine",
]

TASK_FIXED_ORDER = [
    "Alliance Help",
    "Collect Troops",
    "Train Troops",
    "Academy Research",
    "Heal Wounded",
    "Resource Gathering",
    "Gnome Hunting",
]

# Catalog of Ollama Vision Eyes models (none come pre-downloaded by default)
VISION_MODELS: list[dict[str, str]] = [
    {"id": "moondream", "name": "Moondream", "ram": "4GB RAM", "size": "1.7 GB"},
    {"id": "qwen2.5vl:3b", "name": "Qwen2.5-VL 3B", "ram": "8GB RAM", "size": "3.2 GB"},
    {"id": "llava:7b", "name": "LLaVA 7B", "ram": "8GB RAM", "size": "4.7 GB"},
    {"id": "minicpm-v", "name": "MiniCPM-V", "ram": "8GB RAM", "size": "5.5 GB"},
    {"id": "qwen2.5vl:7b", "name": "Qwen2.5-VL 7B", "ram": "16GB RAM", "size": "6.0 GB"},
    {"id": "llama3.2-vision:11b", "name": "Llama 3.2 Vision", "ram": "16GB RAM", "size": "7.9 GB"},
    {"id": "gemma3:12b", "name": "Gemma 3 Vision", "ram": "16GB RAM", "size": "8.1 GB"},
    {"id": "llava:13b", "name": "LLaVA 13B", "ram": "16GB RAM", "size": "8.0 GB"},
    {"id": "qwen2.5vl:32b", "name": "Qwen2.5-VL 32B", "ram": "32GB RAM", "size": "21.0 GB"},
]


def get_vision_model_spec(model_id: str) -> dict[str, str]:
    clean = sanitize_vision_model(model_id)
    for spec in VISION_MODELS:
        if spec["id"] == clean:
            return spec
    return {"id": clean, "name": clean, "ram": "8GB RAM", "size": "Custom"}


def format_vision_model_label(spec: dict[str, str]) -> str:
    return f"{spec['name']} - {spec['ram']}"


TIMESTAMP_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})\s+(.*)$")


def _no_window_flags() -> int:
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def is_frozen_bundle() -> bool:
    """Returns True when running inside a packaged PyInstaller executable."""
    return bool(getattr(sys, "frozen", False))


def check_python_version(version_info: tuple[int, ...] | None = None) -> tuple[bool, str]:
    """Validates Python 3.10 - 3.12 (rejects < 3.10 and 3.13+)."""
    ver_tuple = tuple(version_info or sys.version_info)
    major_minor = ver_tuple[:2]
    if SUPPORTED_PYTHON_MIN <= major_minor <= SUPPORTED_PYTHON_MAX:
        return True, ""
    ver_str = ".".join(str(x) for x in ver_tuple[:3])
    return (
        False,
        f"Unsupported Python {ver_str}. IK-Agent supports Python 3.10 - 3.12 only "
        "(Python 3.13+ is rejected because pinned numpy/onnxruntime dependencies require <= 3.12).",
    )


def _runtime_deps_available() -> bool:
    """Returns True when core runtime packages are already available in the current interpreter."""
    import importlib.util

    return all(
        importlib.util.find_spec(mod) is not None
        for mod in ("cv2", "numpy", "ppadb", "rapidocr_onnxruntime", "psutil")
    )


def reexec_with_venv_if_needed() -> bool:
    """Re-launches app.py inside local venv when invoked from an external Python (e.g. system 3.14)."""
    if is_frozen_bundle() or os.environ.get("IK_AGENT_VENV_REEXEC") == "1":
        return False
    if not os.path.exists(VENV_PYTHON):
        return False

    cur_exe = os.path.normcase(os.path.abspath(sys.executable))
    venv_exes = {
        os.path.normcase(os.path.abspath(VENV_PYTHON)),
        os.path.normcase(os.path.abspath(VENV_PYTHONW)),
    }
    if cur_exe in venv_exes:
        return False

    probe_code = (
        "import importlib.util, sys; "
        "ok = (3, 10) <= sys.version_info[:2] <= (3, 12) or "
        "all(importlib.util.find_spec(m) is not None "
        "for m in ('cv2', 'numpy', 'ppadb', 'rapidocr_onnxruntime', 'psutil')); "
        "sys.exit(0 if ok else 1)"
    )
    try:
        probe = subprocess.run(
            [VENV_PYTHON, "-c", probe_code],
            capture_output=True,
            creationflags=_no_window_flags(),
        )
    except OSError:
        return False
    if probe.returncode != 0:
        return False

    target_py = (
        VENV_PYTHONW
        if os.path.basename(cur_exe) == "pythonw.exe" and os.path.exists(VENV_PYTHONW)
        else VENV_PYTHON
    )
    env = os.environ.copy()
    env["IK_AGENT_VENV_REEXEC"] = "1"
    try:
        res = subprocess.run([target_py, os.path.abspath(__file__), *sys.argv[1:]], env=env)
    except OSError:
        return False
    sys.exit(res.returncode)


def enforce_supported_python_version() -> None:
    """Exits with a clear error if unsupported Python is used without pre-installed runtime deps."""
    ok, msg = check_python_version()
    if ok:
        return
    if _runtime_deps_available():
        print(
            f"[WARNING] {msg} Continuing because runtime packages are already installed.",
            file=sys.stderr,
        )
        return
    print(f"[ERROR] {msg}", file=sys.stderr)
    if tk is not None and messagebox is not None:
        try:
            err_root = tk.Tk()
            err_root.withdraw()
            messagebox.showerror("Unsupported Python Version — IK-Agent", msg)
            err_root.destroy()
        except Exception:
            pass
    sys.exit(1)


def ensure_environment_ready(status_callback=None) -> str:
    """Ensures venv and dependencies exist so a new user can just click Run."""
    if is_frozen_bundle():
        if status_callback:
            status_callback("Standalone desktop runtime verified (bundled dependencies ready).")
        return sys.executable

    if not os.path.exists(VENV_PYTHON):
        if status_callback:
            status_callback("First-time setup: Creating virtual environment...")
        subprocess.run([sys.executable, "-m", "venv", VENV_DIR], check=True)

    check = subprocess.run(
        [VENV_PYTHON, "-c", "import cv2, numpy, ppadb, rapidocr_onnxruntime, psutil"],
        capture_output=True,
    )
    if check.returncode != 0 and os.path.exists(REQ_FILE):
        if status_callback:
            status_callback("First-time setup: Installing required packages (1-2 mins)...")
        subprocess.run([VENV_PYTHON, "-m", "pip", "install", "-r", REQ_FILE], check=True)

    return VENV_PYTHON


def find_bluestacks_adb() -> str | None:
    """Finds HD-Adb.exe via Windows Registry (BlueStacks 5 / MSI App Player) or common drives."""
    if os.name == "nt":
        try:
            import winreg

            hives = (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER)
            reg_keys = (
                r"SOFTWARE\BlueStacks_nxt",
                r"SOFTWARE\WOW6432Node\BlueStacks_nxt",
                r"SOFTWARE\BlueStacks_msi5",
                r"SOFTWARE\WOW6432Node\BlueStacks_msi5",
                r"SOFTWARE\BlueStacks_nxt_cn",
            )
            for hive in hives:
                for key_path in reg_keys:
                    try:
                        with winreg.OpenKey(hive, key_path) as key:
                            install_dir, _ = winreg.QueryValueEx(key, "InstallDir")
                            candidate = os.path.join(str(install_dir), "HD-Adb.exe")
                            if os.path.exists(candidate):
                                return candidate
                    except OSError:
                        continue
        except Exception:
            pass

        for drive in ("C:", "D:", "E:", "F:", "G:"):
            for sub in (
                r"\Program Files\BlueStacks_nxt\HD-Adb.exe",
                r"\Program Files (x86)\BlueStacks_nxt\HD-Adb.exe",
                r"\Program Files\BlueStacks_msi5\HD-Adb.exe",
                r"\Program Files (x86)\BlueStacks_msi5\HD-Adb.exe",
            ):
                candidate = drive + sub
                if os.path.exists(candidate):
                    return candidate
    return "adb"


def try_auto_connect_adb(adb_port: str = "5555") -> str:
    """Connects BlueStacks ADB automatically via Registry/drive lookup or existing daemon."""
    adb_port, _ = sanitize_adb_port(adb_port)
    adb_bin = find_bluestacks_adb()
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    if adb_bin:
        try:
            res = subprocess.run(
                [adb_bin, "connect", f"127.0.0.1:{adb_port}"],
                capture_output=True,
                text=True,
                timeout=12,
                creationflags=flags,
            )
            out = (res.stdout + res.stderr).strip()
            if out:
                return out
        except Exception:
            pass

    # Verify if existing ADB daemon on port 5037 already sees the BlueStacks device
    try:
        from ppadb.client import Client as AdbClient

        devs = AdbClient(host="127.0.0.1", port=5037).devices()
        if devs:
            return f"Connected to {devs[0].serial} via active ADB daemon (port 5037)."
    except Exception:
        pass

    return "No active ADB device detected yet — make sure BlueStacks is open with ADB enabled."


# --- Pure Helper Functions (Lock-Safe Brain Access, Validation & Formatting) ---


def sanitize_adb_port(raw_port: str | None, default: str = "5555") -> tuple[str, bool]:
    """Validates an ADB TCP port (1..65535). Returns (safe_port, is_valid)."""
    cleaned = (raw_port or "").strip()
    if cleaned.isdigit():
        port_num = int(cleaned)
        if 1 <= port_num <= 65535:
            return str(port_num), True
    return default, False


def sanitize_vision_model(raw_model: str | None, default: str = "moondream") -> str:
    """Sanitizes Ollama model name and prevents CLI flag injection."""
    cleaned = (raw_model or "").strip()
    if not cleaned or cleaned.startswith("-"):
        return default
    if not re.fullmatch(r"[A-Za-z0-9._:/-]{1,64}", cleaned):
        return default
    return cleaned


def build_bot_command(
    py_exe: str,
    use_vision: bool,
    vision_model: str,
    reset_first: bool = False,
    frozen: bool | None = None,
    debug: bool = False,
) -> list[str]:
    """Constructs the exact bot.py subprocess command line (source or standalone .exe)."""
    use_frozen = is_frozen_bundle() if frozen is None else frozen
    cmd = [py_exe, "--worker-bot"] if use_frozen else [py_exe, BOT_SCRIPT]
    if reset_first:
        cmd.append("--reset-brain")
    if use_vision:
        cmd.extend(["--vision-model", sanitize_vision_model(vision_model)])
    else:
        cmd.append("--no-vision")
    if debug:
        cmd.append("--debug")
    return cmd


def build_learner_command(py_exe: str, frozen: bool | None = None) -> list[str]:
    """Constructs the exact teach_agent.py subprocess command line (source or standalone .exe)."""
    use_frozen = is_frozen_bundle() if frozen is None else frozen
    return [py_exe, "--worker-learner"] if use_frozen else [py_exe, TEACH_SCRIPT]


def build_reset_brain_command(py_exe: str, frozen: bool | None = None) -> list[str]:
    """Constructs the brain reset subprocess command line (source or standalone .exe)."""
    use_frozen = is_frozen_bundle() if frozen is None else frozen
    if use_frozen:
        return [py_exe, "--worker-reset-brain"]
    return [py_exe, "-c", "from brain_lock import reset_brain; reset_brain()"]


def load_brain_safe() -> dict[str, Any] | None:
    """
    Reads agent_brain.json exclusively through brain_lock.load_brain() so
    cross-process file locks are always respected. Never opens agent_brain.json directly.
    """
    if BASE_DIR not in sys.path:
        sys.path.insert(0, BASE_DIR)

    if is_frozen_bundle() or os.path.abspath(os.getcwd()) == os.path.abspath(DATA_DIR):
        prev_cwd = os.getcwd()
        try:
            if os.path.isdir(DATA_DIR):
                os.chdir(DATA_DIR)
            import brain_lock as _brain_lock  # type: ignore

            data = _brain_lock.load_brain()
            return data if isinstance(data, dict) else None
        except ImportError:
            pass
        except Exception:
            return None
        finally:
            try:
                if os.getcwd() != prev_cwd and os.path.isdir(prev_cwd):
                    os.chdir(prev_cwd)
            except OSError:
                pass

    py_exe = VENV_PYTHON if os.path.exists(VENV_PYTHON) else None
    if not py_exe:
        return None

    flags = _no_window_flags()
    try:
        res = subprocess.run(
            [
                py_exe,
                "-c",
                "import json; from brain_lock import load_brain; print(json.dumps(load_brain()))",
            ],
            cwd=DATA_DIR,
            capture_output=True,
            text=True,
            timeout=6,
            creationflags=flags,
        )
        if res.returncode == 0 and res.stdout.strip():
            last_line = res.stdout.strip().splitlines()[-1]
            data = json.loads(last_line)
            return data if isinstance(data, dict) else None
    except Exception:
        pass
    return None


def extract_stats(brain: dict[str, Any] | None) -> dict[str, int]:
    """Extracts all tracked numeric stat counters safely from a brain snapshot."""
    raw = (brain or {}).get("stats", {})
    if not isinstance(raw, dict):
        raw = {}
    out: dict[str, int] = {}
    for key, _ in STAT_DEFINITIONS:
        val = raw.get(key, 0)
        try:
            out[key] = max(0, int(val))
        except (TypeError, ValueError):
            out[key] = 0
    return out


def format_stats_line(stats: dict[str, int]) -> str:
    """Formats the compact single-row stats bar matching the desktop layout."""
    parts = [f"{label}: {stats.get(key, 0):,}" for key, label in STAT_DEFINITIONS]
    return "  |  ".join(parts)


def format_cooldown(expiry_ts: float | int | None, now: float | None = None) -> tuple[bool, str]:
    """Formats a building cooldown timestamp into (is_active, readable_label)."""
    if expiry_ts is None:
        return False, "Ready"
    current = time.time() if now is None else now
    remaining = int(float(expiry_ts) - current)
    if remaining <= 0:
        return False, "Ready"
    mins, secs = divmod(remaining, 60)
    if mins >= 60:
        hours, rem_mins = divmod(mins, 60)
        return True, f"Cooldown {hours}h {rem_mins:02d}m"
    if mins > 0:
        return True, f"Cooldown {mins}m {secs:02d}s"
    return True, f"Cooldown {secs}s"


def score_tier(score: float) -> tuple[str, str]:
    """Classifies a clamped Q-score in [-5.0, 10.0] into (label, treeview_tag)."""
    if score >= 8.0:
        return "High", "score_high"
    if score >= 4.5:
        return "Medium", "score_mid"
    if score >= 0.0:
        return "Low", "score_low"
    return "Penalized", "score_neg"


def score_bar(score: float, width: int = 8) -> str:
    """Renders a compact proportional bar for Q-scores in [-5.0, 10.0]."""
    clamped = max(-5.0, min(10.0, float(score)))
    ratio = (clamped + 5.0) / 15.0
    filled = max(0, min(width, round(ratio * width)))
    return ("█" * filled) + ("░" * (width - filled))


def format_timer_remaining(
    timer_entry: dict[str, Any] | None, now: float | None = None
) -> tuple[bool, str, int, str, int]:
    """Formats an active upgrade/task timer into (is_active, countdown, pct, eta_text, rem_sec)."""
    if not isinstance(timer_entry, dict):
        return False, "—", 0, "", 0
    try:
        ends_at = float(timer_entry.get("ends_at", 0.0))
        started_at = float(timer_entry.get("started_at", 0.0))
        duration = max(1, int(timer_entry.get("duration", max(1, int(ends_at - started_at)))))
    except (TypeError, ValueError):
        return False, "—", 0, "", 0

    current = time.time() if now is None else now
    remaining = int(ends_at - current)
    if remaining <= 0:
        return False, "—", 0, "", 0

    if remaining >= 86400:
        days, rem_d = divmod(remaining, 86400)
        hours, rem_h = divmod(rem_d, 3600)
        mins = rem_h // 60
        countdown = f"{days}d {hours:02d}:{mins:02d}"
    elif remaining >= 3600:
        hours, rem_h = divmod(remaining, 3600)
        mins, secs = divmod(rem_h, 60)
        countdown = f"{hours:02d}:{mins:02d}:{secs:02d}"
    else:
        mins, secs = divmod(remaining, 60)
        countdown = f"{mins}m {secs:02d}s" if mins > 0 else f"{secs}s"

    elapsed = max(0.0, float(duration) - float(remaining))
    pct = max(1, min(99, int(round((elapsed / float(duration)) * 100.0))))
    eta_text = f"Done {time.strftime('%H:%M', time.localtime(ends_at))}"
    return True, countdown, pct, eta_text, remaining


def progress_bar(pct: int, is_active: bool, width: int = 8) -> str:
    """Renders a compact completion progress bar + percentage for active timers."""
    if not is_active:
        return "—"
    clamped = max(0, min(100, int(pct)))
    filled = max(0, min(width, round((clamped / 100.0) * width)))
    return f"{'█' * filled}{'░' * (width - filled)} {clamped:>2d}%"


_NUMERIC_SUFFIX_RE = re.compile(r"^(.*?)-(\d+)$")


def _strip_numeric_suffix(name: str) -> str:
    text = str(name or "").strip()
    m = _NUMERIC_SUFFIX_RE.match(text)
    if m and m.group(1).strip():
        return m.group(1).strip()
    return text


def assign_unique_display_name(raw_name: str, used_names_lower: set[str]) -> str:
    """Guarantees a non-duplicate row name: keeps distinct names as-is, or appends -2, -3, ..."""
    stem = _strip_numeric_suffix(raw_name)
    if not stem:
        return ""
    if stem.lower() not in used_names_lower:
        used_names_lower.add(stem.lower())
        return stem
    idx = 2
    while f"{stem}-{idx}".lower() in used_names_lower:
        idx += 1
    unique_name = f"{stem}-{idx}"
    used_names_lower.add(unique_name.lower())
    return unique_name


def build_learned_rows(
    brain: dict[str, Any] | None,
    kind_filter: str | None = None,
    search: str = "",
    existing_names: list[str] | tuple[str, ...] | set[str] | None = None,
) -> list[dict[str, Any]]:
    """Returns deduplicated learned events with guaranteed unique names to append to Progress Log."""
    if not brain or not isinstance(brain.get("learned_events"), list):
        return []
    query = search.strip().lower()
    if existing_names is None:
        used_lower = {n.lower() for n in BUILDING_FIXED_ORDER} | {n.lower() for n in TASK_FIXED_ORDER}
    else:
        used_lower = {str(n).strip().lower() for n in existing_names if str(n).strip()}

    out: list[dict[str, Any]] = []
    dedup_index: dict[tuple[str, str], int] = {}

    for ev in brain["learned_events"]:
        if not isinstance(ev, dict):
            continue
        kind = str(ev.get("kind", "building")).lower()
        if kind_filter and kind != kind_filter:
            continue
        raw_name = str(ev.get("name", "")).strip()
        note = str(ev.get("note", "Learned")).strip()
        if not raw_name:
            continue
        try:
            ev_ts = float(ev.get("ts", 0.0))
        except (TypeError, ValueError):
            ev_ts = 0.0
        time_text = time.strftime("%H:%M", time.localtime(ev_ts)) if ev_ts > 0 else "Now"

        stem = _strip_numeric_suffix(raw_name)
        dedup_key = (stem.lower(), note.lower())
        if dedup_key in dedup_index:
            existing_row = out[dedup_index[dedup_key]]
            if ev_ts >= existing_row["ts"]:
                existing_row["ts"] = ev_ts
                existing_row["time_text"] = time_text
            continue

        unique_name = assign_unique_display_name(stem, used_lower)
        if query and query not in f"{unique_name} {note} learned".lower():
            continue
        dedup_index[dedup_key] = len(out)
        out.append(
            {
                "name": unique_name,
                "kind": kind,
                "note": note,
                "ts": ev_ts,
                "time_text": time_text,
                "is_learned": True,
            }
        )
    return out


def build_building_rows(
    brain: dict[str, Any] | None,
    search: str = "",
    sort_mode: str = "score_desc",
    now: float | None = None,
) -> list[dict[str, Any]]:
    """Helper for building priority analysis/testing; Progress Log UI uses fixed-order build_progress_rows()."""
    if not brain or not isinstance(brain.get("building_scores"), dict):
        return []

    current = time.time() if now is None else now
    cooldowns = brain.get("cooldowns", {}) if isinstance(brain.get("cooldowns"), dict) else {}
    prereqs = brain.get("prerequisites", {}) if isinstance(brain.get("prerequisites"), dict) else {}
    active_timers = brain.get("active_timers", {}) if isinstance(brain.get("active_timers"), dict) else {}

    all_items: list[tuple[str, float]] = []
    for name, raw_score in brain["building_scores"].items():
        try:
            all_items.append((str(name), round(float(raw_score), 2)))
        except (TypeError, ValueError):
            continue

    all_items.sort(key=lambda item: (-item[1], item[0].lower()))
    rank_lookup = {name: idx + 1 for idx, (name, _) in enumerate(all_items)}

    query = search.strip().lower()
    rows: list[dict[str, Any]] = []
    for name, score in all_items:
        b_prereqs = [str(p) for p in prereqs.get(name, []) if p]
        cd_active, cd_label = format_cooldown(cooldowns.get(name), now=current)
        t_active, t_text, t_pct, t_eta, t_rem = format_timer_remaining(
            active_timers.get(name), now=current
        )

        tier_label, tag = score_tier(score)
        if t_active:
            status_text = f"Upgrading · {t_eta}"
            row_tag = "upgrading"
        elif cd_active:
            status_text = cd_label
            row_tag = "cooldown"
        elif b_prereqs:
            status_text = f"Needs {', '.join(b_prereqs[:2])}" + ("…" if len(b_prereqs) > 2 else "")
            row_tag = tag
        else:
            status_text = "Ready"
            row_tag = tag

        if query:
            haystack = " ".join([name, status_text, cd_label, t_text, *b_prereqs]).lower()
            if query not in haystack:
                continue

        rows.append(
            {
                "rank": rank_lookup[name],
                "name": name,
                "score": score,
                "score_text": f"{score:>5.2f}",
                "bar": score_bar(score),
                "tier": tier_label,
                "tag": row_tag,
                "status_text": status_text,
                "cooldown_active": cd_active,
                "cooldown_label": cd_label,
                "prerequisites": b_prereqs,
                "timer_active": t_active,
                "timer_text": t_text,
                "timer_remaining_sec": t_rem,
                "progress_pct": t_pct,
                "progress_bar": progress_bar(t_pct, t_active),
                "eta_text": t_eta,
            }
        )

    if sort_mode == "timer_asc":
        rows.sort(
            key=lambda r: (
                0 if r["timer_active"] else 1,
                r["timer_remaining_sec"] if r["timer_active"] else 0,
                -r["score"],
                r["name"].lower(),
            )
        )
    elif sort_mode == "score_asc":
        rows.sort(key=lambda r: (r["score"], r["name"].lower()))
    elif sort_mode == "name_asc":
        rows.sort(key=lambda r: r["name"].lower())
    else:
        rows.sort(key=lambda r: (-r["score"], r["name"].lower()))

    return rows


def build_task_rows(
    brain: dict[str, Any] | None,
    search: str = "",
    sort_mode: str = "score_desc",
    now: float | None = None,
) -> list[dict[str, Any]]:
    """Builds sorted, filtered task priority rows from brain['task_scores']."""
    if not brain or not isinstance(brain.get("task_scores"), dict):
        return []

    current = time.time() if now is None else now
    active_timers = brain.get("active_timers", {}) if isinstance(brain.get("active_timers"), dict) else {}

    all_items: list[tuple[str, float]] = []
    for name, raw_score in brain["task_scores"].items():
        try:
            all_items.append((str(name), round(float(raw_score), 2)))
        except (TypeError, ValueError):
            continue

    all_items.sort(key=lambda item: (-item[1], item[0].lower()))
    rank_lookup = {name: idx + 1 for idx, (name, _) in enumerate(all_items)}

    query = search.strip().lower()
    rows: list[dict[str, Any]] = []
    for name, score in all_items:
        tier_label, tag = score_tier(score)
        t_active, t_text, t_pct, t_eta, t_rem = format_timer_remaining(
            active_timers.get(name), now=current
        )
        status_text = f"Active · {t_eta}" if t_active else tier_label
        row_tag = "upgrading" if t_active else tag
        if query and query not in f"{name} {status_text} {tier_label} {t_text}".lower():
            continue
        rows.append(
            {
                "rank": rank_lookup[name],
                "name": name,
                "score": score,
                "score_text": f"{score:>5.2f}",
                "bar": score_bar(score),
                "tier": tier_label,
                "tag": row_tag,
                "status_text": status_text,
                "timer_active": t_active,
                "timer_text": t_text,
                "timer_remaining_sec": t_rem,
                "progress_pct": t_pct,
                "progress_bar": progress_bar(t_pct, t_active),
                "eta_text": t_eta,
            }
        )

    if sort_mode == "timer_asc":
        rows.sort(
            key=lambda r: (
                0 if r["timer_active"] else 1,
                r["timer_remaining_sec"] if r["timer_active"] else 0,
                -r["score"],
                r["name"].lower(),
            )
        )
    elif sort_mode == "score_asc":
        rows.sort(key=lambda r: (r["score"], r["name"].lower()))
    elif sort_mode == "name_asc":
        rows.sort(key=lambda r: r["name"].lower())
    else:
        rows.sort(key=lambda r: (-r["score"], r["name"].lower()))

    return rows


def build_progress_rows(
    brain: dict[str, Any] | None,
    now: float | None = None,
) -> list[dict[str, Any]]:
    """
    Progress Log core table builder (see docs/PROGRESS_LOG_SPEC.md).

    Merges all 15 buildings and 7 tasks into one table with default active-first sorting:
    - Currently upgrading buildings and active tasks float to the top (soonest finishing first).
    - Remaining idle/cooldown/blocked buildings and tasks follow in canonical order
      (BUILDING_FIXED_ORDER + TASK_FIXED_ORDER).
    - Row numbers (#1, #2, #3, ...) are dynamically assigned from the top based on current order.
    """
    if not brain:
        return []

    current = time.time() if now is None else now
    b_scores = brain.get("building_scores", {}) if isinstance(brain.get("building_scores"), dict) else {}
    t_scores = brain.get("task_scores", {}) if isinstance(brain.get("task_scores"), dict) else {}
    cooldowns = brain.get("cooldowns", {}) if isinstance(brain.get("cooldowns"), dict) else {}
    prereqs = brain.get("prerequisites", {}) if isinstance(brain.get("prerequisites"), dict) else {}
    active_timers = brain.get("active_timers", {}) if isinstance(brain.get("active_timers"), dict) else {}

    building_names = [n for n in BUILDING_FIXED_ORDER if n in b_scores]
    for extra in b_scores:
        if extra not in building_names:
            building_names.append(str(extra))

    task_names = [n for n in TASK_FIXED_ORDER if n in t_scores]
    for extra in t_scores:
        if extra not in task_names:
            task_names.append(str(extra))

    rows: list[dict[str, Any]] = []
    base_idx = 0

    for name in building_names:
        base_idx += 1
        try:
            score = round(float(b_scores.get(name, 0.0)), 2)
        except (TypeError, ValueError):
            score = 0.0
        b_prereqs = [str(p) for p in prereqs.get(name, []) if p]
        cd_active, cd_label = format_cooldown(cooldowns.get(name), now=current)
        t_active, t_text, t_pct, t_eta, t_rem = format_timer_remaining(
            active_timers.get(name), now=current
        )
        tier_label, tag = score_tier(score)
        if t_active:
            status_text = f"Upgrading · {t_eta}"
            row_tag = "upgrading"
        elif cd_active:
            status_text = cd_label
            row_tag = "cooldown"
        elif b_prereqs:
            status_text = f"Needs {', '.join(b_prereqs[:2])}" + ("…" if len(b_prereqs) > 2 else "")
            row_tag = tag
        else:
            status_text = "Ready"
            row_tag = tag

        rows.append(
            {
                "rank": base_idx,
                "_base_order": base_idx,
                "kind": "building",
                "name": name,
                "score": score,
                "score_text": f"{score:>5.2f}",
                "bar": score_bar(score),
                "tier": tier_label,
                "tag": row_tag,
                "status_text": status_text,
                "cooldown_active": cd_active,
                "cooldown_label": cd_label,
                "prerequisites": b_prereqs,
                "timer_active": t_active,
                "timer_text": t_text,
                "timer_remaining_sec": t_rem,
                "progress_pct": t_pct,
                "progress_bar": progress_bar(t_pct, t_active),
                "eta_text": t_eta,
            }
        )

    for name in task_names:
        base_idx += 1
        try:
            score = round(float(t_scores.get(name, 0.0)), 2)
        except (TypeError, ValueError):
            score = 0.0
        tier_label, tag = score_tier(score)
        t_active, t_text, t_pct, t_eta, t_rem = format_timer_remaining(
            active_timers.get(name), now=current
        )
        status_text = f"Active · {t_eta}" if t_active else "Ready"
        row_tag = "upgrading" if t_active else tag

        rows.append(
            {
                "rank": base_idx,
                "_base_order": base_idx,
                "kind": "task",
                "name": name,
                "score": score,
                "score_text": f"{score:>5.2f}",
                "bar": score_bar(score),
                "tier": tier_label,
                "tag": row_tag,
                "status_text": status_text,
                "cooldown_active": False,
                "cooldown_label": "Ready",
                "prerequisites": [],
                "timer_active": t_active,
                "timer_text": t_text,
                "timer_remaining_sec": t_rem,
                "progress_pct": t_pct,
                "progress_bar": progress_bar(t_pct, t_active),
                "eta_text": t_eta,
            }
        )

    # Default sort: active/upgrading buildings & tasks first (soonest remaining first),
    # followed by remaining items in canonical order; dynamically re-number from #1.
    rows.sort(
        key=lambda r: (
            0 if r["timer_active"] else 1,
            r["timer_remaining_sec"] if r["timer_active"] else 0,
            r["_base_order"],
        )
    )
    for display_idx, row in enumerate(rows, start=1):
        row["rank"] = display_idx
        row.pop("_base_order", None)

    return rows


def classify_log_line(line: str) -> str:
    """Classifies a log line for semantic highlighting and level filtering."""
    upper = line.upper()
    if "[TESTER]" in upper:
        if "(FAIL)" in upper or "ISSUES DETECTED" in upper:
            return "error"
        if "(WARN)" in upper:
            return "warning"
        if "(PASS)" in upper or "ALL CHECKS PASSED" in upper:
            return "success"
        return "system"
    if any(tok in upper for tok in ("[ERROR]", "[CRITICAL]", "TRACEBACK", "EXCEPTION", "FAILED")):
        return "error"
    if any(tok in upper for tok in ("[WARNING]", "[WARN]", "COOLDOWN", "NO ACTIVE ADB")):
        return "warning"
    if any(
        tok in upper
        for tok in ("[LEARNED", "[UNLOCKED]", "[ADAPTIVE]", "[VISION", "[KNOWLEDGE]", "UPGRADE STARTED", "CONNECTED TO", "READY", "SUCCESS")
    ):
        return "success"
    if any(tok in upper for tok in ("[UI]", "[ADB]", "[SETUP]", "[DEBUG", "[DIAG]")):
        return "system"
    return "info"


def filter_log_lines(
    entries: list[tuple[str, str]] | collections.deque[tuple[str, str]],
    level_filter: str,
) -> list[tuple[str, str]]:
    """Filters buffered (text, level) log entries by active severity filter."""
    if level_filter == "all":
        return list(entries)
    if level_filter == "info":
        return [e for e in entries if e[1] in ("info", "success", "system")]
    return [e for e in entries if e[1] == level_filter]


def pick_fonts() -> tuple[str, str]:
    """Selects crisp native UI and monospace font families per platform."""
    if sys.platform.startswith("win"):
        return "Segoe UI", "Consolas"
    if sys.platform == "darwin":
        return "Helvetica Neue", "Menlo"
    return "DejaVu Sans", "DejaVu Sans Mono"


def _enable_windows_dpi_awareness() -> None:
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass


def load_launcher_config(config_path: str = LAUNCHER_CONFIG) -> dict[str, Any]:
    """Loads persisted desktop UI preferences (separate from agent_brain.json)."""
    defaults: dict[str, Any] = {
        "adb_port": "5555",
        "use_vision": True,
        "vision_model": "moondream",
        "autoscroll": True,
        "debug_mode": False,
        "knowledge_capture": True,
        "github_sync_enabled": False,
        "github_repo": "Noor-Junior45/InfinityKingdom_agents",
        "github_branch": "knowledge",
        "github_token": "",
    }
    try:
        path = Path(config_path)
        if not path.exists():
            return defaults
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return defaults
        port, _ = sanitize_adb_port(str(raw.get("adb_port", "5555")))
        return {
            "adb_port": port,
            "use_vision": bool(raw.get("use_vision", True)),
            "vision_model": sanitize_vision_model(str(raw.get("vision_model", "moondream"))),
            "autoscroll": bool(raw.get("autoscroll", True)),
            "debug_mode": bool(raw.get("debug_mode", False)),
            "knowledge_capture": bool(raw.get("knowledge_capture", True)),
            "github_sync_enabled": bool(raw.get("github_sync_enabled", False)),
            "github_repo": str(raw.get("github_repo") or "Noor-Junior45/InfinityKingdom_agents").strip(),
            "github_branch": str(raw.get("github_branch") or "knowledge").strip(),
            "github_token": str(raw.get("github_token") or "").strip(),
        }
    except Exception:
        return defaults


def save_launcher_config(prefs: dict[str, Any], config_path: str = LAUNCHER_CONFIG) -> bool:
    """Persists UI preferences atomically to launcher_config.json."""
    try:
        port, _ = sanitize_adb_port(str(prefs.get("adb_port", "5555")))
        payload = {
            "adb_port": port,
            "use_vision": bool(prefs.get("use_vision", True)),
            "vision_model": sanitize_vision_model(str(prefs.get("vision_model", "moondream"))),
            "autoscroll": bool(prefs.get("autoscroll", True)),
            "debug_mode": bool(prefs.get("debug_mode", False)),
            "knowledge_capture": bool(prefs.get("knowledge_capture", True)),
            "github_sync_enabled": bool(prefs.get("github_sync_enabled", False)),
            "github_repo": str(prefs.get("github_repo") or "Noor-Junior45/InfinityKingdom_agents").strip(),
            "github_branch": str(prefs.get("github_branch") or "knowledge").strip(),
            "github_token": str(prefs.get("github_token") or "").strip(),
        }
        cfg_parent = Path(config_path).parent
        cfg_parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(f"{config_path}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(str(tmp), config_path)
        return True
    except Exception:
        return False


OLLAMA_LATEST_ALIASES: dict[str, str] = {
    "llava:latest": "llava:7b",
    "llama3.2-vision:latest": "llama3.2-vision:11b",
    "qwen2.5vl:latest": "qwen2.5vl:7b",
    "gemma3:latest": "gemma3:12b",
}


def match_installed_vision_models(raw_names: list[str] | tuple[str, ...]) -> set[str]:
    """Maps Ollama tag names from /api/tags to canonical VISION_MODELS IDs."""
    matched: set[str] = set()
    for raw in raw_names:
        low = str(raw or "").strip().lower()
        if not low:
            continue
        if low in OLLAMA_LATEST_ALIASES:
            matched.add(OLLAMA_LATEST_ALIASES[low])
        for spec in VISION_MODELS:
            mid = spec["id"]
            mid_low = mid.lower()
            if low == mid_low:
                matched.add(mid)
            elif ":" not in mid_low and low.startswith(f"{mid_low}:"):
                matched.add(mid)
            elif ":" in mid_low and low.startswith(f"{mid_low}-"):
                matched.add(mid)
    return matched


def inspect_ollama_vision_state(timeout: float = 1.5) -> dict[str, Any]:
    """Probes local Ollama daemon and returns online status + installed vision models."""
    try:
        req = urllib.request.Request("http://127.0.0.1:11434/api/tags", method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        raw_models = [str(m.get("name", "")) for m in data.get("models", []) if isinstance(m, dict)]
        installed = match_installed_vision_models(raw_models)
        return {"online": True, "installed_models": installed, "raw_models": raw_models}
    except Exception:
        return {"online": False, "installed_models": set(), "raw_models": []}


def check_ollama_status(model: str = "moondream", timeout: float = 1.5) -> tuple[bool, str]:
    """Checks if local Ollama server is running and whether the chosen vision model exists."""
    target_model = sanitize_vision_model(model)
    state = inspect_ollama_vision_state(timeout=timeout)
    if not state["online"]:
        return False, "Ollama not detected on port 11434 (optional — disable Vision to use OCR only)"
    models = state["raw_models"]
    has_model = target_model in state["installed_models"] or any(
        m == target_model or m.startswith(f"{target_model}:") for m in models
    )
    if has_model:
        return True, f"Ollama online · '{target_model}' installed"
    return True, f"Ollama online · pull '{target_model}' with: ollama pull {target_model}"


def inspect_template_health(templates_dir: str | None = None) -> dict[str, Any]:
    """Audits bundled PNG templates for readability and 1920x1080 bounds."""
    t_dir = templates_dir or os.path.join(BASE_DIR, "templates")
    if not os.path.isdir(t_dir):
        return {"total": 0, "oversized": [], "unreadable": [], "missing_dir": True}

    oversized: list[str] = []
    unreadable: list[str] = []
    pngs = sorted(f for f in os.listdir(t_dir) if f.lower().endswith(".png"))
    try:
        import cv2  # type: ignore
    except Exception:
        cv2 = None

    for fname in pngs:
        fpath = os.path.join(t_dir, fname)
        if cv2 is not None:
            img = cv2.imread(fpath, cv2.IMREAD_COLOR)
            if img is None:
                unreadable.append(fname)
                continue
            h, w = img.shape[:2]
            if w > 1920 or h > 1080:
                oversized.append(f"{fname} ({w}x{h})")
        elif os.path.getsize(fpath) <= 0:
            unreadable.append(fname)

    return {
        "total": len(pngs),
        "oversized": oversized,
        "unreadable": unreadable,
        "missing_dir": False,
    }


def run_system_diagnostics(adb_port: str = "5555", vision_model: str = "moondream") -> dict[str, Any]:
    """Runs an end-to-end readiness & health check across runtime, templates, ADB, Ollama, and state."""
    issues: list[str] = []
    lines: list[str] = []
    py_ver = ".".join(str(x) for x in sys.version_info[:3])
    mode_lbl = "Frozen (.exe)" if is_frozen_bundle() else f"Python {py_ver}"
    lines.append(f"[DIAG] Runtime: {mode_lbl} | Install: {INSTALL_DIR} | Data: {DATA_DIR}")

    tpl_info = inspect_template_health()
    if tpl_info["missing_dir"]:
        issues.append("templates/ directory missing")
        lines.append("[DIAG] Templates: MISSING directory")
    else:
        lines.append(f"[DIAG] Templates: {tpl_info['total']} PNGs checked")
        if tpl_info["oversized"]:
            msg = f"Oversized (>1920x1080): {', '.join(tpl_info['oversized'])}"
            issues.append(msg)
            lines.append(f"[WARNING] [DIAG] {msg}")
        if tpl_info["unreadable"]:
            msg = f"Unreadable templates: {', '.join(tpl_info['unreadable'])}"
            issues.append(msg)
            lines.append(f"[WARNING] [DIAG] {msg}")

    snap = load_brain_safe()
    if isinstance(snap, dict):
        tel = snap.get("telemetry", {}) if isinstance(snap.get("telemetry"), dict) else {}
        lines.append(
            "[DIAG] Brain OK: "
            f"{len(snap.get('building_scores', {}))} buildings, "
            f"{len(snap.get('task_scores', {}))} tasks, "
            f"{len(snap.get('active_timers', {}))} active timers, "
            f"{len(snap.get('learned_events', []))} learned events, "
            f"{len(snap.get('vision_memory', {}))} vision memories "
            f"(recalls={tel.get('vision_recalls', 0)}, miss_cycles={tel.get('template_miss_cycles', 0)})"
        )
    else:
        issues.append("Failed to load brain state via brain_lock")
        lines.append("[WARNING] [DIAG] Could not read brain state via brain_lock.")

    dbg_dir = os.path.join(DATA_DIR, "debug_captures")
    dbg_count = (
        len([f for f in os.listdir(dbg_dir) if f.endswith(".png")])
        if os.path.isdir(dbg_dir)
        else 0
    )
    lines.append(f"[DIAG] Debug snapshots stored: {dbg_count}")
    try:
        import knowledge_capture as _kc  # type: ignore

        k_stats = _kc.get_knowledge_stats()
        lines.append(
            f"[DIAG] Knowledge Base: {k_stats['total']} crop(s) ({k_stats['unsynced']} pending GitHub sync)"
        )
    except Exception:
        pass

    adb_msg = try_auto_connect_adb(adb_port)
    lines.append(f"[DIAG] ADB: {adb_msg.splitlines()[0] if adb_msg else 'No response'}")

    ollama_ok, ollama_msg = check_ollama_status(vision_model)
    lines.append(f"[DIAG] Ollama: {ollama_msg}")
    if not ollama_ok:
        issues.append("Ollama server not reachable (optional)")

    return {
        "issues": issues,
        "lines": lines,
        "template_health": tpl_info,
        "debug_captures": dbg_count,
    }


def create_desktop_shortcut(desktop_dir: str | None = None) -> tuple[bool, str]:
    """Creates a native desktop shortcut so the user can launch IK-Agent with one click."""
    desk = desktop_dir or os.path.join(os.path.expanduser("~"), "Desktop")
    if not os.path.isdir(desk):
        return False, f"Desktop folder not found at {desk}"

    try:
        if os.name == "nt":
            shortcut_path = os.path.join(desk, "IK-Agent.lnk")
            if getattr(sys, "frozen", False):
                target = sys.executable
            else:
                bat_path = os.path.join(BASE_DIR, "Launch_IK_Agent.bat")
                target = bat_path if os.path.exists(bat_path) else os.path.join(BASE_DIR, "app.py")

            icon_path = ICON_ICO if os.path.exists(ICON_ICO) else target
            ps_script = (
                "$ws = New-Object -ComObject WScript.Shell; "
                f"$sc = $ws.CreateShortcut('{shortcut_path.replace(chr(39), chr(39)*2)}'); "
                f"$sc.TargetPath = '{target.replace(chr(39), chr(39)*2)}'; "
                f"$sc.WorkingDirectory = '{INSTALL_DIR.replace(chr(39), chr(39)*2)}'; "
                f"$sc.IconLocation = '{icon_path.replace(chr(39), chr(39)*2)}'; "
                "$sc.Description = 'IK-Agent — Infinity Kingdom Control Panel'; "
                "$sc.Save()"
            )
            res = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
                capture_output=True,
                text=True,
                timeout=10,
                creationflags=_no_window_flags(),
            )
            if res.returncode == 0 and os.path.exists(shortcut_path):
                return True, f"Created Desktop shortcut: {shortcut_path}"
            err = (res.stderr or res.stdout).strip() or "PowerShell shortcut creation failed."
            return False, err

        if sys.platform == "darwin":
            cmd_path = Path(desk) / "IK-Agent.command"
            py_exe = VENV_PYTHON if os.path.exists(VENV_PYTHON) else "python3"
            script = f'#!/bin/bash\ncd "{BASE_DIR}"\n"{py_exe}" app.py &\n'
            cmd_path.write_text(script, encoding="utf-8")
            cmd_path.chmod(cmd_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            return True, f"Created Desktop launcher: {cmd_path}"

        desktop_entry = Path(desk) / "IK-Agent.desktop"
        py_exe = VENV_PYTHON if os.path.exists(VENV_PYTHON) else "python3"
        icon_line = f"Icon={ICON_PNG}\n" if os.path.exists(ICON_PNG) else ""
        content = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=IK-Agent\n"
            "Comment=Infinity Kingdom Control Panel\n"
            f'Exec="{py_exe}" "{os.path.join(BASE_DIR, "app.py")}"\n'
            f"Path={BASE_DIR}\n"
            f"{icon_line}"
            "Terminal=false\n"
            "Categories=Utility;\n"
        )
        desktop_entry.write_text(content, encoding="utf-8")
        desktop_entry.chmod(
            desktop_entry.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
        )
        return True, f"Created Desktop launcher: {desktop_entry}"
    except Exception as e:
        return False, f"Shortcut creation failed: {e}"


# --- High-Craft Custom Tkinter Widgets (DPI-Safe Rounded Buttons & Sliding Switch) ---


def _get_dpi_scale(root: Any) -> float:
    """Returns effective DPI scale factor (1.0 at 96 DPI, 1.25 at 120 DPI, 1.5 at 144 DPI)."""
    try:
        scaling = float(root.tk.call("tk", "scaling"))
        return max(1.0, min(2.25, scaling / (96.0 / 72.0)))
    except Exception:
        return 1.0


def _measure_text(font_spec: tuple[Any, ...], text: str, scale: float = 1.0) -> tuple[int, int]:
    """Measures real rendered pixel width & height of text under the active Tk DPI."""
    if tkfont is not None and tk is not None:
        try:
            f = tkfont.Font(font=font_spec)
            w = int(f.measure(text))
            h = int(f.metrics("linespace"))
            if w > 0 and h > 0:
                return w, h
        except Exception:
            pass
    size = int(font_spec[1]) if len(font_spec) >= 2 and isinstance(font_spec[1], (int, float)) else 9
    is_bold = len(font_spec) >= 3 and "bold" in str(font_spec[2]).lower()
    char_factor = 0.78 if is_bold else 0.70
    return max(24, int(len(text) * size * char_factor * scale)), max(14, int(size * 1.45 * scale))


def _pick_brand_font(fallback_ui: str) -> str:
    """Uses Baloo 2 / Baloo if installed on the OS; otherwise falls back cleanly."""
    if tkfont is not None:
        try:
            fams = {f.lower(): f for f in tkfont.families()}
            for candidate in ("baloo 2", "baloo", "baloo bhai 2", "fredoka"):
                if candidate in fams:
                    return fams[candidate]
        except Exception:
            pass
    return fallback_ui


def _draw_rounded_rect(
    canvas: Any,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    radius: float,
    **kwargs: Any,
) -> Any:
    """Draws a crisp smooth rounded rectangle on a Tkinter Canvas."""
    r = max(2.0, min(radius, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    pts = [
        x1 + r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, splinesteps=24, **kwargs)


class RoundedButton:
    """
    Modern rounded desktop button rendered on tk.Canvas with crisp borders,
    smooth hover/press states, DPI-safe automatic text measurement, and
    clean disabled styling.
    """

    def __init__(
        self,
        parent: Any,
        text: str,
        command: Callable[[], None],
        bg: str,
        hover_bg: str,
        press_bg: str,
        border_color: str,
        fg: str = "#FFFFFF",
        font: tuple[Any, ...] = ("Segoe UI", 9, "bold"),
        width: int = 0,
        height: int = 0,
        pad_x: int = 16,
        pad_y: int = 7,
        radius: int = 7,
        parent_bg: str = THEME["bg_canvas"],
        state: str = "normal",
        disabled_bg: str | None = None,
        disabled_border: str | None = None,
        disabled_fg: str | None = None,
        icon: str | None = None,
        icon_color: str | None = None,
    ):
        self._text = text
        self._command = command
        self._bg = bg
        self._hover_bg = hover_bg
        self._press_bg = press_bg
        self._border_color = border_color
        self._fg = fg
        self._disabled_bg = disabled_bg
        self._disabled_border = disabled_border
        self._disabled_fg = disabled_fg
        self._icon = icon
        self._icon_color = icon_color
        self._font = font
        self._min_width = width
        self._min_height = height
        self._pad_x = pad_x
        self._pad_y = pad_y
        self._radius = radius
        self._state = state
        self._hovered = False
        self._pressed = False
        self._width, self._height = self._compute_dimensions()

        self.widget = tk.Canvas(
            parent,
            width=self._width,
            height=self._height,
            bg=parent_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2" if state == "normal" else "arrow",
        )
        self.widget.bind("<Enter>", self._on_enter)
        self.widget.bind("<Leave>", self._on_leave)
        self.widget.bind("<ButtonPress-1>", self._on_press)
        self.widget.bind("<ButtonRelease-1>", self._on_release)
        self._redraw()

    def _compute_dimensions(self) -> tuple[int, int]:
        tw, th = _measure_text(self._font, self._text)
        icon_extra = 20 if self._icon else 0
        w = max(self._min_width, tw + icon_extra + self._pad_x * 2)
        h = max(self._min_height, th + self._pad_y * 2)
        return w, h

    def pack(self, **kwargs: Any) -> "RoundedButton":
        self.widget.pack(**kwargs)
        return self

    def grid(self, **kwargs: Any) -> "RoundedButton":
        self.widget.grid(**kwargs)
        return self

    def set_palette(
        self,
        bg: str,
        hover_bg: str,
        press_bg: str,
        border_color: str,
        fg: str | None = None,
    ) -> None:
        self._bg = bg
        self._hover_bg = hover_bg
        self._press_bg = press_bg
        self._border_color = border_color
        if fg is not None:
            self._fg = fg
        self._redraw()

    def configure(self, **kwargs: Any) -> None:
        text_changed = False
        if "text" in kwargs:
            self._text = str(kwargs["text"])
            text_changed = True
        if "state" in kwargs:
            self._state = str(kwargs["state"])
            self.widget.configure(cursor="hand2" if self._state == "normal" else "arrow")
        if "bg" in kwargs:
            self._bg = str(kwargs["bg"])
        if "fg" in kwargs:
            self._fg = str(kwargs["fg"])
        if text_changed:
            new_w, new_h = self._compute_dimensions()
            if new_w != self._width or new_h != self._height:
                self._width, self._height = new_w, new_h
                self.widget.configure(width=self._width, height=self._height)
        self._redraw()

    def cget(self, key: str) -> Any:
        if key == "state":
            return self._state
        if key == "text":
            return self._text
        return self.widget.cget(key)

    def _on_enter(self, _evt: Any = None) -> None:
        if self._state == "normal":
            self._hovered = True
            self._redraw()

    def _on_leave(self, _evt: Any = None) -> None:
        self._hovered = False
        self._pressed = False
        self._redraw()

    def _on_press(self, _evt: Any = None) -> None:
        if self._state == "normal":
            self._pressed = True
            self._redraw()

    def _on_release(self, evt: Any = None) -> None:
        was_pressed = self._pressed
        self._pressed = False
        self._redraw()
        if was_pressed and self._state == "normal":
            if evt is None or (0 <= evt.x <= self._width and 0 <= evt.y <= self._height):
                self._command()

    def _redraw(self) -> None:
        c = self.widget
        c.delete("all")
        if self._state != "normal":
            fill = self._disabled_bg or THEME["disabled_bg"]
            outline = self._disabled_border or THEME["disabled_border"]
            fg = self._disabled_fg or THEME["disabled_fg"]
        elif self._pressed:
            fill = self._press_bg
            outline = self._border_color
            fg = self._fg
        elif self._hovered:
            fill = self._hover_bg
            outline = self._border_color
            fg = self._fg
        else:
            fill = self._bg
            outline = self._border_color
            fg = self._fg

        _draw_rounded_rect(
            c,
            1,
            1,
            self._width - 2,
            self._height - 2,
            self._radius,
            fill=fill,
            outline=outline,
            width=1,
        )
        offset_y = 1 if self._pressed and self._state == "normal" else 0
        cy = (self._height / 2) + offset_y
        if self._icon == "trash":
            tw, _ = _measure_text(self._font, self._text)
            icon_w = 13
            gap = 7
            start_x = (self._width - (icon_w + gap + tw)) / 2
            ic = self._icon_color or fg
            if self._state != "normal":
                ic = fg
            if hasattr(c, "create_line"):
                # Crisp vector trash/delete icon matching preview.html SVG
                c.create_line(start_x + 1, cy - 3.5, start_x + 12, cy - 3.5, fill=ic, width=1.6)
                c.create_line(start_x + 4.5, cy - 3.5, start_x + 4.5, cy - 5.5, start_x + 8.5, cy - 5.5, start_x + 8.5, cy - 3.5, fill=ic, width=1.5)
                c.create_line(start_x + 2.5, cy - 3.5, start_x + 3.3, cy + 5.0, start_x + 9.7, cy + 5.0, start_x + 10.5, cy - 3.5, fill=ic, width=1.6)
                c.create_line(start_x + 5.2, cy - 1.0, start_x + 5.2, cy + 2.8, fill=ic, width=1.4)
                c.create_line(start_x + 7.8, cy - 1.0, start_x + 7.8, cy + 2.8, fill=ic, width=1.4)
            else:
                c.create_text(start_x + icon_w / 2, cy, text="🗑", fill=ic, font=self._font)
            c.create_text(
                start_x + icon_w + gap + tw / 2,
                cy,
                text=self._text,
                fill=fg,
                font=self._font,
            )
        else:
            c.create_text(
                self._width / 2,
                cy,
                text=self._text,
                fill=fg,
                font=self._font,
            )


class SlidingViewToggle:
    """
    Smooth animated sliding toggle switch for switching between
    'Live Logs' and 'Progress Log' via click or horizontal swipe drag.
    """

    def __init__(
        self,
        parent: Any,
        left_label: str,
        right_label: str,
        on_change: Callable[[str], None],
        font: tuple[Any, ...] = ("Segoe UI", 8, "bold"),
        width: int = 0,
        height: int = 0,
        pad_x: int = 16,
        pad_y: int = 6,
        parent_bg: str = THEME["bg_canvas"],
    ):
        self._left_label = left_label
        self._right_label = right_label
        self._on_change = on_change
        self._font = font
        lw, lh = _measure_text(font, left_label)
        rw, rh = _measure_text(font, right_label)
        half_w = max(lw, rw) + pad_x * 2
        self._width = max(width, int(half_w * 2 + 8))
        self._height = max(height, max(lh, rh) + pad_y * 2)
        self._active = "logs"
        self._thumb_pos = 0.0  # 0.0 = left (logs), 1.0 = right (priority)
        self._drag_start_x: float | None = None
        self._anim_job: Any = None

        self.widget = tk.Canvas(
            parent,
            width=self._width,
            height=self._height,
            bg=parent_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.widget.bind("<ButtonPress-1>", self._on_press)
        self.widget.bind("<B1-Motion>", self._on_drag)
        self.widget.bind("<ButtonRelease-1>", self._on_release)
        self._redraw()

    def pack(self, **kwargs: Any) -> "SlidingViewToggle":
        self.widget.pack(**kwargs)
        return self

    def set_active(self, target: str, notify: bool = False) -> None:
        if target not in ("logs", "priority"):
            return
        self._active = target
        self._animate_to(0.0 if target == "logs" else 1.0)
        if notify:
            self._on_change(target)

    def _on_press(self, evt: Any) -> None:
        self._drag_start_x = float(evt.x)

    def _on_drag(self, evt: Any) -> None:
        if self._drag_start_x is None:
            return
        pad = 3.0
        half = (self._width - pad * 2) / 2.0
        pos = max(0.0, min(1.0, (float(evt.x) - half / 2.0) / max(1.0, half)))
        self._thumb_pos = pos
        self._redraw()

    def _on_release(self, evt: Any) -> None:
        start_x = self._drag_start_x
        self._drag_start_x = None
        if start_x is not None and abs(float(evt.x) - start_x) > 18:
            target = "priority" if float(evt.x) > start_x else "logs"
        else:
            target = "logs" if float(evt.x) < (self._width / 2.0) else "priority"
        changed = target != self._active
        self._active = target
        self._animate_to(0.0 if target == "logs" else 1.0)
        if changed:
            self._on_change(target)

    def _animate_to(self, target_pos: float) -> None:
        if self._anim_job is not None:
            try:
                self.widget.after_cancel(self._anim_job)
            except Exception:
                pass
            self._anim_job = None

        def step() -> None:
            diff = target_pos - self._thumb_pos
            if abs(diff) <= 0.04:
                self._thumb_pos = target_pos
                self._anim_job = None
                self._redraw()
                return
            self._thumb_pos += diff * 0.35
            self._redraw()
            try:
                self._anim_job = self.widget.after(14, step)
            except Exception:
                self._anim_job = None

        step()

    def _redraw(self) -> None:
        c = self.widget
        c.delete("all")
        w, h = self._width, self._height
        pad = 3
        thumb_w = (w - pad * 2) / 2.0

        # Recessed track
        _draw_rounded_rect(
            c,
            1,
            1,
            w - 2,
            h - 2,
            10,
            fill=THEME["bg_recessed"],
            outline=THEME["border_strong"],
            width=1,
        )

        # Sliding thumb
        tx1 = pad + self._thumb_pos * thumb_w
        tx2 = tx1 + thumb_w
        _draw_rounded_rect(
            c,
            tx1,
            pad,
            tx2,
            h - pad,
            8,
            fill=THEME["blue"],
            outline=THEME["blue_border"],
            width=1,
        )

        left_fg = THEME["text_primary"] if self._thumb_pos < 0.5 else THEME["text_muted"]
        right_fg = THEME["text_primary"] if self._thumb_pos >= 0.5 else THEME["text_muted"]

        c.create_text(
            pad + thumb_w / 2.0,
            h / 2.0,
            text=self._left_label,
            fill=left_fg,
            font=self._font,
        )
        c.create_text(
            pad + thumb_w * 1.5,
            h / 2.0,
            text=self._right_label,
            fill=right_fg,
            font=self._font,
        )


# --- Desktop Dashboard UI ---


class IKAgentDashboard:
    def __init__(self, root: Any):
        self.root = root
        self._dpi_scale = _get_dpi_scale(root)
        self.ui_font, self.mono_font = pick_fonts()
        self.brand_font = _pick_brand_font(self.ui_font)
        self.root.title("Infinity Kingdom Agent")
        self.root.configure(bg=THEME["bg_canvas"])
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        # Subprocess & async coordination state
        self.bot_proc: subprocess.Popen | None = None
        self.teach_proc: subprocess.Popen | None = None
        self._closing = False
        self._starting_bot = False
        self._connecting_adb = False
        self._resetting_brain = False
        self._brain_loading = False
        self._env_ready = False
        self._poll_tick = 0
        self._last_brain_mtime: float | None = None
        self._last_brain_snapshot: dict[str, Any] | None = None
        self._last_brain_sync_str = "Never"

        # Log tailing state (unified live feed + per-source buffers)
        self.log_pos = 0
        self.teach_log_pos = 0
        self._log_buffers: dict[str, collections.deque[tuple[str, str]]] = {
            "all": collections.deque(maxlen=MAX_LOG_LINES),
            "bot": collections.deque(maxlen=MAX_LOG_LINES),
            "learner": collections.deque(maxlen=MAX_LOG_LINES),
        }
        self._active_log_source = "all"
        self._active_log_level = "all"

        # Sliding viewport & Progress Log state (fixed #1-#22 order + #23+ unique learned rows)
        self._active_view = "logs"  # "logs" | "priority"
        self._slide_offset = 0.0  # 0.0 = Live Logs visible, -1.0 = Progress Log visible
        self._slide_anim_job: Any = None
        self._swipe_start_x: float | None = None
        self._building_row_map: dict[str, dict[str, Any]] = {}

        # Load persisted UI preferences
        prefs = load_launcher_config()
        self._window_icon_img: Any = None
        self._setup_win: Any = None
        self._vision_popup: Any = None
        self._ollama_online: bool | None = None
        self._downloaded_vision_models: set[str] = set()
        self._downloading_vision_models: set[str] = set()
        self._failed_vision_models: set[str] = set()

        # Reactive Tk variables
        self.adb_port_var = tk.StringVar(value=prefs["adb_port"])
        self.use_vision_var = tk.BooleanVar(value=prefs["use_vision"])
        self.vision_model_var = tk.StringVar(value=prefs["vision_model"])
        self.vision_display_var = tk.StringVar(
            value=f"{format_vision_model_label(get_vision_model_spec(prefs['vision_model']))}  ▾"
        )
        self.adb_status_var = tk.StringVar(value="Waiting for environment check...")
        self.stats_var = tk.StringVar(value=format_stats_line(extract_stats(None)))
        self.stats_sync_var = tk.StringVar(value="Waiting for sync...")
        self.priority_detail_var = tk.StringVar(value="Loading progress from agent_brain.json...")
        self.autoscroll_var = tk.BooleanVar(value=prefs["autoscroll"])
        self.debug_mode_var = tk.BooleanVar(value=prefs.get("debug_mode", False))
        self.knowledge_capture_var = tk.BooleanVar(value=prefs.get("knowledge_capture", True))
        self.github_sync_var = tk.BooleanVar(value=prefs.get("github_sync_enabled", False))
        self.github_repo_var = tk.StringVar(
            value=str(prefs.get("github_repo") or "Noor-Junior45/InfinityKingdom_agents")
        )
        self.github_branch_var = tk.StringVar(value=str(prefs.get("github_branch") or "knowledge"))
        self.github_token_var = tk.StringVar(value=str(prefs.get("github_token") or ""))
        self.stat_vars: dict[str, Any] = {
            key: tk.StringVar(value="0") for key, _ in STAT_DEFINITIONS
        }

        self._apply_window_icon()
        self._configure_ttk_styles()
        self._build_ui()
        self._update_vision_summary()
        self._apply_medium_window_geometry()
        self._bind_reactive_traces()
        self._bind_keyboard_shortcuts()
        self._bootstrap_async()
        self._poll_status_and_logs()

    def _s(self, px: float) -> int:
        """Scales logical pixel spacing proportionally to the active OS DPI."""
        return max(1, int(round(px * self._dpi_scale)))

    def _apply_medium_window_geometry(self) -> None:
        """Sizes the window to a crisp, balanced medium desktop size centered on screen."""
        try:
            self.root.update_idletasks()
            req_w = int(self.root.winfo_reqwidth())
            screen_w = int(self.root.winfo_screenwidth())
            screen_h = int(self.root.winfo_screenheight())
        except Exception:
            req_w, screen_w, screen_h = 840, 1920, 1080

        if screen_w < 300 or screen_h < 300:
            screen_w, screen_h = 1920, 1080

        base_w = self._s(820)
        base_h = self._s(545)
        max_w = int(screen_w * 0.80)
        max_h = int(screen_h * 0.78)

        target_w = min(max(base_w, req_w + self._s(20)), max_w)
        target_h = min(max(base_h, self._s(500)), max_h)
        min_w = min(max(self._s(740), req_w + self._s(10)), target_w)
        min_h = min(self._s(450), target_h)

        pos_x = max(0, (screen_w - target_w) // 2)
        pos_y = max(0, (screen_h - target_h) // 2 - self._s(18))
        self.root.geometry(f"{target_w}x{target_h}+{pos_x}+{pos_y}")
        self.root.minsize(min_w, min_h)

    def _apply_window_icon(self) -> None:
        try:
            if os.name == "nt" and os.path.exists(ICON_ICO):
                self.root.iconbitmap(ICON_ICO)
            elif os.path.exists(ICON_PNG) and hasattr(tk, "PhotoImage"):
                self._window_icon_img = tk.PhotoImage(file=ICON_PNG)
                self.root.iconphoto(True, self._window_icon_img)
        except Exception:
            pass

    def _bind_keyboard_shortcuts(self) -> None:
        try:
            self.root.bind("<Control-r>", lambda _e: self.refresh_brain_clicked())
            self.root.bind("<F5>", lambda _e: self.refresh_brain_clicked())
            self.root.bind("<Control-l>", lambda _e: self.clear_logs())
            self.root.bind("<Alt-Left>", lambda _e: self.switch_main_view("logs"))
            self.root.bind("<Alt-Right>", lambda _e: self.switch_main_view("priority"))
        except Exception:
            pass

    def _persist_ui_preferences(self) -> None:
        save_launcher_config(
            {
                "adb_port": self.adb_port_var.get(),
                "use_vision": self.use_vision_var.get(),
                "vision_model": self.vision_model_var.get(),
                "autoscroll": self.autoscroll_var.get(),
                "debug_mode": self.debug_mode_var.get(),
                "knowledge_capture": self.knowledge_capture_var.get(),
                "github_sync_enabled": self.github_sync_var.get(),
                "github_repo": self.github_repo_var.get(),
                "github_branch": self.github_branch_var.get(),
                "github_token": self.github_token_var.get(),
            }
        )

    def _safe_after(self, delay_ms: int, callback: Callable[[], None]) -> None:
        if self._closing:
            return
        try:
            self.root.after(delay_ms, callback)
        except Exception:
            pass

    def _configure_ttk_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass

        style.configure(
            "Dark.Treeview",
            background=THEME["bg_recessed"],
            foreground=THEME["text_primary"],
            fieldbackground=THEME["bg_recessed"],
            bordercolor=THEME["bg_recessed"],
            lightcolor=THEME["bg_recessed"],
            darkcolor=THEME["bg_recessed"],
            borderwidth=0,
            rowheight=self._s(27),
            font=(self.mono_font, 9),
        )
        style.map(
            "Dark.Treeview",
            background=[("selected", THEME["bg_selected"])],
            foreground=[("selected", THEME["text_primary"])],
        )
        style.configure(
            "Dark.Treeview.Heading",
            background=THEME["bg_surface"],
            foreground=THEME["text_secondary"],
            bordercolor=THEME["border"],
            lightcolor=THEME["bg_surface"],
            darkcolor=THEME["bg_surface"],
            borderwidth=0,
            relief="flat",
            font=(self.ui_font, 9, "bold"),
            padding=(8, 6),
        )
        style.map(
            "Dark.Treeview.Heading",
            background=[("active", THEME["bg_hover"])],
            foreground=[("active", THEME["text_primary"])],
        )

        style.configure(
            "Dark.Vertical.TScrollbar",
            troughcolor=THEME["bg_recessed"],
            background="#2B3447",
            darkcolor="#2B3447",
            lightcolor="#2B3447",
            bordercolor=THEME["bg_recessed"],
            arrowcolor=THEME["text_muted"],
            relief="flat",
            width=10,
        )
        style.map(
            "Dark.Vertical.TScrollbar",
            background=[("active", "#3D4B66"), ("pressed", "#4E5F80")],
        )

    def _make_mini_button(
        self,
        parent: Any,
        text: str,
        command: Callable[[], None],
        bg: str,
        hover_bg: str,
        fg: str = "#F8FAFC",
        font: tuple[Any, ...] | None = None,
        padx: int = 9,
        pady: int = 3,
    ) -> Any:
        btn = tk.Button(
            parent,
            text=text,
            command=command,
            bg=bg,
            fg=fg,
            activebackground=hover_bg,
            activeforeground=fg,
            disabledforeground=THEME["disabled_fg"],
            font=font or (self.ui_font, 8),
            relief=tk.FLAT,
            bd=0,
            highlightthickness=0,
            padx=padx,
            pady=pady,
            cursor="hand2",
        )
        btn._normal_bg = bg
        btn._hover_bg = hover_bg

        def _on_enter(_evt: Any) -> None:
            if str(btn.cget("state")) == "normal":
                btn.configure(bg=btn._hover_bg)

        def _on_leave(_evt: Any) -> None:
            if str(btn.cget("state")) == "normal":
                btn.configure(bg=btn._normal_bg)

        btn.bind("<Enter>", _on_enter)
        btn.bind("<Leave>", _on_leave)
        return btn

    def _set_button_enabled(self, btn: Any, enabled: bool) -> None:
        btn.configure(state=tk.NORMAL if enabled else tk.DISABLED)

    def _build_ui(self) -> None:
        self._build_header()

        body = tk.Frame(
            self.root,
            bg=THEME["bg_canvas"],
            padx=self._s(14),
            pady=self._s(8),
        )
        body.pack(fill=tk.BOTH, expand=True)

        self._build_settings_row(body)
        self._build_action_buttons_row(body)
        self._build_stats_bar(body)
        self._build_sliding_switcher_row(body)
        self._build_sliding_viewport(body)

    def _build_header(self) -> None:
        header = tk.Frame(
            self.root,
            bg=THEME["bg_header"],
            padx=self._s(14),
            pady=self._s(9),
        )
        header.pack(fill=tk.X)
        tk.Frame(self.root, bg=THEME["border"], height=1).pack(fill=tk.X)

        brand = tk.Frame(header, bg=THEME["bg_header"])
        brand.pack(side=tk.LEFT)

        self._header_logo_img = None
        logo_path = ICON_HEADER_PNG if os.path.exists(ICON_HEADER_PNG) else ICON_PNG
        if os.path.exists(logo_path):
            try:
                img = tk.PhotoImage(file=logo_path)
                if logo_path == ICON_PNG and hasattr(img, "subsample"):
                    img = img.subsample(9, 9)
                self._header_logo_img = img
                tk.Label(
                    brand,
                    image=self._header_logo_img,
                    bg=THEME["bg_header"],
                    bd=0,
                ).pack(side=tk.LEFT, padx=(0, self._s(9)))
            except Exception:
                self._header_logo_img = None

        tk.Label(
            brand,
            text="Infinity Kingdom Agent",
            font=(self.brand_font, 13, "bold"),
            fg=THEME["text_primary"],
            bg=THEME["bg_header"],
        ).pack(side=tk.LEFT)

        right = tk.Frame(header, bg=THEME["bg_header"])
        right.pack(side=tk.RIGHT)

        self.status_badge = tk.Label(
            right,
            text="CHECKING ENV...",
            font=(self.ui_font, 8, "bold"),
            fg=THEME["warning"],
            bg=THEME["warning_soft"],
            padx=self._s(10),
            pady=self._s(3),
        )
        self.status_badge.pack(side=tk.RIGHT)

    def _compute_left_cluster_metrics(self) -> tuple[int, int, int]:
        btn_font = (self.ui_font, 9, "bold")
        btn_pad_x = self._s(15)
        gap = self._s(8)
        start_w = _measure_text(btn_font, "▶  Start Bot", self._dpi_scale)[0]
        stop_w = _measure_text(btn_font, "■  Stop Bot", self._dpi_scale)[0]
        learner_start_w = _measure_text(btn_font, "👁  Start Learner", self._dpi_scale)[0]
        learner_stop_w = _measure_text(btn_font, "■  Stop Learner", self._dpi_scale)[0]
        tri_w = max(
            self._s(150),
            max(start_w, stop_w, learner_start_w, learner_stop_w) + btn_pad_x * 2,
        )
        cluster_w = tri_w * 3 + gap * 2
        return tri_w, gap, cluster_w

    def _compute_right_cluster_width(self) -> int:
        btn_font = (self.ui_font, 9, "bold")
        btn_pad_x = self._s(15)
        adb_connect_w = _measure_text(btn_font, "Connect BlueStacks ADB", self._dpi_scale)[0]
        adb_connected_w = _measure_text(btn_font, "✓  ADB Connected", self._dpi_scale)[0]
        return max(self._s(194), max(adb_connect_w, adb_connected_w) + btn_pad_x * 2)

    def _build_settings_row(self, parent: Any) -> None:
        row = tk.Frame(parent, bg=THEME["bg_canvas"], pady=self._s(3))
        row.pack(fill=tk.X)

        _, gap, cluster_w = self._compute_left_cluster_metrics()
        left_cluster = tk.Frame(
            row,
            bg=THEME["bg_canvas"],
            width=cluster_w,
            height=self._s(32),
        )
        left_cluster.pack(side=tk.LEFT)
        left_cluster.pack_propagate(False)

        self.btn_reset_brain = RoundedButton(
            left_cluster,
            text="Reset Brain",
            command=self.reset_brain_clicked,
            bg=THEME["slate"],
            hover_bg=THEME["slate_hover"],
            press_bg=THEME["slate_press"],
            border_color=THEME["slate_border"],
            fg=THEME["text_primary"],
            font=(self.ui_font, 8, "bold"),
            pad_x=self._s(12),
            pad_y=self._s(6),
            height=self._s(30),
            radius=self._s(6),
            parent_bg=THEME["bg_canvas"],
            icon="trash",
            icon_color="#EF4444",
        )
        self.btn_reset_brain.pack(side=tk.RIGHT)

        self._vision_box = tk.Frame(
            left_cluster,
            bg=THEME["bg_input"],
            highlightbackground=THEME["border_strong"],
            highlightthickness=1,
        )
        self._vision_box.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, gap))

        tk.Label(
            self._vision_box,
            text="Ollama Vision Eyes:",
            fg=THEME["text_secondary"],
            bg=THEME["bg_surface"],
            font=(self.ui_font, 8),
            padx=self._s(8),
            pady=self._s(3),
        ).pack(side=tk.LEFT, fill=tk.Y)

        tk.Frame(self._vision_box, bg=THEME["border_strong"], width=1).pack(
            side=tk.LEFT, fill=tk.Y
        )

        self.btn_download_vision = tk.Button(
            self._vision_box,
            text="⬇",
            command=self.download_vision_model,
            bg=THEME["bg_input"],
            fg=THEME["sky_border"],
            activebackground=THEME["bg_hover"],
            activeforeground="#FFFFFF",
            disabledforeground=THEME["disabled_fg"],
            font=(self.ui_font, 9, "bold"),
            relief=tk.FLAT,
            bd=0,
            highlightthickness=0,
            width=3,
            pady=self._s(2),
            cursor="hand2",
        )
        self.btn_download_vision.pack(side=tk.RIGHT, fill=tk.Y)

        tk.Frame(self._vision_box, bg=THEME["border_strong"], width=1).pack(
            side=tk.RIGHT, fill=tk.Y
        )

        self.entry_vision_model = tk.Button(
            self._vision_box,
            textvariable=self.vision_display_var,
            command=self.toggle_vision_dropdown,
            bg=THEME["bg_input"],
            fg=THEME["text_primary"],
            activebackground=THEME["bg_hover"],
            activeforeground=THEME["text_primary"],
            disabledforeground=THEME["disabled_fg"],
            font=(self.ui_font, 8),
            relief=tk.FLAT,
            bd=0,
            highlightthickness=0,
            anchor="w",
            padx=self._s(7),
            pady=self._s(3),
            cursor="hand2",
        )
        self.entry_vision_model.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        right_w = self._compute_right_cluster_width()
        self._adb_port_box = tk.Frame(
            row,
            bg=THEME["bg_input"],
            highlightbackground=THEME["border_strong"],
            highlightthickness=1,
            width=right_w,
            height=self._s(32),
        )
        self._adb_port_box.pack(side=tk.RIGHT)
        self._adb_port_box.pack_propagate(False)

        tk.Label(
            self._adb_port_box,
            text="ADB Port:",
            fg=THEME["text_secondary"],
            bg=THEME["bg_surface"],
            font=(self.ui_font, 8),
            padx=self._s(8),
            pady=self._s(3),
        ).pack(side=tk.LEFT, fill=tk.Y)

        tk.Frame(self._adb_port_box, bg=THEME["border_strong"], width=1).pack(
            side=tk.LEFT, fill=tk.Y
        )

        self.entry_adb_port = tk.Entry(
            self._adb_port_box,
            textvariable=self.adb_port_var,
            bg=THEME["bg_input"],
            fg=THEME["text_primary"],
            insertbackground=THEME["text_primary"],
            relief=tk.FLAT,
            bd=0,
            highlightthickness=0,
            font=(self.mono_font, 9),
        )
        self.entry_adb_port.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=self._s(8))
        self.adb_port_var.trace_add("write", lambda *_args: self._set_adb_button_connected(False))

    def _build_action_buttons_row(self, parent: Any) -> None:
        controls = tk.Frame(parent, bg=THEME["bg_canvas"], pady=self._s(6))
        controls.pack(fill=tk.X)

        btn_font = (self.ui_font, 9, "bold")
        btn_pad_x = self._s(15)
        btn_pad_y = self._s(7)
        btn_min_h = self._s(34)

        # Shared width across Start Bot, Stop Bot & Start Learner so Row 2 & Row 3 align pixel-for-pixel
        tri_w, gap, _ = self._compute_left_cluster_metrics()
        adb_min_w = self._compute_right_cluster_width()

        self.btn_start_bot = RoundedButton(
            controls,
            text="▶  Start Bot",
            command=self.start_bot,
            bg=THEME["green"],
            hover_bg=THEME["green_hover"],
            press_bg=THEME["green_press"],
            border_color=THEME["green_border"],
            fg="#FFFFFF",
            font=btn_font,
            width=tri_w,
            height=btn_min_h,
            pad_x=btn_pad_x,
            pad_y=btn_pad_y,
            radius=self._s(7),
            parent_bg=THEME["bg_canvas"],
        )
        self.btn_start_bot.pack(side=tk.LEFT, padx=(0, gap))

        self.btn_stop_bot = RoundedButton(
            controls,
            text="■  Stop Bot",
            command=self.stop_bot,
            bg=THEME["red"],
            hover_bg=THEME["red_hover"],
            press_bg=THEME["red_press"],
            border_color=THEME["red_border"],
            fg="#FFFFFF",
            font=btn_font,
            width=tri_w,
            height=btn_min_h,
            pad_x=btn_pad_x,
            pad_y=btn_pad_y,
            radius=self._s(7),
            parent_bg=THEME["bg_canvas"],
            state=tk.DISABLED,
            disabled_bg="#991B1B",
            disabled_border="#DC2626",
            disabled_fg="#FEE2E2",
        )
        self.btn_stop_bot.pack(side=tk.LEFT, padx=(0, gap))

        self.btn_learner = RoundedButton(
            controls,
            text="👁  Start Learner",
            command=self.toggle_learner,
            bg=THEME["sky"],
            hover_bg=THEME["sky_hover"],
            press_bg=THEME["sky_press"],
            border_color=THEME["sky_border"],
            fg="#FFFFFF",
            font=btn_font,
            width=tri_w,
            height=btn_min_h,
            pad_x=btn_pad_x,
            pad_y=btn_pad_y,
            radius=self._s(7),
            parent_bg=THEME["bg_canvas"],
        )
        self.btn_learner.pack(side=tk.LEFT, padx=(0, self._s(12)))

        self.btn_connect_adb = RoundedButton(
            controls,
            text="Connect BlueStacks ADB",
            command=self.connect_adb_clicked,
            bg=THEME["blue"],
            hover_bg=THEME["blue_hover"],
            press_bg=THEME["blue_press"],
            border_color=THEME["blue_border"],
            fg="#FFFFFF",
            font=btn_font,
            width=adb_min_w,
            height=btn_min_h,
            pad_x=btn_pad_x,
            pad_y=btn_pad_y,
            radius=self._s(7),
            parent_bg=THEME["bg_canvas"],
        )
        self.btn_connect_adb.pack(side=tk.RIGHT)

    def _build_stats_bar(self, parent: Any) -> None:
        bar = tk.Frame(
            parent,
            bg=THEME["bg_surface"],
            highlightbackground=THEME["border"],
            highlightthickness=1,
            padx=self._s(12),
            pady=self._s(5),
        )
        bar.pack(fill=tk.X, pady=(self._s(2), self._s(8)))

        tk.Label(
            bar,
            textvariable=self.stats_var,
            font=(self.mono_font, 8),
            fg=THEME["text_secondary"],
            bg=THEME["bg_surface"],
            anchor="w",
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.btn_refresh_brain = self._make_mini_button(
            bar,
            text="Refresh",
            command=self.refresh_brain_clicked,
            bg=THEME["slate"],
            hover_bg=THEME["slate_hover"],
            fg=THEME["text_secondary"],
            padx=self._s(8),
            pady=self._s(2),
        )
        self.btn_refresh_brain.pack(side=tk.RIGHT, padx=(self._s(8), 0))

        tk.Label(
            bar,
            textvariable=self.stats_sync_var,
            font=(self.mono_font, 8),
            fg=THEME["text_muted"],
            bg=THEME["bg_surface"],
        ).pack(side=tk.RIGHT)

    def _build_sliding_switcher_row(self, parent: Any) -> None:
        row = tk.Frame(parent, bg=THEME["bg_canvas"], pady=self._s(2))
        row.pack(fill=tk.X, pady=(0, self._s(6)))

        self.view_toggle = SlidingViewToggle(
            row,
            left_label="Live Logs",
            right_label="Progress Log",
            on_change=self.switch_main_view,
            font=(self.ui_font, 8, "bold"),
            pad_x=self._s(15),
            pad_y=self._s(6),
            height=self._s(30),
            parent_bg=THEME["bg_canvas"],
        )
        self.view_toggle.pack(side=tk.LEFT)

        # Contextual toolbar container on the exact same row (no duplicate switchers)
        self._context_toolbar_host = tk.Frame(row, bg=THEME["bg_canvas"])
        self._context_toolbar_host.pack(side=tk.RIGHT, fill=tk.Y)

        # Log contextual controls
        self._log_toolbar = tk.Frame(self._context_toolbar_host, bg=THEME["bg_canvas"])
        self._log_toolbar.pack(side=tk.RIGHT)

        self._level_buttons: dict[str, Any] = {}
        lvl_seg = tk.Frame(self._log_toolbar, bg=THEME["bg_recessed"], padx=2, pady=2)
        lvl_seg.pack(side=tk.LEFT, padx=(0, self._s(8)))
        for lvl_key, lvl_label in [("all", "All"), ("info", "Info"), ("warning", "Warn"), ("error", "Err")]:
            active = lvl_key == self._active_log_level
            btn = self._make_mini_button(
                lvl_seg,
                text=lvl_label,
                command=lambda k=lvl_key: self._switch_log_level(k),
                bg=THEME["bg_selected"] if active else THEME["bg_recessed"],
                hover_bg=THEME["bg_hover"],
                fg=THEME["text_primary"] if active else THEME["text_muted"],
                font=(self.ui_font, 8, "bold" if active else "normal"),
                padx=self._s(7),
                pady=self._s(2),
            )
            btn.pack(side=tk.LEFT, padx=(0, 1))
            self._level_buttons[lvl_key] = btn

        tk.Checkbutton(
            self._log_toolbar,
            text="Auto-scroll",
            variable=self.autoscroll_var,
            fg=THEME["text_secondary"],
            bg=THEME["bg_canvas"],
            selectcolor=THEME["bg_input"],
            activebackground=THEME["bg_canvas"],
            activeforeground=THEME["text_primary"],
            font=(self.ui_font, 8),
            bd=0,
            highlightthickness=0,
            cursor="hand2",
        ).pack(side=tk.LEFT)

        # Progress Log contextual toolbar (kept clean with no tabs, search, or sort controls)
        self._priority_toolbar = tk.Frame(self._context_toolbar_host, bg=THEME["bg_canvas"])

    def _build_sliding_viewport(self, parent: Any) -> None:
        # Clipped stage showing exactly ONE full-width view at a time with horizontal slide animation
        self._slide_stage = tk.Frame(
            parent,
            bg=THEME["bg_recessed"],
            highlightbackground=THEME["border"],
            highlightthickness=1,
        )
        self._slide_stage.pack(fill=tk.BOTH, expand=True)

        self._logs_page = tk.Frame(self._slide_stage, bg=THEME["bg_recessed"])
        self._priority_page = tk.Frame(self._slide_stage, bg=THEME["bg_recessed"])

        self._logs_page.place(relx=0.0, rely=0.0, relwidth=1.0, relheight=1.0)
        self._priority_page.place(relx=1.0, rely=0.0, relwidth=1.0, relheight=1.0)

        self._build_log_page_contents(self._logs_page)
        self._build_priority_page_contents(self._priority_page)

        # Bind horizontal swipe gesture across both panels
        for target in (self._slide_stage, self.log_box, self.priority_tree):
            target.bind("<ButtonPress-3>", self._on_swipe_start)
            target.bind("<ButtonRelease-3>", self._on_swipe_end)

    def _build_log_page_contents(self, parent: Any) -> None:
        # Compact footer matching Progress Log footer height with inline Clear Logs button
        footer = tk.Frame(parent, bg=THEME["bg_surface"], padx=self._s(10), pady=self._s(4))
        footer.pack(side=tk.BOTTOM, fill=tk.X)
        tk.Frame(parent, bg=THEME["border"], height=1).pack(side=tk.BOTTOM, fill=tk.X)

        clear_wrap = tk.Frame(footer, bg="#4C222B", padx=1, pady=1)
        clear_wrap.pack(side=tk.LEFT)
        self.btn_clear_logs = self._make_mini_button(
            clear_wrap,
            text="✕ Clear Logs",
            command=self.clear_logs,
            bg="#24161B",
            hover_bg="#3A1D24",
            fg="#F87171",
            font=(self.ui_font, 8, "bold"),
            padx=self._s(7),
            pady=0,
        )
        self.btn_clear_logs.pack(side=tk.LEFT)

        tk.Label(
            footer,
            text="Tip: Right-drag left or click Progress Log",
            font=(self.ui_font, 8),
            fg=THEME["text_muted"],
            bg=THEME["bg_surface"],
            anchor="e",
        ).pack(side=tk.RIGHT)

        console_row = tk.Frame(parent, bg=THEME["bg_recessed"])
        console_row.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        self.log_box = tk.Text(
            console_row,
            bg=THEME["bg_recessed"],
            fg=THEME["text_primary"],
            insertbackground=THEME["text_primary"],
            selectbackground=THEME["bg_selected"],
            selectforeground=THEME["text_primary"],
            font=(self.mono_font, 9),
            height=10,
            relief=tk.FLAT,
            bd=0,
            padx=self._s(10),
            pady=self._s(8),
            wrap=tk.WORD,
            state=tk.DISABLED,
        )
        log_scroll = ttk.Scrollbar(
            console_row,
            orient=tk.VERTICAL,
            command=self.log_box.yview,
            style="Dark.Vertical.TScrollbar",
        )
        self.log_box.configure(yscrollcommand=log_scroll.set)
        self.log_box.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        log_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        self.log_box.tag_configure("timestamp", foreground=THEME["text_muted"])
        self.log_box.tag_configure("info", foreground="#E2E8F0")
        self.log_box.tag_configure("system", foreground="#60A5FA")
        self.log_box.tag_configure("success", foreground="#4ADE80")
        self.log_box.tag_configure("warning", foreground="#FBBF24")
        self.log_box.tag_configure("error", foreground="#F87171")

    def _build_priority_page_contents(self, parent: Any) -> None:
        # Pack footer FIRST at bottom so it is never clipped at medium/compact heights
        footer = tk.Frame(parent, bg=THEME["bg_surface"], padx=self._s(10), pady=self._s(5))
        footer.pack(side=tk.BOTTOM, fill=tk.X)
        tk.Frame(parent, bg=THEME["border"], height=1).pack(side=tk.BOTTOM, fill=tk.X)

        tk.Label(
            footer,
            textvariable=self.priority_detail_var,
            font=(self.ui_font, 8),
            fg=THEME["text_muted"],
            bg=THEME["bg_surface"],
            anchor="w",
        ).pack(side=tk.LEFT)

        table_row = tk.Frame(parent, bg=THEME["bg_recessed"])
        table_row.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        columns = ("rank", "name", "score", "meter", "status")
        self.priority_tree = ttk.Treeview(
            table_row,
            columns=columns,
            show="headings",
            height=8,
            style="Dark.Treeview",
            selectmode="browse",
        )
        self.priority_tree.heading("rank", text="#", anchor="center")
        self.priority_tree.heading("name", text="Building / Task", anchor="w")
        self.priority_tree.heading("score", text="Timer", anchor="center")
        self.priority_tree.heading("meter", text="Progress", anchor="center")
        self.priority_tree.heading("status", text="Status / Cooldown", anchor="w")

        self.priority_tree.column("rank", width=self._s(44), minwidth=self._s(36), stretch=False, anchor="center")
        self.priority_tree.column("name", width=self._s(182), minwidth=self._s(125), stretch=True, anchor="w")
        self.priority_tree.column("score", width=self._s(92), minwidth=self._s(74), stretch=False, anchor="center")
        self.priority_tree.column("meter", width=self._s(132), minwidth=self._s(108), stretch=False, anchor="center")
        self.priority_tree.column("status", width=self._s(190), minwidth=self._s(125), stretch=True, anchor="w")

        self.priority_tree.tag_configure("upgrading", foreground="#38BDF8")
        self.priority_tree.tag_configure("score_high", foreground="#4ADE80")
        self.priority_tree.tag_configure("score_mid", foreground="#60A5FA")
        self.priority_tree.tag_configure("score_low", foreground="#CBD5E1")
        self.priority_tree.tag_configure("score_neg", foreground="#F87171")
        self.priority_tree.tag_configure("cooldown", foreground="#FBBF24")
        self.priority_tree.tag_configure("learned_item", foreground="#4ADE80")
        self.priority_tree.tag_configure("empty", foreground=THEME["text_muted"])

        tree_scroll = ttk.Scrollbar(
            table_row,
            orient=tk.VERTICAL,
            command=self.priority_tree.yview,
            style="Dark.Vertical.TScrollbar",
        )
        self.priority_tree.configure(yscrollcommand=tree_scroll.set)
        self.priority_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        tree_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.priority_tree.bind("<<TreeviewSelect>>", self._on_priority_row_selected)

    def _on_swipe_start(self, evt: Any) -> None:
        self._swipe_start_x = float(evt.x_root)

    def _on_swipe_end(self, evt: Any) -> None:
        if self._swipe_start_x is None:
            return
        dx = float(evt.x_root) - self._swipe_start_x
        self._swipe_start_x = None
        if dx <= -45:
            self.switch_main_view("priority")
        elif dx >= 45:
            self.switch_main_view("logs")

    def switch_main_view(self, view: str) -> None:
        """Smoothly slides the main viewport between 'logs' and 'priority'."""
        if view not in ("logs", "priority"):
            return
        self._active_view = view
        self.view_toggle.set_active(view, notify=False)

        if view == "logs":
            self._priority_toolbar.pack_forget()
            self._log_toolbar.pack(side=tk.RIGHT)
        else:
            self._log_toolbar.pack_forget()
            self._priority_toolbar.pack(side=tk.RIGHT)

        target = 0.0 if view == "logs" else -1.0
        if self._slide_anim_job is not None:
            try:
                self.root.after_cancel(self._slide_anim_job)
            except Exception:
                pass
            self._slide_anim_job = None

        def step() -> None:
            if self._closing:
                return
            diff = target - self._slide_offset
            if abs(diff) <= 0.03:
                self._slide_offset = target
                self._logs_page.place(relx=self._slide_offset, rely=0.0, relwidth=1.0, relheight=1.0)
                self._priority_page.place(
                    relx=self._slide_offset + 1.0, rely=0.0, relwidth=1.0, relheight=1.0
                )
                self._slide_anim_job = None
                return
            self._slide_offset += diff * 0.34
            self._logs_page.place(relx=self._slide_offset, rely=0.0, relwidth=1.0, relheight=1.0)
            self._priority_page.place(
                relx=self._slide_offset + 1.0, rely=0.0, relwidth=1.0, relheight=1.0
            )
            try:
                self._slide_anim_job = self.root.after(14, step)
            except Exception:
                self._slide_anim_job = None

        step()

    def _bind_reactive_traces(self) -> None:
        self.use_vision_var.trace_add("write", lambda *_: self._update_vision_summary())
        self.vision_model_var.trace_add("write", lambda *_: self._update_vision_summary())

    def _apply_ollama_vision_state(
        self,
        online: bool,
        installed_models: set[str],
        auto_select: bool = False,
    ) -> None:
        self._ollama_online = bool(online)
        if self._ollama_online:
            self._downloaded_vision_models = set(installed_models)
            self._failed_vision_models.difference_update(self._downloaded_vision_models)
            current = sanitize_vision_model(self.vision_model_var.get())
            if auto_select and current not in self._downloaded_vision_models and self._downloaded_vision_models:
                for spec in VISION_MODELS:
                    if spec["id"] in self._downloaded_vision_models:
                        self.vision_model_var.set(spec["id"])
                        break
        self._update_vision_summary()

    def _refresh_ollama_vision_status(self, auto_select: bool = False) -> None:
        info = inspect_ollama_vision_state(timeout=1.2)
        self._safe_after(
            0,
            lambda online=info["online"], models=set(info["installed_models"]): self._apply_ollama_vision_state(
                online, models, auto_select=auto_select
            ),
        )

    def _update_vision_summary(self) -> None:
        model_id = sanitize_vision_model(self.vision_model_var.get())
        spec = get_vision_model_spec(model_id)
        self.vision_display_var.set(f"{format_vision_model_label(spec)}  ▾")
        self.entry_vision_model.configure(state=tk.NORMAL)

        if model_id in self._downloading_vision_models:
            self.btn_download_vision.configure(
                text="…",
                fg=THEME["warning"],
                disabledforeground=THEME["warning"],
                bg="#2A2212",
                state=tk.DISABLED,
                cursor="arrow",
            )
        elif model_id in self._downloaded_vision_models and self._ollama_online is not False:
            self.btn_download_vision.configure(
                text="✓",
                fg="#22C55E",
                disabledforeground="#22C55E",
                bg="#132A1E",
                state=tk.DISABLED,
                cursor="arrow",
            )
        elif self._ollama_online is False or model_id in self._failed_vision_models:
            self.btn_download_vision.configure(
                text="✕",
                fg="#EF4444",
                disabledforeground="#EF4444",
                bg="#2A1519",
                state=tk.NORMAL,
                cursor="hand2",
            )
        else:
            self.btn_download_vision.configure(
                text="⬇",
                fg=THEME["sky_border"],
                disabledforeground=THEME["disabled_fg"],
                bg=THEME["bg_input"],
                state=tk.NORMAL,
                cursor="hand2",
            )

    def _close_vision_dropdown(self) -> None:
        if self._vision_popup is not None:
            try:
                if self._vision_popup.winfo_exists():
                    self._vision_popup.destroy()
            except Exception:
                pass
            self._vision_popup = None

    def select_vision_model(self, model_id: str) -> None:
        clean = sanitize_vision_model(model_id)
        self.vision_model_var.set(clean)
        self._close_vision_dropdown()
        self._update_vision_summary()

    def toggle_vision_dropdown(self) -> None:
        if self._vision_popup is not None:
            try:
                if self._vision_popup.winfo_exists():
                    self._close_vision_dropdown()
                    return
            except Exception:
                self._vision_popup = None

        popup = tk.Toplevel(self.root)
        self._vision_popup = popup
        try:
            popup.overrideredirect(True)
        except Exception:
            pass
        popup.configure(
            bg=THEME["bg_surface"],
            highlightbackground=THEME["border_strong"],
            highlightthickness=1,
        )
        head = tk.Frame(popup, bg=THEME["bg_header"], padx=self._s(8), pady=self._s(4))
        head.pack(fill=tk.X)
        head_status = (
            "Ollama offline"
            if self._ollama_online is False
            else f"{len(self._downloaded_vision_models)} running"
        )
        tk.Label(
            head,
            text=f"Ollama Vision Agents ({head_status})",
            font=(self.ui_font, 8),
            fg=THEME["text_muted"],
            bg=THEME["bg_header"],
        ).pack(side=tk.LEFT)

        current_id = sanitize_vision_model(self.vision_model_var.get())
        for spec in VISION_MODELS:
            mid = spec["id"]
            is_sel = mid == current_id
            row_bg = THEME["bg_selected"] if is_sel else THEME["bg_surface"]
            item = tk.Frame(popup, bg=row_bg, padx=self._s(6), pady=self._s(2))
            item.pack(fill=tk.X)

            lbl_btn = tk.Button(
                item,
                text=format_vision_model_label(spec),
                command=lambda m=mid: self.select_vision_model(m),
                bg=row_bg,
                fg=THEME["text_primary"],
                activebackground=THEME["bg_hover"],
                activeforeground=THEME["text_primary"],
                font=(self.ui_font, 8, "bold" if is_sel else "normal"),
                relief=tk.FLAT,
                bd=0,
                highlightthickness=0,
                anchor="w",
                padx=self._s(4),
                pady=self._s(2),
                cursor="hand2",
            )
            lbl_btn.pack(side=tk.LEFT, fill=tk.X, expand=True)

            if mid in self._downloading_vision_models:
                dl_txt, dl_fg, dl_bg, dl_state = "…", THEME["warning"], "#2A2212", tk.DISABLED
            elif mid in self._downloaded_vision_models and self._ollama_online is not False:
                dl_txt, dl_fg, dl_bg, dl_state = "✓", "#22C55E", "#132A1E", tk.DISABLED
            elif (mid in self._downloaded_vision_models and self._ollama_online is False) or (
                mid in self._failed_vision_models
            ):
                dl_txt, dl_fg, dl_bg, dl_state = "✕", "#EF4444", "#2A1519", tk.NORMAL
            else:
                dl_txt, dl_fg, dl_bg, dl_state = "⬇", THEME["sky_border"], THEME["bg_recessed"], tk.NORMAL

            dl_btn = tk.Button(
                item,
                text=dl_txt,
                command=lambda m=mid: self.download_vision_model(m),
                bg=dl_bg,
                fg=dl_fg,
                activebackground=THEME["bg_hover"],
                activeforeground="#FFFFFF",
                disabledforeground=dl_fg,
                font=(self.ui_font, 8, "bold"),
                relief=tk.FLAT,
                bd=0,
                highlightthickness=0,
                width=3,
                pady=self._s(2),
                state=dl_state,
                cursor="hand2" if dl_state == tk.NORMAL else "arrow",
            )
            dl_btn.pack(side=tk.RIGHT, padx=(self._s(6), 0))

        # Auto-measure exact DPI-scaled width & height after packing all items
        try:
            popup.update_idletasks()
            bx = int(self._vision_box.winfo_rootx())
            by = int(self._vision_box.winfo_rooty()) + int(self._vision_box.winfo_height()) + self._s(3)
            pop_w = max(int(self._vision_box.winfo_width()), int(popup.winfo_reqwidth()) + self._s(8), self._s(276))
            pop_h = int(popup.winfo_reqheight()) + self._s(4)
            scr_w = int(self.root.winfo_screenwidth())
            scr_h = int(self.root.winfo_screenheight())
            if bx + pop_w > scr_w - 8:
                bx = max(8, scr_w - pop_w - 8)
            if by + pop_h > scr_h - 32:
                by = max(8, int(self._vision_box.winfo_rooty()) - pop_h - self._s(3))
            popup.geometry(f"{pop_w}x{pop_h}+{bx}+{by}")
        except Exception:
            pass

        try:
            popup.bind("<FocusOut>", lambda _e: self._safe_after(120, self._close_vision_dropdown))
            popup.bind("<Escape>", lambda _e: self._close_vision_dropdown())
            popup.focus_force()
        except Exception:
            pass

    def download_vision_model(self, model_id: str | None = None) -> None:
        target = sanitize_vision_model(model_id or self.vision_model_var.get())
        if target in self._downloading_vision_models:
            return
        if target in self._downloaded_vision_models and self._ollama_online is not False:
            return
        spec = get_vision_model_spec(target)
        self.vision_model_var.set(target)
        self._failed_vision_models.discard(target)
        self._downloading_vision_models.add(target)
        self._close_vision_dropdown()
        self._update_vision_summary()
        self.append_log(
            f"[OLLAMA] Downloading {spec['name']} ({target} · {spec['size']}) — requires {spec['ram']}..."
        )

        def worker() -> None:
            try:
                proc = subprocess.Popen(
                    ["ollama", "pull", target],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    creationflags=_no_window_flags(),
                )
                if proc.stdout is not None:
                    for raw_line in proc.stdout:
                        line = raw_line.strip()
                        if line and ("pulling" in line.lower() or "success" in line.lower() or "error" in line.lower()):
                            self._safe_after(0, lambda msg=line: self.append_log(f"[OLLAMA] {msg}"))
                rc = proc.wait()
                if rc == 0:
                    self._ollama_online = True
                    self._downloaded_vision_models.add(target)
                    self._failed_vision_models.discard(target)
                    self._safe_after(
                        0,
                        lambda: self.append_log(
                            f"[OLLAMA] Ready: {spec['name']} ({target}) downloaded and running on this device."
                        ),
                    )
                else:
                    self._failed_vision_models.add(target)
                    self._ollama_online = False
                    self._safe_after(
                        0,
                        lambda code=rc: self.append_log(
                            f"[ERROR] Ollama pull failed for '{target}' (exit code {code}). Make sure Ollama is running."
                        ),
                    )
            except FileNotFoundError:
                self._failed_vision_models.add(target)
                self._ollama_online = False
                self._safe_after(
                    0,
                    lambda: self.append_log(
                        "[WARNING] Ollama CLI not found. Install Ollama from https://ollama.com to download vision agents."
                    ),
                )
            except Exception as e:
                err = str(e)
                self._failed_vision_models.add(target)
                self._ollama_online = False
                self._safe_after(
                    0, lambda msg=err: self.append_log(f"[ERROR] Failed to download '{target}': {msg}")
                )
            finally:
                self._downloading_vision_models.discard(target)
                self._safe_after(0, self._update_vision_summary)

        threading.Thread(target=worker, daemon=True).start()

    # --- Logging Helpers ---

    def append_log(self, msg: str, source: str = "bot") -> None:
        if not msg:
            return
        lines = [ln for ln in msg.splitlines() if ln.strip()]
        if not lines:
            return

        buf = self._log_buffers.get(source, self._log_buffers["bot"])
        unified_buf = self._log_buffers["all"]
        added_visible: list[tuple[str, str]] = []
        show_in_view = self._active_log_source in ("all", source)
        for ln in lines:
            level = classify_log_line(ln)
            entry = (ln, level)
            buf.append(entry)
            unified_buf.append(entry)
            if show_in_view:
                if (
                    self._active_log_level == "all"
                    or (self._active_log_level == "info" and level in ("info", "success", "system"))
                    or level == self._active_log_level
                ):
                    added_visible.append(entry)

        if show_in_view and added_visible:
            self._insert_log_entries(added_visible)

    def _insert_log_entries(self, entries: list[tuple[str, str]]) -> None:
        self.log_box.configure(state=tk.NORMAL)
        for text, level in entries:
            match = TIMESTAMP_PREFIX_RE.match(text)
            if match:
                self.log_box.insert(tk.END, match.group(1) + " ", "timestamp")
                self.log_box.insert(tk.END, match.group(2) + "\n", level)
            else:
                self.log_box.insert(tk.END, text + "\n", level)

        try:
            line_count = int(self.log_box.index("end-1c").split(".")[0])
            if line_count > MAX_LOG_LINES:
                excess = line_count - MAX_LOG_LINES
                self.log_box.delete("1.0", f"{excess + 1}.0")
        except Exception:
            pass

        if self.autoscroll_var.get():
            self.log_box.see(tk.END)
        self.log_box.configure(state=tk.DISABLED)

    def _rerender_log_box(self) -> None:
        self.log_box.configure(state=tk.NORMAL)
        self.log_box.delete("1.0", tk.END)
        self.log_box.configure(state=tk.DISABLED)

        visible = filter_log_lines(self._log_buffers[self._active_log_source], self._active_log_level)
        if visible:
            self._insert_log_entries(visible)

    def _switch_log_source(self, source: str) -> None:
        if source not in self._log_buffers or source == self._active_log_source:
            return
        self._active_log_source = source
        self._rerender_log_box()

    def _switch_log_level(self, level: str) -> None:
        if level == self._active_log_level:
            return
        self._active_log_level = level
        for key, btn in self._level_buttons.items():
            active = key == level
            btn._normal_bg = THEME["bg_selected"] if active else THEME["bg_recessed"]
            btn.configure(
                bg=btn._normal_bg,
                fg=THEME["text_primary"] if active else THEME["text_muted"],
                font=(self.ui_font, 8, "bold" if active else "normal"),
            )
        self._rerender_log_box()

    def clear_logs(self) -> None:
        if self._active_log_source == "all":
            for buf in self._log_buffers.values():
                buf.clear()
        else:
            self._log_buffers[self._active_log_source].clear()
        self._rerender_log_box()

    # --- Progress Log Helpers ---

    def _has_active_cooldowns(self) -> bool:
        if not self._last_brain_snapshot:
            return False
        now = time.time()
        cooldowns = self._last_brain_snapshot.get("cooldowns")
        if isinstance(cooldowns, dict) and any(
            isinstance(ts, (int, float)) and float(ts) > now for ts in cooldowns.values()
        ):
            return True
        timers = self._last_brain_snapshot.get("active_timers")
        if isinstance(timers, dict) and any(
            isinstance(entry, dict) and float(entry.get("ends_at", 0.0)) > now
            for entry in timers.values()
        ):
            return True
        return False

    def _render_priority_table(self) -> None:
        selected_name: str | None = None
        sel = self.priority_tree.selection()
        if sel:
            vals = self.priority_tree.item(sel[0], "values")
            if len(vals) >= 2:
                selected_name = str(vals[1])

        try:
            y_pos = self.priority_tree.yview()[0]
        except Exception:
            y_pos = 0.0

        for item_id in self.priority_tree.get_children():
            self.priority_tree.delete(item_id)
        self._building_row_map.clear()

        if self._last_brain_snapshot is None:
            self.priority_tree.insert(
                "",
                tk.END,
                values=("—", "Waiting for agent_brain.json...", "—", "—", "Pending"),
                tags=("empty",),
            )
            self.priority_detail_var.set("Brain data will load automatically once environment is ready.")
            return

        rows = build_progress_rows(self._last_brain_snapshot)
        learned_rows = build_learned_rows(
            self._last_brain_snapshot,
            existing_names=[r["name"] for r in rows],
        )

        if not rows and not learned_rows:
            self.priority_tree.insert(
                "",
                tk.END,
                values=("—", "No tracked items", "—", "—", "Pending"),
                tags=("empty",),
            )
            self.priority_detail_var.set("No progress data loaded yet.")
            return

        reselect_id: str | None = None
        active_timer_count = 0
        cooldown_count = 0
        for r in rows:
            iid = self.priority_tree.insert(
                "",
                tk.END,
                values=(
                    f"#{r['rank']}",
                    r["name"],
                    r["timer_text"],
                    r["progress_bar"],
                    r["status_text"],
                ),
                tags=(r["tag"],),
            )
            self._building_row_map[iid] = r
            if selected_name and r["name"] == selected_name:
                reselect_id = iid
            if r.get("timer_active"):
                active_timer_count += 1
            if r.get("cooldown_active"):
                cooldown_count += 1

        for offset, ev in enumerate(learned_rows, start=len(rows) + 1):
            label_with_new = f"{ev['name']}  NEW"
            iid = self.priority_tree.insert(
                "",
                tk.END,
                values=(f"#{offset}", label_with_new, ev["time_text"], "Learned", ev["note"]),
                tags=("learned_item",),
            )
            self._building_row_map[iid] = ev
            if selected_name and label_with_new == selected_name:
                reselect_id = iid

        try:
            self.priority_tree.yview_moveto(y_pos)
        except Exception:
            pass

        if reselect_id:
            self.priority_tree.selection_set(reselect_id)
            self._update_selected_row_detail(reselect_id)
        else:
            learned_suffix = f" · {len(learned_rows)} learned" if learned_rows else ""
            self.priority_detail_var.set(
                f"{len(rows)} items · {active_timer_count} active timer(s) · {cooldown_count} on cooldown{learned_suffix}"
            )

    def _on_priority_row_selected(self, _event: Any = None) -> None:
        sel = self.priority_tree.selection()
        if sel:
            self._update_selected_row_detail(sel[0])

    def _update_selected_row_detail(self, item_id: str) -> None:
        row = self._building_row_map.get(item_id)
        if not row:
            return
        if row.get("is_learned"):
            self.priority_detail_var.set(
                f"Learned at {row['time_text']} · {row['name']} · {row['note']}"
            )
            return
        timer_part = (
            f"Timer {row['timer_text']} ({row['progress_pct']}% · {row['eta_text']})"
            if row.get("timer_active")
            else "No active timer"
        )
        if row.get("kind") == "building":
            prereqs = row.get("prerequisites") or []
            prereq_str = ", ".join(prereqs) if prereqs else "None"
            self.priority_detail_var.set(
                f"#{row['rank']} {row['name']} · {timer_part} · Priority {row['score_text'].strip()} · "
                f"{row['cooldown_label']} · Prereqs: {prereq_str}"
            )
        else:
            self.priority_detail_var.set(
                f"#{row['rank']} {row['name']} · {timer_part} · Priority {row['score_text'].strip()} ({row['tier']})"
            )

    # --- Environment Bootstrap & Brain Sync ---

    def _set_badge(self, text: str, fg: str, bg: str) -> None:
        self.status_badge.configure(text=text, fg=fg, bg=bg)

    def _bootstrap_async(self) -> None:
        def worker() -> None:
            try:
                ensure_environment_ready(
                    status_callback=lambda s: self._safe_after(
                        0, lambda msg=s: self.append_log(f"[SETUP] {msg}")
                    )
                )
                self._env_ready = True
                self._request_brain_refresh(force=True)
                port, _ = sanitize_adb_port(self.adb_port_var.get())
                adb_msg = try_auto_connect_adb(port)
                self._safe_after(0, lambda m=adb_msg: self._apply_adb_feedback(m))
                self._safe_after(
                    0,
                    lambda: self._set_badge("READY", THEME["success"], THEME["success_soft"]),
                )
                self._refresh_ollama_vision_status(auto_select=True)
            except Exception as e:
                err_text = str(e)
                self._safe_after(0, lambda err=err_text: self.append_log(f"[ERROR] Setup failed: {err}"))
                self._safe_after(
                    0,
                    lambda: self._set_badge("SETUP ERROR", THEME["danger"], THEME["danger_soft"]),
                )

        threading.Thread(target=worker, daemon=True).start()

    @staticmethod
    def _is_adb_connected_message(adb_msg: str) -> bool:
        low = str(adb_msg or "").lower()
        if any(err in low for err in ("cannot", "unable", "failed", "not found", "timed out", "error", "refused")):
            return False
        return "connected to" in low or "already connected" in low

    def _set_adb_button_connected(self, connected: bool) -> None:
        if not hasattr(self, "btn_connect_adb"):
            return
        if connected:
            self.btn_connect_adb.configure(text="✓  ADB Connected")
            self.btn_connect_adb.set_palette(
                bg="#143528",
                hover_bg="#1A4635",
                press_bg="#0F2A20",
                border_color=THEME["success"],
                fg="#4ADE80",
            )
        else:
            self.btn_connect_adb.configure(text="Connect BlueStacks ADB")
            self.btn_connect_adb.set_palette(
                bg=THEME["blue"],
                hover_bg=THEME["blue_hover"],
                press_bg=THEME["blue_press"],
                border_color=THEME["blue_border"],
                fg="#FFFFFF",
            )

    def _apply_adb_feedback(self, adb_msg: str, from_button: bool = False) -> None:
        self.append_log(f"[ADB] {adb_msg}")
        short = adb_msg.splitlines()[0] if adb_msg else "No ADB output"
        self.adb_status_var.set(short)
        if from_button:
            self._set_adb_button_connected(self._is_adb_connected_message(adb_msg))

    def _request_brain_refresh(self, force: bool = False) -> None:
        if self._brain_loading or self._closing:
            return

        current_mtime: float | None = None
        try:
            if os.path.exists(BRAIN_FILE_PATH):
                current_mtime = os.path.getmtime(BRAIN_FILE_PATH)
        except OSError:
            current_mtime = None

        if not force and self._last_brain_snapshot is not None:
            if current_mtime is not None and current_mtime == self._last_brain_mtime:
                if self._has_active_cooldowns():
                    self._safe_after(0, self._render_priority_table)
                return

        self._brain_loading = True

        def worker() -> None:
            try:
                data = load_brain_safe()
                mtime_after: float | None = None
                try:
                    if os.path.exists(BRAIN_FILE_PATH):
                        mtime_after = os.path.getmtime(BRAIN_FILE_PATH)
                except OSError:
                    pass

                if data is not None:
                    self._last_brain_mtime = mtime_after
                    self._safe_after(0, lambda d=data: self._apply_brain_snapshot(d))
            finally:
                self._brain_loading = False

        threading.Thread(target=worker, daemon=True).start()

    def _apply_brain_snapshot(self, brain: dict[str, Any]) -> None:
        self._last_brain_snapshot = brain
        self._last_brain_sync_str = time.strftime("%H:%M:%S")
        self.stats_sync_var.set(f"Synced {self._last_brain_sync_str}")

        stats = extract_stats(brain)
        for key, _ in STAT_DEFINITIONS:
            self.stat_vars[key].set(f"{stats[key]:,}")
        self.stats_var.set(format_stats_line(stats))
        self._render_priority_table()

    def refresh_brain_clicked(self) -> None:
        self.stats_sync_var.set("Refreshing...")
        self._request_brain_refresh(force=True)

    # --- User Actions (ADB, Bot, Learner, Reset Brain) ---

    def connect_adb_clicked(self) -> None:
        if self._connecting_adb:
            return

        port, valid = sanitize_adb_port(self.adb_port_var.get())
        if not valid:
            self.adb_port_var.set(port)
            self.append_log(f"[WARNING] Invalid ADB port entered — reverted to default {port}.")

        self._connecting_adb = True
        self._set_button_enabled(self.btn_connect_adb, False)

        def worker() -> None:
            try:
                msg = try_auto_connect_adb(port)
                self._safe_after(0, lambda m=msg: self._apply_adb_feedback(m, from_button=True))
            finally:
                self._connecting_adb = False
                self._safe_after(0, lambda: self._set_button_enabled(self.btn_connect_adb, True))

        threading.Thread(target=worker, daemon=True).start()

    def start_bot(self, reset_first: bool = False) -> None:
        if self._starting_bot or (self.bot_proc and self.bot_proc.poll() is None):
            return

        port, valid = sanitize_adb_port(self.adb_port_var.get())
        if not valid:
            self.adb_port_var.set(port)
            self.append_log(f"[WARNING] Invalid ADB port entered — using default {port}.")

        use_vision = True
        vision_model = sanitize_vision_model(self.vision_model_var.get())
        if vision_model != self.vision_model_var.get().strip():
            self.vision_model_var.set(vision_model)

        self._starting_bot = True
        self._set_button_enabled(self.btn_start_bot, False)
        self._set_badge("STARTING...", THEME["warning"], THEME["warning_soft"])

        def worker() -> None:
            try:
                adb_msg = try_auto_connect_adb(port)
                self._safe_after(0, lambda m=adb_msg: self._apply_adb_feedback(m))

                py_exe = (
                    sys.executable
                    if is_frozen_bundle()
                    else (VENV_PYTHON if os.path.exists(VENV_PYTHON) else sys.executable)
                )
                cmd = build_bot_command(
                    py_exe=py_exe,
                    use_vision=use_vision,
                    vision_model=vision_model,
                    reset_first=reset_first,
                    debug=bool(self.debug_mode_var.get()),
                )
                flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
                proc = subprocess.Popen(cmd, cwd=DATA_DIR, creationflags=flags)

                def on_started() -> None:
                    self.bot_proc = proc
                    self._starting_bot = False
                    self._set_button_enabled(self.btn_start_bot, False)
                    self._set_button_enabled(self.btn_stop_bot, True)
                    self._set_badge("FARMING ACTIVE", THEME["success"], THEME["success_soft"])
                    self.append_log("[UI] Started Autonomous Farming Bot.")

                self._safe_after(0, on_started)
            except Exception as e:
                err = str(e)

                def on_error() -> None:
                    self._starting_bot = False
                    self._set_button_enabled(self.btn_start_bot, True)
                    self._set_button_enabled(self.btn_stop_bot, False)
                    self._set_badge("LAUNCH ERROR", THEME["danger"], THEME["danger_soft"])
                    self.append_log(f"[ERROR] Failed to start bot: {err}")

                self._safe_after(0, on_error)

        threading.Thread(target=worker, daemon=True).start()

    def stop_bot(self) -> None:
        if self.bot_proc and self.bot_proc.poll() is None:
            self.bot_proc.terminate()
            try:
                self.bot_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.bot_proc.kill()
        self.bot_proc = None
        self._starting_bot = False
        self._set_button_enabled(self.btn_start_bot, True)
        self._set_button_enabled(self.btn_stop_bot, False)
        self._set_badge("OFFLINE", THEME["danger"], THEME["danger_soft"])
        self.append_log("[UI] Stopped Farming Bot.")

    def toggle_learner(self) -> None:
        if self.teach_proc and self.teach_proc.poll() is None:
            self.teach_proc.terminate()
            try:
                self.teach_proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.teach_proc.kill()
            self.teach_proc = None
            self.btn_learner.set_palette(
                THEME["sky"], THEME["sky_hover"], THEME["sky_press"], THEME["sky_border"]
            )
            self.btn_learner.configure(text="👁  Start Learner")
            self.append_log("[UI] Stopped Background Gameplay Learner.")
        else:
            py_exe = (
                sys.executable
                if is_frozen_bundle()
                else (VENV_PYTHONW if os.path.exists(VENV_PYTHONW) else sys.executable)
            )
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            try:
                self.teach_proc = subprocess.Popen(
                    build_learner_command(py_exe),
                    cwd=DATA_DIR,
                    creationflags=flags,
                )
                self.btn_learner.set_palette(
                    THEME["red"], THEME["red_hover"], THEME["red_press"], THEME["red_border"]
                )
                self.btn_learner.configure(text="■  Stop Learner")
                self.append_log("[UI] Started Background Gameplay Learner (watching manual play).")
            except Exception as e:
                self.append_log(f"[ERROR] Failed to start Gameplay Learner: {e}")

    def reset_brain_clicked(self) -> None:
        if self._resetting_brain:
            return
        if not messagebox.askyesno(
            "Reset Brain",
            "Reset agent_brain.json back to default priorities and zero all stats?",
        ):
            return

        self._resetting_brain = True
        self._set_button_enabled(self.btn_reset_brain, False)
        was_running = self.bot_proc is not None and self.bot_proc.poll() is None
        if was_running:
            self.stop_bot()

        def worker() -> None:
            try:
                py_exe = (
                    sys.executable
                    if is_frozen_bundle()
                    else (VENV_PYTHON if os.path.exists(VENV_PYTHON) else sys.executable)
                )
                flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
                subprocess.run(
                    build_reset_brain_command(py_exe),
                    cwd=DATA_DIR,
                    check=True,
                    creationflags=flags,
                )

                def on_done() -> None:
                    self._resetting_brain = False
                    self._set_button_enabled(self.btn_reset_brain, True)
                    self.append_log("[UI] Brain reset to agent_brain.default.json.")
                    self._request_brain_refresh(force=True)
                    if was_running:
                        self.start_bot()

                self._safe_after(0, on_done)
            except Exception as e:
                err = str(e)

                def on_err() -> None:
                    self._resetting_brain = False
                    self._set_button_enabled(self.btn_reset_brain, True)
                    self.append_log(f"[ERROR] Brain reset failed: {err}")

                self._safe_after(0, on_err)

        threading.Thread(target=worker, daemon=True).start()

    # --- Polling Loop ---

    def _tail_log_file(self, path: str, pos_attr: str, source: str) -> None:
        if not os.path.exists(path):
            return
        try:
            file_size = os.path.getsize(path)
            current_pos = getattr(self, pos_attr)
            if file_size < current_pos:
                current_pos = 0
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                f.seek(current_pos)
                new_text = f.read()
                setattr(self, pos_attr, f.tell())
            if new_text:
                self.append_log(new_text, source=source)
        except OSError:
            pass

    def _poll_status_and_logs(self) -> None:
        if self._closing:
            return

        self._poll_tick += 1

        self._tail_log_file(IK_LOG, "log_pos", source="bot")
        self._tail_log_file(TEACH_LOG, "teach_log_pos", source="learner")

        if self._env_ready and (self._poll_tick % BRAIN_POLL_EVERY_TICKS == 0):
            self._request_brain_refresh(force=False)
        elif self._has_active_cooldowns():
            self._render_priority_table()

        if self.bot_proc and self.bot_proc.poll() is not None:
            exit_code = self.bot_proc.returncode
            self.bot_proc = None
            self._set_button_enabled(self.btn_start_bot, True)
            self._set_button_enabled(self.btn_stop_bot, False)
            self._set_badge("EXITED", THEME["warning"], THEME["warning_soft"])
            self.append_log(f"[WARNING] Farming Bot exited with code {exit_code}.")

        if self.teach_proc and self.teach_proc.poll() is not None:
            self.teach_proc = None
            self.btn_learner.set_palette(
                THEME["sky"], THEME["sky_hover"], THEME["sky_press"], THEME["sky_border"]
            )
            self.btn_learner.configure(text="👁  Start Learner")

        self._safe_after(POLL_INTERVAL_MS, self._poll_status_and_logs)

    # --- Setup & Diagnostics Modal ---

    def open_setup_modal(self) -> None:
        """Opens the Desktop Setup & Diagnostics dialog for first-time setup and shortcuts."""
        if self._setup_win is not None:
            try:
                if self._setup_win.winfo_exists():
                    self._setup_win.lift()
                    self._setup_win.focus_force()
                    return
            except Exception:
                self._setup_win = None

        win = tk.Toplevel(self.root)
        self._setup_win = win
        win.title("IK-Agent — Desktop Setup & Diagnostics")
        win.geometry("610x635")
        win.resizable(False, False)
        win.configure(bg=THEME["bg_canvas"])
        win.transient(self.root)

        if os.name == "nt" and os.path.exists(ICON_ICO):
            try:
                win.iconbitmap(ICON_ICO)
            except Exception:
                pass

        body = tk.Frame(win, bg=THEME["bg_canvas"], padx=18, pady=16)
        body.pack(fill=tk.BOTH, expand=True)

        tk.Label(
            body,
            text="Desktop Setup & Readiness Checklist",
            font=(self.ui_font, 13, "bold"),
            fg=THEME["text_primary"],
            bg=THEME["bg_canvas"],
            anchor="w",
        ).pack(fill=tk.X)

        tk.Label(
            body,
            text="Verify your environment, connect BlueStacks ADB, or pin IK-Agent to your Desktop.",
            font=(self.ui_font, 9),
            fg=THEME["text_secondary"],
            bg=THEME["bg_canvas"],
            anchor="w",
        ).pack(fill=tk.X, pady=(2, 12))

        checklist_card = tk.Frame(
            body,
            bg=THEME["bg_surface"],
            highlightbackground=THEME["border"],
            highlightthickness=1,
            padx=14,
            pady=8,
        )
        checklist_card.pack(fill=tk.BOTH, expand=True)

        env_var = tk.StringVar(
            value="Ready (venv active)" if self._env_ready else "Not ready — click Repair Env"
        )
        adb_var = tk.StringVar(value=self.adb_status_var.get())
        ollama_var = tk.StringVar(value="Checking local Ollama server...")
        shortcut_var = tk.StringVar(value=f"Install: {INSTALL_DIR}  |  Data: {DATA_DIR}")

        def add_row(title: str, status_var: Any, btn_text: str | None = None, cmd: Any = None) -> None:
            row = tk.Frame(checklist_card, bg=THEME["bg_surface"], pady=8)
            row.pack(fill=tk.X)
            left = tk.Frame(row, bg=THEME["bg_surface"])
            left.pack(side=tk.LEFT, fill=tk.X, expand=True)
            tk.Label(
                left,
                text=title,
                font=(self.ui_font, 9, "bold"),
                fg=THEME["text_primary"],
                bg=THEME["bg_surface"],
                anchor="w",
            ).pack(fill=tk.X)
            tk.Label(
                left,
                textvariable=status_var,
                font=(self.ui_font, 8),
                fg=THEME["text_secondary"],
                bg=THEME["bg_surface"],
                anchor="w",
            ).pack(fill=tk.X, pady=(2, 0))
            if btn_text and cmd:
                RoundedButton(
                    row,
                    text=btn_text,
                    command=cmd,
                    bg=THEME["slate"],
                    hover_bg=THEME["slate_hover"],
                    press_bg=THEME["slate_press"],
                    border_color=THEME["slate_border"],
                    fg=THEME["text_primary"],
                    font=(self.ui_font, 8, "bold"),
                    width=102,
                    height=28,
                    radius=6,
                    parent_bg=THEME["bg_surface"],
                ).pack(side=tk.RIGHT, padx=(10, 0))
            tk.Frame(checklist_card, bg=THEME["border"], height=1).pack(fill=tk.X)

        def run_repair_env() -> None:
            env_var.set("Checking & installing venv dependencies...")

            def worker() -> None:
                try:
                    ensure_environment_ready(
                        status_callback=lambda s: self._safe_after(0, lambda m=s: env_var.set(m))
                    )
                    self._env_ready = True
                    self._safe_after(0, lambda: env_var.set("Ready (venv verified)"))
                except Exception as exc:
                    self._safe_after(0, lambda e=str(exc): env_var.set(f"Error: {e}"))

            threading.Thread(target=worker, daemon=True).start()

        def run_test_adb() -> None:
            port, _ = sanitize_adb_port(self.adb_port_var.get())
            adb_var.set(f"Testing ADB on 127.0.0.1:{port}...")

            def worker() -> None:
                msg = try_auto_connect_adb(port)
                self._safe_after(0, lambda m=msg: (adb_var.set(m), self._apply_adb_feedback(m)))

            threading.Thread(target=worker, daemon=True).start()

        def run_check_ollama() -> None:
            ollama_var.set("Checking http://127.0.0.1:11434...")

            def worker() -> None:
                _ok, msg = check_ollama_status(self.vision_model_var.get())
                self._safe_after(0, lambda m=msg: ollama_var.set(m))

            threading.Thread(target=worker, daemon=True).start()

        def run_create_shortcut() -> None:
            ok, msg = create_desktop_shortcut()
            shortcut_var.set(msg)
            self.append_log(f"[UI] {msg}" if ok else f"[WARNING] {msg}")

        diag_var = tk.StringVar(
            value=f"Debug capture mode: {'ON (--debug)' if self.debug_mode_var.get() else 'OFF'}"
        )

        def toggle_debug_mode() -> None:
            new_val = not bool(self.debug_mode_var.get())
            self.debug_mode_var.set(new_val)
            self._persist_ui_preferences()
            state_lbl = "ON (--debug)" if new_val else "OFF"
            diag_var.set(f"Debug capture mode: {state_lbl} (applies on next Start Bot)")
            self.append_log(f"[UI] Debug Mode set to {state_lbl}.")

        def run_full_diagnostics() -> None:
            diag_var.set("Running diagnostics across templates, ADB, Ollama & brain...")
            port_val, _ = sanitize_adb_port(self.adb_port_var.get())
            model_val = sanitize_vision_model(self.vision_model_var.get())

            def worker() -> None:
                report = run_system_diagnostics(adb_port=port_val, vision_model=model_val)
                issue_cnt = len(report["issues"])
                summary = (
                    f"Diagnostics complete: {issue_cnt} issue(s) | "
                    f"Captures: {report['debug_captures']} | Check Live Logs"
                )
                self._safe_after(
                    0,
                    lambda s=summary, ls=report["lines"]: (
                        diag_var.set(s),
                        [self.append_log(line) for line in ls],
                    ),
                )

            threading.Thread(target=worker, daemon=True).start()

        add_row("1. Python Virtual Environment (venv)", env_var, "Repair Env", run_repair_env)
        add_row(
            "2. BlueStacks Display Settings",
            tk.StringVar(value="Landscape · 1920 × 1080 · Fixed DPI (240 or 320)"),
        )
        add_row("3. BlueStacks ADB Connection", adb_var, "Test ADB", run_test_adb)
        add_row("4. Local Ollama Vision (Optional)", ollama_var, "Check Ollama", run_check_ollama)
        def _knowledge_label() -> str:
            try:
                import knowledge_capture as _kc  # type: ignore

                st = _kc.get_knowledge_stats()
                cnt_txt = f"{st['total']} local ({st['unsynced']} unsynced)"
            except Exception:
                cnt_txt = "0 local"
            auto_txt = "Auto ON" if self.github_sync_var.get() else "Manual"
            return f"Crops: {cnt_txt} | GitHub: {auto_txt} ({self.github_branch_var.get()})"

        knowledge_var = tk.StringVar(value=_knowledge_label())

        def run_github_sync() -> None:
            knowledge_var.set("Uploading learned crops to GitHub...")
            repo_val = self.github_repo_var.get().strip()
            branch_val = self.github_branch_var.get().strip()
            token_val = self.github_token_var.get().strip()

            def worker() -> None:
                try:
                    import knowledge_capture as _kc  # type: ignore

                    res = _kc.sync_knowledge_to_github(
                        repo=repo_val,
                        branch=branch_val,
                        token=token_val or None,
                        max_items=15,
                    )
                    msg = str(res.get("message") or "Sync done.")
                    ok_sync = bool(res.get("ok"))
                except Exception as exc:
                    msg = f"GitHub sync error: {exc}"
                    ok_sync = False

                self._safe_after(
                    0,
                    lambda m=msg, ok=ok_sync: (
                        knowledge_var.set(f"{_knowledge_label()} — {m[:48]}"),
                        self.append_log(f"[KNOWLEDGE] {m}" if ok else f"[WARNING] {m}"),
                    ),
                )

            threading.Thread(target=worker, daemon=True).start()

        def open_github_config() -> None:
            cfg_win = tk.Toplevel(win)
            cfg_win.title("Knowledge Capture & GitHub Sync")
            cfg_win.geometry("440x310")
            cfg_win.resizable(False, False)
            cfg_win.configure(bg=THEME["bg_canvas"])
            cfg_win.transient(win)

            frm = tk.Frame(cfg_win, bg=THEME["bg_canvas"], padx=16, pady=14)
            frm.pack(fill=tk.BOTH, expand=True)

            tk.Label(
                frm,
                text="Learned Photo Crop & GitHub Knowledge Sync",
                font=(self.ui_font, 11, "bold"),
                fg=THEME["text_primary"],
                bg=THEME["bg_canvas"],
                anchor="w",
            ).pack(fill=tk.X, pady=(0, 8))

            def add_field(lbl: str, var: Any, masked: bool = False) -> None:
                tk.Label(
                    frm,
                    text=lbl,
                    font=(self.ui_font, 8),
                    fg=THEME["text_secondary"],
                    bg=THEME["bg_canvas"],
                    anchor="w",
                ).pack(fill=tk.X)
                tk.Entry(
                    frm,
                    textvariable=var,
                    show="*" if masked else "",
                    bg=THEME["bg_input"],
                    fg=THEME["text_primary"],
                    insertbackground=THEME["text_primary"],
                    relief=tk.FLAT,
                ).pack(fill=tk.X, pady=(2, 6))

            add_field("GitHub Repo (owner/repo):", self.github_repo_var)
            add_field("Target Branch (e.g. knowledge):", self.github_branch_var)
            add_field("GitHub Token (or set IK_GITHUB_TOKEN env):", self.github_token_var, masked=True)

            tog_row = tk.Frame(frm, bg=THEME["bg_canvas"], pady=4)
            tog_row.pack(fill=tk.X)

            cap_btn = RoundedButton(
                tog_row,
                text=f"Photo Crop: {'ON' if self.knowledge_capture_var.get() else 'OFF'}",
                command=lambda: (
                    self.knowledge_capture_var.set(not self.knowledge_capture_var.get()),
                    cap_btn.configure(text=f"Photo Crop: {'ON' if self.knowledge_capture_var.get() else 'OFF'}"),
                ),
                bg=THEME["slate"],
                hover_bg=THEME["slate_hover"],
                press_bg=THEME["slate_press"],
                border_color=THEME["slate_border"],
                fg=THEME["text_primary"],
                font=(self.ui_font, 8, "bold"),
                width=124,
                height=28,
                radius=6,
                parent_bg=THEME["bg_canvas"],
            )
            cap_btn.pack(side=tk.LEFT)

            sync_btn = RoundedButton(
                tog_row,
                text=f"Auto-Sync GitHub: {'ON' if self.github_sync_var.get() else 'OFF'}",
                command=lambda: (
                    self.github_sync_var.set(not self.github_sync_var.get()),
                    sync_btn.configure(text=f"Auto-Sync GitHub: {'ON' if self.github_sync_var.get() else 'OFF'}"),
                ),
                bg=THEME["slate"],
                hover_bg=THEME["slate_hover"],
                press_bg=THEME["slate_press"],
                border_color=THEME["slate_border"],
                fg=THEME["text_primary"],
                font=(self.ui_font, 8, "bold"),
                width=164,
                height=28,
                radius=6,
                parent_bg=THEME["bg_canvas"],
            )
            sync_btn.pack(side=tk.LEFT, padx=(8, 0))

            def save_and_close() -> None:
                self._persist_ui_preferences()
                knowledge_var.set(_knowledge_label())
                self.append_log(
                    f"[KNOWLEDGE] Updated GitHub sync ({self.github_repo_var.get()}@{self.github_branch_var.get()}, "
                    f"auto={'ON' if self.github_sync_var.get() else 'OFF'})."
                )
                cfg_win.destroy()

            RoundedButton(
                frm,
                text="Save Settings",
                command=save_and_close,
                bg=THEME["blue"],
                hover_bg=THEME["blue_hover"],
                press_bg=THEME["blue_press"],
                border_color=THEME["blue_border"],
                fg="#FFFFFF",
                font=(self.ui_font, 9, "bold"),
                width=130,
                height=32,
                radius=7,
                parent_bg=THEME["bg_canvas"],
            ).pack(side=tk.RIGHT, pady=(8, 0))

        add_row("5. Debug Mode & Diagnostics", diag_var, "Toggle Debug", toggle_debug_mode)
        tester_var = tk.StringVar(value="Non-destructive template, brain, OCR & live ADB probe")

        def run_tester_agent() -> None:
            tester_var.set("Running Test Agent checks...")
            port_val, _ = sanitize_adb_port(self.adb_port_var.get())
            model_val = sanitize_vision_model(self.vision_model_var.get())

            def worker() -> None:
                try:
                    import test_agent as _ta  # type: ignore

                    rep = _ta.run_test_agent(
                        mode="auto",
                        adb_port=port_val,
                        vision_model=model_val,
                        test_vision=False,
                        include_unit=False,
                    )
                    status_txt = "PASS — All checks passed (see Live Logs)" if rep["passed"] else "WARN/FAIL — Check Live Logs"
                    lines = rep.get("lines", [])
                except Exception as exc:
                    status_txt = f"Tester error: {exc}"
                    lines = [f"[TESTER] (FAIL): {exc}"]

                self._safe_after(
                    0,
                    lambda s=status_txt, ls=lines: (
                        tester_var.set(s),
                        [self.append_log(line) for line in ls],
                    ),
                )

            threading.Thread(target=worker, daemon=True).start()

        add_row("6. Knowledge Crops & GitHub Sync", knowledge_var, "Sync GitHub", run_github_sync)
        add_row("7. Test Agent (Safe Live & Dry Probe)", tester_var, "Run Tester", run_tester_agent)

        footer = tk.Frame(body, bg=THEME["bg_canvas"], pady=12)
        footer.pack(fill=tk.X)

        tk.Label(
            footer,
            textvariable=shortcut_var,
            font=(self.ui_font, 8),
            fg=THEME["text_muted"],
            bg=THEME["bg_canvas"],
            anchor="w",
        ).pack(fill=tk.X, pady=(0, 8))

        btn_row = tk.Frame(footer, bg=THEME["bg_canvas"])
        btn_row.pack(fill=tk.X)

        RoundedButton(
            btn_row,
            text="Create Desktop Shortcut",
            command=run_create_shortcut,
            bg=THEME["blue"],
            hover_bg=THEME["blue_hover"],
            press_bg=THEME["blue_press"],
            border_color=THEME["blue_border"],
            fg="#FFFFFF",
            font=(self.ui_font, 9, "bold"),
            width=182,
            height=34,
            radius=7,
            parent_bg=THEME["bg_canvas"],
        ).pack(side=tk.LEFT)

        RoundedButton(
            btn_row,
            text="Run Diagnostics",
            command=run_full_diagnostics,
            bg=THEME["sky"],
            hover_bg=THEME["sky_hover"],
            press_bg=THEME["sky_press"],
            border_color=THEME["sky_border"],
            fg="#FFFFFF",
            font=(self.ui_font, 9, "bold"),
            width=136,
            height=34,
            radius=7,
            parent_bg=THEME["bg_canvas"],
        ).pack(side=tk.LEFT, padx=(8, 0))

        RoundedButton(
            btn_row,
            text="GitHub Config",
            command=open_github_config,
            bg=THEME["slate"],
            hover_bg=THEME["slate_hover"],
            press_bg=THEME["slate_press"],
            border_color=THEME["slate_border"],
            fg=THEME["text_primary"],
            font=(self.ui_font, 9, "bold"),
            width=120,
            height=34,
            radius=7,
            parent_bg=THEME["bg_canvas"],
        ).pack(side=tk.LEFT, padx=(8, 0))

        def close_modal(_evt: Any = None) -> None:
            self._setup_win = None
            try:
                win.destroy()
            except Exception:
                pass

        RoundedButton(
            btn_row,
            text="Close",
            command=close_modal,
            bg=THEME["slate"],
            hover_bg=THEME["slate_hover"],
            press_bg=THEME["slate_press"],
            border_color=THEME["slate_border"],
            fg=THEME["text_primary"],
            font=(self.ui_font, 9, "bold"),
            width=86,
            height=34,
            radius=7,
            parent_bg=THEME["bg_canvas"],
        ).pack(side=tk.RIGHT)

        win.protocol("WM_DELETE_WINDOW", close_modal)
        win.bind("<Escape>", close_modal)
        run_check_ollama()

    def on_close(self) -> None:
        self._closing = True
        self._persist_ui_preferences()
        if self.bot_proc and self.bot_proc.poll() is None:
            self.bot_proc.terminate()
            try:
                self.bot_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.bot_proc.kill()
        self.bot_proc = None

        if self.teach_proc and self.teach_proc.poll() is None:
            self.teach_proc.terminate()
            try:
                self.teach_proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.teach_proc.kill()
        self.teach_proc = None

        self.root.destroy()


def dispatch_worker_mode(argv: list[str] | None = None) -> bool:
    """
    Executes bundled bot/learner/reset workers when launched from a standalone
    PyInstaller .exe without requiring Python to be installed on the user's PC.
    Returns True if a worker mode handled execution, False for normal GUI startup.
    """
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        return False

    mode = args[0]
    if mode not in (
        "--worker-bot",
        "--worker-learner",
        "--worker-reset-brain",
        "--worker-learn-video",
        "--worker-test-agent",
    ):
        return False

    if BASE_DIR not in sys.path:
        sys.path.insert(0, BASE_DIR)
    if os.path.isdir(DATA_DIR):
        os.chdir(DATA_DIR)

    if mode == "--worker-reset-brain":
        import brain_lock as _brain_lock  # type: ignore

        _brain_lock.reset_brain()
        return True

    script_map = {
        "--worker-bot": BOT_SCRIPT,
        "--worker-learner": TEACH_SCRIPT,
        "--worker-learn-video": LEARN_VIDEO_SCRIPT,
        "--worker-test-agent": TEST_AGENT_SCRIPT,
    }
    script_path = script_map[mode]
    if not os.path.exists(script_path):
        raise FileNotFoundError(f"Bundled worker script missing: {script_path}")

    sys.argv = [script_path, *args[1:]]
    runpy.run_path(script_path, run_name="__main__")
    return True


def main() -> None:
    if not is_frozen_bundle():
        reexec_with_venv_if_needed()
        enforce_supported_python_version()
    if dispatch_worker_mode():
        return
    if tk is None:
        raise RuntimeError("Tkinter is required to launch the IK-Agent desktop UI.")
    _enable_windows_dpi_awareness()
    root = tk.Tk()
    IKAgentDashboard(root)
    root.mainloop()


if __name__ == "__main__":
    main()