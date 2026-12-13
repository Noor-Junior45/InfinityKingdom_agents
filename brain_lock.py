import copy
import difflib
import json
import os
import re
import shutil
import sys
import time
from contextlib import contextmanager
import psutil

def get_bundle_dir() -> str:
    """Returns bundled resource root (sys._MEIPASS when frozen, repo root otherwise)."""
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(sys.executable)))
    return os.path.dirname(os.path.abspath(__file__))


def get_data_dir() -> str:
    """Returns writable user data directory (%APPDATA%\\IK-Agent when frozen, repo root otherwise)."""
    if getattr(sys, "frozen", False):
        if os.name == "nt":
            base = os.environ.get("APPDATA") or os.path.expanduser("~")
            data_dir = os.path.join(base, "IK-Agent")
        else:
            data_dir = os.path.join(os.path.expanduser("~"), ".ik-agent")
        os.makedirs(data_dir, exist_ok=True)
        return data_dir
    return os.path.dirname(os.path.abspath(__file__))


BUNDLE_DIR = get_bundle_dir()
DATA_DIR = get_data_dir()
BRAIN_FILE = os.path.join(DATA_DIR, "agent_brain.json")
DEFAULT_BRAIN_FILE = os.path.join(BUNDLE_DIR, "agent_brain.default.json")
LOCK_FILE = os.path.join(DATA_DIR, "agent_brain.json.lock")

BUILDING_WHITELIST = [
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

TASK_WHITELIST = [
    "Alliance Help",
    "Collect Troops",
    "Train Troops",
    "Academy Research",
    "Heal Wounded",
    "Resource Gathering",
    "Gnome Hunting",
]

TASK_KEYWORD_ALIASES = {
    "help": "Alliance Help",
    "collect": "Collect Troops",
    "complete": "Collect Troops",
    "train": "Train Troops",
    "research": "Academy Research",
    "heal": "Heal Wounded",
    "gather": "Resource Gathering",
    "attack": "Gnome Hunting",
    "gnome": "Gnome Hunting",
    "gnomes": "Gnome Hunting",
}

IGNORED_TOKENS = {
    "temporary builders left",
    "temporarybuildersleft",
    "time",
    "needed",
    "level",
    "upgrade",
    "management",
    "condition",
    "wood",
    "stone",
    "iron",
    "food",
    "hall",
}

DEFAULT_BRAIN = {
    "building_scores": {
        "Castle": 10.0,
        "Wall": 8.5,
        "Academy": 8.0,
        "Spearmen Barracks": 7.5,
        "Cavalry Barracks": 7.5,
        "Bowmen Barracks": 7.5,
        "Shieldmen Barracks": 7.5,
        "Hospital": 6.5,
        "Training Ground": 6.0,
        "Dragon Cave": 6.0,
        "Warehouse": 4.0,
        "Farm": 2.5,
        "Sawmill": 2.5,
        "Quarry": 2.5,
        "Iron Mine": 2.5,
    },
    "task_scores": {
        "Alliance Help": 10.0,
        "Collect Troops": 9.5,
        "Train Troops": 9.0,
        "Academy Research": 8.5,
        "Heal Wounded": 8.0,
        "Resource Gathering": 7.5,
        "Gnome Hunting": 7.0,
    },
    "prerequisites": {},
    "cooldowns": {},
    "stats": {
        "upgrades_started": 0,
        "troops_trained": 0,
        "research_started": 0,
        "healing_cycles": 0,
        "resources_farmed": 0,
        "gnomes_hunted": 0,
        "cycles": 0,
    },
}


def enforce_single_instance(pid_file: str) -> None:
    """Atomic O_CREAT | O_EXCL PID lock with psutil.pid_exists stale recovery."""
    pid_parent = os.path.dirname(os.path.abspath(pid_file))
    if pid_parent:
        os.makedirs(pid_parent, exist_ok=True)
    current_pid = str(os.getpid())
    for _ in range(3):
        try:
            fd = os.open(pid_file, os.O_CREAT | os.O_EXCL | os.O_RDWR)
            os.write(fd, current_pid.encode("utf-8"))
            os.close(fd)
            return
        except FileExistsError:
            try:
                with open(pid_file, "r", encoding="utf-8") as f:
                    old_pid_str = f.read().strip()
                old_pid = int(old_pid_str)
                if old_pid != os.getpid() and psutil.pid_exists(old_pid):
                    sys.exit(0)  # Active instance already running
            except (ValueError, OSError):
                pass
            # Stale PID file; remove and retry atomic creation
            try:
                os.remove(pid_file)
            except OSError:
                time.sleep(0.05)

    sys.exit(0)


def clamp_score(score: float) -> float:
    return round(max(-5.0, min(10.0, float(score))), 2)


def normalize_building_name(raw_text: str) -> str | None:
    if not raw_text:
        return None

    cleaned = re.sub(r"[^a-zA-Z\s]", "", raw_text).strip()
    if not cleaned:
        return None

    lowered = cleaned.lower()
    compact = re.sub(r"\s+", "", lowered)

    if lowered in IGNORED_TOKENS or compact in IGNORED_TOKENS:
        return None
    for ignored in IGNORED_TOKENS:
        if len(ignored) > 5 and ignored in lowered:
            return None

    cutoff = 0.85 if len(compact) < 6 else 0.75

    whitelist_map = {b.lower(): b for b in BUILDING_WHITELIST}
    compact_map = {re.sub(r"\s+", "", b.lower()): b for b in BUILDING_WHITELIST}

    matches_spaced = difflib.get_close_matches(lowered, whitelist_map.keys(), n=1, cutoff=cutoff)
    if matches_spaced:
        return whitelist_map[matches_spaced[0]]

    matches_compact = difflib.get_close_matches(compact, compact_map.keys(), n=1, cutoff=cutoff)
    if matches_compact:
        return compact_map[matches_compact[0]]

    return None


def normalize_task_name(raw_text: str) -> str | None:
    """Maps short UI verbs via alias table first, then fuzzy-matches TASK_WHITELIST."""
    if not raw_text:
        return None
    cleaned = re.sub(r"[^a-zA-Z\s]", "", raw_text).strip()
    if not cleaned:
        return None

    lowered = cleaned.lower()
    words = lowered.split()
    for word in words:
        if word in TASK_KEYWORD_ALIASES:
            return TASK_KEYWORD_ALIASES[word]

    cutoff = 0.85 if len(lowered) < 6 else 0.75
    task_map = {t.lower(): t for t in TASK_WHITELIST}
    matches = difflib.get_close_matches(lowered, task_map.keys(), n=1, cutoff=cutoff)
    return task_map[matches[0]] if matches else None


def _write_default_brain_to_target() -> None:
    brain_parent = os.path.dirname(os.path.abspath(BRAIN_FILE))
    if brain_parent:
        os.makedirs(brain_parent, exist_ok=True)
    if os.path.exists(DEFAULT_BRAIN_FILE):
        shutil.copyfile(DEFAULT_BRAIN_FILE, BRAIN_FILE)
    else:
        with open(BRAIN_FILE, "w", encoding="utf-8") as f:
            json.dump(DEFAULT_BRAIN, f, indent=2)


def _ensure_default_files() -> None:
    brain_parent = os.path.dirname(os.path.abspath(BRAIN_FILE))
    if brain_parent:
        os.makedirs(brain_parent, exist_ok=True)
    if not os.path.exists(DEFAULT_BRAIN_FILE) and not getattr(sys, "frozen", False):
        with open(DEFAULT_BRAIN_FILE, "w", encoding="utf-8") as f:
            json.dump(DEFAULT_BRAIN, f, indent=2)
    if not os.path.exists(BRAIN_FILE):
        _write_default_brain_to_target()


def _sanitize_brain_dict(data: dict) -> dict:
    clean = copy.deepcopy(DEFAULT_BRAIN)

    raw_b_scores = data.get("building_scores", {})
    for b_name in BUILDING_WHITELIST:
        if b_name in raw_b_scores:
            clean["building_scores"][b_name] = clamp_score(raw_b_scores[b_name])

    raw_t_scores = data.get("task_scores", {})
    for t_name in DEFAULT_BRAIN["task_scores"]:
        if t_name in raw_t_scores:
            clean["task_scores"][t_name] = clamp_score(raw_t_scores[t_name])

    raw_prereqs = data.get("prerequisites", {})
    if isinstance(raw_prereqs, dict):
        for raw_k, raw_vals in raw_prereqs.items():
            norm_k = normalize_building_name(raw_k)
            if not norm_k or not isinstance(raw_vals, list):
                continue
            valid_vals = []
            for v in raw_vals:
                norm_v = normalize_building_name(str(v))
                if norm_v and norm_v != norm_k and norm_v not in valid_vals:
                    valid_vals.append(norm_v)
            if valid_vals:
                clean["prerequisites"][norm_k] = valid_vals

    raw_cooldowns = data.get("cooldowns", {})
    if isinstance(raw_cooldowns, dict):
        for raw_k, ts in raw_cooldowns.items():
            norm_k = normalize_building_name(raw_k)
            if norm_k and isinstance(ts, (int, float)):
                clean["cooldowns"][norm_k] = float(ts)

    raw_stats = data.get("stats", {})
    if isinstance(raw_stats, dict):
        for k in DEFAULT_BRAIN["stats"]:
            if isinstance(raw_stats.get(k), int):
                clean["stats"][k] = raw_stats[k]

    return clean


@contextmanager
def acquire_brain_lock(timeout: float = 10.0):
    lock_parent = os.path.dirname(os.path.abspath(LOCK_FILE))
    if lock_parent:
        os.makedirs(lock_parent, exist_ok=True)
    pid = os.getpid()
    lock_payload = f"{pid}:{time.time()}"
    start = time.time()

    while True:
        try:
            fd = os.open(LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_RDWR)
            os.write(fd, lock_payload.encode("utf-8"))
            os.close(fd)
            break
        except FileExistsError:
            try:
                with open(LOCK_FILE, "r", encoding="utf-8") as f:
                    content = f.read().strip()
                parts = content.split(":")
                lock_ts = float(parts[1]) if len(parts) == 2 else os.path.getmtime(LOCK_FILE)
                if time.time() - lock_ts > 30.0:
                    with open(LOCK_FILE, "r", encoding="utf-8") as f2:
                        if f2.read().strip() == content:
                            os.remove(LOCK_FILE)
                            continue
            except OSError:
                pass

            if time.time() - start > timeout:
                raise TimeoutError("Timed out waiting for agent_brain.json lock.")
            time.sleep(0.05)

    try:
        yield
    finally:
        try:
            with open(LOCK_FILE, "r", encoding="utf-8") as f:
                current_content = f.read().strip()
            if current_content == lock_payload:
                os.remove(LOCK_FILE)
        except OSError:
            pass


def _read_brain_unlocked() -> dict:
    _ensure_default_files()
    try:
        with open(BRAIN_FILE, "r", encoding="utf-8") as f:
            raw_data = json.load(f)
    except (json.JSONDecodeError, OSError):
        _write_default_brain_to_target()
        with open(BRAIN_FILE, "r", encoding="utf-8") as f:
            raw_data = json.load(f)
    return _sanitize_brain_dict(raw_data)


def _write_brain_unlocked(brain: dict) -> None:
    sanitized = _sanitize_brain_dict(brain)
    tmp_file = f"{BRAIN_FILE}.{os.getpid()}.tmp"
    with open(tmp_file, "w", encoding="utf-8") as f:
        json.dump(sanitized, f, indent=2)
    os.replace(tmp_file, BRAIN_FILE)


def load_brain() -> dict:
    with acquire_brain_lock():
        return _read_brain_unlocked()


def reset_brain() -> dict:
    with acquire_brain_lock():
        _ensure_default_files()
        _write_default_brain_to_target()
        return _read_brain_unlocked()


def save_brain(
    building_deltas: dict[str, float] | None = None,
    task_deltas: dict[str, float] | None = None,
    stat_deltas: dict[str, int] | None = None,
    prerequisites_update: dict[str, list[str]] | None = None,
    cooldowns_update: dict[str, float] | None = None,
) -> dict:
    with acquire_brain_lock():
        current = _read_brain_unlocked()

        if building_deltas:
            for b_name, delta in building_deltas.items():
                canonical = normalize_building_name(b_name)
                if canonical:
                    base = current["building_scores"].get(canonical, 0.0)
                    current["building_scores"][canonical] = clamp_score(base + delta)

        if task_deltas:
            for t_name, delta in task_deltas.items():
                if t_name in current["task_scores"]:
                    base = current["task_scores"][t_name]
                    current["task_scores"][t_name] = clamp_score(base + delta)

        if stat_deltas:
            for s_key, inc in stat_deltas.items():
                if s_key in current["stats"]:
                    current["stats"][s_key] = int(current["stats"][s_key]) + int(inc)

        if prerequisites_update:
            for raw_k, vals in prerequisites_update.items():
                norm_k = normalize_building_name(raw_k)
                if norm_k:
                    existing = current["prerequisites"].get(norm_k, [])
                    for v in vals:
                        norm_v = normalize_building_name(v)
                        if norm_v and norm_v != norm_k and norm_v not in existing:
                            existing.append(norm_v)
                    if existing:
                        current["prerequisites"][norm_k] = existing

        if cooldowns_update:
            for raw_k, expiry_ts in cooldowns_update.items():
                norm_k = normalize_building_name(raw_k)
                if norm_k:
                    current["cooldowns"][norm_k] = float(expiry_ts)

        _write_brain_unlocked(current)
        return current