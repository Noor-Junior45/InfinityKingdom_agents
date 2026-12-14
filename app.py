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


APP_VERSION = "1.1.0"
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
    """Constructs the brain reset subprocess command line (source or standalone .exe)."""
    use_frozen = is_frozen_bundle() if frozen is None else frozen
    if use_frozen:
        return [py_exe, "--worker-reset-brain"]
    return [py_exe, "-c", "from brain_lock import reset_brain; reset_brain()"]


SHADOW_DECISION_TYPES: tuple[tuple[str, str], ...] = (
    ("builders", "Builders"),
    ("troops", "Troops"),
    ("research", "Research"),
    ("world", "World"),
)


def list_brain_versions_safe() -> list[str]:
    if BASE_DIR not in sys.path:
        sys.path.insert(0, BASE_DIR)
    try:
        import brain_lock as _bl  # type: ignore

        return _bl.list_brain_versions()
    except Exception:
        return []


def rollback_brain_safe(version: str) -> dict[str, Any] | None:
    if BASE_DIR not in sys.path:
        sys.path.insert(0, BASE_DIR)
    try:
        import brain_lock as _bl  # type: ignore

        return _bl.rollback_brain(version)
    except Exception:
        return None


def load_daily_metrics_safe(days: int = 7) -> dict[str, Any]:
    if BASE_DIR not in sys.path:
        sys.path.insert(0, BASE_DIR)
    try:
        import game_state as _gs  # type: ignore

        return _gs.compute_daily_metrics(days=days)
    except Exception:
        return {"daily": [], "summary": {}, "regressions": []}


def load_playbook_rules_safe() -> list[dict[str, Any]]:
    if BASE_DIR not in sys.path:
        sys.path.insert(0, BASE_DIR)
    try:
        import memory as _mem  # type: ignore

        return _mem.list_playbook_rules()
    except Exception:
        return []


def pin_playbook_rule_safe(rule_id: int, pinned: bool) -> bool:
    if BASE_DIR not in sys.path:
        sys.path.insert(0, BASE_DIR)
    try:
        import memory as _mem  # type: ignore

        return _mem.pin_playbook_rule(rule_id, pinned=pinned)
    except Exception:
        return False


def edit_playbook_rule_safe(
    rule_id: int,
    rule_text: str | None = None,
    decision_type: str | None = None,
) -> bool:
    if BASE_DIR not in sys.path:
        sys.path.insert(0, BASE_DIR)
    try:
        import memory as _mem  # type: ignore

        return _mem.edit_playbook_rule(rule_id, rule_text=rule_text, decision_type=decision_type)
    except Exception:
        return False


def delete_playbook_rule_safe(rule_id: int) -> bool:
    if BASE_DIR not in sys.path:
        sys.path.insert(0, BASE_DIR)
    try:
        import memory as _mem  # type: ignore

        return _mem.delete_playbook_rule(rule_id)
    except Exception:
        return False


def load_skills_safe() -> list[dict[str, Any]]:
    if BASE_DIR not in sys.path:
        sys.path.insert(0, BASE_DIR)
    try:
        import memory as _mem  # type: ignore

        return _mem.list_skills()
    except Exception:
        return []


def load_shadow_stats_safe() -> dict[str, dict[str, Any]]:
    """Reads per-decision-type shadow agreement stats safely from game_state SQLite."""
    defaults = {
        k: {"total": 0, "matches": 0, "rolling_agreement_pct": 0.0, "updated_at": 0.0}
        for k, _ in SHADOW_DECISION_TYPES
    }
    if BASE_DIR not in sys.path:
        sys.path.insert(0, BASE_DIR)
    try:
        import game_state as _gs  # type: ignore

        raw = _gs.get_decision_type_stats()
        if isinstance(raw, dict):
            for k, _ in SHADOW_DECISION_TYPES:
                if isinstance(raw.get(k), dict):
                    defaults[k] = raw[k]
            return defaults
    except Exception:
        pass
    return defaults


def set_autonomy_level_safe(decision_type: str, level: str) -> dict[str, Any] | None:
    """Applies a manual autonomy_level override exclusively via brain_lock."""
    if BASE_DIR not in sys.path:
        sys.path.insert(0, BASE_DIR)
    try:
        import brain_lock as _bl  # type: ignore

        return _bl.set_manual_autonomy_level(decision_type, level)
    except ImportError:
        pass
    except Exception:
        return None
    py_exe = VENV_PYTHON if os.path.exists(VENV_PYTHON) else None
    if not py_exe:
        return None
    try:
        res = subprocess.run(
            [
                py_exe,
                "-c",
                "import json, sys; from brain_lock import set_manual_autonomy_level; "
                "print(json.dumps(set_manual_autonomy_level(sys.argv[1], sys.argv[2])))",
                decision_type,
                level,
            ],
            cwd=DATA_DIR,
            capture_output=True,
            text=True,
            timeout=6,
            creationflags=_no_window_flags(),
        )
        if res.returncode == 0 and res.stdout.strip():
            return json.loads(res.stdout.strip().splitlines()[-1])
    except Exception:
        pass
    return None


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
    return " | ".join(parts)


def format_metrics_summary_line(
    metrics_report: dict[str, Any] | None = None,
    mode: str = "away",
    hourly_limit: int = 60,
    upgrades_fallback: int = 0,
) -> str:
    """Formats the second horizontal line in the stats box with live health metrics & safety status."""
    summary = (
        metrics_report.get("summary")
        if isinstance(metrics_report, dict) and isinstance(metrics_report.get("summary"), dict)
        else (metrics_report if isinstance(metrics_report, dict) else {})
    )
    idle_pct = float(summary.get("builder_idle_pct", 0.0) or 0.0)
    upd_day = summary.get("upgrades_per_day")
    upd_val = int(round(float(upd_day))) if upd_day is not None else int(max(0, upgrades_fallback))
    blocked_pct = float(summary.get("blocked_rate", 0.0) or 0.0)
    recov = int(round(float(summary.get("recoveries_per_day", 0.0) or 0.0)))
    mode_key = str(mode or "away").strip().lower()
    mode_label = "Suggest" if mode_key == "together" else ("Watch" if mode_key == "watch" else "Auto")
    limit_val = max(1, int(hourly_limit or 60))
    return (
        f"Idle: {idle_pct:.0f}% | Upgrades/d: {upd_val} | Blocked: {blocked_pct:.0f}% | "
        f"Recoveries: {recov} | Mode: {mode_label} | Limit: {limit_val}/hr | Gems: Off"
    )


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
    if any(tok in upper for tok in ("[WARNING]", "[WARN]", "COOLDOWN", "NO ACTIVE ADB", "PAUSED: USER ACTIVE", "[SHADOW SKIP]", "[PLANNER FALLBACK]")):
        return "warning"
    if any(
        tok in upper
        for tok in ("[LEARNED", "[UNLOCKED]", "[ADAPTIVE]", "[VISION", "[KNOWLEDGE]", "UPGRADE STARTED", "CONNECTED TO", "READY", "SUCCESS")
    ):
        return "success"
    if any(tok in upper for tok in ("[UI]", "[ADB]", "[SETUP]", "[DEBUG", "[DIAG]", "[SHADOW", "[SUGGEST]", "[PLANNER]", "[REFLECT]", "[SKILLS]", "[PLAYBOOK]")):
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


def _sanitize_mode_str(raw: Any, default: str = "away") -> str:
    val = str(raw or "").strip().lower()
    return val if val in ("away", "together", "watch") else default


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
        "use_ollama_planner": False,
        "embedding_model": "nomic-embed-text",
        "vision_model": "moondream",
        "autoscroll": True,
        "debug_mode": False,
        "pause_on_user_active": True,
        "mode": "away",
        "auto_restore_mode": "",
        "auto_mode_switch": True,
        "bluestacks_path": "",
        "server_timezone": "UTC",
        "server_reset_hour": 0,
        "hourly_action_cap": 60,
        "human_delay_enabled": True,
        "human_delay_min": 0.35,
        "human_delay_max": 1.15,
        "stop_on_repeated_failure": True,
        "max_failed_recoveries": 5,
        "stuck_alert_minutes": 30,
        "planner_low_confidence_threshold": 0.65,
        "telegram_enabled": False,
        "telegram_bot_token": "",
        "telegram_chat_id": "",
        "discord_enabled": False,
        "discord_webhook_url": "",
        "knowledge_capture": False,
        "privacy_acknowledged": False,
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
        auto_restore = str(raw.get("auto_restore_mode") or "").strip().lower()
        d_min = _clamp_float_cfg(raw.get("human_delay_min", 0.35), 0.35, 0.0, 5.0)
        d_max = _clamp_float_cfg(raw.get("human_delay_max", 1.15), 1.15, d_min, 10.0)
        return {
            "adb_port": port,
            "use_vision": bool(raw.get("use_vision", True)),
            "use_ollama_planner": bool(raw.get("use_ollama_planner", False)),
            "embedding_model": sanitize_vision_model(str(raw.get("embedding_model") or "nomic-embed-text")) if raw.get("embedding_model") else "nomic-embed-text",
            "vision_model": sanitize_vision_model(str(raw.get("vision_model", "moondream"))),
            "autoscroll": bool(raw.get("autoscroll", True)),
            "debug_mode": bool(raw.get("debug_mode", False)),
            "pause_on_user_active": bool(raw.get("pause_on_user_active", True)),
            "mode": _sanitize_mode_str(raw.get("mode", "away")),
            "auto_restore_mode": auto_restore if auto_restore in ("away", "together", "watch") else "",
            "auto_mode_switch": bool(raw.get("auto_mode_switch", raw.get("pause_on_user_active", True))),
            "bluestacks_path": str(raw.get("bluestacks_path") or "").strip(),
            "server_timezone": str(raw.get("server_timezone") or "UTC").strip() or "UTC",
            "server_reset_hour": _clamp_int_cfg(raw.get("server_reset_hour", 0), 0, 0, 23),
            "hourly_action_cap": _clamp_int_cfg(raw.get("hourly_action_cap", 60), 60, 1, 1000),
            "human_delay_enabled": bool(raw.get("human_delay_enabled", True)),
            "human_delay_min": d_min,
            "human_delay_max": d_max,
            "stop_on_repeated_failure": bool(raw.get("stop_on_repeated_failure", True)),
            "max_failed_recoveries": _clamp_int_cfg(raw.get("max_failed_recoveries", 5), 5, 1, 50),
            "stuck_alert_minutes": _clamp_int_cfg(raw.get("stuck_alert_minutes", 30), 30, 5, 720),
            "planner_low_confidence_threshold": _clamp_float_cfg(raw.get("planner_low_confidence_threshold", 0.65), 0.65, 0.1, 0.95),
            "telegram_enabled": bool(raw.get("telegram_enabled", False)),
            "telegram_bot_token": str(raw.get("telegram_bot_token") or "").strip(),
            "telegram_chat_id": str(raw.get("telegram_chat_id") or "").strip(),
            "discord_enabled": bool(raw.get("discord_enabled", False)),
            "discord_webhook_url": str(raw.get("discord_webhook_url") or "").strip(),
            "knowledge_capture": bool(raw.get("knowledge_capture", False)),
            "privacy_acknowledged": bool(raw.get("privacy_acknowledged", False)),
            "github_sync_enabled": bool(raw.get("github_sync_enabled", False)),
            "github_repo": str(raw.get("github_repo") or "Noor-Junior45/InfinityKingdom_agents").strip(),
            "github_branch": str(raw.get("github_branch") or "knowledge").strip(),
            "github_token": str(raw.get("github_token") or "").strip(),
        }
    except Exception:
        return defaults


def save_launcher_config(prefs: dict[str, Any], config_path: str = LAUNCHER_CONFIG) -> bool:
    """Persists UI preferences atomically to launcher_config.json (preserving omitted keys)."""
    try:
        base = load_launcher_config(config_path) if Path(config_path).exists() else load_launcher_config(config_path)
        merged = dict(base)
        merged.update(prefs or {})
        port, _ = sanitize_adb_port(str(merged.get("adb_port", "5555")))
        auto_restore = str(merged.get("auto_restore_mode") or "").strip().lower()
        d_min = _clamp_float_cfg(merged.get("human_delay_min", 0.35), 0.35, 0.0, 5.0)
        d_max = _clamp_float_cfg(merged.get("human_delay_max", 1.15), 1.15, d_min, 10.0)
        payload = {
            "adb_port": port,
            "use_vision": bool(merged.get("use_vision", True)),
            "use_ollama_planner": bool(merged.get("use_ollama_planner", False)),
            "embedding_model": str(merged.get("embedding_model") or "nomic-embed-text").strip() or "nomic-embed-text",
            "vision_model": sanitize_vision_model(str(merged.get("vision_model", "moondream"))),
            "autoscroll": bool(merged.get("autoscroll", True)),
            "debug_mode": bool(merged.get("debug_mode", False)),
            "pause_on_user_active": bool(merged.get("pause_on_user_active", True)),
            "mode": _sanitize_mode_str(merged.get("mode", "away")),
            "auto_restore_mode": auto_restore if auto_restore in ("away", "together", "watch") else "",
            "auto_mode_switch": bool(merged.get("auto_mode_switch", True)),
            "bluestacks_path": str(merged.get("bluestacks_path") or "").strip(),
            "server_timezone": str(merged.get("server_timezone") or "UTC").strip() or "UTC",
            "server_reset_hour": _clamp_int_cfg(merged.get("server_reset_hour", 0), 0, 0, 23),
            "hourly_action_cap": _clamp_int_cfg(merged.get("hourly_action_cap", 60), 60, 1, 1000),
            "human_delay_enabled": bool(merged.get("human_delay_enabled", True)),
            "human_delay_min": d_min,
            "human_delay_max": d_max,
            "stop_on_repeated_failure": bool(merged.get("stop_on_repeated_failure", True)),
            "max_failed_recoveries": _clamp_int_cfg(merged.get("max_failed_recoveries", 5), 5, 1, 50),
            "stuck_alert_minutes": _clamp_int_cfg(merged.get("stuck_alert_minutes", 30), 30, 5, 720),
            "planner_low_confidence_threshold": _clamp_float_cfg(merged.get("planner_low_confidence_threshold", 0.65), 0.65, 0.1, 0.95),
            "telegram_enabled": bool(merged.get("telegram_enabled", False)),
            "telegram_bot_token": str(merged.get("telegram_bot_token") or "").strip(),
            "telegram_chat_id": str(merged.get("telegram_chat_id") or "").strip(),
            "discord_enabled": bool(merged.get("discord_enabled", False)),
            "discord_webhook_url": str(merged.get("discord_webhook_url") or "").strip(),
            "knowledge_capture": bool(merged.get("knowledge_capture", False)),
            "privacy_acknowledged": bool(merged.get("privacy_acknowledged", False)),
            "github_sync_enabled": bool(merged.get("github_sync_enabled", False)),
            "github_repo": str(merged.get("github_repo") or "Noor-Junior45/InfinityKingdom_agents").strip(),
            "github_branch": str(merged.get("github_branch") or "knowledge").strip(),
            "github_token": str(merged.get("github_token") or "").strip(),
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



_SECRET_SCRUB_PATTERNS = (
    (re.compile(r"gh[pousr]_[A-Za-z0-9_]{12,}"), "[REDACTED_TOKEN]"),
    (re.compile(r"github_pat_[A-Za-z0-9_]{16,}"), "[REDACTED_TOKEN]"),
    (re.compile(r"bot\d{5,}:[A-Za-z0-9_-]{16,}"), "bot[REDACTED]"),
    (re.compile(r'''https://(?:canary\.|ptb\.)?discord(?:app)?\.com/api/webhooks/[^\s"']+'''), "https://discord.com/api/webhooks/[REDACTED]"),
    (re.compile(r'''(Authorization:\s*(?:Bearer|token)\s+)[^\s"']+''', re.IGNORECASE), r"\1[REDACTED]"),
)

_SENSITIVE_CONFIG_KEYS = (
    "github_token",
    "telegram_bot_token",
    "telegram_chat_id",
    "discord_webhook_url",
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
        for sec_k in _SENSITIVE_CONFIG_KEYS:
            if redacted_cfg.get(sec_k):
                redacted_cfg[sec_k] = "[REDACTED]"

        # 7-day metrics & regression check (never copying raw image/token artifacts)
        metrics_payload: dict[str, Any] = {}
        try:
            if db_path:
                import game_state as _gs  # type: ignore

                daily_rows = _gs.compute_daily_metrics(days=7, db_path=db_path)
                metrics_payload = {
                    "daily": daily_rows,
                    "regressions": _gs.detect_metric_regressions(daily_rows),
                }
            else:
                metrics_payload = load_daily_metrics_safe()
        except Exception as exc:
            metrics_payload = {"error": str(exc)}

        # Brain snapshot via brain_lock helper (never open() brain directly)
        brain_snap = brain_data if isinstance(brain_data, dict) else (load_brain_safe() or {})

        manifest = {
            "app_version": APP_VERSION,
            "exported_at": stamp,
            "python_version": ".".join(str(x) for x in sys.version_info[:3]),
            "platform": sys.platform,
            "excluded": ["tokens", "webhooks", "screenshots", "debug_captures", "knowledge_base"],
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

            for log_name in ("ik_agent.log", "teach_agent.log"):
                log_p = Path(target_dir) / log_name
                if log_p.exists():
                    raw_log = log_p.read_text(encoding="utf-8", errors="replace")
                    zf.writestr(f"logs/{log_name}", scrub_secrets_from_text(raw_log))
                    included_files.append(f"logs/{log_name}")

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
        self._inline_log_texts: dict[str, str] = {}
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
        self._shadow_win: Any = None
        self._playbook_win: Any = None
        self._metrics_win: Any = None
        self._last_regression_warn_key: str = ""
        self.rollback_version_var = tk.StringVar(value="")
        self._reliability_win: Any = None
        self._privacy_win: Any = None
        self.mode_var = tk.StringVar(value=prefs.get("mode", "away"))
        self.auto_mode_switch_var = tk.BooleanVar(value=prefs.get("auto_mode_switch", True))
        self.bluestacks_path_var = tk.StringVar(value=str(prefs.get("bluestacks_path") or ""))
        self.server_tz_var = tk.StringVar(value=str(prefs.get("server_timezone") or "UTC"))
        self.server_reset_hour_var = tk.StringVar(value=str(prefs.get("server_reset_hour", 0)))
        self.hourly_action_cap_var = tk.StringVar(value=str(prefs.get("hourly_action_cap", 60)))
        self.human_delay_enabled_var = tk.BooleanVar(value=prefs.get("human_delay_enabled", True))
        self.stop_on_failure_var = tk.BooleanVar(value=prefs.get("stop_on_repeated_failure", True))
        self.max_failed_recoveries_var = tk.StringVar(value=str(prefs.get("max_failed_recoveries", 5)))
        self.telegram_enabled_var = tk.BooleanVar(value=prefs.get("telegram_enabled", False))
        self.telegram_token_var = tk.StringVar(value=str(prefs.get("telegram_bot_token") or ""))
        self.telegram_chat_id_var = tk.StringVar(value=str(prefs.get("telegram_chat_id") or ""))
        self.discord_enabled_var = tk.BooleanVar(value=prefs.get("discord_enabled", False))
        self.discord_webhook_var = tk.StringVar(value=str(prefs.get("discord_webhook_url") or ""))
        self._playbook_rules_cache: list[dict[str, Any]] = []
        self._shadow_stat_vars: dict[str, Any] = {}
        self._shadow_level_vars: dict[str, Any] = {}
        self._vision_popup: Any = None
        self._ollama_online: bool | None = None
        self._downloaded_vision_models: set[str] = set()
        self._downloading_vision_models: set[str] = set()
        self._failed_vision_models: set[str] = set()

        # Reactive Tk variables
        self.adb_port_var = tk.StringVar(value=prefs["adb_port"])
        self.use_vision_var = tk.BooleanVar(value=prefs["use_vision"])
        self.use_ollama_planner_var = tk.BooleanVar(value=prefs.get("use_ollama_planner", False))
        self.vision_model_var = tk.StringVar(value=prefs["vision_model"])
        self.vision_display_var = tk.StringVar(
            value=f"{format_vision_model_label(get_vision_model_spec(prefs['vision_model']))}  ▾"
        )
        self.adb_status_var = tk.StringVar(value="Waiting for environment check...")
        self.stats_var = tk.StringVar(value=format_stats_line(extract_stats(None)))
        self.metrics_line_var = tk.StringVar(
            value=format_metrics_summary_line(
                None,
                mode=str(prefs.get("operation_mode") or "away"),
                hourly_limit=int(prefs.get("max_actions_per_hour", 60) or 60),
            )
        )
        self.stats_sync_var = tk.StringVar(value="Waiting for sync...")
        self.priority_detail_var = tk.StringVar(value="Loading progress from agent_brain.json...")
        self.autoscroll_var = tk.BooleanVar(value=prefs["autoscroll"])
        self.debug_mode_var = tk.BooleanVar(value=prefs.get("debug_mode", False))
        self.pause_on_user_active_var = tk.BooleanVar(value=prefs.get("pause_on_user_active", True))
        self.privacy_acknowledged_var = tk.BooleanVar(value=prefs.get("privacy_acknowledged", False))
        self.knowledge_capture_var = tk.BooleanVar(value=prefs.get("knowledge_capture", False))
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
                "mode": _sanitize_mode_str(self.mode_var.get()),
                "auto_mode_switch": self.auto_mode_switch_var.get(),
                "bluestacks_path": self.bluestacks_path_var.get().strip(),
                "server_timezone": self.server_tz_var.get().strip() or "UTC",
                "server_reset_hour": _clamp_int_cfg(self.server_reset_hour_var.get(), 0, 0, 23),
                "hourly_action_cap": _clamp_int_cfg(self.hourly_action_cap_var.get(), 60, 1, 1000),
                "human_delay_enabled": self.human_delay_enabled_var.get(),
                "stop_on_repeated_failure": self.stop_on_failure_var.get(),
                "max_failed_recoveries": _clamp_int_cfg(self.max_failed_recoveries_var.get(), 5, 1, 50),
                "telegram_enabled": self.telegram_enabled_var.get(),
                "telegram_bot_token": self.telegram_token_var.get().strip(),
                "telegram_chat_id": self.telegram_chat_id_var.get().strip(),
                "discord_enabled": self.discord_enabled_var.get(),
                "discord_webhook_url": self.discord_webhook_var.get().strip(),
                "privacy_acknowledged": self.privacy_acknowledged_var.get(),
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

        self.btn_privacy = self._build_header_info_button(
            brand,
            command=lambda: self.open_privacy_panel(first_run=False),
        )
        self.btn_privacy.pack(side=tk.LEFT, padx=(self._s(7), 0), pady=(self._s(1), 0))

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

    def _build_header_info_button(self, parent: Any, command: Any) -> Any:
        """Creates a crisp circular 'i' Privacy & Data Controls button next to the app name."""
        size = self._s(22)
        canvas = tk.Canvas(
            parent,
            width=size,
            height=size,
            bg=THEME["bg_header"],
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        state = {"hovered": False}

        def _draw() -> None:
            canvas.delete("all")
            pad = max(1, self._s(2))
            fill_bg = "#1E3A5F" if state["hovered"] else "#182235"
            ring = "#60A5FA" if state["hovered"] else "#64748B"
            fg = "#E0F2FE" if state["hovered"] else "#CBD5E1"
            canvas.create_oval(pad, pad, size - pad, size - pad, fill=fill_bg, outline=ring, width=1.4)
            cx = size / 2.0
            dot_r = max(1.1, size * 0.068)
            dot_y = size * 0.30
            canvas.create_oval(cx - dot_r, dot_y - dot_r, cx + dot_r, dot_y + dot_r, fill=fg, outline=fg)
            canvas.create_line(cx, size * 0.44, cx, size * 0.72, fill=fg, width=max(1.5, size * 0.085))

        def _on_enter(_e: Any = None) -> None:
            state["hovered"] = True
            _draw()

        def _on_leave(_e: Any = None) -> None:
            state["hovered"] = False
            _draw()

        def _on_click(_e: Any = None) -> None:
            command()

        _draw()
        canvas.bind("<Enter>", _on_enter)
        canvas.bind("<Leave>", _on_leave)
        canvas.bind("<Button-1>", _on_click)
        canvas.invoke = _on_click  # type: ignore[attr-defined]
        return canvas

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
            padx=self._s(10),
            pady=self._s(5),
        )
        bar.pack(fill=tk.X, pady=(self._s(2), self._s(8)))

        # Row 1: Live activity counters + sync timestamp
        row1 = tk.Frame(bar, bg=THEME["bg_surface"])
        row1.pack(fill=tk.X)
        tk.Label(
            row1,
            textvariable=self.stats_var,
            font=(self.mono_font, 8),
            fg=THEME["text_secondary"],
            bg=THEME["bg_surface"],
            anchor="w",
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)

        tk.Label(
            row1,
            textvariable=self.stats_sync_var,
            font=(self.mono_font, 8),
            fg=THEME["text_muted"],
            bg=THEME["bg_surface"],
        ).pack(side=tk.RIGHT, padx=(self._s(8), 0))

        # Horizontal divider between stats and metrics lines
        tk.Frame(bar, bg=THEME["border"], height=1).pack(fill=tk.X, pady=self._s(4))

        # Row 2: Live health & safety metrics moved out from Tools
        row2 = tk.Frame(bar, bg=THEME["bg_surface"])
        row2.pack(fill=tk.X)
        tk.Label(
            row2,
            textvariable=self.metrics_line_var,
            font=(self.mono_font, 8),
            fg=THEME["text_muted"],
            bg=THEME["bg_surface"],
            anchor="w",
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)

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

        # Separate Tools button placed directly beside the Live Logs / Progress Log switcher
        tools_wrap = tk.Frame(row, bg=THEME["border_strong"], padx=1, pady=1)
        tools_wrap.pack(side=tk.LEFT, padx=(self._s(8), 0))
        self.btn_agent_tools = self._make_mini_button(
            tools_wrap,
            text="⚙ Tools",
            command=self.open_agent_tools_panel,
            bg=THEME["bg_surface"],
            hover_bg=THEME["bg_hover"],
            fg=THEME["text_primary"],
            font=(self.ui_font, 8, "bold"),
            padx=self._s(10),
            pady=self._s(4),
        )
        self.btn_agent_tools.pack(side=tk.LEFT)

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

    def upsert_log_line(self, key: str, msg: str, source: str = "bot") -> None:
        """Updates a single horizontal log line in-place by key so progress bars never stack vertically."""
        single_line = " ".join(str(msg or "").replace("\r", " ").splitlines()).strip()
        if not single_line:
            return
        level = classify_log_line(single_line)
        entry = (single_line, level)
        prev_text = self._inline_log_texts.get(key)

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

        self._inline_log_texts[key] = single_line

        show_in_view = self._active_log_source in ("all", source)
        if not show_in_view:
            return
        if replaced:
            self._rerender_log_box()
        elif (
            self._active_log_level == "all"
            or (self._active_log_level == "info" and level in ("info", "success", "system"))
            or level == self._active_log_level
        ):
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
                if not bool(self.privacy_acknowledged_var.get()):
                    self._safe_after(120, lambda: self.open_privacy_panel(first_run=True))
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
        try:
            prefs = load_launcher_config()
            self.metrics_line_var.set(
                format_metrics_summary_line(
                    None,
                    mode=str(prefs.get("operation_mode") or "away"),
                    hourly_limit=int(prefs.get("max_actions_per_hour", 60) or 60),
                    upgrades_fallback=stats.get("upgrades_started", 0),
                )
            )
        except Exception:
            pass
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
        win.geometry("630x795")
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
            env_token = (os.environ.get("IK_GITHUB_TOKEN") or "").strip()
            token_val = env_token or self.github_token_var.get().strip()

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
            cfg_win.geometry("460x365")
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
            add_field("GitHub Token (prefers IK_GITHUB_TOKEN env var):", self.github_token_var, masked=True)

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

            tk.Label(
                frm,
                text="⚠ Uploads game screenshots to the configured repo/branch. Use a private repository.",
                font=(self.ui_font, 8),
                fg=THEME["warning"],
                bg=THEME["bg_canvas"],
                anchor="w",
                wraplength=420,
                justify=tk.LEFT,
            ).pack(fill=tk.X, pady=(6, 2))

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

        add_row("6. Knowledge Crops & GitHub Sync", knowledge_var, "Sync GitHub", run_github_sync)
        add_row("7. Test Agent (Safe Live & Dry Probe)", tester_var, "Run Tester", run_tester_agent)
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

        add_row("8. Activity-Aware Pause (10m Idle Guard)", activity_pause_var, "Toggle Pause", toggle_activity_pause)
        versions_init = list_brain_versions_safe()
        if versions_init and not self.rollback_version_var.get():
            self.rollback_version_var.set(versions_init[0])
        rb_status_var = tk.StringVar(
            value=f"{len(versions_init)} snapshot(s) in brain_versions/ (latest: {versions_init[0]})"
            if versions_init
            else "No snapshots in brain_versions/ yet"
        )
        add_row("9. Ollama Strategic Planner (/api/chat)", planner_var, "Toggle Planner", toggle_ollama_planner)
        rb_row = tk.Frame(checklist_card, bg=THEME["bg_surface"], pady=6)
        rb_row.pack(fill=tk.X)
        rb_left = tk.Frame(rb_row, bg=THEME["bg_surface"])
        rb_left.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(rb_left, text="10. Brain Version Rollback (Last 14 Nightly)", font=(self.ui_font, 9, "bold"), fg=THEME["text_primary"], bg=THEME["bg_surface"], anchor="w").pack(fill=tk.X)
        tk.Label(rb_left, textvariable=rb_status_var, font=(self.ui_font, 8), fg=THEME["text_secondary"], bg=THEME["bg_surface"], anchor="w").pack(fill=tk.X, pady=(2, 0))
        self.setup_rollback_combo = ttk.Combobox(rb_row, textvariable=self.rollback_version_var, values=tuple(versions_init), state="readonly", width=22, style="Dark.TCombobox")
        self.setup_rollback_combo.pack(side=tk.LEFT, padx=(6, 6))
        RoundedButton(
            rb_row,
            text="Rollback",
            command=lambda: (self.rollback_selected_brain(), rb_status_var.set(f"Restored: {self.rollback_version_var.get()}")),
            bg=THEME["slate"],
            hover_bg=THEME["slate_hover"],
            press_bg=THEME["slate_press"],
            border_color=THEME["slate_border"],
            fg=THEME["text_primary"],
            font=(self.ui_font, 8, "bold"),
            width=82,
            height=28,
            radius=6,
            parent_bg=THEME["bg_surface"],
        ).pack(side=tk.RIGHT)
        tk.Frame(checklist_card, bg=THEME["border"], height=1).pack(fill=tk.X)
        rel_summary_var = tk.StringVar(
            value=(
                f"Mode={self.mode_var.get().upper()} · Cap={self.hourly_action_cap_var.get()}/h · "
                f"Reset={self.server_reset_hour_var.get()}:00 {self.server_tz_var.get()} · "
                f"Breaker={'ON (' + self.max_failed_recoveries_var.get() + ')' if self.stop_on_failure_var.get() else 'OFF'}"
            )
        )
        add_row(
            "11. Always-On Mode, Watchdogs & Alerts",
            rel_summary_var,
            "Configure",
            self.open_reliability_panel,
        )
        privacy_status_var = tk.StringVar(
            value=(
                f"Capture={'ON' if self.knowledge_capture_var.get() else 'OFF'} · "
                f"GitHub Sync={'ON' if self.github_sync_var.get() else 'OFF'} "
                "(both default OFF on first run)"
            )
        )
        add_row(
            "12. First-Run Privacy & Consent",
            privacy_status_var,
            "Review Privacy",
            lambda: self.open_privacy_panel(first_run=False),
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

    def _refresh_shadow_panel_data(self, brain: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
        b = brain if isinstance(brain, dict) else (load_brain_safe() or {})
        aut_map = b.get("autonomy_level") if isinstance(b.get("autonomy_level"), dict) else {}
        ovr_map = b.get("autonomy_manual_overrides") if isinstance(b.get("autonomy_manual_overrides"), dict) else {}
        stats = load_shadow_stats_safe()
        for dtype, _label in SHADOW_DECISION_TYPES:
            row = stats.get(dtype, {})
            total = int(row.get("total", 0))
            matches = int(row.get("matches", 0))
            pct = float(row.get("rolling_agreement_pct", 0.0))
            lvl = str(aut_map.get(dtype, "shadow"))
            tag = " [Manual]" if ovr_map.get(dtype) else (" [Auto-ready]" if total >= 30 and pct >= 80.0 else "")
            if dtype in self._shadow_stat_vars:
                self._shadow_stat_vars[dtype].set(
                    f"{pct:.1f}% agreement ({matches}/{total} samples · rolling 50){tag}"
                )
            if dtype in self._shadow_level_vars:
                self._shadow_level_vars[dtype].set(lvl)
        return stats

    def open_agent_tools_panel(self) -> None:
        """Opens one unified Agent Tools hub combining Reliability, Metrics, Playbook, and Shadow."""
        if getattr(self, "_tools_win", None) is not None:
            try:
                if self._tools_win.winfo_exists():
                    self._tools_win.lift()
                    self._tools_win.focus_force()
                    return
            except Exception:
                self._tools_win = None

        win = tk.Toplevel(self.root)
        self._tools_win = win
        win.title(f"IK-Agent v{APP_VERSION} — Agent Tools")
        win.geometry("500x320")
        win.resizable(False, False)
        win.configure(bg=THEME["bg_canvas"])
        win.transient(self.root)

        body = tk.Frame(win, bg=THEME["bg_canvas"], padx=16, pady=14)
        body.pack(fill=tk.BOTH, expand=True)

        tk.Label(
            body,
            text="Agent Tools",
            font=(self.ui_font, 11, "bold"),
            fg=THEME["text_primary"],
            bg=THEME["bg_canvas"],
            anchor="w",
        ).pack(fill=tk.X)

        tk.Label(
            body,
            text="Manage bot safety, backups, learned rules, and per-task autonomy.",
            font=(self.ui_font, 8),
            fg=THEME["text_muted"],
            bg=THEME["bg_canvas"],
            anchor="w",
        ).pack(fill=tk.X, pady=(2, 10))

        def _close_tools(_evt: Any = None) -> None:
            self._tools_win = None
            try:
                win.destroy()
            except Exception:
                pass

        def _launch(fn: Any) -> None:
            _close_tools()
            fn()

        cards = (
            (
                "Safety & Bot Mode",
                "Set Auto / Suggest / Watch mode, hourly safety limits, and Discord/Telegram alerts.",
                self.open_reliability_panel,
            ),
            (
                "Backup & Restore",
                "Restore a saved brain backup or export a clean diagnostics report.",
                self.open_metrics_panel,
            ),
            (
                "Learned Rules",
                "Pin or remove gameplay rules learned from your manual play.",
                self.open_playbook_panel,
            ),
            (
                "Task Control",
                "Choose Auto, Suggest, or Watch separately for Buildings, Troops, Research, and World.",
                self.open_shadow_panel,
            ),
        )

        for title, desc, handler in cards:
            row = tk.Frame(
                body,
                bg=THEME["bg_surface"],
                highlightbackground=THEME["border"],
                highlightthickness=1,
                padx=12,
                pady=8,
            )
            row.pack(fill=tk.X, pady=(0, 7))
            txt = tk.Frame(row, bg=THEME["bg_surface"])
            txt.pack(side=tk.LEFT, fill=tk.X, expand=True)
            tk.Label(
                txt,
                text=title,
                font=(self.ui_font, 9, "bold"),
                fg=THEME["text_primary"],
                bg=THEME["bg_surface"],
                anchor="w",
            ).pack(fill=tk.X)
            tk.Label(
                txt,
                text=desc,
                font=(self.ui_font, 8),
                fg=THEME["text_muted"],
                bg=THEME["bg_surface"],
                anchor="w",
                wraplength=365,
                justify=tk.LEFT,
            ).pack(fill=tk.X)
            RoundedButton(
                row,
                text="Open",
                command=lambda fn=handler: _launch(fn),
                bg=THEME["blue"],
                hover_bg=THEME["blue_hover"],
                press_bg=THEME["blue_press"],
                border_color=THEME["blue_border"],
                fg="#FFFFFF",
                font=(self.ui_font, 8, "bold"),
                width=68,
                height=28,
                radius=6,
                parent_bg=THEME["bg_surface"],
            ).pack(side=tk.RIGHT, padx=(10, 0))

        footer = tk.Frame(body, bg=THEME["bg_canvas"], pady=4)
        footer.pack(fill=tk.X)
        RoundedButton(
            footer,
            text="Close",
            command=_close_tools,
            bg=THEME["slate"],
            hover_bg=THEME["slate_hover"],
            press_bg=THEME["slate_press"],
            border_color=THEME["slate_border"],
            fg=THEME["text_primary"],
            font=(self.ui_font, 8, "bold"),
            width=84,
            height=30,
            radius=6,
            parent_bg=THEME["bg_canvas"],
        ).pack(side=tk.RIGHT)

        win.protocol("WM_DELETE_WINDOW", _close_tools)
        win.bind("<Escape>", _close_tools)

    def open_shadow_panel(self) -> None:
        """Opens the Shadow Mode agreement & autonomy level panel."""
        if self._shadow_win is not None:
            try:
                if self._shadow_win.winfo_exists():
                    self._refresh_shadow_panel_data()
                    self._shadow_win.lift()
                    self._shadow_win.focus_force()
                    return
            except Exception:
                self._shadow_win = None

        win = tk.Toplevel(self.root)
        self._shadow_win = win
        win.title("IK-Agent — Shadow Mode & Autonomy")
        win.geometry("540x345")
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
            text="Shadow Mode Agreement & Autonomy",
            font=(self.ui_font, 13, "bold"),
            fg=THEME["text_primary"],
            bg=THEME["bg_canvas"],
            anchor="w",
        ).pack(fill=tk.X)

        tk.Label(
            body,
            text="Auto promotes at >=80% rolling 50-sample agreement over >=30 samples (or override manually).",
            font=(self.ui_font, 8),
            fg=THEME["text_secondary"],
            bg=THEME["bg_canvas"],
            anchor="w",
        ).pack(fill=tk.X, pady=(2, 12))

        card = tk.Frame(
            body,
            bg=THEME["bg_surface"],
            highlightbackground=THEME["border"],
            highlightthickness=1,
            padx=14,
            pady=8,
        )
        card.pack(fill=tk.BOTH, expand=True)

        self._shadow_stat_vars = {}
        self._shadow_level_vars = {}
        self._shadow_combos: dict[str, Any] = {}

        for dtype, title in SHADOW_DECISION_TYPES:
            row = tk.Frame(card, bg=THEME["bg_surface"], pady=8)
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

            s_var = tk.StringVar(value="0.0% agreement (0/0 samples · rolling 50)")
            self._shadow_stat_vars[dtype] = s_var
            tk.Label(
                left,
                textvariable=s_var,
                font=(self.ui_font, 8),
                fg=THEME["text_secondary"],
                bg=THEME["bg_surface"],
                anchor="w",
            ).pack(fill=tk.X, pady=(2, 0))

            lvl_var = tk.StringVar(value="shadow")
            self._shadow_level_vars[dtype] = lvl_var
            combo = ttk.Combobox(
                row,
                textvariable=lvl_var,
                values=("shadow", "suggest", "auto"),
                state="readonly",
                width=10,
                style="Dark.TCombobox",
            )
            combo.pack(side=tk.RIGHT, padx=(10, 0))
            self._shadow_combos[dtype] = combo

            def _on_select(_evt: Any = None, d: str = dtype, var: Any = lvl_var) -> None:
                chosen = str(var.get() or "shadow").strip().lower()
                updated = set_autonomy_level_safe(d, chosen)
                if isinstance(updated, dict):
                    self._last_brain = updated
                self._refresh_shadow_panel_data(updated)
                self.append_log(f"[SHADOW] Manual autonomy for '{d}' set to '{chosen}'.")

            combo.bind("<<ComboboxSelected>>", _on_select)
            tk.Frame(card, bg=THEME["border"], height=1).pack(fill=tk.X)

        self._refresh_shadow_panel_data()

        footer = tk.Frame(body, bg=THEME["bg_canvas"], pady=10)
        footer.pack(fill=tk.X)

        def _close_shadow(_evt: Any = None) -> None:
            self._shadow_win = None
            try:
                win.destroy()
            except Exception:
                pass

        RoundedButton(
            footer,
            text="Refresh Stats",
            command=lambda: self._refresh_shadow_panel_data(),
            bg=THEME["slate"],
            hover_bg=THEME["slate_hover"],
            press_bg=THEME["slate_press"],
            border_color=THEME["slate_border"],
            fg=THEME["text_primary"],
            font=(self.ui_font, 9, "bold"),
            width=120,
            height=32,
            radius=7,
            parent_bg=THEME["bg_canvas"],
        ).pack(side=tk.LEFT)

        RoundedButton(
            footer,
            text="Close",
            command=_close_shadow,
            bg=THEME["blue"],
            hover_bg=THEME["blue_hover"],
            press_bg=THEME["blue_press"],
            border_color=THEME["blue_border"],
            fg="#FFFFFF",
            font=(self.ui_font, 9, "bold"),
            width=90,
            height=32,
            radius=7,
            parent_bg=THEME["bg_canvas"],
        ).pack(side=tk.RIGHT)

        win.protocol("WM_DELETE_WINDOW", _close_shadow)
        win.bind("<Escape>", _close_shadow)

    def _refresh_playbook_panel_data(self) -> list[dict[str, Any]]:
        rules = load_playbook_rules_safe()
        self._playbook_rules_cache = rules
        tree = getattr(self, "playbook_tree", None)
        if tree is not None:
            for iid in tree.get_children():
                tree.delete(iid)
            for r in rules:
                pin_lbl = "PIN" if r.get("pinned") else "-"
                tree.insert(
                    "",
                    tk.END,
                    values=(
                        str(r.get("id")),
                        pin_lbl,
                        str(r.get("decision_type", "general")),
                        f"{float(r.get('confidence', 0.0)):.2f}",
                        str(r.get("evidence_count", 1)),
                        str(r.get("rule_text", "")),
                    ),
                )
        sk_tree = getattr(self, "skills_tree", None)
        if sk_tree is not None:
            for iid in sk_tree.get_children():
                sk_tree.delete(iid)
            for sk in load_skills_safe():
                sk_tree.insert(
                    "",
                    tk.END,
                    values=(
                        str(sk.get("skill_id", "")),
                        f"{float(sk.get('success_rate', 1.0)) * 100:.0f}%",
                        " -> ".join(sk.get("steps") or []),
                    ),
                )
        return rules

    def _selected_playbook_rule_id(self) -> int | None:
        tree = getattr(self, "playbook_tree", None)
        if tree is None:
            return None
        sel = tree.selection()
        if not sel:
            return None
        vals = tree.item(sel[0], "values")
        if not vals:
            return None
        try:
            return int(vals[0])
        except (TypeError, ValueError):
            return None

    def pin_selected_playbook_rule(self) -> bool:
        rid = self._selected_playbook_rule_id()
        if rid is None:
            return False
        cur = next((r for r in self._playbook_rules_cache if int(r.get("id", -1)) == rid), None)
        new_pin = not bool(cur.get("pinned")) if cur else True
        ok = pin_playbook_rule_safe(rid, new_pin)
        if ok:
            self._refresh_playbook_panel_data()
            self.append_log(f"[PLAYBOOK] {'Pinned' if new_pin else 'Unpinned'} rule #{rid} (pinned rules never prune).")
        return ok

    def delete_selected_playbook_rule(self) -> bool:
        rid = self._selected_playbook_rule_id()
        if rid is None:
            return False
        ok = delete_playbook_rule_safe(rid)
        if ok:
            self._refresh_playbook_panel_data()
            self.append_log(f"[PLAYBOOK] Deleted rule #{rid}.")
        return ok

    def edit_selected_playbook_rule(self, new_text: str | None = None, new_type: str | None = None) -> bool:
        rid = self._selected_playbook_rule_id()
        if rid is None:
            return False
        cur = next((r for r in self._playbook_rules_cache if int(r.get("id", -1)) == rid), None)
        if new_text is not None:
            ok = edit_playbook_rule_safe(rid, rule_text=new_text, decision_type=new_type)
            if ok:
                self._refresh_playbook_panel_data()
                self.append_log(f"[PLAYBOOK] Updated rule #{rid}.")
            return ok

        parent_win = self._playbook_win or self.root
        dlg = tk.Toplevel(parent_win)
        dlg.title(f"Edit Playbook Rule #{rid}")
        dlg.geometry("460x185")
        dlg.resizable(False, False)
        dlg.configure(bg=THEME["bg_canvas"])
        dlg.transient(parent_win)

        frm = tk.Frame(dlg, bg=THEME["bg_canvas"], padx=14, pady=12)
        frm.pack(fill=tk.BOTH, expand=True)

        txt_var = tk.StringVar(value=str(cur.get("rule_text", "")) if cur else "")
        type_var = tk.StringVar(value=str(cur.get("decision_type", "general")) if cur else "general")

        tk.Label(frm, text="Rule Text:", font=(self.ui_font, 8), fg=THEME["text_secondary"], bg=THEME["bg_canvas"], anchor="w").pack(fill=tk.X)
        tk.Entry(frm, textvariable=txt_var, bg=THEME["bg_input"], fg=THEME["text_primary"], insertbackground=THEME["text_primary"], relief=tk.FLAT).pack(fill=tk.X, pady=(2, 8))

        tk.Label(frm, text="Decision Type:", font=(self.ui_font, 8), fg=THEME["text_secondary"], bg=THEME["bg_canvas"], anchor="w").pack(fill=tk.X)
        ttk.Combobox(frm, textvariable=type_var, values=("builders", "troops", "research", "world", "general"), state="readonly", width=16, style="Dark.TCombobox").pack(anchor="w", pady=(2, 10))

        def _save_edit() -> None:
            if edit_playbook_rule_safe(rid, rule_text=txt_var.get(), decision_type=type_var.get()):
                self._refresh_playbook_panel_data()
                self.append_log(f"[PLAYBOOK] Edited rule #{rid}.")
            dlg.destroy()

        RoundedButton(
            frm,
            text="Save Rule",
            command=_save_edit,
            bg=THEME["blue"],
            hover_bg=THEME["blue_hover"],
            press_bg=THEME["blue_press"],
            border_color=THEME["blue_border"],
            fg="#FFFFFF",
            font=(self.ui_font, 9, "bold"),
            width=110,
            height=30,
            radius=6,
            parent_bg=THEME["bg_canvas"],
        ).pack(side=tk.RIGHT)
        return True

    def open_playbook_panel(self) -> None:
        """Opens the Playbook & Skills window with a Playbook tab listing rules + delete/edit/pin."""
        if self._playbook_win is not None:
            try:
                if self._playbook_win.winfo_exists():
                    self._refresh_playbook_panel_data()
                    self._playbook_win.lift()
                    self._playbook_win.focus_force()
                    return
            except Exception:
                self._playbook_win = None

        win = tk.Toplevel(self.root)
        self._playbook_win = win
        win.title("IK-Agent — Playbook & Memory")
        win.geometry("680x440")
        win.resizable(False, False)
        win.configure(bg=THEME["bg_canvas"])
        win.transient(self.root)

        body = tk.Frame(win, bg=THEME["bg_canvas"], padx=16, pady=14)
        body.pack(fill=tk.BOTH, expand=True)

        notebook = ttk.Notebook(body, style="Dark.TNotebook")
        notebook.pack(fill=tk.BOTH, expand=True)

        pb_tab = tk.Frame(notebook, bg=THEME["bg_recessed"], padx=8, pady=8)
        sk_tab = tk.Frame(notebook, bg=THEME["bg_recessed"], padx=8, pady=8)
        notebook.add(pb_tab, text="Playbook")
        notebook.add(sk_tab, text="Skills")

        cols = ("id", "pin", "type", "conf", "evid", "rule")
        self.playbook_tree = ttk.Treeview(pb_tab, columns=cols, show="headings", height=10, style="Dark.Treeview", selectmode="browse")
        self.playbook_tree.heading("id", text="#", anchor="center")
        self.playbook_tree.heading("pin", text="Pin", anchor="center")
        self.playbook_tree.heading("type", text="Type", anchor="center")
        self.playbook_tree.heading("conf", text="Conf", anchor="center")
        self.playbook_tree.heading("evid", text="Evid", anchor="center")
        self.playbook_tree.heading("rule", text="Rule", anchor="w")
        self.playbook_tree.column("id", width=40, stretch=False, anchor="center")
        self.playbook_tree.column("pin", width=46, stretch=False, anchor="center")
        self.playbook_tree.column("type", width=78, stretch=False, anchor="center")
        self.playbook_tree.column("conf", width=56, stretch=False, anchor="center")
        self.playbook_tree.column("evid", width=48, stretch=False, anchor="center")
        self.playbook_tree.column("rule", width=340, stretch=True, anchor="w")
        self.playbook_tree.pack(fill=tk.BOTH, expand=True)

        pb_btns = tk.Frame(pb_tab, bg=THEME["bg_recessed"], pady=8)
        pb_btns.pack(fill=tk.X)

        self.btn_pin_rule = RoundedButton(
            pb_btns,
            text="Pin / Unpin",
            command=self.pin_selected_playbook_rule,
            bg=THEME["blue"],
            hover_bg=THEME["blue_hover"],
            press_bg=THEME["blue_press"],
            border_color=THEME["blue_border"],
            fg="#FFFFFF",
            font=(self.ui_font, 8, "bold"),
            width=104,
            height=28,
            radius=6,
            parent_bg=THEME["bg_recessed"],
        )
        self.btn_pin_rule.pack(side=tk.LEFT, padx=(0, 8))

        self.btn_edit_rule = RoundedButton(
            pb_btns,
            text="Edit Rule",
            command=self.edit_selected_playbook_rule,
            bg=THEME["slate"],
            hover_bg=THEME["slate_hover"],
            press_bg=THEME["slate_press"],
            border_color=THEME["slate_border"],
            fg=THEME["text_primary"],
            font=(self.ui_font, 8, "bold"),
            width=96,
            height=28,
            radius=6,
            parent_bg=THEME["bg_recessed"],
        )
        self.btn_edit_rule.pack(side=tk.LEFT, padx=(0, 8))

        self.btn_delete_rule = RoundedButton(
            pb_btns,
            text="Delete Rule",
            command=self.delete_selected_playbook_rule,
            bg=THEME["red"],
            hover_bg=THEME["red_hover"],
            press_bg=THEME["red_press"],
            border_color=THEME["red_border"],
            fg="#FFFFFF",
            font=(self.ui_font, 8, "bold"),
            width=104,
            height=28,
            radius=6,
            parent_bg=THEME["bg_recessed"],
        )
        self.btn_delete_rule.pack(side=tk.LEFT)

        sk_cols = ("skill_id", "rate", "steps")
        self.skills_tree = ttk.Treeview(sk_tab, columns=sk_cols, show="headings", height=10, style="Dark.Treeview", selectmode="browse")
        self.skills_tree.heading("skill_id", text="Skill ID", anchor="w")
        self.skills_tree.heading("rate", text="Success", anchor="center")
        self.skills_tree.heading("steps", text="Steps", anchor="w")
        self.skills_tree.column("skill_id", width=180, stretch=False, anchor="w")
        self.skills_tree.column("rate", width=72, stretch=False, anchor="center")
        self.skills_tree.column("steps", width=360, stretch=True, anchor="w")
        self.skills_tree.pack(fill=tk.BOTH, expand=True)

        self._refresh_playbook_panel_data()

        footer = tk.Frame(body, bg=THEME["bg_canvas"], pady=8)
        footer.pack(fill=tk.X)

        def _close_playbook(_evt: Any = None) -> None:
            self._playbook_win = None
            try:
                win.destroy()
            except Exception:
                pass

        RoundedButton(
            footer,
            text="Refresh",
            command=self._refresh_playbook_panel_data,
            bg=THEME["slate"],
            hover_bg=THEME["slate_hover"],
            press_bg=THEME["slate_press"],
            border_color=THEME["slate_border"],
            fg=THEME["text_primary"],
            font=(self.ui_font, 8, "bold"),
            width=94,
            height=30,
            radius=6,
            parent_bg=THEME["bg_canvas"],
        ).pack(side=tk.LEFT)

        RoundedButton(
            footer,
            text="Close",
            command=_close_playbook,
            bg=THEME["blue"],
            hover_bg=THEME["blue_hover"],
            press_bg=THEME["blue_press"],
            border_color=THEME["blue_border"],
            fg="#FFFFFF",
            font=(self.ui_font, 8, "bold"),
            width=90,
            height=30,
            radius=6,
            parent_bg=THEME["bg_canvas"],
        ).pack(side=tk.RIGHT)

        win.protocol("WM_DELETE_WINDOW", _close_playbook)
        win.bind("<Escape>", _close_playbook)

    def rollback_selected_brain(self, version: str | None = None) -> bool:
        target = str(version or self.rollback_version_var.get() or "").strip()
        if not target:
            versions = list_brain_versions_safe()
            if not versions:
                self.append_log("[WARNING] No brain snapshots available in brain_versions/ to roll back.")
                return False
            target = versions[0]
            self.rollback_version_var.set(target)
        restored = rollback_brain_safe(target)
        if not isinstance(restored, dict):
            self.append_log(f"[WARNING] Failed to roll back brain to '{target}'.")
            return False
        self._last_brain = restored
        self._apply_brain_snapshot(restored)
        self.append_log(f"[UI] Rolled back agent_brain.json to snapshot '{target}'.")
        return True

    def _refresh_metrics_panel_data(self) -> dict[str, Any]:
        report = load_daily_metrics_safe(days=7)
        summary = report.get("summary") or {}
        daily = report.get("daily") or []
        regressions = report.get("regressions") or []

        if hasattr(self, "metrics_summary_var"):
            self.metrics_summary_var.set(
                f"7d Summary — Idle: {summary.get('builder_idle_pct', 0.0):.1f}%  |  "
                f"Upgrades/d: {summary.get('upgrades_per_day', 0.0):.2f}  |  "
                f"Wasted Cap: {summary.get('resources_wasted_at_cap', 0)}  |  "
                f"Blocked: {summary.get('blocked_rate', 0.0):.1f}%  |  "
                f"Recoveries/d: {summary.get('recoveries_per_day', 0.0):.2f}  |  "
                f"Fallback: {summary.get('planner_fallback_rate', 0.0):.1f}%"
            )

        if hasattr(self, "metrics_warning_var"):
            if regressions:
                msgs = "; ".join(str(r.get("message") or r.get("label")) for r in regressions)
                warn_txt = f"⚠ 3-Day Regression Warning (post-learning update): {msgs}"
                self.metrics_warning_var.set(warn_txt)
                if warn_txt != self._last_regression_warn_key:
                    self._last_regression_warn_key = warn_txt
                    self.append_log(f"[WARNING] {warn_txt}")
            else:
                self.metrics_warning_var.set("No 3-day post-learning regressions detected.")

        tree = getattr(self, "metrics_tree", None)
        if tree is not None:
            for iid in tree.get_children():
                tree.delete(iid)
            for row in daily:
                tree.insert(
                    "",
                    tk.END,
                    values=(
                        str(row.get("date", "")),
                        f"{float(row.get('builder_idle_pct', 0.0)):.1f}%",
                        str(row.get("upgrades_per_day", 0)),
                        str(row.get("resources_wasted_at_cap", 0)),
                        f"{float(row.get('blocked_rate', 0.0)):.1f}%",
                        str(row.get("recoveries_per_day", 0)),
                        f"{float(row.get('planner_fallback_rate', 0.0)):.1f}%",
                    ),
                )

        versions = list_brain_versions_safe()
        rb_combo = getattr(self, "metrics_rollback_combo", None)
        if rb_combo is not None:
            rb_combo.configure(values=tuple(versions))
        if versions and not self.rollback_version_var.get():
            self.rollback_version_var.set(versions[0])
        return report

    def open_metrics_panel(self) -> None:
        """Opens the 7-day SQLite Metrics tab with 3-day worsening warnings & Rollback dropdown."""
        if self._metrics_win is not None:
            try:
                if self._metrics_win.winfo_exists():
                    self._refresh_metrics_panel_data()
                    self._metrics_win.lift()
                    self._metrics_win.focus_force()
                    return
            except Exception:
                self._metrics_win = None

        win = tk.Toplevel(self.root)
        self._metrics_win = win
        win.title("IK-Agent — Metrics & Brain Rollback")
        win.geometry("760x450")
        win.resizable(False, False)
        win.configure(bg=THEME["bg_canvas"])
        win.transient(self.root)

        body = tk.Frame(win, bg=THEME["bg_canvas"], padx=16, pady=14)
        body.pack(fill=tk.BOTH, expand=True)

        notebook = ttk.Notebook(body, style="Dark.TNotebook")
        notebook.pack(fill=tk.BOTH, expand=True)

        metrics_tab = tk.Frame(notebook, bg=THEME["bg_recessed"], padx=10, pady=10)
        notebook.add(metrics_tab, text="Metrics")

        self.metrics_summary_var = tk.StringVar(value="Loading 7-day telemetry metrics...")
        tk.Label(
            metrics_tab,
            textvariable=self.metrics_summary_var,
            font=(self.mono_font, 8),
            fg=THEME["text_primary"],
            bg=THEME["bg_recessed"],
            anchor="w",
        ).pack(fill=tk.X, pady=(0, 6))

        self.metrics_warning_var = tk.StringVar(value="")
        tk.Label(
            metrics_tab,
            textvariable=self.metrics_warning_var,
            font=(self.ui_font, 8, "bold"),
            fg=THEME["warning"],
            bg=THEME["bg_recessed"],
            anchor="w",
            wraplength=700,
        ).pack(fill=tk.X, pady=(0, 8))

        cols = ("date", "idle", "upgrades", "wasted", "blocked", "recov", "fallback")
        self.metrics_tree = ttk.Treeview(metrics_tab, columns=cols, show="headings", height=8, style="Dark.Treeview", selectmode="browse")
        for col_k, title, w in (
            ("date", "Day", 104),
            ("idle", "Idle %", 80),
            ("upgrades", "Upgrades", 86),
            ("wasted", "Cap Wasted", 96),
            ("blocked", "Blocked %", 90),
            ("recov", "Recoveries", 96),
            ("fallback", "Fallback %", 92),
        ):
            self.metrics_tree.heading(col_k, text=title, anchor="center")
            self.metrics_tree.column(col_k, width=w, stretch=False, anchor="center")
        self.metrics_tree.pack(fill=tk.BOTH, expand=True)

        rb_bar = tk.Frame(metrics_tab, bg=THEME["bg_recessed"], pady=8)
        rb_bar.pack(fill=tk.X)
        tk.Label(rb_bar, text="Rollback Brain Snapshot:", font=(self.ui_font, 8, "bold"), fg=THEME["text_secondary"], bg=THEME["bg_recessed"]).pack(side=tk.LEFT, padx=(0, 8))
        versions = list_brain_versions_safe()
        if versions and not self.rollback_version_var.get():
            self.rollback_version_var.set(versions[0])
        self.metrics_rollback_combo = ttk.Combobox(rb_bar, textvariable=self.rollback_version_var, values=tuple(versions), state="readonly", width=34, style="Dark.TCombobox")
        self.metrics_rollback_combo.pack(side=tk.LEFT, padx=(0, 8))
        RoundedButton(
            rb_bar,
            text="Rollback",
            command=self.rollback_selected_brain,
            bg=THEME["red"],
            hover_bg=THEME["red_hover"],
            press_bg=THEME["red_press"],
            border_color=THEME["red_border"],
            fg="#FFFFFF",
            font=(self.ui_font, 8, "bold"),
            width=96,
            height=28,
            radius=6,
            parent_bg=THEME["bg_recessed"],
        ).pack(side=tk.LEFT)

        self._refresh_metrics_panel_data()

        footer = tk.Frame(body, bg=THEME["bg_canvas"], pady=8)
        footer.pack(fill=tk.X)

        def _close_metrics(_evt: Any = None) -> None:
            self._metrics_win = None
            try:
                win.destroy()
            except Exception:
                pass

        RoundedButton(
            footer,
            text="Refresh",
            command=self._refresh_metrics_panel_data,
            bg=THEME["slate"],
            hover_bg=THEME["slate_hover"],
            press_bg=THEME["slate_press"],
            border_color=THEME["slate_border"],
            fg=THEME["text_primary"],
            font=(self.ui_font, 8, "bold"),
            width=94,
            height=30,
            radius=6,
            parent_bg=THEME["bg_canvas"],
        ).pack(side=tk.LEFT)

        RoundedButton(
            footer,
            text="Export Diagnostics",
            command=self.export_diagnostics_clicked,
            bg=THEME["green"],
            hover_bg=THEME["green_hover"],
            press_bg=THEME["green_press"],
            border_color=THEME["green_border"],
            fg="#FFFFFF",
            font=(self.ui_font, 8, "bold"),
            width=136,
            height=30,
            radius=6,
            parent_bg=THEME["bg_canvas"],
        ).pack(side=tk.LEFT, padx=(8, 0))

        RoundedButton(
            footer,
            text="Close",
            command=_close_metrics,
            bg=THEME["blue"],
            hover_bg=THEME["blue_hover"],
            press_bg=THEME["blue_press"],
            border_color=THEME["blue_border"],
            fg="#FFFFFF",
            font=(self.ui_font, 8, "bold"),
            width=90,
            height=30,
            radius=6,
            parent_bg=THEME["bg_canvas"],
        ).pack(side=tk.RIGHT)

        win.protocol("WM_DELETE_WINDOW", _close_metrics)
        win.bind("<Escape>", _close_metrics)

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
            text="Always-On Reliability, Mode Auto-Switch & Alerts",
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

        mode_row = tk.Frame(card, bg=THEME["bg_surface"], pady=3)
        mode_row.pack(fill=tk.X)
        tk.Label(mode_row, text="Operation Mode ('away' | 'together' | 'watch'):", font=(self.ui_font, 8, "bold"), fg=THEME["text_primary"], bg=THEME["bg_surface"], anchor="w").pack(side=tk.LEFT)
        ttk.Combobox(mode_row, textvariable=self.mode_var, values=("away", "together", "watch"), state="readonly", width=14, style="Dark.TCombobox").pack(side=tk.RIGHT)

        chk_opts = tk.Frame(card, bg=THEME["bg_surface"], pady=4)
        chk_opts.pack(fill=tk.X)
        for text_lbl, var in (
            ("Auto-switch 'away' <-> 'together' (10m user input/idle)", self.auto_mode_switch_var),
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
        add_labeled_entry(card, "Hourly Action Cap (actions / 60m):", self.hourly_action_cap_var)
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
            alert_status_var.set(f"Saved: mode={self.mode_var.get()}, cap={self.hourly_action_cap_var.get()}/h, breaker={self.max_failed_recoveries_var.get()}")
            self.append_log(f"[UI] Saved always-on reliability settings (mode={self.mode_var.get()}, tz={self.server_tz_var.get()} reset={self.server_reset_hour_var.get()}:00).")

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


    def accept_privacy_preferences(
        self,
        capture_enabled: bool | None = None,
        sync_enabled: bool | None = None,
    ) -> None:
        if capture_enabled is not None:
            self.knowledge_capture_var.set(bool(capture_enabled))
        if sync_enabled is not None:
            self.github_sync_var.set(bool(sync_enabled))
        self.privacy_acknowledged_var.set(True)
        self._persist_ui_preferences()
        self.append_log(
            f"[PRIVACY] Saved preferences: knowledge_capture={'ON' if self.knowledge_capture_var.get() else 'OFF'}, "
            f"github_sync={'ON' if self.github_sync_var.get() else 'OFF'}."
        )
        if getattr(self, "_privacy_win", None) is not None:
            try:
                self._privacy_win.destroy()
            except Exception:
                pass
            self._privacy_win = None

    def open_privacy_panel(self, first_run: bool = False) -> None:
        """First-run and on-demand privacy notice explaining local vs optional screenshot sync."""
        if getattr(self, "_privacy_win", None) is not None:
            try:
                if self._privacy_win.winfo_exists():
                    self._privacy_win.lift()
                    self._privacy_win.focus_force()
                    return
            except Exception:
                self._privacy_win = None

        win = tk.Toplevel(self.root)
        self._privacy_win = win
        win.title(f"IK-Agent v{APP_VERSION} — Privacy & Data Controls")
        win.geometry("540x380")
        win.resizable(False, False)
        win.configure(bg=THEME["bg_canvas"])
        win.transient(self.root)

        body = tk.Frame(win, bg=THEME["bg_canvas"], padx=18, pady=14)
        body.pack(fill=tk.BOTH, expand=True)

        tk.Label(
            body,
            text="Welcome to IK-Agent — Privacy & Telemetry Controls" if first_run else "Privacy & Screenshot Controls",
            font=(self.ui_font, 11, "bold"),
            fg=THEME["text_primary"],
            bg=THEME["bg_canvas"],
            anchor="w",
        ).pack(fill=tk.X, pady=(0, 8))

        card = tk.Frame(body, bg=THEME["bg_surface"], highlightbackground=THEME["border"], highlightthickness=1, padx=12, pady=10)
        card.pack(fill=tk.BOTH, expand=True)

        explanation = (
            "1. Runs Locally on Your PC: OpenCV template matching, RapidOCR, SQLite metrics, "
            "agent_brain.json, and optional Ollama AI stay on your computer (127.0.0.1).\n\n"
            "2. Optional Features Both Default OFF: Local Screenshot Knowledge Capture and GitHub "
            "Knowledge Sync are disabled unless you explicitly turn them ON below. GitHub Sync "
            "uploads game screenshots to your configured repository (use a private repo)."
        )
        tk.Label(
            card,
            text=explanation,
            font=(self.ui_font, 9),
            fg=THEME["text_secondary"],
            bg=THEME["bg_surface"],
            anchor="w",
            justify=tk.LEFT,
            wraplength=475,
        ).pack(fill=tk.X, pady=(0, 10))

        draft_capture_var = tk.BooleanVar(value=bool(self.knowledge_capture_var.get()))
        draft_sync_var = tk.BooleanVar(value=bool(self.github_sync_var.get()))

        tk.Checkbutton(
            card,
            text="Enable Screenshot Knowledge Capture (saves local crops in knowledge_base/)",
            variable=draft_capture_var,
            bg=THEME["bg_surface"],
            fg=THEME["text_primary"],
            selectcolor=THEME["bg_input"],
            activebackground=THEME["bg_surface"],
            anchor="w",
        ).pack(fill=tk.X, pady=2)

        tk.Checkbutton(
            card,
            text="Enable GitHub Knowledge Sync (uploads captured screenshots — OFF recommended unless private)",
            variable=draft_sync_var,
            bg=THEME["bg_surface"],
            fg=THEME["warning"],
            selectcolor=THEME["bg_input"],
            activebackground=THEME["bg_surface"],
            anchor="w",
        ).pack(fill=tk.X, pady=2)

        footer = tk.Frame(body, bg=THEME["bg_canvas"], pady=10)
        footer.pack(fill=tk.X)

        def _save_priv(_evt: Any = None) -> None:
            self.accept_privacy_preferences(
                capture_enabled=bool(draft_capture_var.get()),
                sync_enabled=bool(draft_sync_var.get()),
            )

        def _dismiss_priv(_evt: Any = None) -> None:
            if first_run and not self.privacy_acknowledged_var.get():
                self.accept_privacy_preferences(
                    capture_enabled=bool(self.knowledge_capture_var.get()),
                    sync_enabled=bool(self.github_sync_var.get()),
                )
                return
            self._privacy_win = None
            try:
                win.destroy()
            except Exception:
                pass

        RoundedButton(
            footer,
            text="Close",
            command=_dismiss_priv,
            bg=THEME["slate"],
            hover_bg=THEME["slate_hover"],
            press_bg=THEME["slate_press"],
            border_color=THEME["slate_border"],
            fg=THEME["text_primary"],
            font=(self.ui_font, 9, "bold"),
            width=88,
            height=32,
            radius=6,
            parent_bg=THEME["bg_canvas"],
        ).pack(side=tk.LEFT)

        RoundedButton(
            footer,
            text="Save & Continue",
            command=_save_priv,
            bg=THEME["green"],
            hover_bg=THEME["green_hover"],
            press_bg=THEME["green_press"],
            border_color=THEME["green_border"],
            fg="#FFFFFF",
            font=(self.ui_font, 9, "bold"),
            width=140,
            height=32,
            radius=6,
            parent_bg=THEME["bg_canvas"],
        ).pack(side=tk.RIGHT)

        win.protocol("WM_DELETE_WINDOW", _dismiss_priv)
        win.bind("<Escape>", _dismiss_priv)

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