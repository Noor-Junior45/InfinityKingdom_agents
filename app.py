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
import zipfile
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


APP_VERSION = "1.1.1"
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
def get_current_debug_log_path(data_dir: str | None = None, now: Any = None) -> str:
    """Returns today's technical debug log path (get_data_dir()/logs/debug-YYYY-MM-DD.log)."""
    base = data_dir if data_dir is not None else DATA_DIR
    try:
        import data_store as _ds  # type: ignore

        return _ds.get_debug_log_path(now=now, data_dir=base)
    except Exception:
        stamp = time.strftime("%Y-%m-%d")
        return os.path.join(base, "logs", f"debug-{stamp}.log")


def resolve_log_file_path(data_dir: str | None = None, now: Any = None) -> str:
    """Locates the active daily log file on disk (creating an empty today debug log if none exists)."""
    base = data_dir if data_dir is not None else DATA_DIR
    debug_path = get_current_debug_log_path(data_dir=base, now=now)
    logs_dir = os.path.dirname(debug_path)
    os.makedirs(logs_dir, exist_ok=True)
    if os.path.isfile(debug_path):
        return debug_path

    try:
        import data_store as _ds  # type: ignore

        diary_path = _ds.get_diary_log_path(now=now, data_dir=base)
    except Exception:
        diary_path = os.path.join(logs_dir, f"{time.strftime('%Y-%m-%d')}.log")
    if os.path.isfile(diary_path):
        return diary_path

    try:
        candidates = [
            os.path.join(logs_dir, name)
            for name in os.listdir(logs_dir)
            if name.lower().endswith(".log") and os.path.isfile(os.path.join(logs_dir, name))
        ]
        if candidates:
            candidates.sort(key=os.path.getmtime, reverse=True)
            return candidates[0]
    except OSError:
        pass

    try:
        with open(debug_path, "a", encoding="utf-8"):
            pass
    except OSError:
        return logs_dir
    return debug_path


def open_log_file_on_system(
    log_path: str | None = None,
    *,
    data_dir: str | None = None,
    platform_name: str | None = None,
    startfile_fn: Any = None,
    popen_fn: Any = None,
) -> tuple[bool, str]:
    """Locates and opens the log file on the user's computer using the OS file handler."""
    target = os.path.abspath(log_path) if log_path else os.path.abspath(resolve_log_file_path(data_dir=data_dir))
    plat = (platform_name if platform_name is not None else sys.platform).lower()
    opener_popen = popen_fn if popen_fn is not None else subprocess.Popen

    try:
        if plat.startswith("win") or plat == "nt":
            sf = startfile_fn if startfile_fn is not None else getattr(os, "startfile", None)
            if sf is not None:
                try:
                    sf(target)
                    return True, target
                except OSError:
                    pass
            opener_popen(["explorer", f"/select,{target}"])
            return True, target
        if plat == "darwin":
            opener_popen(["open", target])
            return True, target
        opener_popen(["xdg-open", target])
        return True, target
    except Exception as exc:
        return False, str(exc)


TEACH_LOG = os.path.join(DATA_DIR, "teach_agent.log")
TEACH_PID_FILE = os.path.join(DATA_DIR, "teach_agent.pid")
BOT_PID_FILE = os.path.join(DATA_DIR, "bot.pid")
BRAIN_FILE_PATH = os.path.join(DATA_DIR, "agent_brain.json")


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        import psutil  # type: ignore

        if not psutil.pid_exists(pid):
            return False
        try:
            proc = psutil.Process(pid)
            if proc.status() == psutil.STATUS_ZOMBIE:
                return False
        except Exception:
            pass
        return True
    except ImportError:
        pass
    if os.name == "nt":
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _read_running_pid_from_file(
    target: str,
    *,
    pid_exists_fn: Any = None,
    expected_tokens: tuple[str, ...] = (),
) -> int | None:
    if not target or not os.path.isfile(target):
        return None
    try:
        with open(target, "r", encoding="utf-8") as fh:
            raw = fh.read().strip()
        pid = int(raw)
    except (OSError, ValueError):
        return None
    if pid <= 0 or pid == os.getpid():
        return None
    checker = pid_exists_fn if pid_exists_fn is not None else _pid_is_alive
    try:
        if not checker(pid):
            return None
    except Exception:
        return None
    if pid_exists_fn is None and expected_tokens:
        try:
            import psutil  # type: ignore

            proc = psutil.Process(pid)
            cmdline = proc.cmdline() or []
            if not cmdline:
                return None
            joined = " ".join(str(part) for part in cmdline).lower()
            if not any(tok in joined for tok in expected_tokens):
                return None
        except Exception as exc:
            if exc.__class__.__name__ == "AccessDenied" or isinstance(exc, PermissionError):
                return None
    return pid


def _terminate_pid_with_file(pid: int, target: str) -> bool:
    if pid <= 0 or pid == os.getpid():
        return False
    stopped = False
    try:
        import psutil  # type: ignore

        proc = psutil.Process(pid)
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except Exception:
            proc.kill()
        stopped = True
    except Exception:
        try:
            if os.name == "nt":
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T", "/F"],
                    capture_output=True,
                    timeout=4,
                    creationflags=flags,
                )
            else:
                os.kill(pid, 15)
            stopped = True
        except Exception:
            stopped = False

    if target and os.path.isfile(target):
        try:
            with open(target, "r", encoding="utf-8") as fh:
                if fh.read().strip() == str(pid):
                    os.remove(target)
        except OSError:
            pass
    return stopped


def get_running_learner_pid(
    pid_file: str | None = None,
    *,
    pid_exists_fn: Any = None,
) -> int | None:
    """Returns the live PID from teach_agent.pid if an active Learner process is running."""
    target = pid_file if pid_file is not None else TEACH_PID_FILE
    return _read_running_pid_from_file(
        target,
        pid_exists_fn=pid_exists_fn,
        expected_tokens=("teach_agent.py", "--worker-learner"),
    )


def terminate_learner_pid(pid: int, pid_file: str | None = None) -> bool:
    """Terminates a background Learner PID cleanly and cleans up its PID file."""
    target = pid_file if pid_file is not None else TEACH_PID_FILE
    return _terminate_pid_with_file(pid, target)


def get_running_bot_pid(
    pid_file: str | None = None,
    *,
    pid_exists_fn: Any = None,
) -> int | None:
    """Returns the live PID from bot.pid if an active Farming Bot process is running."""
    target = pid_file if pid_file is not None else BOT_PID_FILE
    return _read_running_pid_from_file(
        target,
        pid_exists_fn=pid_exists_fn,
        expected_tokens=("bot.py", "--worker-bot"),
    )


def terminate_bot_pid(pid: int, pid_file: str | None = None) -> bool:
    """Terminates an attached Farming Bot PID cleanly and cleans up its PID file."""
    target = pid_file if pid_file is not None else BOT_PID_FILE
    return _terminate_pid_with_file(pid, target)

MAX_LOG_LINES = 2000
POLL_INTERVAL_MS = 1500
ARCHIVE_INTERVAL_MS = 24 * 60 * 60 * 1000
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


_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_BRAILLE_SPINNER_RE = re.compile(r"[\u2800-\u28ff]+")
_OLLAMA_PCT_RE = re.compile(r"(\d{1,3})\s*%")
_OLLAMA_BYTES_RE = re.compile(
    r"(\d+(?:\.\d+)?\s*[KMGTP]?B\s*/\s*\d+(?:\.\d+)?\s*[KMGTP]?B)",
    re.IGNORECASE,
)
_OLLAMA_SPEED_RE = re.compile(r"(\d+(?:\.\d+)?\s*[KMGTP]?B/s)", re.IGNORECASE)


def format_ollama_pull_progress_line(
    model_name: str,
    target: str,
    raw_segment: str,
    bar_width: int = 16,
) -> str | None:
    """Normalizes an Ollama pull stdout chunk into ONE compact single-line horizontal progress string."""
    if not raw_segment:
        return None
    cleaned = _ANSI_ESCAPE_RE.sub("", str(raw_segment))
    cleaned = _BRAILLE_SPINNER_RE.sub(" ", cleaned)
    cleaned = " ".join(cleaned.replace("\r", " ").replace("\n", " ").split()).strip()
    if not cleaned:
        return None

    low = cleaned.lower()
    width = max(8, min(24, int(bar_width)))
    label = (model_name or target or "model").strip()

    if "error" in low:
        return f"[ERROR] Ollama pull ({target}): {cleaned}"

    pct_match = _OLLAMA_PCT_RE.search(cleaned)
    if pct_match:
        pct = max(0, min(100, int(pct_match.group(1))))
        filled = int(round((pct / 100.0) * width))
        bar = ("█" * filled) + ("░" * (width - filled))
        extras: list[str] = []
        bytes_match = _OLLAMA_BYTES_RE.search(cleaned)
        if bytes_match:
            extras.append(" ".join(bytes_match.group(1).split()))
        speed_match = _OLLAMA_SPEED_RE.search(cleaned)
        if speed_match:
            extras.append(" ".join(speed_match.group(1).split()))
        suffix = f" · {' · '.join(extras)}" if extras else ""
        return f"[OLLAMA] Pulling {label} [{bar}] {pct:3d}%{suffix}"

    if "success" in low:
        return f"[OLLAMA] Pulling {label} [{'█' * width}] 100% · complete"

    if any(
        kw in low
        for kw in ("pulling", "verifying", "writing manifest", "removing any unused")
    ):
        short_status = cleaned[:36].rstrip()
        return f"[OLLAMA] Pulling {label} [{'░' * width}] {short_status}"

    return None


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
    """Constructs the brain backup + reset subprocess command line (source or standalone .exe)."""
    use_frozen = is_frozen_bundle() if frozen is None else frozen
    if use_frozen:
        return [py_exe, "--worker-reset-brain"]
    return [
        py_exe,
        "-c",
        "from brain_lock import snapshot_brain_version, reset_brain; "
        "fname = snapshot_brain_version(label='before-reset'); "
        "reset_brain(); "
        "print(fname)",
    ]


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


def format_stats_line(
    stats: dict[str, int],
    idle_pct: float = 0.0,
) -> str:
    """Formats the compact single-row dashboard metrics bar matching the desktop layout."""
    idle_val = max(0.0, float(idle_pct or 0.0))
    parts = [
        f"Cycles: {int(stats.get('cycles', 0) or 0):,}",
        f"Upgrades: {int(stats.get('upgrades_started', 0) or 0):,}",
        f"Troops: {int(stats.get('troops_trained', 0) or 0):,}",
        f"Research: {int(stats.get('research_started', 0) or 0):,}",
        f"Farmed: {int(stats.get('resources_gathered', 0) or 0):,}",
        f"Idle: {idle_val:.0f}%",
    ]
    return " | ".join(parts)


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


HUMAN_PAUSE_WINDOW_SECONDS = 60.0
PAUSED_TIMER_RE = re.compile(r"\[PAUSED TIMER\]\s*Bot start in\s+(\d+)s", re.IGNORECASE)
FREEZE_RECOVERY_LOG_TOKENS: tuple[str, ...] = (
    "[ollama watchdog]",
    "[freeze",
    "freeze detected",
    "frozen_same_screen",
    "no active task performing",
    "60s page inactivity",
    "[recovery",
    "[vision recovery]",
    "[24/7 recovery]",
    "[overlay exit]",
    "return to city",
    "returning to city home screen",
    "returned to home screen",
    "recovered to city",
    "recovery to city",
    "restarted into foreground",
    "cleanly on city screen",
    "to the city home screen",
    "back to city home screen",
)


def is_freeze_or_recovery_log(line: str) -> bool:
    """Returns True for 1-minute freeze detection and automatic home-screen recovery log lines."""
    low = str(line or "").lower()
    return any(tok in low for tok in FREEZE_RECOVERY_LOG_TOKENS)


def format_human_pause_timer_line(
    seconds_left: int,
    stamp: str | None = None,
    resumed: bool = False,
) -> str:
    """Formats the single updating 60s human-intervention countdown log line."""
    ts = stamp or time.strftime("%Y-%m-%d %H:%M:%S")
    if resumed:
        return f"{ts} [PAUSED TIMER] Bot start in 0s (resumed)."
    sec = max(0, min(int(HUMAN_PAUSE_WINDOW_SECONDS), int(seconds_left)))
    return f"{ts} [PAUSED TIMER] Bot start in {sec}s (resets on your tap)."


def read_live_human_pause_remaining(
    data_dir: str | None = None,
    now: float | None = None,
) -> tuple[bool, float]:
    """Reads remaining seconds from human_activity.json when heartbeat is fresh (<= 30s)."""
    base = data_dir or DATA_DIR
    path = os.path.join(base, "human_activity.json")
    cur_now = float(now if now is not None else time.time())
    try:
        if not os.path.isfile(path):
            return False, 0.0
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            return False, 0.0
        hb = float(data.get("heartbeat_ts", 0.0) or 0.0)
        if hb <= 0.0 or (cur_now - hb) > 30.0:
            return False, 0.0
        last_tap = float(data.get("last_human_tap_ts", 0.0) or 0.0)
        if last_tap <= 0.0:
            return False, 0.0
        elapsed = cur_now - last_tap
        if 0.0 <= elapsed < HUMAN_PAUSE_WINDOW_SECONDS:
            return True, max(0.0, HUMAN_PAUSE_WINDOW_SECONDS - elapsed)
    except Exception:
        pass
    return False, 0.0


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
    if any(
        tok in upper
        for tok in (
            "[WARNING]",
            "[WARN]",
            "COOLDOWN",
            "NO ACTIVE ADB",
            "[PAUSED]",
            "[PAUSED TIMER]",
            "[HUMAN PAUSE]",
            "PAUSED: USER ACTIVE",
            "[PLANNER FALLBACK]",
        )
    ):
        return "warning"
    if "[LEARNED]" in upper or "[LEARNED " in upper:
        return "learned"
    if any(
        tok in upper
        for tok in ("[RESUME]", "[UNLOCKED]", "[ADAPTIVE]", "[VISION", "[KNOWLEDGE]", "UPGRADE STARTED", "CONNECTED TO", "READY", "SUCCESS")
    ):
        return "success"
    if any(tok in upper for tok in ("[UI]", "[ADB]", "[SETUP]", "[DEBUG", "[DIAG]", "[PLANNER]", "[REFLECT]", "[SKILLS]", "[PLAYBOOK]")):
        return "system"
    return "info"


def _entry_matches_log_level(text: str, level: str, level_filter: str) -> bool:
    if level_filter == "all":
        return True
    if level_filter == "info":
        return level in ("info", "success", "learned", "system")
    if level_filter == "recovery":
        return is_freeze_or_recovery_log(text)
    return level == level_filter


def filter_log_lines(
    entries: list[tuple[str, str]] | collections.deque[tuple[str, str]],
    level_filter: str,
) -> list[tuple[str, str]]:
    """Filters buffered (text, level) log entries by active severity or Freeze/Home filter."""
    if level_filter == "all":
        return list(entries)
    return [e for e in entries if _entry_matches_log_level(e[0], e[1], level_filter)]


ERROR_CODE_GUIDE: tuple[dict[str, Any], ...] = (
    {
        "code": "Code 1",
        "title": "Bot / Startup Error",
        "meaning": "Bot process stopped due to a runtime exception or startup failure.",
        "fix": "Read red [ERROR] lines on left, click Connect BlueStacks ADB, then click Start Bot.",
        "tokens": ("exited with code 1", "exit code 1", "return code 1", "failed to start bot"),
    },
    {
        "code": "Code 2",
        "title": "Invalid Command / Flag",
        "meaning": "Wrong CLI flag or broken script argument was passed at launch.",
        "fix": "Launch IK-Agent normally via IK-Agent.exe or python app.py without custom arguments.",
        "tokens": ("exited with code 2", "exit code 2", "unrecognized arguments"),
    },
    {
        "code": "Code 130",
        "title": "Manual Interrupt (Ctrl+C)",
        "meaning": "Bot or terminal worker was stopped manually via Ctrl+C interrupt.",
        "fix": "Normal manual stop. Click Start Bot whenever you want 24/7 automation back.",
        "tokens": ("exited with code 130", "exit code 130", "keyboardinterrupt"),
    },
    {
        "code": "0xC000013A",
        "title": "Code 3221225786 (Closed)",
        "meaning": "Windows closed the background console or killed the process externally.",
        "fix": "Click Start Bot again; avoid closing console windows while the agent runs.",
        "tokens": ("3221225786", "0xc000013a", "-1073741510"),
    },
    {
        "code": "0xC0000005",
        "title": "Code 3221225477 (Native Crash)",
        "meaning": "OpenCV or ONNX graphics/OCR runtime hit a Windows memory access fault.",
        "fix": "Switch BlueStacks graphics to OpenGL, update GPU drivers, or reinstall deps.",
        "tokens": ("3221225477", "0xc0000005", "-1073741819", "access violation"),
    },
    {
        "code": "WinError 10061",
        "title": "Ollama Vision Offline",
        "meaning": "Local Ollama Vision server (port 11434) is not running or refused connection.",
        "fix": "Start Ollama ('ollama serve') or wait for auto-start; OCR + template matching still run.",
        "tokens": ("10061", "actively refused", "ollama is offline", "make sure ollama is running"),
    },
    {
        "code": "TIMED OUT",
        "title": "Ollama / ADB Timeout",
        "meaning": "Vision AI inference or ADB shell command took longer than 15-20s.",
        "fix": "Pick lighter 'moondream' model in Vision Eyes or restart frozen BlueStacks.",
        "tokens": ("timed out", "timeout"),
    },
    {
        "code": "ADB Offline",
        "title": "BlueStacks Disconnected",
        "meaning": "Cannot connect to BlueStacks emulator on the configured ADB port.",
        "fix": "In BlueStacks Settings -> Advanced, enable ADB, verify port (5555), click Connect ADB.",
        "tokens": (
            "no active adb",
            "adb disconnected",
            "cannot connect",
            "unable to connect",
            "failed to connect",
            "device offline",
        ),
    },
    {
        "code": "BS Retry 3/3",
        "title": "Emulator Launch Limit",
        "meaning": "Watchdog failed to relaunch BlueStacks after 3 consecutive attempts.",
        "fix": "Open BlueStacks manually once to City screen, then click Start Bot.",
        "tokens": ("retry limit", "failed after 3", "hd-player.exe"),
    },
    {
        "code": "Circuit Breaker",
        "title": "Repeated Recovery Fails",
        "meaning": "Game screen stayed stuck across multiple consecutive recovery attempts.",
        "fix": "Return to Infinity Kingdom City screen inside BlueStacks and click Start Bot.",
        "tokens": ("circuit breaker", "repeated failure"),
    },
    {
        "code": "Safety Blocked",
        "title": "No-Gem / Hourly Cap Guard",
        "meaning": "Safety rule blocked a gem spend, occupied PvP tile, or hit the hourly cap.",
        "fix": "Built-in account safety protection — automation resumes automatically.",
        "tokens": ("safety blocked", "no-gems", "hourly action cap", "occupied"),
    },
    {
        "code": "Logged Out",
        "title": "Game Session Expired",
        "meaning": "Infinity Kingdom logged out or detected a login from another device.",
        "fix": "Sign back into your account inside BlueStacks; bot detects City screen and resumes.",
        "tokens": ("logged out", "other device", "session expired"),
    },
    {
        "code": "Learner Error",
        "title": "Touch Stream Lost",
        "meaning": "Auto Learner lost its ADB getevent listener (often after emulator restart).",
        "fix": "Click Connect BlueStacks ADB if offline, then click Start Learner.",
        "tokens": ("failed to start gameplay learner", "getevent", "[learner] [error]"),
    },
)


def match_error_guide_codes(entries: list[tuple[str, str]] | collections.deque[tuple[str, str]]) -> set[str]:
    """Returns ERROR_CODE_GUIDE codes matched by any recorded error/warning log line."""
    matched: set[str] = set()
    relevant_lines = [text.lower() for text, lvl in entries if lvl in ("error", "warning")]
    if not relevant_lines:
        return matched
    for item in ERROR_CODE_GUIDE:
        tokens = item.get("tokens", ())
        if any(tok in line for line in relevant_lines for tok in tokens):
            matched.add(str(item["code"]))
    return matched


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


def _clamp_int_cfg(raw: Any, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(raw)))
    except (TypeError, ValueError):
        return default


def _clamp_float_cfg(raw: Any, default: float, lo: float, hi: float) -> float:
    try:
        return round(max(lo, min(hi, float(raw))), 3)
    except (TypeError, ValueError):
        return default


def load_launcher_config(config_path: str = LAUNCHER_CONFIG) -> dict[str, Any]:
    """Loads persisted desktop UI preferences (separate from agent_brain.json)."""
    defaults: dict[str, Any] = {
        "adb_port": "5555",
        "use_vision": True,
        "use_ollama_planner": True,
        "embedding_model": "nomic-embed-text",
        "vision_model": "moondream",
        "autoscroll": True,
        "debug_mode": False,
        "pause_on_user_active": True,
        "bluestacks_path": "",
        "server_timezone": "UTC",
        "server_reset_hour": 0,
        "hourly_action_cap": 0,
        "human_delay_enabled": True,
        "human_delay_min": 0.35,
        "human_delay_max": 1.15,
        "stop_on_repeated_failure": False,
        "max_failed_recoveries": 5,
        "stuck_alert_minutes": 30,
        "planner_low_confidence_threshold": 0.65,
        "telegram_enabled": False,
        "telegram_bot_token": "",
        "telegram_chat_id": "",
        "discord_enabled": False,
        "discord_webhook_url": "",
    }
    legacy_removed_keys = (
        "github_sync_enabled",
        "github_repo",
        "github_branch",
        "github_token",
        "knowledge_capture",
        "privacy_acknowledged",
        "mode",
        "auto_restore_mode",
        "auto_mode_switch",
        "hourly_action_cap",
    )
    try:
        path = Path(config_path)
        if not path.exists():
            return defaults
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return defaults
        had_legacy_keys = any(k in raw for k in legacy_removed_keys)
        port, _ = sanitize_adb_port(str(raw.get("adb_port", "5555")))
        d_min = _clamp_float_cfg(raw.get("human_delay_min", 0.35), 0.35, 0.0, 5.0)
        d_max = _clamp_float_cfg(raw.get("human_delay_max", 1.15), 1.15, d_min, 10.0)
        cleaned = {
            "adb_port": port,
            "use_vision": bool(raw.get("use_vision", True)),
            "use_ollama_planner": bool(raw.get("use_ollama_planner", True)),
            "embedding_model": sanitize_vision_model(str(raw.get("embedding_model") or "nomic-embed-text")) if raw.get("embedding_model") else "nomic-embed-text",
            "vision_model": sanitize_vision_model(str(raw.get("vision_model", "moondream"))),
            "autoscroll": bool(raw.get("autoscroll", True)),
            "debug_mode": bool(raw.get("debug_mode", False)),
            "pause_on_user_active": bool(raw.get("pause_on_user_active", True)),
            "bluestacks_path": str(raw.get("bluestacks_path") or "").strip(),
            "server_timezone": str(raw.get("server_timezone") or "UTC").strip() or "UTC",
            "server_reset_hour": _clamp_int_cfg(raw.get("server_reset_hour", 0), 0, 0, 23),
            "human_delay_enabled": bool(raw.get("human_delay_enabled", True)),
            "human_delay_min": d_min,
            "human_delay_max": d_max,
            "stop_on_repeated_failure": bool(raw.get("stop_on_repeated_failure", False)),
            "max_failed_recoveries": _clamp_int_cfg(raw.get("max_failed_recoveries", 5), 5, 1, 50),
            "stuck_alert_minutes": _clamp_int_cfg(raw.get("stuck_alert_minutes", 30), 30, 5, 720),
            "planner_low_confidence_threshold": _clamp_float_cfg(raw.get("planner_low_confidence_threshold", 0.65), 0.65, 0.1, 0.95),
            "telegram_enabled": bool(raw.get("telegram_enabled", False)),
            "telegram_bot_token": str(raw.get("telegram_bot_token") or "").strip(),
            "telegram_chat_id": str(raw.get("telegram_chat_id") or "").strip(),
            "discord_enabled": bool(raw.get("discord_enabled", False)),
            "discord_webhook_url": str(raw.get("discord_webhook_url") or "").strip(),
        }
        if had_legacy_keys:
            try:
                tmp = Path(f"{config_path}.{os.getpid()}.tmp")
                tmp.write_text(json.dumps(cleaned, indent=2), encoding="utf-8")
                os.replace(str(tmp), config_path)
            except Exception:
                pass
        cleaned["hourly_action_cap"] = 0
        return cleaned
    except Exception:
        return defaults


def save_launcher_config(prefs: dict[str, Any], config_path: str = LAUNCHER_CONFIG) -> bool:
    """Persists UI preferences atomically to launcher_config.json (preserving omitted keys)."""
    try:
        base = load_launcher_config(config_path) if Path(config_path).exists() else load_launcher_config(config_path)
        merged = dict(base)
        merged.update(prefs or {})
        for old_key in (
            "github_sync_enabled",
            "github_repo",
            "github_branch",
            "github_token",
            "knowledge_capture",
            "privacy_acknowledged",
            "mode",
            "auto_restore_mode",
            "auto_mode_switch",
            "hourly_action_cap",
        ):
            merged.pop(old_key, None)
        port, _ = sanitize_adb_port(str(merged.get("adb_port", "5555")))
        d_min = _clamp_float_cfg(merged.get("human_delay_min", 0.35), 0.35, 0.0, 5.0)
        d_max = _clamp_float_cfg(merged.get("human_delay_max", 1.15), 1.15, d_min, 10.0)
        payload = {
            "adb_port": port,
            "use_vision": bool(merged.get("use_vision", True)),
            "use_ollama_planner": bool(merged.get("use_ollama_planner", True)),
            "embedding_model": str(merged.get("embedding_model") or "nomic-embed-text").strip() or "nomic-embed-text",
            "vision_model": sanitize_vision_model(str(merged.get("vision_model", "moondream"))),
            "autoscroll": bool(merged.get("autoscroll", True)),
            "debug_mode": bool(merged.get("debug_mode", False)),
            "pause_on_user_active": bool(merged.get("pause_on_user_active", True)),
            "bluestacks_path": str(merged.get("bluestacks_path") or "").strip(),
            "server_timezone": str(merged.get("server_timezone") or "UTC").strip() or "UTC",
            "server_reset_hour": _clamp_int_cfg(merged.get("server_reset_hour", 0), 0, 0, 23),
            "human_delay_enabled": bool(merged.get("human_delay_enabled", True)),
            "human_delay_min": d_min,
            "human_delay_max": d_max,
            "stop_on_repeated_failure": bool(merged.get("stop_on_repeated_failure", False)),
            "max_failed_recoveries": _clamp_int_cfg(merged.get("max_failed_recoveries", 5), 5, 1, 50),
            "stuck_alert_minutes": _clamp_int_cfg(merged.get("stuck_alert_minutes", 30), 30, 5, 720),
            "planner_low_confidence_threshold": _clamp_float_cfg(merged.get("planner_low_confidence_threshold", 0.65), 0.65, 0.1, 0.95),
            "telegram_enabled": bool(merged.get("telegram_enabled", False)),
            "telegram_bot_token": str(merged.get("telegram_bot_token") or "").strip(),
            "telegram_chat_id": str(merged.get("telegram_chat_id") or "").strip(),
            "discord_enabled": bool(merged.get("discord_enabled", False)),
            "discord_webhook_url": str(merged.get("discord_webhook_url") or "").strip(),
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
            f"[DIAG] Knowledge Base: {k_stats['total']} local crop(s)"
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



_SECRET_SCRUB_PATTERNS = (
    (re.compile(r"gh[pousr]_[A-Za-z0-9_]{12,}"), "[REDACTED_TOKEN]"),
    (re.compile(r"github_pat_[A-Za-z0-9_]{16,}"), "[REDACTED_TOKEN]"),
    (re.compile(r"bot\d{5,}:[A-Za-z0-9_-]{16,}"), "bot[REDACTED]"),
    (re.compile(r'''https://(?:canary\.|ptb\.)?discord(?:app)?\.com/api/webhooks/[^\s"']+'''), "https://discord.com/api/webhooks/[REDACTED]"),
    (re.compile(r'''(Authorization:\s*(?:Bearer|token)\s+)[^\s"']+''', re.IGNORECASE), r"\1[REDACTED]"),
)

_SENSITIVE_CONFIG_KEYS = (
    "telegram_bot_token",
    "telegram_chat_id",
    "discord_webhook_url",
)

_REMOVED_CONFIG_KEYS = (
    "github_sync_enabled",
    "github_repo",
    "github_branch",
    "github_token",
    "knowledge_capture",
    "privacy_acknowledged",
)


def scrub_secrets_from_text(text: str) -> str:
    """Removes API tokens, webhooks, and Authorization headers from exported diagnostic logs."""
    out = str(text or "")
    for pat, repl in _SECRET_SCRUB_PATTERNS:
        out = pat.sub(repl, out)
    return out


def export_diagnostics_zip(
    output_path: str | None = None,
    data_dir: str | None = None,
    db_path: str | None = None,
    config_path: str | None = None,
    brain_data: dict[str, Any] | None = None,
) -> tuple[bool, str, dict[str, Any]]:
    """
    Exports a sanitized diagnostics archive (.zip) containing scrubbed logs, 7-day SQLite metrics,
    brain state, and redacted configuration while excluding all tokens/webhooks and screenshots.
    """
    target_dir = data_dir or DATA_DIR
    cfg_file = config_path or os.path.join(target_dir, "launcher_config.json")
    stamp = time.strftime("%Y%m%d_%H%M%S")
    zip_path = output_path or os.path.join(target_dir, f"ik_agent_diagnostics_{stamp}.zip")

    included_files: list[str] = []
    try:
        zip_parent = os.path.dirname(os.path.abspath(zip_path))
        if zip_parent:
            os.makedirs(zip_parent, exist_ok=True)

        # Redacted launcher config
        cfg = load_launcher_config(cfg_file)
        redacted_cfg = dict(cfg)
        for rem_k in _REMOVED_CONFIG_KEYS:
            redacted_cfg.pop(rem_k, None)
        for sec_k in _SENSITIVE_CONFIG_KEYS:
            if redacted_cfg.get(sec_k):
                redacted_cfg[sec_k] = "[REDACTED]"

        # 7-day metrics & regression check (never copying raw image/token artifacts)
        metrics_payload: dict[str, Any] = {}
        try:
            import game_state as _gs  # type: ignore

            daily_rows = _gs.compute_daily_metrics(days=7, db_path=db_path)
            metrics_payload = {
                "daily": daily_rows,
                "regressions": _gs.detect_metric_regressions(daily_rows),
            }
        except Exception as exc:
            metrics_payload = {"error": str(exc)}

        # Brain snapshot via brain_lock helper (never open() brain directly)
        brain_snap = brain_data if isinstance(brain_data, dict) else (load_brain_safe() or {})

        manifest = {
            "app_version": APP_VERSION,
            "exported_at": stamp,
            "python_version": ".".join(str(x) for x in sys.version_info[:3]),
            "platform": sys.platform,
            "excluded": ["tokens", "webhooks", "screenshots", "debug_captures", "knowledge_base", "photos", "archive"],
        }

        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", json.dumps(manifest, indent=2))
            included_files.append("manifest.json")

            zf.writestr("config/launcher_config_redacted.json", json.dumps(redacted_cfg, indent=2))
            included_files.append("config/launcher_config_redacted.json")

            zf.writestr("metrics/metrics_7d.json", json.dumps(metrics_payload, indent=2))
            included_files.append("metrics/metrics_7d.json")

            sched_path = Path(target_dir) / "daily_schedule_state.json"
            if sched_path.exists():
                zf.writestr("metrics/daily_schedule_state.json", scrub_secrets_from_text(sched_path.read_text(encoding="utf-8", errors="replace")))
                included_files.append("metrics/daily_schedule_state.json")

            zf.writestr("brain/agent_brain.json", json.dumps(brain_snap, indent=2))
            included_files.append("brain/agent_brain.json")

            today_debug_path = Path(get_current_debug_log_path(data_dir=target_dir))
            today_diary_path = today_debug_path.with_name(
                today_debug_path.name.removeprefix("debug-")
            )
            log_sources = [
                (today_debug_path, f"logs/{today_debug_path.name}"),
                (today_diary_path, f"logs/{today_diary_path.name}"),
                (Path(target_dir) / "teach_agent.log", "logs/teach_agent.log"),
            ]
            for log_p, arc_name in log_sources:
                if log_p.exists():
                    raw_log = log_p.read_text(encoding="utf-8", errors="replace")
                    zf.writestr(arc_name, scrub_secrets_from_text(raw_log))
                    included_files.append(arc_name)

        return True, zip_path, {"files": included_files, "count": len(included_files)}
    except Exception as exc:
        return False, str(exc), {"files": included_files, "error": str(exc)}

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
        self.root.title(f"Infinity Kingdom Agent v{APP_VERSION}")
        self.root.configure(bg=THEME["bg_canvas"])
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        # Subprocess & async coordination state
        self.bot_proc: subprocess.Popen | None = None
        self.teach_proc: subprocess.Popen | None = None
        self._closing = False
        self._starting_bot = False
        self._bot_wanted_running = False
        self._auto_restart_pending = False
        self._connecting_adb = False
        self._resetting_brain = False
        self._brain_loading = False
        self._env_ready = False
        self._poll_tick = 0
        self._last_brain_mtime: float | None = None
        self._last_brain_snapshot: dict[str, Any] | None = None
        self._last_brain_sync_str = "Never"

        # Log tailing state (unified live feed + per-source buffers)
        self._log_data_dir: str | None = None
        self._now_fn: Callable[[], Any] | None = None
        self._current_debug_log_path = self._resolve_debug_log_path()
        self.log_pos = 0
        self.teach_log_pos = 0
        self._log_buffers: dict[str, collections.deque[tuple[str, str]]] = {
            "all": collections.deque(maxlen=MAX_LOG_LINES),
            "bot": collections.deque(maxlen=MAX_LOG_LINES),
            "learner": collections.deque(maxlen=MAX_LOG_LINES),
        }
        self._inline_log_texts: dict[str, str] = {}
        self._active_log_source = "all"
        self._active_log_level = "all"
        self._human_pause_active = False
        self._human_pause_secs = 0
        self._human_pause_updated_mono = 0.0
        self._human_pause_source = "bot"
        self._human_pause_tick_pending = False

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
        self._last_regression_warn_key: str = ""
        self._reliability_win: Any = None
        self._learner_started_by_bot: bool = False
        self.bluestacks_path_var = tk.StringVar(value=str(prefs.get("bluestacks_path") or ""))
        self.server_tz_var = tk.StringVar(value=str(prefs.get("server_timezone") or "UTC"))
        self.server_reset_hour_var = tk.StringVar(value=str(prefs.get("server_reset_hour", 0)))
        self.human_delay_enabled_var = tk.BooleanVar(value=prefs.get("human_delay_enabled", True))
        self.stop_on_failure_var = tk.BooleanVar(value=prefs.get("stop_on_repeated_failure", False))
        self.max_failed_recoveries_var = tk.StringVar(value=str(prefs.get("max_failed_recoveries", 5)))
        self.telegram_enabled_var = tk.BooleanVar(value=prefs.get("telegram_enabled", False))
        self.telegram_token_var = tk.StringVar(value=str(prefs.get("telegram_bot_token") or ""))
        self.telegram_chat_id_var = tk.StringVar(value=str(prefs.get("telegram_chat_id") or ""))
        self.discord_enabled_var = tk.BooleanVar(value=prefs.get("discord_enabled", False))
        self.discord_webhook_var = tk.StringVar(value=str(prefs.get("discord_webhook_url") or ""))
        self._vision_popup: Any = None
        self._ollama_online: bool | None = None
        self._downloaded_vision_models: set[str] = set()
        self._downloading_vision_models: set[str] = set()
        self._failed_vision_models: set[str] = set()

        # Reactive Tk variables
        self.adb_port_var = tk.StringVar(value=prefs["adb_port"])
        self.use_vision_var = tk.BooleanVar(value=prefs["use_vision"])
        self.use_ollama_planner_var = tk.BooleanVar(value=prefs.get("use_ollama_planner", True))
        self.vision_model_var = tk.StringVar(value=prefs["vision_model"])
        self.vision_display_var = tk.StringVar(
            value=f"{format_vision_model_label(get_vision_model_spec(prefs['vision_model']))}  ▾"
        )
        self.adb_status_var = tk.StringVar(value="Waiting for environment check...")
        self.stats_var = tk.StringVar(
            value=format_stats_line(extract_stats(None))
        )
        self.stats_sync_var = tk.StringVar(value="Waiting for sync...")
        self.priority_detail_var = tk.StringVar(value="Loading progress from agent_brain.json...")
        self.autoscroll_var = tk.BooleanVar(value=prefs["autoscroll"])
        self.debug_mode_var = tk.BooleanVar(value=prefs.get("debug_mode", False))
        self.pause_on_user_active_var = tk.BooleanVar(value=prefs.get("pause_on_user_active", True))
        self.stat_vars: dict[str, Any] = {
            key: tk.StringVar(value="0") for key, _ in STAT_DEFINITIONS
        }

        self._apply_window_icon()
        self._configure_ttk_styles()
        self._build_ui()
        self._set_bot_button_running(False)
        self._sync_learner_button_state()
        self._update_vision_summary()
        self._apply_medium_window_geometry()
        self._bind_reactive_traces()
        self._bind_keyboard_shortcuts()
        self._bootstrap_async()
        self._poll_status_and_logs()
        self._safe_after(ARCHIVE_INTERVAL_MS, self._run_scheduled_archive)

    def _s(self, px: float) -> int:
        """Scales logical pixel spacing proportionally to the active OS DPI."""
        return max(1, int(round(px * self._dpi_scale)))

    def _apply_medium_window_geometry(self) -> None:
        """Sizes the window to a sleek, slightly narrower desktop width centered on screen."""
        try:
            self.root.update_idletasks()
            req_w = int(self.root.winfo_reqwidth())
            screen_w = int(self.root.winfo_screenwidth())
            screen_h = int(self.root.winfo_screenheight())
        except Exception:
            req_w, screen_w, screen_h = 720, 1920, 1080

        if screen_w < 300 or screen_h < 300:
            screen_w, screen_h = 1920, 1080

        base_w = self._s(740)
        base_h = self._s(545)
        max_w = int(screen_w * 0.78)
        max_h = int(screen_h * 0.78)

        target_w = min(max(base_w, req_w + self._s(14)), max_w)
        target_h = min(max(base_h, self._s(500)), max_h)
        min_w = min(max(self._s(680), req_w + self._s(8)), target_w)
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
                "use_ollama_planner": self.use_ollama_planner_var.get(),
                "vision_model": self.vision_model_var.get(),
                "autoscroll": self.autoscroll_var.get(),
                "debug_mode": self.debug_mode_var.get(),
                "pause_on_user_active": self.pause_on_user_active_var.get(),
                "bluestacks_path": self.bluestacks_path_var.get().strip(),
                "server_timezone": self.server_tz_var.get().strip() or "UTC",
                "server_reset_hour": _clamp_int_cfg(self.server_reset_hour_var.get(), 0, 0, 23),
                "human_delay_enabled": self.human_delay_enabled_var.get(),
                "stop_on_repeated_failure": self.stop_on_failure_var.get(),
                "max_failed_recoveries": _clamp_int_cfg(self.max_failed_recoveries_var.get(), 5, 1, 50),
                "telegram_enabled": self.telegram_enabled_var.get(),
                "telegram_bot_token": self.telegram_token_var.get().strip(),
                "telegram_chat_id": self.telegram_chat_id_var.get().strip(),
                "discord_enabled": self.discord_enabled_var.get(),
                "discord_webhook_url": self.discord_webhook_var.get().strip(),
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
        style.configure(
            "Dark.TCombobox",
            fieldbackground=THEME["bg_input"],
            background=THEME["slate"],
            foreground=THEME["text_primary"],
            arrowcolor=THEME["text_primary"],
            bordercolor=THEME["border"],
            lightcolor=THEME["border"],
            darkcolor=THEME["border"],
        )
        style.configure("Dark.TNotebook", background=THEME["bg_canvas"], borderwidth=0)
        style.configure(
            "Dark.TNotebook.Tab",
            background=THEME["slate"],
            foreground=THEME["text_secondary"],
            padding=(12, 5),
            borderwidth=0,
        )
        style.map(
            "Dark.TNotebook.Tab",
            background=[("selected", THEME["bg_surface"])],
            foreground=[("selected", THEME["text_primary"])],
        )
        style.map(
            "Dark.TCombobox",
            fieldbackground=[("readonly", THEME["bg_input"])],
            foreground=[("readonly", THEME["text_primary"])],
            selectbackground=[("readonly", THEME["bg_input"])],
            selectforeground=[("readonly", THEME["text_primary"])],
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
        normal_val = tk.NORMAL if tk is not None else "normal"
        disabled_val = tk.DISABLED if tk is not None else "disabled"
        target_state = normal_val if enabled else disabled_val
        try:
            if btn.cget("state") == target_state:
                return
        except Exception:
            pass
        btn.configure(state=target_state)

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
        btn_pad_x = self._s(11)
        gap = self._s(6)
        start_w = _measure_text(btn_font, "▶  Start Bot", self._dpi_scale)[0]
        stop_w = _measure_text(btn_font, "■  Stop Bot", self._dpi_scale)[0]
        learner_start_w = _measure_text(btn_font, "👁  Start Learner", self._dpi_scale)[0]
        learner_stop_w = _measure_text(btn_font, "■  Stop Learner", self._dpi_scale)[0]
        tri_w = max(
            self._s(128),
            max(start_w, stop_w, learner_start_w, learner_stop_w) + btn_pad_x * 2,
        )
        cluster_w = tri_w * 3 + gap * 2
        return tri_w, gap, cluster_w

    def _compute_right_cluster_width(self) -> int:
        btn_font = (self.ui_font, 9, "bold")
        btn_pad_x = self._s(11)
        adb_connect_w = _measure_text(btn_font, "Connect BlueStacks ADB", self._dpi_scale)[0]
        adb_connected_w = _measure_text(btn_font, "✓  ADB Connected", self._dpi_scale)[0]
        return max(self._s(176), max(adb_connect_w, adb_connected_w) + btn_pad_x * 2)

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
        btn_pad_x = self._s(11)
        btn_pad_y = self._s(7)
        btn_min_h = self._s(34)

        # Shared width across merged Start/Stop Bot & Start Learner so Row 2 & Row 3 align pixel-for-pixel
        _, gap, cluster_w = self._compute_left_cluster_metrics()
        pair_w = (cluster_w - gap) // 2
        learner_w = cluster_w - gap - pair_w
        adb_min_w = self._compute_right_cluster_width()

        self.btn_start_bot = RoundedButton(
            controls,
            text="▶  Start Bot",
            command=self.toggle_bot,
            bg=THEME["green"],
            hover_bg=THEME["green_hover"],
            press_bg=THEME["green_press"],
            border_color=THEME["green_border"],
            fg="#FFFFFF",
            font=btn_font,
            width=pair_w,
            height=btn_min_h,
            pad_x=btn_pad_x,
            pad_y=btn_pad_y,
            radius=self._s(7),
            parent_bg=THEME["bg_canvas"],
        )
        self.btn_start_bot.pack(side=tk.LEFT, padx=(0, gap))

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
            width=learner_w,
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
            padx=self._s(10),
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

        tk.Label(
            bar,
            textvariable=self.stats_sync_var,
            font=(self.mono_font, 8),
            fg=THEME["text_muted"],
            bg=THEME["bg_surface"],
        ).pack(side=tk.RIGHT, padx=(self._s(8), 0))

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
        for lvl_key, lvl_label in [
            ("all", "All"),
            ("info", "Info"),
            ("warning", "Warn"),
            ("error", "Err"),
            ("recovery", "Freeze/Home"),
        ]:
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
        # Compact footer matching Progress Log footer height with Clear Logs + Refresh buttons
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

        refresh_wrap = tk.Frame(footer, bg="#263B59", padx=1, pady=1)
        refresh_wrap.pack(side=tk.LEFT, padx=(self._s(6), 0))
        self.btn_refresh_brain = self._make_mini_button(
            refresh_wrap,
            text="↻ Refresh",
            command=self.refresh_brain_clicked,
            bg="#172336",
            hover_bg="#213552",
            fg="#93C5FD",
            font=(self.ui_font, 8, "bold"),
            padx=self._s(7),
            pady=0,
        )
        self.btn_refresh_brain.pack(side=tk.LEFT)

        log_wrap = tk.Frame(footer, bg="#475569", padx=1, pady=1)
        log_wrap.pack(side=tk.RIGHT)
        self.btn_open_log = self._make_mini_button(
            log_wrap,
            text="Log",
            command=self.open_log_file_clicked,
            bg="#252C3B",
            hover_bg="#333D52",
            fg="#CBD5E1",
            font=(self.ui_font, 8, "bold"),
            padx=self._s(16),
            pady=0,
        )
        self.btn_open_log.pack(side=tk.LEFT)

        tk.Label(
            footer,
            text="Tip: Right-drag left or click Progress Log",
            font=(self.ui_font, 8),
            fg=THEME["text_muted"],
            bg=THEME["bg_surface"],
            anchor="center",
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=self._s(8))

        console_row = tk.Frame(parent, bg=THEME["bg_recessed"])
        console_row.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        self._log_console_wrap = tk.Frame(console_row, bg=THEME["bg_recessed"])
        self._log_console_wrap.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.log_box = tk.Text(
            self._log_console_wrap,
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
            self._log_console_wrap,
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
        self.log_box.tag_configure("learned", foreground="#2DD4BF")
        self.log_box.tag_configure("warning", foreground="#FBBF24")
        self.log_box.tag_configure("error", foreground="#F87171")

        # Dedicated right-side Error Code Reference (packed beside _log_console_wrap only when Err filter is active)
        self._error_guide_frame = tk.Frame(
            console_row,
            bg=THEME["bg_surface"],
            width=self._s(265),
        )
        self._error_guide_frame.pack_propagate(False)
        tk.Frame(self._error_guide_frame, bg=THEME["border"], width=1).pack(side=tk.LEFT, fill=tk.Y)

        guide_inner = tk.Frame(self._error_guide_frame, bg=THEME["bg_surface"])
        guide_inner.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        guide_hdr = tk.Frame(
            guide_inner,
            bg=THEME["bg_header"],
            padx=self._s(9),
            pady=self._s(6),
        )
        guide_hdr.pack(side=tk.TOP, fill=tk.X)
        tk.Frame(guide_inner, bg=THEME["border"], height=1).pack(side=tk.TOP, fill=tk.X)

        tk.Label(
            guide_hdr,
            text="ERROR CODE MEANING",
            font=(self.ui_font, 8, "bold"),
            fg=THEME["text_primary"],
            bg=THEME["bg_header"],
            anchor="w",
        ).pack(side=tk.LEFT)

        self._error_guide_badge_var = tk.StringVar(value=f"{len(ERROR_CODE_GUIDE)} codes")
        tk.Label(
            guide_hdr,
            textvariable=self._error_guide_badge_var,
            font=(self.ui_font, 7, "bold"),
            fg="#FCA5A5",
            bg="#3A1D24",
            padx=self._s(5),
            pady=self._s(1),
        ).pack(side=tk.RIGHT)

        guide_body = tk.Frame(guide_inner, bg=THEME["bg_surface"])
        guide_body.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        self.error_guide_box = tk.Text(
            guide_body,
            bg=THEME["bg_surface"],
            fg=THEME["text_secondary"],
            font=(self.ui_font, 8),
            width=32,
            relief=tk.FLAT,
            bd=0,
            padx=self._s(9),
            pady=self._s(7),
            wrap=tk.WORD,
            state=tk.DISABLED,
        )
        guide_scroll = ttk.Scrollbar(
            guide_body,
            orient=tk.VERTICAL,
            command=self.error_guide_box.yview,
            style="Dark.Vertical.TScrollbar",
        )
        self.error_guide_box.configure(yscrollcommand=guide_scroll.set)
        self.error_guide_box.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        guide_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        self.error_guide_box.tag_configure("guide_code", foreground="#F87171", font=(self.mono_font, 8, "bold"))
        self.error_guide_box.tag_configure("guide_match", foreground="#FECACA", font=(self.ui_font, 7, "bold"))
        self.error_guide_box.tag_configure("guide_title", foreground=THEME["text_primary"], font=(self.ui_font, 8, "bold"))
        self.error_guide_box.tag_configure("guide_meaning", foreground=THEME["text_secondary"], font=(self.ui_font, 8))
        self.error_guide_box.tag_configure("guide_fix", foreground="#93C5FD", font=(self.ui_font, 8))
        self._render_error_guide()
        self._sync_error_guide_visibility()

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
        progress_key = f"ollama_pull:{target}"
        init_line = (
            f"[OLLAMA] Pulling {spec['name']} [{'░' * 14}]   0% · {spec['size']}"
        )
        self.upsert_log_line(progress_key, init_line)

        def worker() -> None:
            last_emitted = init_line
            try:
                proc = subprocess.Popen(
                    ["ollama", "pull", target],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=_no_window_flags(),
                )
                if proc.stdout is not None:
                    for raw_line in proc.stdout:
                        for seg in raw_line.replace("\r", "\n").splitlines():
                            formatted = format_ollama_pull_progress_line(
                                spec["name"], target, seg, bar_width=14
                            )
                            if not formatted or formatted == last_emitted:
                                continue
                            last_emitted = formatted
                            if formatted.startswith("[ERROR]"):
                                self._safe_after(0, lambda msg=formatted: self.append_log(msg))
                            else:
                                self._safe_after(
                                    0,
                                    lambda msg=formatted, k=progress_key: self.upsert_log_line(k, msg),
                                )
                rc = proc.wait()
                if rc == 0:
                    self._ollama_online = True
                    self._downloaded_vision_models.add(target)
                    self._failed_vision_models.discard(target)
                    done_msg = (
                        f"[OLLAMA] Ready: {spec['name']} ({target}) [{'█' * 14}] 100% · Ready"
                    )
                    self._safe_after(
                        0,
                        lambda msg=done_msg, k=progress_key: (
                            self.upsert_log_line(k, msg),
                            self._inline_log_texts.pop(k, None),
                        ),
                    )
                else:
                    self._failed_vision_models.add(target)
                    self._ollama_online = False
                    self._safe_after(
                        0,
                        lambda code=rc, k=progress_key: (
                            self._inline_log_texts.pop(k, None),
                            self.append_log(
                                f"[ERROR] Ollama pull failed for '{target}' (exit code {code}). Make sure Ollama is running."
                            ),
                        ),
                    )
            except FileNotFoundError:
                self._failed_vision_models.add(target)
                self._ollama_online = False
                self._safe_after(
                    0,
                    lambda k=progress_key: (
                        self._inline_log_texts.pop(k, None),
                        self.append_log(
                            "[WARNING] Ollama CLI not found. Install Ollama from https://ollama.com to download vision agents."
                        ),
                    ),
                )
            except Exception as e:
                err = str(e)
                self._failed_vision_models.add(target)
                self._ollama_online = False
                self._safe_after(
                    0,
                    lambda msg=err, k=progress_key: (
                        self._inline_log_texts.pop(k, None),
                        self.append_log(f"[ERROR] Failed to download '{target}': {msg}"),
                    ),
                )
            finally:
                self._downloading_vision_models.discard(target)
                self._safe_after(0, self._update_vision_summary)

        threading.Thread(target=worker, daemon=True).start()

    # --- Logging Helpers ---

    def _schedule_human_pause_tick(self) -> None:
        if (
            not getattr(self, "_human_pause_active", False)
            or getattr(self, "_closing", False)
            or getattr(self, "_human_pause_tick_pending", False)
            or not hasattr(self, "_safe_after")
        ):
            return
        self._human_pause_tick_pending = True
        self._safe_after(1000, self._tick_human_pause_countdown)

    def _tick_human_pause_countdown(self) -> None:
        self._human_pause_tick_pending = False
        if not getattr(self, "_human_pause_active", False) or getattr(self, "_closing", False):
            return
        live_paused, live_rem = read_live_human_pause_remaining(getattr(self, "_log_data_dir", None))
        cur_sec = int(getattr(self, "_human_pause_secs", 0))
        if live_paused and live_rem > 0.0:
            new_sec = max(0, min(int(HUMAN_PAUSE_WINDOW_SECONDS), int(live_rem + 0.999)))
            self._human_pause_updated_mono = time.monotonic()
        else:
            now_mono = time.monotonic()
            last_mono = float(getattr(self, "_human_pause_updated_mono", now_mono) or now_mono)
            elapsed = max(0.0, now_mono - last_mono)
            if elapsed < 1.0:
                self._schedule_human_pause_tick()
                return
            step = int(elapsed)
            new_sec = max(0, cur_sec - step)
            self._human_pause_updated_mono = now_mono

        if new_sec != cur_sec:
            self._human_pause_secs = new_sec
            self.upsert_log_line(
                "human_pause_timer",
                format_human_pause_timer_line(new_sec),
                source=getattr(self, "_human_pause_source", "bot"),
            )
        if new_sec <= 0:
            self._human_pause_active = False
        else:
            self._schedule_human_pause_tick()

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
        adb_connected_seen: bool | None = None
        saw_issue = False
        for ln in lines:
            timer_match = PAUSED_TIMER_RE.search(ln)
            if timer_match:
                if show_in_view and added_visible:
                    self._insert_log_entries(added_visible)
                    added_visible.clear()
                rem_sec = max(0, min(int(HUMAN_PAUSE_WINDOW_SECONDS), int(timer_match.group(1))))
                self._human_pause_active = rem_sec > 0
                self._human_pause_secs = rem_sec
                self._human_pause_updated_mono = time.monotonic()
                self._human_pause_source = source
                self.upsert_log_line("human_pause_timer", ln, source=source)
                if rem_sec > 0:
                    self._schedule_human_pause_tick()
                continue

            level = classify_log_line(ln)
            entry = (ln, level)
            buf.append(entry)
            unified_buf.append(entry)
            if level in ("error", "warning"):
                saw_issue = True
            if self._is_adb_connected_message(ln):
                adb_connected_seen = True
            elif self._is_adb_disconnected_message(ln):
                adb_connected_seen = False
            if show_in_view and _entry_matches_log_level(ln, level, self._active_log_level):
                added_visible.append(entry)

            if "[RESUME]" in ln.upper():
                was_paused = getattr(self, "_human_pause_active", False)
                self._human_pause_active = False
                self._human_pause_secs = 0
                inline_map = getattr(self, "_inline_log_texts", None)
                if was_paused or (isinstance(inline_map, dict) and "human_pause_timer" in inline_map):
                    self.upsert_log_line(
                        "human_pause_timer",
                        format_human_pause_timer_line(0, resumed=True),
                        source=getattr(self, "_human_pause_source", source),
                    )

        if show_in_view and added_visible:
            self._insert_log_entries(added_visible)
        if self._active_log_level == "error" and saw_issue:
            self._render_error_guide()
        if adb_connected_seen is not None:
            self._set_adb_button_connected(adb_connected_seen)

    def upsert_log_line(self, key: str, msg: str, source: str = "bot") -> None:
        """Updates a single horizontal log line in-place by key so progress bars never stack vertically."""
        single_line = " ".join(str(msg or "").replace("\r", " ").splitlines()).strip()
        if not single_line:
            return
        level = classify_log_line(single_line)
        entry = (single_line, level)
        inline_map = getattr(self, "_inline_log_texts", None)
        if inline_map is None:
            inline_map = {}
            self._inline_log_texts = inline_map
        prev_text = inline_map.get(key)

        buf = self._log_buffers.get(source, self._log_buffers["bot"])
        unified_buf = self._log_buffers["all"]
        replaced = False
        if prev_text is not None:
            for target_buf in (buf, unified_buf):
                for idx in range(len(target_buf) - 1, -1, -1):
                    if target_buf[idx][0] == prev_text:
                        target_buf[idx] = entry
                        replaced = True
                        break

        if not replaced:
            buf.append(entry)
            unified_buf.append(entry)

        inline_map[key] = single_line

        show_in_view = self._active_log_source in ("all", source)
        if not show_in_view:
            return
        if replaced:
            if hasattr(self, "log_box"):
                self._rerender_log_box()
        elif _entry_matches_log_level(single_line, level, self._active_log_level):
            self._insert_log_entries([entry])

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
        if self._active_log_level == "error":
            self._render_error_guide()

    def _render_error_guide(self) -> None:
        if not hasattr(self, "error_guide_box"):
            return
        all_entries = self._log_buffers.get(self._active_log_source, ())
        matched = match_error_guide_codes(all_entries)
        ordered = sorted(
            ERROR_CODE_GUIDE,
            key=lambda item: (0 if item["code"] in matched else 1),
        )
        if hasattr(self, "_error_guide_badge_var"):
            badge = f"{len(matched)} in log" if matched else f"{len(ERROR_CODE_GUIDE)} codes"
            self._error_guide_badge_var.set(badge)

        self.error_guide_box.configure(state=tk.NORMAL)
        self.error_guide_box.delete("1.0", tk.END)
        for idx, item in enumerate(ordered):
            code = str(item["code"])
            is_match = code in matched
            self.error_guide_box.insert(tk.END, f"{code}: ", "guide_code")
            self.error_guide_box.insert(tk.END, f"{item['title']}", "guide_title")
            if is_match:
                self.error_guide_box.insert(tk.END, "  [IN LOG]", "guide_match")
            self.error_guide_box.insert(tk.END, "\n")
            self.error_guide_box.insert(tk.END, f"{item['meaning']}\n", "guide_meaning")
            self.error_guide_box.insert(tk.END, f"Fix: {item['fix']}\n", "guide_fix")
            if idx < len(ordered) - 1:
                self.error_guide_box.insert(tk.END, "\n", "guide_meaning")
        self.error_guide_box.configure(state=tk.DISABLED)

    def _sync_error_guide_visibility(self) -> None:
        if not hasattr(self, "_error_guide_frame"):
            return
        if self._active_log_level == "error":
            self._render_error_guide()
            self._error_guide_frame.pack(side=tk.RIGHT, fill=tk.Y, before=self._log_console_wrap)
        else:
            self._error_guide_frame.pack_forget()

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
            if active and key == "error":
                btn._normal_bg = "#3A1D24"
                fg_color = "#FCA5A5"
            elif active and key == "recovery":
                btn._normal_bg = "#172B42"
                fg_color = "#7DD3FC"
            elif active:
                btn._normal_bg = THEME["bg_selected"]
                fg_color = THEME["text_primary"]
            else:
                btn._normal_bg = THEME["bg_recessed"]
                fg_color = THEME["text_muted"]
            btn.configure(
                bg=btn._normal_bg,
                fg=fg_color,
                font=(self.ui_font, 8, "bold" if active else "normal"),
            )
        self._sync_error_guide_visibility()
        self._rerender_log_box()

    def clear_logs(self) -> None:
        self._human_pause_active = False
        self._human_pause_secs = 0
        if self._active_log_source == "all":
            for buf in self._log_buffers.values():
                buf.clear()
            self._inline_log_texts.clear()
        else:
            self._log_buffers[self._active_log_source].clear()
            if self._active_log_source == "bot":
                self._inline_log_texts.clear()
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
        state = (text, fg, bg)
        if getattr(self, "_badge_state", None) == state:
            return
        self._badge_state = state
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
                def _apply_ready_badge() -> None:
                    if self._is_bot_running():
                        self._set_badge("FARMING ACTIVE", THEME["success"], THEME["success_soft"])
                    elif not getattr(self, "_starting_bot", False):
                        self._set_badge("READY", THEME["success"], THEME["success_soft"])

                self._safe_after(0, _apply_ready_badge)
                try:
                    import data_store as _ds  # type: ignore

                    _ds.archive_old_days(days_old=7)
                except Exception:
                    pass
                try:
                    import knowledge_capture as _kc  # type: ignore

                    size_warn = _kc.check_photos_folder_size_warning()
                    if size_warn:
                        self._safe_after(
                            0, lambda msg=size_warn: self.append_log(f"[WARNING] {msg}")
                        )
                except Exception:
                    pass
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
        err_tokens = (
            "cannot",
            "unable",
            "failed",
            "not found",
            "timed out",
            "error",
            "refused",
            "disconnected",
            "offline",
            "no active adb",
        )
        for raw_line in str(adb_msg or "").splitlines():
            low = raw_line.strip().lower()
            if not low:
                continue
            if any(err in low for err in err_tokens):
                continue
            if "already connected" in low or "connected to" in low or "reconnected adb" in low:
                return True
        return False

    @staticmethod
    def _is_adb_disconnected_message(adb_msg: str) -> bool:
        disconnect_tokens = (
            "no active adb",
            "adb disconnected",
            "cannot connect",
            "unable to connect",
            "failed to connect",
            "connection refused",
            "adb not found",
        )
        for raw_line in str(adb_msg or "").splitlines():
            low = raw_line.strip().lower()
            if not low:
                continue
            if any(tok in low for tok in disconnect_tokens):
                return True
        return False

    def _set_adb_button_connected(self, connected: bool) -> None:
        if not hasattr(self, "btn_connect_adb"):
            return
        target_text = "✓  ADB Connected" if connected else "Connect BlueStacks ADB"
        prev = getattr(self, "_adb_connected_state", None)
        cur_text = None
        try:
            cur_text = self.btn_connect_adb.cget("text")
        except Exception:
            cur_text = None
        if prev is connected and cur_text == target_text:
            return
        self._adb_connected_state = bool(connected)
        if connected:
            self.btn_connect_adb.configure(text=target_text)
            self.btn_connect_adb.set_palette(
                bg="#143528",
                hover_bg="#1A4635",
                press_bg="#0F2A20",
                border_color=THEME["success"],
                fg="#4ADE80",
            )
        else:
            self.btn_connect_adb.configure(text=target_text)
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

    def open_log_file_clicked(self) -> None:
        ok, detail = open_log_file_on_system()
        if ok:
            self.append_log(f"[LOGS] Opened log file: {detail}")
        else:
            self.append_log(f"[WARNING] Could not open log file: {detail}")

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

    def _is_bot_running(self) -> bool:
        proc = getattr(self, "bot_proc", None)
        if proc is not None:
            if proc.poll() is None:
                return True
            self.bot_proc = None
        if getattr(self, "_check_external_bot_pid", True) and getattr(self, "_bot_wanted_running", False):
            return get_running_bot_pid(getattr(self, "_bot_pid_file", None)) is not None
        return False

    def _set_bot_button_running(self, running: bool) -> None:
        if not hasattr(self, "btn_start_bot"):
            return
        running_flag = bool(running)
        target_text = "■  Stop Bot" if running_flag else "▶  Start Bot"
        prev = getattr(self, "_bot_btn_running_state", None)
        cur_text = None
        try:
            cur_text = self.btn_start_bot.cget("text")
        except Exception:
            cur_text = getattr(self.btn_start_bot, "text", None)
        if prev is not running_flag or cur_text != target_text:
            self._bot_btn_running_state = running_flag
            if running_flag:
                self.btn_start_bot.set_palette(
                    THEME["red"], THEME["red_hover"], THEME["red_press"], THEME["red_border"]
                )
                self.btn_start_bot.configure(text=target_text)
            else:
                self.btn_start_bot.set_palette(
                    THEME["green"], THEME["green_hover"], THEME["green_press"], THEME["green_border"]
                )
                self.btn_start_bot.configure(text=target_text)
        self._set_button_enabled(self.btn_start_bot, True)

    def _sync_bot_button_state(self) -> bool:
        if getattr(self, "_starting_bot", False):
            return False
        running = self._is_bot_running()
        if running:
            self._bot_wanted_running = True
            self._auto_restart_pending = False
            self._set_bot_button_running(True)
            self._set_badge("FARMING ACTIVE", THEME["success"], THEME["success_soft"])
            return True
        self._set_bot_button_running(False)
        return False

    def toggle_bot(self) -> None:
        if self._starting_bot:
            return
        if self._is_bot_running():
            self.stop_bot()
        else:
            self.start_bot()

    def _is_learner_running(self) -> bool:
        proc = getattr(self, "teach_proc", None)
        if proc is not None:
            if proc.poll() is None:
                return True
            self.teach_proc = None
        if getattr(self, "_check_external_learner_pid", True):
            return get_running_learner_pid(getattr(self, "_teach_pid_file", None)) is not None
        return False

    def _set_learner_button_running(self, running: bool) -> None:
        if not hasattr(self, "btn_learner"):
            return
        target_text = "■  Stop Learner" if running else "👁  Start Learner"
        prev = getattr(self, "_learner_btn_running_state", None)
        cur_text = None
        try:
            cur_text = self.btn_learner.cget("text")
        except Exception:
            cur_text = getattr(self.btn_learner, "text", None)
        if prev is running and cur_text == target_text:
            return
        self._learner_btn_running_state = bool(running)
        if running:
            self.btn_learner.set_palette(
                THEME["red"], THEME["red_hover"], THEME["red_press"], THEME["red_border"]
            )
            self.btn_learner.configure(text=target_text)
        else:
            self.btn_learner.set_palette(
                THEME["sky"], THEME["sky_hover"], THEME["sky_press"], THEME["sky_border"]
            )
            self.btn_learner.configure(text=target_text)

    def _sync_learner_button_state(self) -> bool:
        running = self._is_learner_running()
        if not running:
            self._learner_started_by_bot = False
        self._set_learner_button_running(running)
        return running

    def _launch_learner_process(self, *, started_by_bot: bool) -> bool:
        if self._is_learner_running():
            self._set_learner_button_running(True)
            return True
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
            self._learner_started_by_bot = bool(started_by_bot)
            self._set_learner_button_running(True)
            self.append_log("[UI] Started Background Gameplay Learner (watching manual play).")
            return True
        except Exception as e:
            self._sync_learner_button_state()
            self.append_log(f"[ERROR] Failed to start Gameplay Learner: {e}")
            return False

    def start_bot(self, reset_first: bool = False) -> None:
        if self._starting_bot:
            return
        if self._is_bot_running():
            self._bot_wanted_running = True
            self._auto_restart_pending = False
            self._set_bot_button_running(True)
            self._set_badge("FARMING ACTIVE", THEME["success"], THEME["success_soft"])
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
        self._bot_wanted_running = True
        self._auto_restart_pending = False
        self._bot_start_gen = int(getattr(self, "_bot_start_gen", 0)) + 1
        start_gen = self._bot_start_gen
        self._set_button_enabled(self.btn_start_bot, False)
        self._set_badge("STARTING...", THEME["warning"], THEME["warning_soft"])

        def worker() -> None:
            try:
                adb_msg = try_auto_connect_adb(port)
                self._safe_after(0, lambda m=adb_msg: self._apply_adb_feedback(m))

                if self._closing or start_gen != int(getattr(self, "_bot_start_gen", start_gen)):
                    return

                ext_pid = (
                    get_running_bot_pid(getattr(self, "_bot_pid_file", None))
                    if getattr(self, "_check_external_bot_pid", True)
                    else None
                )
                if ext_pid is not None and not reset_first:
                    def on_attached() -> None:
                        if self._closing or start_gen != int(getattr(self, "_bot_start_gen", start_gen)):
                            return
                        self._starting_bot = False
                        self._auto_restart_pending = False
                        self._set_bot_button_running(True)
                        self._set_badge("FARMING ACTIVE", THEME["success"], THEME["success_soft"])
                        if self._is_learner_running():
                            self._set_learner_button_running(True)

                    self._safe_after(0, on_attached)
                    return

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
                    if self._closing or start_gen != int(getattr(self, "_bot_start_gen", start_gen)):
                        try:
                            proc.terminate()
                        except Exception:
                            pass
                        return
                    self.bot_proc = proc
                    self._starting_bot = False
                    self._set_bot_button_running(True)
                    self._set_badge("FARMING ACTIVE", THEME["success"], THEME["success_soft"])
                    self.append_log("[UI] Started Autonomous Farming Bot.")
                    if self._is_learner_running():
                        self._set_learner_button_running(True)
                    else:
                        self._launch_learner_process(started_by_bot=True)

                self._safe_after(0, on_started)
            except Exception as e:
                err = str(e)

                def on_error() -> None:
                    if start_gen != int(getattr(self, "_bot_start_gen", start_gen)):
                        return
                    self._starting_bot = False
                    self._set_bot_button_running(False)
                    self._set_badge("LAUNCH ERROR", THEME["danger"], THEME["danger_soft"])
                    self.append_log(f"[ERROR] Failed to start bot: {err}")

                self._safe_after(0, on_error)

        threading.Thread(target=worker, daemon=True).start()

    @staticmethod
    def _record_stop_diary_summary(label: str) -> None:
        """Writes a stop entry and daily summary block without ever raising."""
        try:
            import data_store as _ds  # type: ignore

            _ds.diary(f"{label} stopped")
            _ds.append_diary_summary(reason=f"{label} stopped")
        except Exception:
            pass

    def stop_bot(self, log_message: str | None = None) -> None:
        self._bot_wanted_running = False
        self._auto_restart_pending = False
        self._bot_start_gen = int(getattr(self, "_bot_start_gen", 0)) + 1
        was_running = bool(self.bot_proc and self.bot_proc.poll() is None)
        if was_running and self.bot_proc is not None:
            self.bot_proc.terminate()
            try:
                self.bot_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.bot_proc.kill()
        self.bot_proc = None
        if getattr(self, "_check_external_bot_pid", True):
            ext_pid = get_running_bot_pid(getattr(self, "_bot_pid_file", None))
            if ext_pid is not None:
                if terminate_bot_pid(ext_pid, getattr(self, "_bot_pid_file", None)):
                    was_running = True
        self._starting_bot = False
        self._human_pause_active = False
        self._human_pause_secs = 0
        self._set_bot_button_running(False)
        self._set_badge("OFFLINE", THEME["danger"], THEME["danger_soft"])
        self.append_log(log_message or "[UI] Stopped Farming Bot.")
        if was_running:
            self._record_stop_diary_summary("Bot")
        if getattr(self, "_learner_started_by_bot", False):
            self._learner_started_by_bot = False
            self.stop_learner()

    def stop_learner(self, log_message: str | None = None) -> bool:
        was_running = bool(self.teach_proc and self.teach_proc.poll() is None)
        if was_running and self.teach_proc is not None:
            self.teach_proc.terminate()
            try:
                self.teach_proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.teach_proc.kill()
        self.teach_proc = None
        if getattr(self, "_check_external_learner_pid", True):
            ext_pid = get_running_learner_pid(getattr(self, "_teach_pid_file", None))
            if ext_pid is not None:
                if terminate_learner_pid(ext_pid, getattr(self, "_teach_pid_file", None)):
                    was_running = True
        self._learner_started_by_bot = False
        self._set_learner_button_running(False)
        if was_running or log_message:
            self.append_log(log_message or "[UI] Stopped Background Gameplay Learner.")
        if was_running:
            self._record_stop_diary_summary("Learner")
        return was_running

    def toggle_learner(self) -> None:
        if self._is_learner_running():
            self.stop_learner()
        else:
            self._launch_learner_process(started_by_bot=False)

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
                res = subprocess.run(
                    build_reset_brain_command(py_exe),
                    cwd=DATA_DIR,
                    check=True,
                    capture_output=True,
                    text=True,
                    creationflags=flags,
                )
                lines = [ln.strip() for ln in (res.stdout or "").splitlines() if ln.strip()]
                backup_name = lines[-1] if lines else "brain_versions/before-reset.json"

                def on_done() -> None:
                    self._resetting_brain = False
                    self._set_button_enabled(self.btn_reset_brain, True)
                    self.append_log(f"[UI] Brain backed up as {backup_name}, then reset.")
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
            max_initial_bytes = 256 * 1024
            if current_pos == 0 and file_size > max_initial_bytes:
                current_pos = file_size - max_initial_bytes
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                f.seek(current_pos)
                if current_pos > 0 and getattr(self, pos_attr) == 0:
                    f.readline()  # discard partial first line when seeking into tail
                new_text = f.read()
                setattr(self, pos_attr, f.tell())
            if new_text:
                self.append_log(new_text, source=source)
        except OSError:
            pass

    def _resolve_debug_log_path(self) -> str:
        now_fn = getattr(self, "_now_fn", None)
        now_val = now_fn() if callable(now_fn) else None
        data_dir = getattr(self, "_log_data_dir", None)
        return get_current_debug_log_path(
            data_dir=data_dir if data_dir is not None else DATA_DIR,
            now=now_val,
        )

    def _run_scheduled_archive(self) -> None:
        if self._closing:
            return

        def worker() -> None:
            try:
                import data_store as _ds  # type: ignore

                _ds.archive_old_days(days_old=7)
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True).start()
        self._safe_after(ARCHIVE_INTERVAL_MS, self._run_scheduled_archive)

    def _poll_status_and_logs(self) -> None:
        if self._closing:
            return

        self._poll_tick += 1

        target_debug_log = self._resolve_debug_log_path()
        prev_debug_log = getattr(self, "_current_debug_log_path", target_debug_log)
        if target_debug_log != prev_debug_log:
            # Flush any trailing lines written right before midnight rollover
            self._tail_log_file(prev_debug_log, "log_pos", source="bot")
            self._current_debug_log_path = target_debug_log
            self.log_pos = 0
        self._tail_log_file(self._current_debug_log_path, "log_pos", source="bot")
        self._tail_log_file(TEACH_LOG, "teach_log_pos", source="learner")

        if self._env_ready and (self._poll_tick % BRAIN_POLL_EVERY_TICKS == 0):
            self._request_brain_refresh(force=False)
        elif self._has_active_cooldowns():
            self._render_priority_table()

        if self.bot_proc and self.bot_proc.poll() is not None:
            exit_code = self.bot_proc.returncode
            self.bot_proc = None
            ext_pid = (
                get_running_bot_pid(getattr(self, "_bot_pid_file", None))
                if getattr(self, "_check_external_bot_pid", True)
                else None
            )
            if ext_pid is not None:
                self._bot_wanted_running = True
                self._auto_restart_pending = False
                self._set_bot_button_running(True)
                self._set_badge("FARMING ACTIVE", THEME["success"], THEME["success_soft"])
            elif getattr(self, "_bot_wanted_running", False) and not self._closing:
                self._set_bot_button_running(False)
                self._set_badge("RESTARTING...", THEME["warning"], THEME["warning_soft"])
                self.append_log(
                    f"[WATCHDOG] Farming Bot exited unexpectedly (code {exit_code}); 24/7 auto-restoring in 5s..."
                )
                if not getattr(self, "_auto_restart_pending", False):
                    self._auto_restart_pending = True
                    self._safe_after(5000, self._watchdog_restart_bot)
            else:
                self._set_bot_button_running(False)
                self._set_badge("EXITED", THEME["warning"], THEME["warning_soft"])
                self.append_log(f"[WARNING] Farming Bot exited with code {exit_code}.")
        elif not getattr(self, "_starting_bot", False) and not getattr(self, "_auto_restart_pending", False):
            if self._is_bot_running():
                self._bot_wanted_running = True
                self._set_bot_button_running(True)
                self._set_badge("FARMING ACTIVE", THEME["success"], THEME["success_soft"])
            elif getattr(self, "_bot_btn_running_state", False):
                if getattr(self, "_bot_wanted_running", False) and not self._closing:
                    self._set_bot_button_running(False)
                    self._set_badge("RESTARTING...", THEME["warning"], THEME["warning_soft"])
                    self.append_log(
                        "[WATCHDOG] Attached Farming Bot exited unexpectedly; 24/7 auto-restoring in 5s..."
                    )
                    self._auto_restart_pending = True
                    self._safe_after(5000, self._watchdog_restart_bot)
                else:
                    self._set_bot_button_running(False)
                    self._set_badge("OFFLINE", THEME["danger"], THEME["danger_soft"])

        self._sync_learner_button_state()

        self._safe_after(POLL_INTERVAL_MS, self._poll_status_and_logs)

    def _watchdog_restart_bot(self) -> None:
        self._auto_restart_pending = False
        if self._closing or not getattr(self, "_bot_wanted_running", False):
            return
        if self._starting_bot or self._is_bot_running():
            if self._is_bot_running():
                self._set_bot_button_running(True)
                self._set_badge("FARMING ACTIVE", THEME["success"], THEME["success_soft"])
            return
        self.start_bot()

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
        win.geometry("630x695")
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

        def _activity_pause_text(enabled: bool) -> str:
            return (
                "ON — Pauses bot while mouse/keyboard active in last 10m"
                if enabled
                else "OFF — Bot runs continuously regardless of PC input"
            )

        activity_pause_var = tk.StringVar(
            value=_activity_pause_text(bool(self.pause_on_user_active_var.get()))
        )

        def toggle_activity_pause() -> None:
            new_val = not bool(self.pause_on_user_active_var.get())
            self.pause_on_user_active_var.set(new_val)
            self._persist_ui_preferences()
            activity_pause_var.set(_activity_pause_text(new_val))
            self.append_log(f"[UI] Activity-aware pause set to {'ON' if new_val else 'OFF'}.")

        add_row("6. Test Agent (Safe Live & Dry Probe)", tester_var, "Run Tester", run_tester_agent)
        def _planner_text(enabled: bool) -> str:
            return (
                "ON — Selects validated legal actions via local Ollama /api/chat"
                if enabled
                else "OFF — Uses classic RL priority score selection"
            )

        planner_var = tk.StringVar(value=_planner_text(bool(self.use_ollama_planner_var.get())))

        def toggle_ollama_planner() -> None:
            new_val = not bool(self.use_ollama_planner_var.get())
            self.use_ollama_planner_var.set(new_val)
            self._persist_ui_preferences()
            planner_var.set(_planner_text(new_val))
            self.append_log(f"[UI] Ollama Strategic Planner set to {'ON' if new_val else 'OFF'}.")

        add_row("7. Activity-Aware Pause (Game Tap Guard)", activity_pause_var, "Toggle Pause", toggle_activity_pause)
        add_row("8. Ollama Strategic Planner (/api/chat)", planner_var, "Toggle Planner", toggle_ollama_planner)
        rel_summary_var = tk.StringVar(
            value=(
                "Hourly Cap=Off · "
                f"Reset={self.server_reset_hour_var.get()}:00 {self.server_tz_var.get()} · "
                f"Breaker={'ON (' + self.max_failed_recoveries_var.get() + ')' if self.stop_on_failure_var.get() else 'OFF'}"
            )
        )
        add_row(
            "9. Always-On Mode, Watchdogs & Alerts",
            rel_summary_var,
            "Configure",
            self.open_reliability_panel,
        )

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
            text="Export Diagnostics",
            command=self.export_diagnostics_clicked,
            bg=THEME["green"],
            hover_bg=THEME["green_hover"],
            press_bg=THEME["green_press"],
            border_color=THEME["green_border"],
            fg="#FFFFFF",
            font=(self.ui_font, 9, "bold"),
            width=142,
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

    def open_reliability_panel(self) -> None:
        """Opens the Always-On Reliability, Watchdog, Scheduler, Safety & Alerts modal."""
        if getattr(self, "_reliability_win", None) is not None:
            try:
                if self._reliability_win.winfo_exists():
                    self._reliability_win.lift()
                    self._reliability_win.focus_force()
                    return
            except Exception:
                self._reliability_win = None

        win = tk.Toplevel(self.root)
        self._reliability_win = win
        win.title("IK-Agent — Always-On Reliability & Alerts")
        win.geometry("620x590")
        win.resizable(False, False)
        win.configure(bg=THEME["bg_canvas"])
        win.transient(self.root)

        body = tk.Frame(win, bg=THEME["bg_canvas"], padx=16, pady=12)
        body.pack(fill=tk.BOTH, expand=True)

        tk.Label(
            body,
            text="Always-On Reliability, Watchdogs & Alerts",
            font=(self.ui_font, 11, "bold"),
            fg=THEME["text_primary"],
            bg=THEME["bg_canvas"],
            anchor="w",
        ).pack(fill=tk.X, pady=(0, 8))

        card = tk.Frame(body, bg=THEME["bg_surface"], highlightbackground=THEME["border"], highlightthickness=1, padx=12, pady=10)
        card.pack(fill=tk.BOTH, expand=True)

        def add_labeled_entry(parent: Any, label: str, var: Any, masked: bool = False, width: int = 26) -> None:
            row = tk.Frame(parent, bg=THEME["bg_surface"], pady=3)
            row.pack(fill=tk.X)
            tk.Label(row, text=label, font=(self.ui_font, 8), fg=THEME["text_secondary"], bg=THEME["bg_surface"], anchor="w", width=36).pack(side=tk.LEFT)
            tk.Entry(row, textvariable=var, show="*" if masked else "", width=width, bg=THEME["bg_input"], fg=THEME["text_primary"], insertbackground=THEME["text_primary"], relief=tk.FLAT).pack(side=tk.RIGHT, fill=tk.X, expand=True)

        chk_opts = tk.Frame(card, bg=THEME["bg_surface"], pady=4)
        chk_opts.pack(fill=tk.X)
        for text_lbl, var in (
            ("Randomized human-like pre-tap delays + hard no-gems rule", self.human_delay_enabled_var),
            ("Stop on repeated failure (circuit breaker)", self.stop_on_failure_var),
        ):
            tk.Checkbutton(
                chk_opts,
                text=text_lbl,
                variable=var,
                bg=THEME["bg_surface"],
                fg=THEME["text_secondary"],
                selectcolor=THEME["bg_input"],
                activebackground=THEME["bg_surface"],
                activeforeground=THEME["text_primary"],
                anchor="w",
            ).pack(fill=tk.X)

        add_labeled_entry(card, "BlueStacks Executable Override (optional):", self.bluestacks_path_var)
        add_labeled_entry(card, "Server Reset Timezone (UTC, UTC+2, IANA):", self.server_tz_var)
        add_labeled_entry(card, "Server Reset Hour (0-23):", self.server_reset_hour_var)
        add_labeled_entry(card, "Circuit Breaker Max Failed Recoveries (N):", self.max_failed_recoveries_var)

        tk.Frame(card, bg=THEME["border"], height=1).pack(fill=tk.X, pady=6)
        alert_chk_row = tk.Frame(card, bg=THEME["bg_surface"], pady=2)
        alert_chk_row.pack(fill=tk.X)
        tk.Checkbutton(
            alert_chk_row,
            text="Enable Telegram Alerts",
            variable=self.telegram_enabled_var,
            bg=THEME["bg_surface"],
            fg=THEME["text_primary"],
            selectcolor=THEME["bg_input"],
            activebackground=THEME["bg_surface"],
            anchor="w",
        ).pack(side=tk.LEFT, padx=(0, 14))
        tk.Checkbutton(
            alert_chk_row,
            text="Enable Discord Webhook Alerts",
            variable=self.discord_enabled_var,
            bg=THEME["bg_surface"],
            fg=THEME["text_primary"],
            selectcolor=THEME["bg_input"],
            activebackground=THEME["bg_surface"],
            anchor="w",
        ).pack(side=tk.LEFT)

        add_labeled_entry(card, "Telegram Bot Token (prefers IK_TELEGRAM_BOT_TOKEN):", self.telegram_token_var, masked=True)
        add_labeled_entry(card, "Telegram Chat ID (prefers IK_TELEGRAM_CHAT_ID):", self.telegram_chat_id_var)
        add_labeled_entry(card, "Discord Webhook (prefers IK_DISCORD_WEBHOOK_URL):", self.discord_webhook_var, masked=True)

        alert_status_var = tk.StringVar(value="Alerts fire on: stuck >30m, logged out, planner low-confidence, 3 recoveries, circuit breaker.")
        tk.Label(card, textvariable=alert_status_var, font=(self.ui_font, 8), fg=THEME["text_muted"], bg=THEME["bg_surface"], anchor="w", wraplength=560, justify=tk.LEFT).pack(fill=tk.X, pady=(6, 0))

        footer = tk.Frame(body, bg=THEME["bg_canvas"], pady=10)
        footer.pack(fill=tk.X)

        def save_rel() -> None:
            self._persist_ui_preferences()
            alert_status_var.set(f"Saved: hourly cap=Off, breaker={self.max_failed_recoveries_var.get()}")
            self.append_log(f"[UI] Saved always-on reliability settings (tz={self.server_tz_var.get()} reset={self.server_reset_hour_var.get()}:00).")

        def send_test_alert() -> None:
            self._persist_ui_preferences()
            alert_status_var.set("Sending test alert...")
            def worker() -> None:
                try:
                    import reliability as _rel
                    res = _rel.AlertManager(cooldown_seconds=0.0).send_alert("test_alert", "Test Alert", "Verification message from IK-Agent UI.", force=True)
                    msg = f"Alert result: {res.get('reason')} ({res.get('channels')})"
                except Exception as exc:
                    msg = f"Alert error: {exc}"
                self._safe_after(0, lambda m=msg: (alert_status_var.set(m), self.append_log(f"[ALERT TEST] {m}")))
            threading.Thread(target=worker, daemon=True).start()

        def _close_rel(_evt: Any = None) -> None:
            self._reliability_win = None
            try:
                win.destroy()
            except Exception:
                pass

        RoundedButton(footer, text="Save Settings", command=save_rel, bg=THEME["green"], hover_bg=THEME["green_hover"], press_bg=THEME["green_press"], border_color=THEME["green_border"], fg="#FFFFFF", font=(self.ui_font, 8, "bold"), width=116, height=30, radius=6, parent_bg=THEME["bg_canvas"]).pack(side=tk.LEFT)
        RoundedButton(footer, text="Send Test Alert", command=send_test_alert, bg=THEME["sky"], hover_bg=THEME["sky_hover"], press_bg=THEME["sky_press"], border_color=THEME["sky_border"], fg="#FFFFFF", font=(self.ui_font, 8, "bold"), width=124, height=30, radius=6, parent_bg=THEME["bg_canvas"]).pack(side=tk.LEFT, padx=(8, 0))
        RoundedButton(footer, text="Close", command=_close_rel, bg=THEME["slate"], hover_bg=THEME["slate_hover"], press_bg=THEME["slate_press"], border_color=THEME["slate_border"], fg=THEME["text_primary"], font=(self.ui_font, 8, "bold"), width=86, height=30, radius=6, parent_bg=THEME["bg_canvas"]).pack(side=tk.RIGHT)
        win.protocol("WM_DELETE_WINDOW", _close_rel)
        win.bind("<Escape>", _close_rel)

    def export_diagnostics_clicked(self, output_path: str | None = None) -> tuple[bool, str, dict[str, Any]]:
        """Exports a sanitized diagnostics ZIP (logs, metrics, brain; tokens & screenshots excluded)."""
        ok, result_path, info = export_diagnostics_zip(output_path=output_path)
        if ok:
            self.append_log(
                f"[DIAGNOSTICS] Exported sanitized bundle ({info.get('count', 0)} files, "
                f"tokens & screenshots excluded): {result_path}"
            )
        else:
            self.append_log(f"[ERROR] Failed to export diagnostics: {result_path}")
        return ok, result_path, info

    def on_close(self) -> None:
        self._closing = True
        self._bot_wanted_running = False
        self._auto_restart_pending = False
        self._persist_ui_preferences()
        bot_was_running = bool(self.bot_proc and self.bot_proc.poll() is None)
        if bot_was_running and self.bot_proc is not None:
            self.bot_proc.terminate()
            try:
                self.bot_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.bot_proc.kill()
        self.bot_proc = None
        if getattr(self, "_check_external_bot_pid", True):
            ext_bot = get_running_bot_pid(getattr(self, "_bot_pid_file", None))
            if ext_bot is not None and terminate_bot_pid(ext_bot, getattr(self, "_bot_pid_file", None)):
                bot_was_running = True
        if bot_was_running:
            self._record_stop_diary_summary("Bot")

        teach_was_running = bool(self.teach_proc and self.teach_proc.poll() is None)
        if teach_was_running and self.teach_proc is not None:
            self.teach_proc.terminate()
            try:
                self.teach_proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.teach_proc.kill()
        self.teach_proc = None
        if teach_was_running:
            self._record_stop_diary_summary("Learner")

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

        backup_file = _brain_lock.snapshot_brain_version(label="before-reset")
        _brain_lock.reset_brain()
        print(backup_file)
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