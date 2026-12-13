import difflib
import json
import os
import re
import time
from contextlib import contextmanager

BRAIN_FILE = "agent_brain.json"
LOCK_FILE = "agent_brain.json.lock"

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


def clamp_score(score: float) -> float:
    return round(max(-5.0, min(10.0, float(score))), 2)


def normalize_building_name(raw_text: str, cutoff: float = 0.75) -> str | None:
    """Fuzzy-matches OCR text against BUILDING_WHITELIST; returns canonical name or None."""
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

    # Compare both spaced and space-stripped forms (handles "BowmenBarracks" -> "Bowmen Barracks")
    whitelist_map = {b.lower(): b for b in BUILDING_WHITELIST}
    compact_map = {re.sub(r"\s+", "", b.lower()): b for b in BUILDING_WHITELIST}

    matches_spaced = difflib.get_close_matches(lowered, whitelist_map.keys(), n=1, cutoff=cutoff)
    if matches_spaced:
        return whitelist_map[matches_spaced[0]]

    matches_compact = difflib.get_close_matches(compact, compact_map.keys(), n=1, cutoff=cutoff)
    if matches_compact:
        return compact_map[matches_compact[0]]

    return None


@contextmanager
def acquire_brain_lock(timeout: float = 10.0):
    """Cross-process exclusive lock using atomic O_CREAT | O_EXCL lockfile."""
    start = time.time()
    while True:
        try:
            fd = os.open(LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_RDWR)
            os.write(fd, str(os.getpid()).encode("utf-8"))
            os.close(fd)
            break
        except FileExistsError:
            # Break stale locks older than 30 seconds
            try:
                if time.time() - os.path.getmtime(LOCK_FILE) > 30:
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
            os.remove(LOCK_FILE)
        except OSError:
            pass


def load_brain() -> dict:
    with acquire_brain_lock():
        if os.path.exists(BRAIN_FILE):
            with open(BRAIN_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
        else:
            data = {}

        # Sanitize and enforce schema + clamped whitelist scores
        clean_scores = {}
        raw_scores = data.get("building_scores", {})
        for b_name in BUILDING_WHITELIST:
            base = DEFAULT_BRAIN["building_scores"].get(b_name, 0.0)
            clean_scores[b_name] = clamp_score(raw_scores.get(b_name, base))

        # Migrate any fuzzy-matchable legacy keys safely
        for raw_key, val in raw_scores.items():
            canonical = normalize_building_name(raw_key)
            if canonical and raw_key not in clean_scores:
                clean_scores[canonical] = clamp_score(val)

        data["building_scores"] = clean_scores
        data.setdefault("task_scores", DEFAULT_BRAIN["task_scores"].copy())
        data.setdefault("prerequisites", {})
        data.setdefault("stats", DEFAULT_BRAIN["stats"].copy())
        for k, v in DEFAULT_BRAIN["stats"].items():
            data["stats"].setdefault(k, v)
        return data


def save_brain(brain: dict) -> None:
    # Enforce whitelist and clamp before every write
    sanitized_scores = {}
    for b_name in BUILDING_WHITELIST:
        val = brain.get("building_scores", {}).get(
            b_name, DEFAULT_BRAIN["building_scores"].get(b_name, 0.0)
        )
        sanitized_scores[b_name] = clamp_score(val)
    brain["building_scores"] = sanitized_scores

    with acquire_brain_lock():
        tmp_file = f"{BRAIN_FILE}.tmp"
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(brain, f, indent=2)
        os.replace(tmp_file, BRAIN_FILE)