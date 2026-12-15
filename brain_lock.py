"""
Atomic cross-process brain storage for IK-Agent (see GEMINI.md & docs/PROGRESS_LOG_SPEC.md).

Key guarantees:
- Strict whitelisting & [-5.0, 10.0] clamping for building_scores (15), task_scores (7),
  prerequisites, and cooldowns (OCR junk is always rejected).
- Live game timer tracking (active_timers) preserving started_at & max duration across speedups.
- Zero-duplicate learned_events storage: recognizes distinct secondary buildings in
  EXTRA_LEARNED_BUILDINGS (e.g. 'Gate Wall' without polluting building_scores), auto-numbers
  colliding names ('Wall-2', 'Wall-3'), and collapses identical (base_name, note) repeats in place.
"""

import copy
import difflib
import json
import os
import re
import shutil
import sys
import time
from contextlib import contextmanager
from typing import Any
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
_DEFAULT_DATA_DIR = DATA_DIR
_DEFAULT_BRAIN_FILE = BRAIN_FILE
LOCK_FILE = os.path.join(DATA_DIR, "agent_brain.json.lock")
LEARNED_HISTORY_FILE = os.path.join(DATA_DIR, "learned_history.jsonl")
_DEFAULT_LEARNED_HISTORY_FILE = LEARNED_HISTORY_FILE
_DEFAULT_VERSIONS_DIR = os.path.join(DATA_DIR, "brain_versions")
BRAIN_VERSIONS_DIR = _DEFAULT_VERSIONS_DIR
MAX_BRAIN_VERSIONS = 14
EPSILON_EXPLORE = 0.1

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

EXTRA_LEARNED_BUILDINGS = [
    "Gate Wall",
    "Hall of Immortals",
    "Tower of Knowledge",
    "Alchemy Lab",
    "Alliance Hall",
    "Watchtower",
    "Wishing Fountain",
    "Merlin's Tower",
    "Harbor",
    "Market",
    "Forge",
    "Tavern",
    "Arena",
    "Mint",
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
    "active_timers": {},
    "learned_events": [],
    "vision_memory": {},
    "autonomy_level": {
        "builders": "shadow",
        "troops": "shadow",
        "research": "shadow",
        "world": "shadow",
    },
    "autonomy_manual_overrides": {},
    "telemetry": {
        "vision_recalls": 0,
        "vision_failures": 0,
        "template_miss_cycles": 0,
        "last_decay_cycle": 0,
    },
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

MAX_LEARNED_EVENTS = 25
MAX_VISION_MEMORY = 30

DECISION_TYPES = ("builders", "troops", "research", "world")
AUTONOMY_LEVELS = ("shadow", "suggest", "auto")
AUTO_PROMOTION_MIN_SAMPLES = 30
AUTO_PROMOTION_MIN_AGREEMENT = 80.0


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


_NUMERIC_SUFFIX_RE = re.compile(r"^(.*?)-(\d+)$")


def strip_numeric_suffix(name: str) -> str:
    """Strips a trailing '-2', '-3', etc. disambiguation suffix from a building/task name."""
    text = str(name or "").strip()
    m = _NUMERIC_SUFFIX_RE.match(text)
    if m and m.group(1).strip():
        return m.group(1).strip()
    return text


def normalize_extra_building_name(raw_text: str) -> str | None:
    """Fuzzy-matches distinct secondary Infinity Kingdom buildings (e.g. Gate Wall, Tower of Knowledge)."""
    if not raw_text:
        return None
    base = strip_numeric_suffix(raw_text)
    cleaned = re.sub(r"[^a-zA-Z'\s]", "", base).strip()
    if not cleaned:
        return None
    lowered = cleaned.lower()
    compact = re.sub(r"[\s']+", "", lowered)
    if lowered in IGNORED_TOKENS or compact in IGNORED_TOKENS:
        return None
    cutoff = 0.85 if len(compact) < 6 else 0.75
    extra_map = {b.lower(): b for b in EXTRA_LEARNED_BUILDINGS}
    compact_map = {re.sub(r"[\s']+", "", b.lower()): b for b in EXTRA_LEARNED_BUILDINGS}
    matches = difflib.get_close_matches(lowered, extra_map.keys(), n=1, cutoff=cutoff)
    if matches:
        return extra_map[matches[0]]
    matches_c = difflib.get_close_matches(compact, compact_map.keys(), n=1, cutoff=cutoff)
    if matches_c:
        return compact_map[matches_c[0]]
    return None


def normalize_learned_name(raw_text: str, kind: str = "building") -> str | None:
    """Normalizes a learned event label against distinct extra buildings, BUILDING_WHITELIST, or TASK_WHITELIST."""
    if not raw_text:
        return None
    base = strip_numeric_suffix(raw_text)
    if kind == "task":
        return normalize_task_name(base)
    # Check distinct secondary buildings (e.g. 'Gate Wall') before core buildings so they never collapse into 'Wall'
    extra = normalize_extra_building_name(base)
    if extra:
        return extra
    return normalize_building_name(base) or normalize_task_name(base)


def assign_unique_learned_name(base_name: str, used_names_lower: set[str]) -> str:
    """Returns a guaranteed non-duplicate display name: keeps distinct names as-is, or appends -2, -3, ..."""
    stem = strip_numeric_suffix(base_name)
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


def get_learned_history_path() -> str:
    """Returns the append-only learned_history.jsonl path alongside BRAIN_FILE or get_data_dir()."""
    if LEARNED_HISTORY_FILE != _DEFAULT_LEARNED_HISTORY_FILE:
        return LEARNED_HISTORY_FILE
    if BRAIN_FILE != _DEFAULT_BRAIN_FILE:
        return os.path.join(os.path.dirname(os.path.abspath(BRAIN_FILE)), "learned_history.jsonl")
    return os.path.join(get_data_dir(), "learned_history.jsonl")


def _append_learned_history_overflow(overflow_events: list[dict]) -> int:
    """Appends overflow learned_events to get_data_dir()/learned_history.jsonl (append-only, never drops)."""
    if not overflow_events:
        return 0
    hist_path = get_learned_history_path()
    written = 0
    try:
        parent = os.path.dirname(os.path.abspath(hist_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(hist_path, "a", encoding="utf-8") as fh:
            for ev in overflow_events:
                if not isinstance(ev, dict):
                    continue
                fh.write(json.dumps(ev, ensure_ascii=False, sort_keys=True) + "\n")
                written += 1
    except OSError:
        pass
    return written


def _merge_unique_learned_events(
    raw_events: list[dict],
    base_used: set[str] | None = None,
    *,
    persist_overflow: bool = False,
) -> list[dict]:
    """
    Deduplicates identical (base, note) events in place and assigns guaranteed unique names (-2, -3, ...).
    If the list exceeds MAX_LEARNED_EVENTS and persist_overflow=True, appends overflow items to
    get_data_dir()/learned_history.jsonl instead of dropping them.
    """
    used_lower: set[str] = (
        set(base_used)
        if base_used is not None
        else ({b.lower() for b in BUILDING_WHITELIST} | {t.lower() for t in TASK_WHITELIST})
    )
    out: list[dict] = []
    dedup_index: dict[tuple[str, str], int] = {}

    for ev in raw_events:
        if not isinstance(ev, dict):
            continue
        kind = str(ev.get("kind", "building")).lower()
        raw_name = str(ev.get("name", "")).strip()
        norm_base = normalize_learned_name(raw_name, kind=kind)
        if not norm_base:
            continue
        if kind not in ("building", "task"):
            kind = "task" if norm_base in TASK_WHITELIST else "building"
        note = str(ev.get("note", "Learned")).strip()[:80]
        try:
            ev_ts = float(ev.get("ts", time.time()))
        except (TypeError, ValueError):
            ev_ts = time.time()

        dedup_key = (norm_base.lower(), note.lower())
        if dedup_key in dedup_index:
            # Same building/task + same learned reason: refresh timestamp instead of duplicating
            existing = out[dedup_index[dedup_key]]
            existing["ts"] = max(float(existing.get("ts", 0.0)), ev_ts)
            continue

        unique_name = assign_unique_learned_name(norm_base, used_lower)
        dedup_index[dedup_key] = len(out)
        out.append({"name": unique_name, "kind": kind, "note": note, "ts": ev_ts})

    if len(out) > MAX_LEARNED_EVENTS:
        overflow = out[:-MAX_LEARNED_EVENTS]
        if persist_overflow:
            _append_learned_history_overflow(overflow)
        return out[-MAX_LEARNED_EVENTS:]
    return out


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

    raw_timers = data.get("active_timers", {})
    if isinstance(raw_timers, dict):
        now_ts = time.time()
        for raw_k, entry in raw_timers.items():
            norm_k = normalize_building_name(raw_k) or normalize_task_name(raw_k)
            if not norm_k or not isinstance(entry, dict):
                continue
            try:
                started_at = float(entry.get("started_at", 0.0))
                ends_at = float(entry.get("ends_at", 0.0))
                duration = max(1, int(entry.get("duration", max(1, int(ends_at - started_at)))))
            except (TypeError, ValueError):
                continue
            # Keep active timers and very recently finished ones (5m grace)
            if ends_at > now_ts - 300:
                clean["active_timers"][norm_k] = {
                    "started_at": started_at,
                    "ends_at": ends_at,
                    "duration": duration,
                }

    raw_events = data.get("learned_events", [])
    if isinstance(raw_events, list):
        clean["learned_events"] = _merge_unique_learned_events(raw_events, persist_overflow=False)

    raw_vision = data.get("vision_memory", {})
    if isinstance(raw_vision, dict):
        sanitized_vision: list[tuple[float, str, dict]] = []
        for raw_key, entry in raw_vision.items():
            key = re.sub(r"\s+", " ", str(raw_key or "").strip().lower())[:80]
            if not key or not isinstance(entry, dict):
                continue
            btn_text = str(entry.get("button_text") or "").strip()[:48]
            sx = entry.get("x")
            sy = entry.get("y")
            has_coords = isinstance(sx, (int, float)) and isinstance(sy, (int, float))
            if not btn_text and not has_coords:
                continue
            hits_val = max(1, int(entry.get("hits", 1))) if isinstance(entry.get("hits", 1), (int, float)) else 1
            fail_val = max(0, int(entry.get("failures", 0))) if isinstance(entry.get("failures", 0), (int, float)) else 0
            if fail_val >= 3 and fail_val > hits_val:
                continue
            item: dict[str, object] = {
                "screen_state": str(entry.get("screen_state") or key).strip()[:80],
                "button_text": btn_text or None,
                "x": int(sx) if has_coords else None,
                "y": int(sy) if has_coords else None,
                "hits": hits_val,
                "failures": fail_val,
                "last_used": float(entry.get("last_used", time.time()))
                if isinstance(entry.get("last_used", 0.0), (int, float))
                else time.time(),
            }
            sanitized_vision.append((float(item["last_used"]), key, item))
        sanitized_vision.sort(key=lambda t: t[0], reverse=True)
        for _, key, item in sanitized_vision[:MAX_VISION_MEMORY]:
            clean["vision_memory"][key] = item

    raw_aut = data.get("autonomy_level", {})
    clean["autonomy_level"] = {}
    for dtype in DECISION_TYPES:
        lvl = str(raw_aut.get(dtype, "shadow") if isinstance(raw_aut, dict) else "shadow").strip().lower()
        clean["autonomy_level"][dtype] = lvl if lvl in AUTONOMY_LEVELS else "shadow"

    raw_overrides = data.get("autonomy_manual_overrides", {})
    clean["autonomy_manual_overrides"] = {}
    if isinstance(raw_overrides, dict):
        for dtype in DECISION_TYPES:
            if raw_overrides.get(dtype):
                clean["autonomy_manual_overrides"][dtype] = True

    raw_tel = data.get("telemetry", {})
    if isinstance(raw_tel, dict):
        for k in DEFAULT_BRAIN["telemetry"]:
            val = raw_tel.get(k)
            if isinstance(val, int) and not isinstance(val, bool):
                clean["telemetry"][k] = max(0, val)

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
                lock_pid = int(parts[0]) if len(parts) >= 1 and parts[0].isdigit() else None
                lock_ts = float(parts[1]) if len(parts) == 2 else os.path.getmtime(LOCK_FILE)
                owner_dead = lock_pid is not None and lock_pid != pid and not psutil.pid_exists(lock_pid)
                if owner_dead or (time.time() - lock_ts > 30.0):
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
        for attempt in range(5):
            try:
                with open(LOCK_FILE, "r", encoding="utf-8") as f:
                    current_content = f.read().strip()
                if current_content == lock_payload:
                    os.remove(LOCK_FILE)
                break
            except FileNotFoundError:
                break
            except OSError:
                time.sleep(0.02 * (attempt + 1))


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


def _write_brain_unlocked(brain: dict) -> dict:
    sanitized = _sanitize_brain_dict(brain)
    tmp_file = f"{BRAIN_FILE}.{os.getpid()}.tmp"
    with open(tmp_file, "w", encoding="utf-8") as f:
        json.dump(sanitized, f, indent=2)
    for attempt in range(5):
        try:
            os.replace(tmp_file, BRAIN_FILE)
            return sanitized
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.025 * (attempt + 1))
    return sanitized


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
    active_timers_update: dict[str, int | float] | None = None,
    learned_events_append: list[dict[str, object]] | None = None,
    vision_memory_update: dict[str, dict[str, object]] | None = None,
    autonomy_level_update: dict[str, str] | None = None,
    autonomy_manual_override_update: dict[str, bool] | None = None,
    telemetry_deltas: dict[str, int] | None = None,
    apply_decay: bool = False,
) -> dict:
    with acquire_brain_lock():
        current = _read_brain_unlocked()
        now_ts = time.time()

        if building_deltas:
            for b_name, delta in building_deltas.items():
                canonical = normalize_building_name(b_name)
                if canonical:
                    base = current["building_scores"].get(canonical, 0.0)
                    current["building_scores"][canonical] = clamp_score(base + delta)

        if task_deltas:
            for t_name, delta in task_deltas.items():
                canonical_t = t_name if t_name in current["task_scores"] else normalize_task_name(t_name)
                if canonical_t and canonical_t in current["task_scores"]:
                    base = current["task_scores"][canonical_t]
                    current["task_scores"][canonical_t] = clamp_score(base + delta)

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
                    ts_val = float(expiry_ts)
                    if ts_val <= 0.0:
                        current["cooldowns"].pop(norm_k, None)
                    else:
                        current["cooldowns"][norm_k] = ts_val

        if active_timers_update:
            timers_map = current.setdefault("active_timers", {})
            for raw_k, rem_sec in active_timers_update.items():
                norm_k = normalize_building_name(raw_k) or normalize_task_name(raw_k)
                if not norm_k:
                    continue
                try:
                    rem = int(rem_sec)
                except (TypeError, ValueError):
                    continue
                if rem <= 0:
                    timers_map.pop(norm_k, None)
                    continue
                new_ends = now_ts + rem
                existing = timers_map.get(norm_k)
                if isinstance(existing, dict) and float(existing.get("ends_at", 0.0)) > now_ts:
                    started_at = float(existing.get("started_at", now_ts))
                    orig_dur = int(existing.get("duration", rem))
                    duration = max(orig_dur, rem, int(new_ends - started_at))
                else:
                    started_at = now_ts
                    duration = rem
                timers_map[norm_k] = {
                    "started_at": started_at,
                    "ends_at": new_ends,
                    "duration": max(1, duration),
                }

        if learned_events_append:
            combined = list(current.get("learned_events", []))
            for ev in learned_events_append:
                if not isinstance(ev, dict):
                    continue
                ev_copy = dict(ev)
                ev_copy.setdefault("ts", now_ts)
                combined.append(ev_copy)
            current["learned_events"] = _merge_unique_learned_events(combined, persist_overflow=True)

        if vision_memory_update:
            v_mem = current.setdefault("vision_memory", {})
            for raw_k, entry in vision_memory_update.items():
                key = re.sub(r"\s+", " ", str(raw_k or "").strip().lower())[:80]
                if not key or not isinstance(entry, dict):
                    continue
                outcome = str(entry.get("_outcome") or "success").lower()
                prev = v_mem.get(key) if isinstance(v_mem.get(key), dict) else None
                if outcome == "failure":
                    if prev:
                        prev_hits = int(prev.get("hits", 1))
                        prev_fails = int(prev.get("failures", 0)) + 1
                        if prev_fails >= 3 and prev_fails > prev_hits:
                            v_mem.pop(key, None)
                        else:
                            prev["failures"] = prev_fails
                            prev["last_used"] = now_ts
                            v_mem[key] = prev
                    continue
                hits = int(prev.get("hits", 0)) + 1 if prev else 1
                fails = int(prev.get("failures", 0)) if prev else 0
                merged = {k: v for k, v in entry.items() if k != "_outcome"}
                merged["hits"] = hits
                merged["failures"] = fails
                merged["last_used"] = now_ts
                v_mem[key] = merged

        if autonomy_level_update:
            aut_map = current.setdefault("autonomy_level", copy.deepcopy(DEFAULT_BRAIN["autonomy_level"]))
            for dtype, lvl in autonomy_level_update.items():
                if dtype in DECISION_TYPES:
                    norm_lvl = str(lvl or "").strip().lower()
                    if norm_lvl in AUTONOMY_LEVELS:
                        aut_map[dtype] = norm_lvl

        if autonomy_manual_override_update is not None:
            ovr_map = current.setdefault("autonomy_manual_overrides", {})
            for dtype, flag in autonomy_manual_override_update.items():
                if dtype in DECISION_TYPES:
                    if flag:
                        ovr_map[dtype] = True
                    else:
                        ovr_map.pop(dtype, None)

        if telemetry_deltas:
            tel = current.setdefault("telemetry", copy.deepcopy(DEFAULT_BRAIN["telemetry"]))
            for t_key, inc in telemetry_deltas.items():
                if t_key in tel:
                    tel[t_key] = max(0, int(tel[t_key]) + int(inc))

        if apply_decay:
            for b_name, default_val in DEFAULT_BRAIN["building_scores"].items():
                cur_val = float(current["building_scores"].get(b_name, default_val))
                current["building_scores"][b_name] = clamp_score(cur_val * 0.96 + default_val * 0.04)
            for t_name, default_val in DEFAULT_BRAIN["task_scores"].items():
                cur_val = float(current["task_scores"].get(t_name, default_val))
                current["task_scores"][t_name] = clamp_score(cur_val * 0.96 + default_val * 0.04)
            tel = current.setdefault("telemetry", copy.deepcopy(DEFAULT_BRAIN["telemetry"]))
            tel["last_decay_cycle"] = int(current["stats"].get("cycles", 0))

        return _write_brain_unlocked(current)


def can_promote_to_auto(total_samples: int, agreement_pct: float) -> bool:
    """Returns True only when >=30 samples reach >=80% rolling agreement."""
    return int(total_samples) >= AUTO_PROMOTION_MIN_SAMPLES and float(agreement_pct) >= AUTO_PROMOTION_MIN_AGREEMENT


def compute_autonomy_level(
    total_samples: int,
    agreement_pct: float,
    current_level: str = "shadow",
    manual_override: bool = False,
) -> str:
    """Computes effective autonomy_level ('shadow' | 'suggest' | 'auto') honoring gating & UI overrides."""
    cur = str(current_level or "shadow").strip().lower()
    if cur not in AUTONOMY_LEVELS:
        cur = "shadow"
    if manual_override:
        return cur
    if can_promote_to_auto(total_samples, agreement_pct):
        return "auto"
    if cur == "auto":
        return "suggest" if int(total_samples) >= 10 else "shadow"
    return cur


def set_manual_autonomy_level(decision_type: str, level: str) -> dict:
    """Persists a manual UI override for a decision_type's autonomy_level atomically."""
    if decision_type not in DECISION_TYPES:
        raise ValueError(f"Unsupported decision_type: {decision_type}")
    norm_lvl = str(level or "").strip().lower()
    if norm_lvl not in AUTONOMY_LEVELS:
        raise ValueError(f"Unsupported autonomy level: {level}")
    return save_brain(
        autonomy_level_update={decision_type: norm_lvl},
        autonomy_manual_override_update={decision_type: True},
    )


def sync_autonomy_from_shadow_stats(stats_map: dict[str, dict]) -> dict:
    """Updates brain autonomy_level for non-manually-overridden decision types from rolling stats."""
    current = load_brain()
    aut = current.get("autonomy_level", {})
    overrides = current.get("autonomy_manual_overrides", {})
    updates: dict[str, str] = {}
    for dtype in DECISION_TYPES:
        row = stats_map.get(dtype) or {}
        total = int(row.get("total", 0))
        pct = float(row.get("rolling_agreement_pct", 0.0))
        target_lvl = compute_autonomy_level(
            total_samples=total,
            agreement_pct=pct,
            current_level=str(aut.get(dtype, "shadow")),
            manual_override=bool(overrides.get(dtype, False)),
        )
        if target_lvl != aut.get(dtype):
            updates[dtype] = target_lvl
    if updates:
        return save_brain(autonomy_level_update=updates)
    return current


def _resolve_versions_dir(versions_dir: str | None = None) -> str:
    if versions_dir:
        return str(versions_dir)
    if BRAIN_VERSIONS_DIR != _DEFAULT_VERSIONS_DIR:
        return BRAIN_VERSIONS_DIR
    if DATA_DIR != _DEFAULT_DATA_DIR:
        return os.path.join(DATA_DIR, "brain_versions")
    if BRAIN_FILE != _DEFAULT_BRAIN_FILE:
        return os.path.join(os.path.dirname(os.path.abspath(BRAIN_FILE)), "brain_versions")
    return os.path.join(get_data_dir(), "brain_versions")


def list_brain_versions(versions_dir: str | None = None) -> list[str]:
    """Lists available brain snapshots sorted newest-first."""
    vdir = _resolve_versions_dir(versions_dir)
    if not os.path.isdir(vdir):
        return []
    files = [
        f for f in os.listdir(vdir)
        if f.lower().endswith(".json") and os.path.isfile(os.path.join(vdir, f))
    ]
    files.sort(key=lambda fn: (os.path.getmtime(os.path.join(vdir, fn)), fn), reverse=True)
    return files


def snapshot_brain_version(
    label: str = "nightly",
    now: float | None = None,
    versions_dir: str | None = None,
    max_versions: int = MAX_BRAIN_VERSIONS,
) -> str:
    """Snapshots agent_brain.json into brain_versions/ keeping the newest 14 versions."""
    vdir = _resolve_versions_dir(versions_dir)
    os.makedirs(vdir, exist_ok=True)
    cur_now = float(now if now is not None else time.time())
    safe_label = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(label or "nightly")).strip("_")[:24] or "nightly"
    stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime(cur_now))

    with acquire_brain_lock():
        current = _read_brain_unlocked()
        seq = 1
        while True:
            fname = f"brain_{stamp}_{seq:03d}_{safe_label}.json"
            target = os.path.join(vdir, fname)
            if not os.path.exists(target):
                break
            seq += 1
        tmp_path = f"{target}.{os.getpid()}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(current, f, indent=2)
        os.replace(tmp_path, target)
        try:
            os.utime(target, (cur_now, cur_now))
        except OSError:
            pass

        # Prune oldest snapshots beyond max_versions
        keep_limit = max(1, int(max_versions))
        all_files = sorted(
            (
                os.path.join(vdir, fn)
                for fn in os.listdir(vdir)
                if fn.lower().endswith(".json") and os.path.isfile(os.path.join(vdir, fn))
            ),
            key=lambda p: (os.path.getmtime(p), os.path.basename(p)),
        )
        while len(all_files) > keep_limit:
            victim = all_files.pop(0)
            try:
                os.remove(victim)
            except OSError:
                pass
    return fname


def rollback_brain(version: str, versions_dir: str | None = None) -> dict:
    """Restores agent_brain.json from a named snapshot in brain_versions/ safely under lock."""
    raw_ver = str(version or "").strip()
    if not raw_ver:
        raise ValueError("Version name must be non-empty.")
    vdir = _resolve_versions_dir(versions_dir)
    if os.path.isabs(raw_ver) and os.path.exists(raw_ver):
        target = raw_ver
    else:
        safe_name = os.path.basename(raw_ver)
        target = os.path.join(vdir, safe_name)
    if not os.path.exists(target):
        raise FileNotFoundError(f"Brain snapshot not found: {target}")
    with open(target, "r", encoding="utf-8") as f:
        loaded = json.load(f)
    if not isinstance(loaded, dict):
        raise ValueError("Invalid brain snapshot JSON.")
    with acquire_brain_lock():
        return _write_brain_unlocked(loaded)


def compute_progress_reward(
    outcome: str,
    verified_timer_sec: int | float = 0,
    idle_builder_seconds: float = 0.0,
) -> float:
    """
    Computes continuous RL reward based on progress per hour:
    - 'verified': positive (+0.6 to +2.5 scaled by progress hours minus idle penalty)
    - 'blocked_popup' / 'blocked': small negative (-0.25, adjusted slightly by idle time)
    - 'no_effect': small negative (-0.5 - idle_penalty)
    - 'builder_idle' / 'idle': negative proportional to builder idle hours (down to -1.5)
    """
    out = str(outcome or "").strip().lower()
    idle_hrs = max(0.0, float(idle_builder_seconds or 0.0)) / 3600.0
    idle_penalty = min(0.5, idle_hrs * 0.25)

    if out == "verified":
        prog_hrs = max(0.25, float(verified_timer_sec or 0.0) / 3600.0)
        # Progress per hour bonus bounded cleanly, penalized if builders sat idle before upgrade
        gain = 0.8 + min(1.4, prog_hrs * 0.7) - idle_penalty
        return round(max(0.2, min(2.5, gain)), 2)

    if out in ("blocked", "blocked_popup"):
        return round(max(-1.0, -0.25 - min(0.25, idle_penalty)), 2)

    if out in ("idle", "builder_idle"):
        return round(max(-1.5, min(-0.05, -0.15 - idle_hrs * 0.6)), 2)

    # 'no_effect' or failed tap
    return round(max(-1.5, -0.5 - idle_penalty), 2)


def select_epsilon_greedy(
    candidates: list[Any],
    epsilon: float = EPSILON_EXPLORE,
    rng_value: float | None = None,
    choice_index: int | None = None,
) -> tuple[Any, bool]:
    """
    Epsilon-greedy selector: explores random non-greedy candidate with probability epsilon (default 0.1),
    otherwise exploits the top-scoring candidate[0]. Assumes candidates are sorted best-first.
    """
    import random as _rand

    if not candidates:
        raise ValueError("candidates must be non-empty")
    if len(candidates) == 1:
        return candidates[0], False
    roll = _rand.random() if rng_value is None else float(rng_value)
    if roll < float(epsilon):
        if choice_index is not None:
            idx = max(1, min(len(candidates) - 1, int(choice_index)))
        else:
            idx = _rand.randrange(1, len(candidates))
        return candidates[idx], True
    return candidates[0], False
