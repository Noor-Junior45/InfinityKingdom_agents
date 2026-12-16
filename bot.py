import argparse
import atexit
import base64
import json
import logging
import os
import random
import re
import sys
import threading
import time
import urllib.request
from typing import Any, Callable
import cv2
import numpy as np
from ppadb.client import Client as AdbClient
from rapidocr_onnxruntime import RapidOCR

from brain_lock import (
    BUILDING_WHITELIST,
    EPSILON_EXPLORE,
    compute_progress_reward,
    enforce_single_instance,
    get_bundle_dir,
    get_data_dir,
    load_brain,
    normalize_building_name,
    normalize_extra_building_name,
    release_single_instance,
    reset_brain,
    save_brain,
    select_epsilon_greedy,
)
from knowledge_capture import (
    capture_event_photo_async,
    capture_learned_knowledge_async,
    check_photos_folder_size_warning,
    mark_first_seen,
)
from data_store import (
    DailyDebugFileHandler,
    append_diary_summary,
    archive_old_days,
    date_str_for,
    diary,
    get_debug_log_path,
    log_learned,
)
from planner import (
    discover_installed_ollama_model,
    ensure_ollama_running,
    enumerate_legal_actions,
    plan_next_action,
    read_planner_config,
    select_fallback_action,
)
from memory import (
    detect_and_store_skills_from_history,
    get_skill_by_id,
    reflect_daily,
)
from game_state import (
    build_game_state,
    compute_wakeup_sleep,
    get_pattern_hint,
    get_user_idle_seconds,
    log_action,
    log_outcome,
    log_state,
)
from reliability import (
    DEFAULT_HOURLY_ACTION_CAP,
    AlertManager,
    CircuitBreaker,
    DailyScheduler,
    SafetyGuard,
    WatchdogManager,
    detect_logged_out_screen,
    read_reliability_config,
)

# --- Configuration & Base Resolution Constants (1920x1080) ---
APP_VERSION = "1.1.1"
GAME_PACKAGE = "com.gtarcade.ioe.global"
BASE_WIDTH = 1920
BASE_HEIGHT = 1080
BUNDLE_DIR = get_bundle_dir()
_DEFAULT_DATA_DIR = get_data_dir()
DATA_DIR = _DEFAULT_DATA_DIR
LOG_FILE = get_debug_log_path(data_dir=DATA_DIR)
BOT_PID_FILE = os.path.join(DATA_DIR, "bot.pid")
DEBUG_DIR = os.path.join(DATA_DIR, "debug_captures")
MAX_DEBUG_CAPTURES = 20
DECAY_INTERVAL_CYCLES = 25
BLOCKED_COOLDOWN_SECONDS = 30 * 60
TASK_RESTORE_INTERVAL_SECONDS = 300
OLLAMA_OFFLINE_COOLDOWN_SECONDS = 180.0
FREEZE_THRESHOLD_CYCLES = 2
PAGE_STALL_TIMEOUT_SECONDS = 60.0
MAX_BUILDERS_PER_CYCLE = 4
CLOSE_BUTTON_TEMPLATES: tuple[str, ...] = ("templates/close_btn.png", "templates/close_btn_blue.png")
MAX_PATTERN_TIEBREAKER_BONUS = 0.5
HUMAN_PAUSE_WINDOW_SECONDS = 60.0
HUMAN_HEARTBEAT_MAX_AGE_SECONDS = 30.0
HUMAN_TAKEOVER_WINDOW_SECONDS = 5.0
BOT_ACTIVITY_WRITE_MIN_INTERVAL = 1.0
OLLAMA_URL = "http://127.0.0.1:11434/api/generate"
OLLAMA_TAGS_URL = "http://127.0.0.1:11434/api/tags"

_BOT_ACTIVITY_LOCK = threading.Lock()
_LAST_BOT_ACTIVITY_WRITE_TS = 0.0


class UserTookOver(Exception):
    """Raised when the player taps in Infinity Kingdom while the bot is about to tap or swipe."""


def _resolve_bot_data_dir(data_dir: str | None = None) -> str:
    if data_dir is not None:
        return str(data_dir)
    if DATA_DIR != _DEFAULT_DATA_DIR:
        return DATA_DIR
    return get_data_dir()


def get_human_activity_path(data_dir: str | None = None) -> str:
    return os.path.join(_resolve_bot_data_dir(data_dir), "human_activity.json")


def get_bot_activity_path(data_dir: str | None = None) -> str:
    return os.path.join(_resolve_bot_data_dir(data_dir), "bot_activity.json")


def read_human_activity(data_dir: str | None = None) -> dict[str, float] | None:
    """Reads human_activity.json safely; returns None if missing or unreadable."""
    path = get_human_activity_path(data_dir)
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        if isinstance(raw, dict):
            return {
                "last_human_tap_ts": float(raw.get("last_human_tap_ts", 0.0) or 0.0),
                "heartbeat_ts": float(raw.get("heartbeat_ts", 0.0) or 0.0),
            }
    except Exception:
        pass
    return None


_LAST_BOT_ACTIVITY_WRITE_BY_PATH: dict[str, float] = {}


def reset_bot_activity_throttle() -> None:
    """Resets bot_activity.json write throttle (for tests)."""
    global _LAST_BOT_ACTIVITY_WRITE_TS
    with _BOT_ACTIVITY_LOCK:
        _LAST_BOT_ACTIVITY_WRITE_TS = 0.0
        _LAST_BOT_ACTIVITY_WRITE_BY_PATH.clear()


def record_bot_tap(
    now: float | None = None,
    *,
    data_dir: str | None = None,
    force: bool = False,
) -> bool:
    """
    Atomically writes {"last_bot_tap_ts": ...} to get_data_dir()/bot_activity.json,
    throttled to at most once per second unless force=True.
    """
    global _LAST_BOT_ACTIVITY_WRITE_TS
    cur_now = float(now if now is not None else time.time())
    path = os.path.abspath(get_bot_activity_path(data_dir))
    with _BOT_ACTIVITY_LOCK:
        last_ts = _LAST_BOT_ACTIVITY_WRITE_BY_PATH.get(path, 0.0)
        if (
            not force
            and last_ts > 0.0
            and 0.0 <= (cur_now - last_ts) < BOT_ACTIVITY_WRITE_MIN_INTERVAL
        ):
            return False
        payload = {"last_bot_tap_ts": round(cur_now, 3)}
        try:
            parent = os.path.dirname(path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(payload, fh)
            os.replace(tmp, path)
            _LAST_BOT_ACTIVITY_WRITE_BY_PATH[path] = cur_now
            if data_dir is None:
                _LAST_BOT_ACTIVITY_WRITE_TS = cur_now
            return True
        except Exception:
            return False


def get_human_pause_remaining_seconds(
    *,
    now: float | None = None,
    data_dir: str | None = None,
    idle_fn: Callable[[], float | None] | None = None,
) -> tuple[bool, float, str]:
    """
    Returns (paused, remaining_seconds, reason) using the 60s human-intervention rules:
      - If human_activity.json heartbeat is fresh (<= 30s old), pauses while
        (now - last_human_tap_ts) < 60s and returns remaining seconds until 60s.
      - If heartbeat is missing or > 30s old (Learner not running), falls back to
        PC-input idle check with the same 60s threshold and returns remaining seconds.
    """
    cur_now = float(now if now is not None else time.time())
    activity = read_human_activity(data_dir)
    if activity is not None:
        hb = float(activity.get("heartbeat_ts", 0.0) or 0.0)
        if hb > 0.0 and (cur_now - hb) <= HUMAN_HEARTBEAT_MAX_AGE_SECONDS:
            last_tap = float(activity.get("last_human_tap_ts", 0.0) or 0.0)
            if last_tap > 0.0:
                elapsed = cur_now - last_tap
                if 0.0 <= elapsed < HUMAN_PAUSE_WINDOW_SECONDS:
                    return True, max(0.0, HUMAN_PAUSE_WINDOW_SECONDS - elapsed), "human_tap"
            return False, 0.0, "human_idle"

    probe = idle_fn if callable(idle_fn) else get_user_idle_seconds
    try:
        idle_sec = probe()
    except Exception:
        idle_sec = None
    if idle_sec is not None and float(idle_sec) < HUMAN_PAUSE_WINDOW_SECONDS:
        return True, max(0.0, HUMAN_PAUSE_WINDOW_SECONDS - max(0.0, float(idle_sec))), "pc_input_fallback"
    return False, 0.0, "pc_idle"


def should_pause_for_human_play(
    *,
    now: float | None = None,
    data_dir: str | None = None,
    idle_fn: Callable[[], float | None] | None = None,
) -> tuple[bool, str]:
    """
    Returns (paused, reason):
      - If human_activity.json heartbeat is fresh (<= 30s old), pauses only when
        last_human_tap_ts is within the last 60 seconds.
      - If heartbeat is missing or > 30s old (Learner not running), falls back to
        PC-input idle check with a 60-second threshold.
    """
    paused, _, reason = get_human_pause_remaining_seconds(
        now=now, data_dir=data_dir, idle_fn=idle_fn
    )
    return paused, reason


def check_human_takeover(
    *,
    now: float | None = None,
    data_dir: str | None = None,
) -> None:
    """Raises UserTookOver if a real human tap occurred in the game within the last 5 seconds."""
    cur_now = float(now if now is not None else time.time())
    activity = read_human_activity(data_dir)
    if activity is None:
        return
    last_tap = float(activity.get("last_human_tap_ts", 0.0) or 0.0)
    if last_tap > 0.0 and 0.0 <= (cur_now - last_tap) < HUMAN_TAKEOVER_WINDOW_SECONDS:
        raise UserTookOver(f"Human tapped {cur_now - last_tap:.2f}s ago")


def compute_pattern_tiebreaker_bonus(
    previous_action: str | None,
    candidate_action: str,
    db_path: str | None = None,
) -> float:
    """
    Returns a small bounded tie-breaker bonus in [0.0, 0.5] from learned human sequence
    patterns for `previous_action -> candidate_action`. Never raises.
    """
    if not previous_action or not candidate_action:
        return 0.0
    try:
        hints = get_pattern_hint(previous_action, limit=10, db_path=db_path)
        for item in hints:
            if str(item.get("action") or "") == str(candidate_action):
                cnt = int(item.get("count") or 0)
                if cnt > 0:
                    raw_bonus = MAX_PATTERN_TIEBREAKER_BONUS * (cnt / (cnt + 2.0))
                    return round(min(MAX_PATTERN_TIEBREAKER_BONUS, max(0.0, raw_bonus)), 4)
        return 0.0
    except Exception:
        return 0.0

REGIONS = {
    "building_name_col": (0.0, 0.47, 0.0, 1.0),
    "popup_prereq_box": (0.15, 0.45, 0.27, 0.62),
    "popup_modal": (0.15, 0.85, 0.18, 0.82),
    "confirm_dialog": (0.33, 0.67, 0.50, 0.80),
    "right_action_btns": (0.62, 0.97, 0.0, 1.0),
    "left_sidebar_tabs": (0.0, 0.32, 0.12, 0.92),
    "heal_tab_left": (0.02, 0.19, 0.0, 1.0),
    "world_city_toggle": (0.01, 0.14, 0.78, 0.98),
    "world_search_panel": (0.0, 1.0, 0.55, 0.98),
    "world_map_center": (0.25, 0.75, 0.22, 0.78),
}


def setup_logging() -> logging.Logger:
    logger = logging.getLogger("IKAgent")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not logger.handlers:
        fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
        fh = DailyDebugFileHandler(data_dir=DATA_DIR, encoding="utf-8")
        fh.setFormatter(fmt)
        logger.addHandler(fh)
        if sys.stdout is not None:
            sh = logging.StreamHandler(sys.stdout)
            sh.setFormatter(fmt)
            logger.addHandler(sh)
    return logger


logger = setup_logging()

DAILY_RESOURCE_TYPES: tuple[dict[str, Any], ...] = (
    {
        "name": "Farm",
        "resource": "Food",
        "template": "templates/resource_farm.png",
        "ocr": ["Farm"],
    },
    {
        "name": "Logging Camp",
        "resource": "Wood",
        "template": "templates/resource_logging_camp.png",
        "ocr": ["Logging Camp", "Logging", "Wood"],
    },
    {
        "name": "Stone Deposit",
        "resource": "Stone",
        "template": "templates/resource_stone_deposit.png",
        "ocr": ["Stone Deposit", "Stone"],
    },
    {
        "name": "Iron",
        "resource": "Iron",
        "template": "templates/resource_iron.png",
        "ocr": ["Iron"],
    },
)

_OCCUPIED_PHRASES: tuple[str, ...] = (
    "occupied by",
    "already occupied",
    "occupying",
    "gathering by",
    "gatherer",
    "other lord",
    "peace shield",
    "break shield",
    "pvp",
    "plunder",
    "rally",
    "marching",
    "en route",
    "troops inside",
    "owner:",
    "lord:",
    "alliance:",
)

_OCCUPIED_ACTION_WORDS: frozenset[str] = frozenset(
    {"attack", "scout", "plunder", "rally", "recall"}
)

_PVP_WARNING_PHRASES: tuple[str, ...] = (
    "already occupied",
    "occupied by another",
    "occupied by",
    "peace shield",
    "initiate pvp",
    "attack another",
    "attack this",
    "will lose your shield",
    "march to attack",
)


def is_resource_node_occupied(
    ocr_items: list[tuple[str, str, int, int]],
) -> tuple[bool, str]:
    """
    Inspects a tapped World Map resource popup to ensure another player is NOT
    already gathering/occupying the tile.

    Safely ignores the regional speed-up buff line (e.g. 'Occupy Hesperus +20K/h'
    under 'Speed Up resource gathering'). Returns (True, reason) if occupied or unsafe.
    """
    if not ocr_items:
        return True, "empty_node_popup"

    has_gather_btn = False
    for norm, raw, _, _ in ocr_items:
        candidates = []
        for piece in (norm, raw):
            low = str(piece or "").strip().lower()
            if low and low not in candidates:
                candidates.append(low)
        if not candidates:
            continue

        # Harmless regional city speed-up bonus line on open tiles
        if any("speed up resource gathering" in low for low in candidates):
            continue
        if all(low.startswith("occupy ") and "by " not in low and "occupied" not in low for low in candidates):
            continue

        if any(low == "gather" for low in candidates):
            has_gather_btn = True
            continue

        for low in candidates:
            if low in _OCCUPIED_ACTION_WORDS:
                return True, f"occupied_action:{low}"

            for phrase in _OCCUPIED_PHRASES:
                if phrase in low:
                    return True, f"occupied_text:{phrase}"

    if not has_gather_btn:
        return True, "no_gather_button"

    return False, "unoccupied"


def is_pvp_or_occupied_warning(
    ocr_items: list[tuple[str, str, int, int]],
) -> bool:
    """Returns True if a post-Gather dialog warns about attacking/stealing an occupied tile."""
    parts = []
    for norm, raw, _, _ in (ocr_items or []):
        if norm:
            parts.append(str(norm).strip().lower())
        if raw:
            parts.append(str(raw).strip().lower())
    joined = " ".join(parts)
    if not joined:
        return False
    return any(phrase in joined for phrase in _PVP_WARNING_PHRASES)


RESEARCH_LEVEL_RE = re.compile(r"^(\d{1,2})\s*/\s*(\d{1,2})$")
_RESEARCH_TREE_TIMER_RE = re.compile(r"^\d{1,2}:\d{2}:\d{2}$")

RESEARCH_TREE_CATEGORIES: tuple[dict[str, Any], ...] = (
    {
        "name": "Production",
        "banner_template": "templates/research_banner_production.png",
        "tab_template": "templates/research_tab_production.png",
        "ocr": ["Production"],
    },
    {
        "name": "Troops",
        "banner_template": "templates/research_banner_troops.png",
        "tab_template": "templates/research_tab_troops.png",
        "active_tab_template": "templates/research_tab_troops_active.png",
        "ocr": ["Troops"],
    },
)

_RESEARCH_BLOCKED_POPUP_PHRASES: tuple[str, ...] = (
    "insufficient",
    "not enough",
    "upgrade academy",
    "academy lv",
    "prerequisite",
    "requirement",
    "unlock",
    "locked",
    "researching",
    "in progress",
)


def parse_research_node_levels(
    ocr_items: list[tuple[str, str, int, int]],
    screen_w: int = 1920,
) -> list[dict[str, Any]]:
    """
    Parses unlocked research boxes from OCR items by matching 'cur/max' level ratios
    (e.g. '4/10', '0/10', '1/10'). Grey/locked research boxes in Infinity Kingdom
    do NOT display a 'cur/max' counter until their prerequisite is completed.
    """
    if not ocr_items:
        return []
    sidebar_cutoff = int(screen_w * 0.08)
    levels: list[dict[str, Any]] = []
    for norm, raw, lx, ly in ocr_items:
        if lx < sidebar_cutoff:
            continue
        text = str(raw or norm or "").strip()
        m = RESEARCH_LEVEL_RE.match(text)
        if not m:
            continue
        cur_lvl = int(m.group(1))
        max_lvl = int(m.group(2))
        if max_lvl <= 0 or cur_lvl > max_lvl:
            continue

        # Pair with the closest tech title directly above the level text
        best_title = ""
        best_dist = 10**9
        for t_norm, t_raw, tx, ty in ocr_items:
            cand = str(t_raw or t_norm or "").strip()
            if not cand or RESEARCH_LEVEL_RE.match(cand) or _RESEARCH_TREE_TIMER_RE.match(cand):
                continue
            if tx < sidebar_cutoff:
                continue
            dy = ly - ty
            dx = tx - lx
            if 8 <= dy <= 115 and -90 <= dx <= 240:
                dist = abs(dx) + dy * 2
                if dist < best_dist:
                    best_dist = dist
                    best_title = cand

        levels.append(
            {
                "name": best_title or f"Research@{lx},{ly}",
                "current": cur_lvl,
                "max": max_lvl,
                "is_maxed": cur_lvl >= max_lvl,
                "x": lx + 40,
                "y": max(20, ly - 18),
                "level_x": lx,
                "level_y": ly,
            }
        )
    return levels


def is_research_node_grey_locked(
    screen: Any,
    cx: int,
    cy: int,
    screen_w: int = 1920,
    screen_h: int = 1080,
) -> bool:
    """
    Detects whether a research box's circular icon (to the left of the text/arrow)
    is greyscale (locked — requires previous research to be completed first).
    Returns False when screen is None so OCR/arrow checks still run cleanly.
    """
    if screen is None or isinstance(screen, (str, bytes)):
        return False
    try:
        if hasattr(screen, "shape"):
            if len(screen.shape) < 3:
                return False
            h, w = int(screen.shape[0]), int(screen.shape[1])
        else:
            h = len(screen)
            w = len(screen[0]) if h > 0 and not isinstance(screen[0], (str, bytes)) else 0
    except Exception:
        return False
    if h <= 0 or w <= 0:
        return False

    # Sample the circular icon area to the left of the card text / arrow
    x1 = max(0, min(w - 1, int(cx - w * 0.11)))
    x2 = max(x1 + 1, min(w, int(cx - w * 0.015)))
    y1 = max(0, min(h - 1, int(cy - h * 0.045)))
    y2 = max(y1 + 1, min(h, int(cy + h * 0.055)))

    step_x = max(1, (x2 - x1) // 14)
    step_y = max(1, (y2 - y1) // 12)
    chroma_sum = 0.0
    colorful = 0
    total = 0
    for yy in range(y1, y2, step_y):
        row = screen[yy]
        for xx in range(x1, x2, step_x):
            px = row[xx]
            if isinstance(px, (str, bytes)) or len(px) < 3:
                continue
            b, g, r = int(px[0]), int(px[1]), int(px[2])
            chroma = max(b, g, r) - min(b, g, r)
            chroma_sum += chroma
            if chroma >= 35:
                colorful += 1
            total += 1
    if total == 0:
        return False
    mean_chroma = chroma_sum / total
    colorful_ratio = colorful / total
    return mean_chroma < 18.0 and colorful_ratio < 0.08


def extract_research_tree_timer(
    ocr_items: list[tuple[str, str, int, int]],
) -> int | None:
    """
    Extracts an active research countdown timer (e.g. '04:08:18') displayed on an
    actively researching tech card inside the Research Tree (ignores static modal costs
    when a 'Research' start button is present).
    """
    if not ocr_items:
        return None
    has_start_btn = any(
        str(norm or raw or "").strip().lower() == "research"
        for norm, raw, _, _ in ocr_items
    )
    if has_start_btn:
        return None

    timers: list[int] = []
    for norm, raw, _, _ in ocr_items:
        txt = str(raw or norm or "").strip()
        if not _RESEARCH_TREE_TIMER_RE.match(txt):
            continue
        parts = txt.split(":")
        secs = int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
        if 5 <= secs <= 30 * 86400:
            timers.append(secs)
    return min(timers) if timers else None


def select_open_research_candidates(
    ocr_items: list[tuple[str, str, int, int]],
    arrow_points: list[tuple[int, int]] | None = None,
    screen: Any = None,
    screen_w: int = 1920,
    screen_h: int = 1080,
) -> list[dict[str, Any]]:
    """
    Finds unlocked, unmaxed, non-grey research boxes on the current Research Tree page.
    - Grey/locked boxes have no golden arrow, no 'cur/max' counter, and desaturated icons
      so they are strictly skipped (their open prerequisite box is selected first).
    - Prefers brand-new open boxes (0/10), then lower-level open boxes and deeper
      unlocked tiers so research progresses cleanly across the tree.
    """
    levels = parse_research_node_levels(ocr_items, screen_w=screen_w)

    # Identify any box that already has an active countdown timer directly underneath it
    timer_pts = [
        (tx, ty)
        for norm, raw, tx, ty in (ocr_items or [])
        if _RESEARCH_TREE_TIMER_RE.match(str(raw or norm or "").strip())
    ]

    def _has_active_timer_below(lx: int, ly: int) -> bool:
        return any(
            abs(tx - lx) <= int(screen_w * 0.12) and 10 <= (ty - ly) <= int(screen_h * 0.11)
            for tx, ty in timer_pts
        )

    candidates: list[dict[str, Any]] = []
    matched_level_indices: set[int] = set()

    # 1. Golden upward-arrow matches (only rendered on OPEN, unlocked boxes!)
    for ax, ay in (arrow_points or []):
        tap_x = min(screen_w - 40, ax + int(screen_w * 0.06))
        tap_y = min(screen_h - 40, ay + int(screen_h * 0.045))

        matched_idx: int | None = None
        best_dist = 10**9
        for idx, lv in enumerate(levels):
            dx = lv["level_x"] - ax
            dy = lv["level_y"] - ay
            if -30 <= dx <= int(screen_w * 0.14) and -20 <= dy <= int(screen_h * 0.12):
                d = abs(dx) + abs(dy)
                if d < best_dist:
                    best_dist = d
                    matched_idx = idx

        if matched_idx is not None:
            matched_level_indices.add(matched_idx)
            lv = levels[matched_idx]
            if lv["is_maxed"] or _has_active_timer_below(lv["level_x"], lv["level_y"]):
                continue
            if is_research_node_grey_locked(screen, lv["x"], lv["y"], screen_w, screen_h):
                continue
            candidates.append(
                {
                    "name": lv["name"],
                    "current": lv["current"],
                    "max": lv["max"],
                    "x": lv["x"],
                    "y": lv["y"],
                    "source": "arrow+ocr",
                }
            )
        else:
            if is_research_node_grey_locked(screen, tap_x, tap_y, screen_w, screen_h):
                continue
            candidates.append(
                {
                    "name": f"OpenResearch@{ax},{ay}",
                    "current": 0,
                    "max": 10,
                    "x": tap_x,
                    "y": tap_y,
                    "source": "arrow",
                }
            )

    # 2. Unmaxed OCR 'cur/max' boxes (only open boxes display cur/max; double-check not grey)
    for idx, lv in enumerate(levels):
        if idx in matched_level_indices:
            continue
        if lv["is_maxed"] or _has_active_timer_below(lv["level_x"], lv["level_y"]):
            continue
        if is_research_node_grey_locked(screen, lv["x"], lv["y"], screen_w, screen_h):
            continue
        candidates.append(
            {
                "name": lv["name"],
                "current": lv["current"],
                "max": lv["max"],
                "x": lv["x"],
                "y": lv["y"],
                "source": "ocr",
            }
        )

    # Prefer brand-new open boxes (0/10) first, then lowest level, then further-right open tier
    candidates.sort(
        key=lambda c: (
            0 if c["current"] == 0 else 1,
            c["current"],
            -c["x"],
            c["y"],
        )
    )
    return candidates


class IKAutomationAgent:
    _ESCAPE_TEMPLATES: frozenset[str] = frozenset(
        CLOSE_BUTTON_TEMPLATES + ("templates/back_arrow.png", "templates/city_btn.png")
    )
    _CITY_HUD_TEMPLATES: tuple[str, ...] = (
        "templates/builder_menu.png",
        "templates/world_btn.png",
        "templates/alliance_help.png",
        "templates/military_menu.png",
        "templates/research_menu.png",
    )
    _NON_CITY_OCR_BLOCKLIST = re.compile(
        r"\b(?:"
        r"condition|prerequisite|requires|claim\s*all|activity\s*gifts|golden\s*gifts|"
        r"growth\s*mission|alliance\s*missions|building\s*management|exit\s*game|reconnect|logged\s*out"
        r")\b",
        re.IGNORECASE,
    )

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 5037,
        vision_model: str = "moondream",
        use_vision: bool = True,
        debug: bool = False,
        use_ollama_planner: bool | None = None,
    ):
        self.debug = bool(debug or os.environ.get("IK_DEBUG") == "1")
        if self.debug:
            logger.setLevel(logging.DEBUG)
        self.ocr = RapidOCR()
        self.brain = load_brain()
        self.template_cache: dict[str, np.ndarray] = {}
        self.screen_w = BASE_WIDTH
        self.screen_h = BASE_HEIGHT
        self.consecutive_idle_cycles = 0
        self.any_template_matched_this_cycle = False
        self.vision_model = vision_model
        self.use_vision = use_vision
        self.current_state_id: int | None = None
        self.last_game_state = None
        self._cycle_matched_templates: dict[str, list[tuple[int, int]]] = {}
        self._last_march_timers: list[int] = []
        self.use_ollama_planner = use_ollama_planner
        self.host = host
        self.adb_server_port = int(port)
        self._planner_world_override: str | None = None
        self._last_bot_action_ts: float = time.time()
        self._last_progress_ts: float = time.time()
        self._builder_idle_since: float | None = None
        self._last_ocr_items: list[tuple[str, str, int, int]] = []
        self._due_daily_tasks: list[str] = []
        self._stopped_by_circuit_breaker: bool = False
        self._daily_resource_idx: int = 0
        self._current_diary_date: str = date_str_for()
        self._session_recoveries: int = 0
        self._ollama_offline_until: float = 0.0
        self._last_ollama_conn_refused_at: float = 0.0
        self._resolved_vision_model: str | None = None
        self._resolved_planner_model: str | None = None
        self._ollama_tags_checked_at: float = 0.0
        self._bs_retry_limit_at: float = 0.0
        self._last_unknown_screen_sig: str = ""
        self._last_cycle_frame: Any = None
        self._last_cycle_ocr: list[tuple[str, str, int, int]] = []
        self._same_screen_count: int = 0
        self._last_full_task_restore_ts: float = 0.0
        self._active_page_sig: str | None = None
        self._page_entered_at: float | None = None
        self._last_task_progress_at: float | None = None
        self._sync_reliability_settings()
        try:
            check_photos_folder_size_warning(logger)
        except Exception as exc:
            logger.debug(f"[PHOTOS] Startup size check skipped: {exc}")
        try:
            archive_old_days(days_old=7)
        except Exception as exc:
            logger.debug(f"[ARCHIVE] Startup archive skipped: {exc}")
        diary("Bot started")

        devices: list[Any] = []
        try:
            client = AdbClient(host=host, port=port)
            devices = list(client.devices() or [])
        except Exception as exc:
            logger.warning(f"[WATCHDOG] Initial ADB client query skipped ({exc}); launching/reconnecting...")

        if not devices:
            try:
                wd = self._get_watchdog()
                wd.ensure_bluestacks_running()
                for _attempt in range(3):
                    reconnected, _ = wd.reconnect_adb()
                    if reconnected is not None:
                        devices = [reconnected]
                        break
                    time.sleep(5)
            except Exception as exc:
                logger.warning(f"[WATCHDOG] Startup BlueStacks/ADB wait encountered error ({exc}); continuing 24/7 loop...")

        if not devices:
            logger.warning(
                "[WATCHDOG] No BlueStacks ADB device found at startup — staying active 24/7 and waiting for ADB..."
            )
            self.device = None
            return

        self.device = devices[0]
        try:
            self._verify_resolution()
        except Exception as exc:
            logger.warning(f"[WATCHDOG] Resolution check deferred during cold boot ({exc}); continuing 24/7 loop...")
        logger.info(
            f"Connected to {self.device.serial} ({self.screen_w}x{self.screen_h}) - "
            f"Agent Ready (Ollama Vision: {'ON [' + self.vision_model + ']' if self.use_vision else 'OFF'}"
            f"{', Debug: ON' if self.debug else ''})."
        )

    def _verify_resolution(self) -> None:
        if self.device is None:
            return
        try:
            wm_out = self.device.shell("wm size")
        except Exception as exc:
            logger.warning(f"Skipping resolution check ({exc}); keeping default {BASE_WIDTH}x{BASE_HEIGHT}.")
            return
        match = re.search(r"(\d+)x(\d+)", wm_out)
        if not match:
            logger.warning(f"Could not read screen resolution from 'wm size': {wm_out.strip()}")
            return

        w, h = int(match.group(1)), int(match.group(2))
        if (w, h) != (BASE_WIDTH, BASE_HEIGHT):
            logger.warning(
                f"Detected resolution {w}x{h} (recommended 1920x1080 Landscape)."
            )
            return
        self.screen_w, self.screen_h = w, h

    def scale_region(self, region_key: str) -> tuple[int, int, int, int]:
        rx1, rx2, ry1, ry2 = REGIONS[region_key]
        return (
            int(rx1 * self.screen_w),
            int(rx2 * self.screen_w),
            int(ry1 * self.screen_h),
            int(ry2 * self.screen_h),
        )

    def scale_point(self, norm_x: float, norm_y: float) -> tuple[int, int]:
        return int(norm_x * self.screen_w), int(norm_y * self.screen_h)

    def _sync_reliability_settings(self) -> dict:
        cfg = read_reliability_config()
        self._reliability_cfg = cfg
        host = getattr(self, "host", "127.0.0.1")
        srv_port = int(getattr(self, "adb_server_port", 5037))
        if not hasattr(self, "watchdog") or self.watchdog is None:
            self.watchdog = WatchdogManager(
                host=host,
                adb_server_port=srv_port,
                adb_connect_port=str(cfg.get("adb_port", "5555")),
                package_name=GAME_PACKAGE,
                custom_bluestacks_path=cfg.get("bluestacks_path") or None,
            )
        else:
            self.watchdog.adb_connect_port = str(cfg.get("adb_port", "5555"))
            self.watchdog.custom_bluestacks_path = cfg.get("bluestacks_path") or None

        if not hasattr(self, "daily_scheduler") or self.daily_scheduler is None:
            self.daily_scheduler = DailyScheduler(
                server_tz=cfg.get("server_timezone", "UTC"),
                reset_hour=int(cfg.get("server_reset_hour", 0)),
            )
        else:
            self.daily_scheduler.server_tz = cfg.get("server_timezone", "UTC")
            self.daily_scheduler.reset_hour = int(cfg.get("server_reset_hour", 0))

        if not hasattr(self, "safety_guard") or self.safety_guard is None:
            self.safety_guard = SafetyGuard(
                hourly_action_cap=0,
                delay_enabled=bool(cfg.get("human_delay_enabled", True)),
                delay_min=float(cfg.get("human_delay_min", 0.35)),
                delay_max=float(cfg.get("human_delay_max", 1.15)),
            )
        else:
            self.safety_guard.hourly_action_cap = 0
            self.safety_guard.delay_enabled = bool(cfg.get("human_delay_enabled", True))
            self.safety_guard.delay_min = float(cfg.get("human_delay_min", 0.35))
            self.safety_guard.delay_max = max(self.safety_guard.delay_min, float(cfg.get("human_delay_max", 1.15)))

        if not hasattr(self, "alert_manager") or self.alert_manager is None:
            self.alert_manager = AlertManager()

        if not hasattr(self, "circuit_breaker") or self.circuit_breaker is None:
            self.circuit_breaker = CircuitBreaker(
                enabled=bool(cfg.get("stop_on_repeated_failure", False)),
                max_failed_recoveries=int(cfg.get("max_failed_recoveries", 5)),
            )
        else:
            self.circuit_breaker.enabled = bool(cfg.get("stop_on_repeated_failure", False))
            self.circuit_breaker.max_failed_recoveries = max(1, int(cfg.get("max_failed_recoveries", 5)))
        return cfg

    def _get_watchdog(self) -> WatchdogManager:
        if not hasattr(self, "watchdog") or self.watchdog is None:
            self._sync_reliability_settings()
        return self.watchdog

    def _get_daily_scheduler(self) -> DailyScheduler:
        if not hasattr(self, "daily_scheduler") or self.daily_scheduler is None:
            self._sync_reliability_settings()
        return self.daily_scheduler

    def _get_safety_guard(self) -> SafetyGuard:
        if not hasattr(self, "safety_guard") or self.safety_guard is None:
            self._sync_reliability_settings()
        return self.safety_guard

    def _get_alert_manager(self) -> AlertManager:
        if not hasattr(self, "alert_manager") or self.alert_manager is None:
            self._sync_reliability_settings()
        return self.alert_manager

    def _get_circuit_breaker(self) -> CircuitBreaker:
        if not hasattr(self, "circuit_breaker") or self.circuit_breaker is None:
            self._sync_reliability_settings()
        return self.circuit_breaker

    def _telemetry_log_state(self, state) -> int | None:
        try:
            return log_state(state)
        except Exception as exc:
            logger.debug(f"[TELEMETRY] log_state skipped: {exc}")
            return None

    def _telemetry_log_action(self, action: str, target: str = "", params: dict | None = None) -> int | None:
        self._last_bot_action_ts = time.time()
        try:
            return log_action(
                action,
                target=target,
                params=params or {},
                state_id=getattr(self, "current_state_id", None),
            )
        except Exception as exc:
            logger.debug(f"[TELEMETRY] log_action skipped: {exc}")
            return None

    def _refresh_ollama_availability(self, force: bool = False) -> bool:
        now = time.time()
        if not force and (now - float(getattr(self, "_ollama_tags_checked_at", 0.0) or 0.0)) < 60.0:
            return float(getattr(self, "_ollama_offline_until", 0.0) or 0.0) <= now
        self._ollama_tags_checked_at = now
        pref = getattr(self, "vision_model", None) or "moondream"
        online, vis_model, installed = discover_installed_ollama_model(
            preferred=pref,
            prefer_vision=True,
            tags_url=OLLAMA_TAGS_URL,
            timeout=1.0,
        )
        if online:
            self._ollama_offline_until = 0.0
            if vis_model:
                self._resolved_vision_model = vis_model
            _, plan_model, _ = discover_installed_ollama_model(
                preferred=pref,
                prefer_vision=False,
                tags_url=OLLAMA_TAGS_URL,
                timeout=1.0,
            )
            if plan_model:
                self._resolved_planner_model = plan_model
            elif installed:
                self._resolved_planner_model = installed[0]
            return True
        return False

    def is_ollama_planner_enabled(self) -> bool:
        override = getattr(self, "use_ollama_planner", None)
        if override is not None:
            return bool(override)
        return bool(read_planner_config().get("use_ollama_planner", True))

    def select_planner_stage_order(
        self, game_state: Any, base_plan: list[str] | None = None
    ) -> tuple[list[str], dict | None]:
        """Orders stages via Ollama planner when enabled (no autonomy gating)."""
        plan = list(base_plan if base_plan is not None else self.get_task_execution_plan())
        if not self.is_ollama_planner_enabled():
            return plan, None
        legal = enumerate_legal_actions(game_state, self.brain)
        if not legal:
            return plan, None
        stage_map = {
            "builders": "buildings",
            "troops": "military",
            "research": "research",
            "world": "world",
        }
        now = time.time()
        offline_until = float(getattr(self, "_ollama_offline_until", 0.0) or 0.0)
        if offline_until > now and not self._refresh_ollama_availability(force=False):
            fb = select_fallback_action(legal, self.brain)
            fb_type = str((fb or {}).get("type") or "")
            if fb_type in stage_map and stage_map[fb_type] in plan:
                stg = stage_map[fb_type]
                plan = [s for s in plan if s != stg]
                insert_at = 1 if ("city_claims" in plan and plan[0] == "city_claims") else 0
                plan.insert(insert_at, stg)
            return plan, {
                "chosen": str((fb or {}).get("id") or ""),
                "chosen_type": fb_type,
                "chosen_target": str((fb or {}).get("target") or ""),
                "reason": "ollama_offline_cooldown",
                "confidence": 0.0,
                "fallback_used": True,
                "fallback_reason": "ollama_offline_cooldown",
            }

        resolved_model = getattr(self, "_resolved_planner_model", None)
        plan_kwargs: dict[str, Any] = {
            "legal_actions": legal,
            "state_id": getattr(self, "current_state_id", None),
        }
        if resolved_model:
            plan_kwargs["model"] = resolved_model
        decision = plan_next_action(
            game_state,
            self.brain,
            **plan_kwargs,
        )
        chosen_type = str(decision.get("chosen_type") or "")
        chosen_id = str(decision.get("chosen") or "")
        cfg = getattr(self, "_reliability_cfg", None) or read_reliability_config()
        low_thresh = float(cfg.get("planner_low_confidence_threshold", 0.65))
        fb_reason = str(decision.get("fallback_reason") or "")
        if fb_reason.startswith("ollama_offline:") or fb_reason.startswith("ollama_timeout:"):
            self._ollama_offline_until = time.time() + OLLAMA_OFFLINE_COOLDOWN_SECONDS
            if fb_reason.startswith("ollama_offline:"):
                self._last_ollama_conn_refused_at = time.time()
                ensure_ollama_running()
        conf_val = float(decision.get("confidence") or 0.0)
        if fb_reason.startswith("validation_failed:confidence_below_threshold") or (0.0 < conf_val < low_thresh):
            self._get_alert_manager().send_alert(
                "planner_low_confidence",
                "Planner Low-Confidence Decision",
                f"chosen={chosen_id}, confidence={conf_val:.2f} (< {low_thresh:.2f}), reason={decision.get('reason')}",
            )
        promoted_stages: list[str] = []
        if chosen_id.startswith("skill:"):
            sk = get_skill_by_id(chosen_id)
            if sk and isinstance(sk.get("steps"), list):
                for step in sk["steps"]:
                    st_type = "builders" if str(step).startswith("upgrade:") else (
                        "troops" if step in ("train", "heal", "collect") else (
                            "research" if step == "research" else ("world" if step in ("gather", "gnome_hunt") else "")
                        )
                    )
                    stg = stage_map.get(st_type)
                    if stg and stg in plan and stg not in promoted_stages:
                        promoted_stages.append(stg)
        elif chosen_type in stage_map and stage_map[chosen_type] in plan:
            promoted_stages.append(stage_map[chosen_type])

        if promoted_stages:
            reordered = [s for s in plan if s not in promoted_stages]
            insert_at = 1 if ("city_claims" in reordered and reordered[0] == "city_claims") else 0
            for idx_p, stg in enumerate(promoted_stages):
                reordered.insert(insert_at + idx_p, stg)
            plan = reordered
        if chosen_id == "gnome_hunt":
            self._planner_world_override = "gnome"
        elif chosen_id == "gather":
            self._planner_world_override = "resource"
        else:
            self._planner_world_override = None
        return plan, decision

    def _telemetry_log_outcome(
        self, action_id: int | None, verified: bool, seconds_to_result: float, notes: str = ""
    ) -> None:
        if action_id is None:
            return
        try:
            log_outcome(
                action_id,
                verified=bool(verified),
                seconds_to_result=round(max(0.0, float(seconds_to_result)), 3),
                notes=notes,
            )
        except Exception as exc:
            logger.debug(f"[TELEMETRY] log_outcome skipped: {exc}")

    def ensure_game_foreground(self) -> bool:
        wd = self._get_watchdog()
        dev = getattr(self, "device", None)
        if not wd._probe_device(dev):
            bs_ok, bs_reason = wd.ensure_bluestacks_running()
            if not bs_ok and bs_reason == "bluestacks_retry_limit_reached":
                now = time.time()
                limit_at = float(getattr(self, "_bs_retry_limit_at", 0.0) or 0.0)
                if limit_at <= 0.0:
                    self._bs_retry_limit_at = now
                elif (now - limit_at) >= 600.0:
                    logger.info("[WATCHDOG] 10m cooldown elapsed — resetting BlueStacks relaunch counter for 24/7 recovery.")
                    wd.bs_retry_count = 0
                    wd.next_bs_retry_at = 0.0
                    self._bs_retry_limit_at = 0.0
                    bs_ok, bs_reason = wd.ensure_bluestacks_running()
            if bs_ok:
                self._bs_retry_limit_at = 0.0
            if not bs_ok and bs_reason == "bluestacks_retry_limit_reached":
                logger.warning("[WATCHDOG] BlueStacks retry limit reached; waiting 10m before next relaunch cycle.")
                return False
            new_dev, adb_status = wd.reconnect_adb(current_device=dev)
            if new_dev is None:
                logger.warning(f"[WATCHDOG] ADB disconnected and reconnect failed ({adb_status}).")
                return False
            self.device = new_dev
        ok_fg, _ = wd.ensure_game_foreground(self.device)
        return ok_fg

    def capture_state(self) -> tuple[np.ndarray, list[tuple[str, str, int, int]]]:
        try:
            raw_png = self.device.screencap()
        except Exception as exc:
            logger.warning(f"[WATCHDOG] screencap failed ({exc}); attempting ADB reconnect...")
            new_dev, _ = self._get_watchdog().reconnect_adb(current_device=None)
            if new_dev is not None:
                self.device = new_dev
                raw_png = self.device.screencap()
            else:
                return None, []
        img_array = np.frombuffer(raw_png, np.uint8)
        screen = cv2.imdecode(img_array, cv2.IMREAD_COLOR)
        if screen is None:
            return None, []
        ocr_items = self.run_ocr(screen)
        self._last_ocr_items = ocr_items
        logged_out, out_detail = detect_logged_out_screen(ocr_items)
        if logged_out:
            logger.warning(f"[ALERT] Logged-out/disconnected game state detected: {out_detail}")
            self._get_alert_manager().send_alert(
                "logged_out",
                "Infinity Kingdom Logged Out",
                f"Detected on screen: {out_detail}",
            )
        return screen, ocr_items

    def run_ocr(self, screen: np.ndarray) -> list[tuple[str, str, int, int]]:
        result, _ = self.ocr(screen)
        items = []
        if result:
            for box, text, conf in result:
                raw = text.strip()
                conf_val = float(conf)
                # White countdown timers over bright green progress bars often score 0.42-0.64;
                # keep strict 0.65 threshold for all non-timer text to avoid OCR noise.
                is_timer_like = bool(re.search(r"\d{1,2}:\d{2}", raw))
                if conf_val >= 0.65 or (is_timer_like and conf_val >= 0.42):
                    xs = [pt[0] for pt in box]
                    ys = [pt[1] for pt in box]
                    cx = int(sum(xs) / 4)
                    cy = int(sum(ys) / 4)
                    clean = re.sub(r"[\d:]+", "", raw).strip()
                    items.append((clean, raw, cx, cy))
        return items

    @staticmethod
    def _resolve_template_path(template_path: str) -> str:
        if os.path.isabs(template_path):
            return template_path
        bundled = os.path.join(BUNDLE_DIR, template_path)
        if os.path.exists(bundled):
            return bundled
        return template_path

    def _get_template(self, template_path: str) -> np.ndarray | None:
        cache = getattr(self, "template_cache", None)
        if not isinstance(cache, dict):
            cache = {}
            self.template_cache = cache
        if template_path not in cache:
            resolved_path = self._resolve_template_path(template_path)
            tpl = None
            if os.path.exists(resolved_path):
                try:
                    raw = np.fromfile(resolved_path, dtype=np.uint8)
                    if getattr(raw, "size", 0) > 0:
                        tpl = cv2.imdecode(raw, cv2.IMREAD_COLOR)
                except OSError:
                    tpl = None
            if tpl is None:
                logger.warning(f"Missing template file: {resolved_path}")
                return None
            cache[template_path] = tpl
        return cache[template_path]

    def _invoke_tap_point(self, x: int, y: int, bypass_cap: bool = False) -> bool:
        if bypass_cap:
            try:
                res = self.tap_point(x, y, bypass_cap=True)
            except TypeError:
                res = self.tap_point(x, y)
        else:
            res = self.tap_point(x, y)
        return True if res is None else bool(res)

    def _invoke_tap(self, x: int, y: int, bypass_cap: bool = False) -> bool:
        if bypass_cap:
            try:
                res = self.tap(x, y, bypass_cap=True)
            except TypeError:
                res = self.tap(x, y)
        else:
            res = self.tap(x, y)
        return True if res is None else bool(res)

    def _invoke_tap_text_ocr(
        self,
        ocr_items: list[tuple[str, str, int, int]],
        target_words: list[str],
        region_key: str | None = None,
        bypass_cap: bool = False,
    ) -> bool:
        if bypass_cap:
            try:
                res = self.tap_text_ocr(ocr_items, target_words, region_key, bypass_cap=True)
            except TypeError:
                res = self.tap_text_ocr(ocr_items, target_words, region_key)
        else:
            res = self.tap_text_ocr(ocr_items, target_words, region_key)
        return bool(res)

    def tap_point(self, x: int, y: int, bypass_cap: bool = False) -> bool:
        check_human_takeover()
        guard = self._get_safety_guard()
        safe, block_reason = guard.check_tap_safe(
            getattr(self, "_last_ocr_items", None),
            x=x,
            y=y,
            screen_w=getattr(self, "screen_w", BASE_WIDTH),
            screen_h=getattr(self, "screen_h", BASE_HEIGHT),
        )
        if not safe:
            logger.warning(f"[SAFETY BLOCKED] Refused tap at ({x}, {y}) — hard no-gems rule ({block_reason}).")
            return False
        guard.human_delay(
            min_s=min(guard.delay_min, 0.25),
            max_s=min(guard.delay_max, 0.55),
        )
        check_human_takeover()
        rx = max(0, min(self.screen_w - 1, x + random.randint(-5, 5)))
        ry = max(0, min(self.screen_h - 1, y + random.randint(-5, 5)))
        record_bot_tap()
        self.device.shell(f"input tap {rx} {ry}")
        guard.record_action()
        return True

    def tap(self, x: int, y: int, bypass_cap: bool = False) -> bool:
        return self._invoke_tap_point(x, y, bypass_cap=bypass_cap)

    def swipe_down_list(self) -> None:
        check_human_takeover()
        x, y1 = self.scale_point(0.50, 0.74)
        _, y2 = self.scale_point(0.50, 0.32)
        record_bot_tap()
        self.device.shell(f"input swipe {x} {y1} {x} {y2} 400")
        time.sleep(1.2)

    def swipe_up_list(self) -> None:
        check_human_takeover()
        x, y1 = self.scale_point(0.50, 0.32)
        _, y2 = self.scale_point(0.50, 0.74)
        record_bot_tap()
        self.device.shell(f"input swipe {x} {y1} {x} {y2} 400")
        time.sleep(1.2)

    def swipe_research_tree_right(self) -> None:
        """Scrolls the Academy Research Tree horizontally to reveal deeper tech boxes."""
        check_human_takeover()
        x1, y = self.scale_point(0.78, 0.52)
        x2, _ = self.scale_point(0.26, 0.52)
        record_bot_tap()
        self.device.shell(f"input swipe {x1} {y} {x2} {y} 420")
        time.sleep(1.0)

    def swipe_research_tree_left(self) -> None:
        """Scrolls the Academy Research Tree back toward the left prerequisite boxes."""
        check_human_takeover()
        x1, y = self.scale_point(0.26, 0.52)
        x2, _ = self.scale_point(0.78, 0.52)
        record_bot_tap()
        self.device.shell(f"input swipe {x1} {y} {x2} {y} 420")
        time.sleep(1.0)

    def find_and_tap(
        self, screen: np.ndarray, template_path: str, threshold: float = 0.82
    ) -> bool:
        if screen is None or not hasattr(screen, "shape") or not callable(getattr(cv2, "matchTemplate", None)):
            return False
        candidates = CLOSE_BUTTON_TEMPLATES if template_path == "templates/close_btn.png" else (template_path,)
        for cand_path in candidates:
            template = self._get_template(cand_path)
            if template is None or not hasattr(template, "shape"):
                continue
            if screen.shape[0] < template.shape[0] or screen.shape[1] < template.shape[1]:
                logger.warning(f"Skipping {cand_path}: template larger than screen frame.")
                continue

            res = cv2.matchTemplate(screen, template, cv2.TM_CCOEFF_NORMED)
            _, max_val, _, max_loc = cv2.minMaxLoc(res)

            if max_val >= threshold:
                self.any_template_matched_this_cycle = True
                h, w = template.shape[:2]
                cx = max_loc[0] + w // 2
                cy = max_loc[1] + h // 2
                is_escape = template_path in self._ESCAPE_TEMPLATES or cand_path in self._ESCAPE_TEMPLATES
                if self._invoke_tap_point(cx, cy, bypass_cap=is_escape):
                    logger.info(f"Tapped {cand_path} at ({cx}, {cy}) [conf: {max_val:.2f}]")
                    return True
                logger.debug(f"[CAP SKIPPED] Did not tap {cand_path} at ({cx}, {cy}).")
                return False
        return False

    def find_all_matches(
        self, screen: np.ndarray, template_path: str, threshold: float = 0.82
    ) -> list[tuple[int, int]]:
        if (
            screen is None
            or not hasattr(screen, "shape")
            or not callable(getattr(cv2, "matchTemplate", None))
            or not callable(getattr(np, "where", None))
        ):
            return []
        candidates = CLOSE_BUTTON_TEMPLATES if template_path == "templates/close_btn.png" else (template_path,)
        for cand_path in candidates:
            template = self._get_template(cand_path)
            if template is None or not hasattr(template, "shape"):
                continue
            if screen.shape[0] < template.shape[0] or screen.shape[1] < template.shape[1]:
                logger.warning(f"Skipping {cand_path}: template larger than screen frame.")
                continue

            res = cv2.matchTemplate(screen, template, cv2.TM_CCOEFF_NORMED)
            loc = np.where(res >= threshold)
            h, w = template.shape[:2]

            points: list[tuple[int, int]] = []
            for pt in zip(*loc[::-1]):
                cx = pt[0] + w // 2
                cy = pt[1] + h // 2
                if not any(abs(cx - px) < 25 and abs(cy - py) < 25 for px, py in points):
                    points.append((cx, cy))

            if points:
                self.any_template_matched_this_cycle = True
                matched_map = getattr(self, "_cycle_matched_templates", None)
                if isinstance(matched_map, dict):
                    matched_map[cand_path] = list(points)
                points.sort(key=lambda p: p[1])
                return points
        return []

    def tap_any_close_button(self, screen: np.ndarray | None) -> bool:
        """Tries all known close [X] button templates (classic close_btn + blue ribbon banner)."""
        return self.find_and_tap(screen, "templates/close_btn.png")

    def has_any_close_button(self, screen: np.ndarray | None) -> bool:
        """Returns True if any known close [X] button template is detected on screen."""
        return len(self.find_all_matches(screen, "templates/close_btn.png")) > 0

    def tap_text_ocr(
        self,
        ocr_items: list[tuple[str, str, int, int]],
        target_words: list[str],
        region_key: str | None = None,
        bypass_cap: bool = False,
    ) -> bool:
        guard = self._get_safety_guard()
        safe_words, word_reason = guard.check_tap_safe(ocr_items, target_words=target_words)
        if not safe_words:
            logger.warning(f"[SAFETY BLOCKED] Refused OCR tap for {target_words} ({word_reason}).")
            return False
        self._last_ocr_items = ocr_items
        bounds = self.scale_region(region_key) if region_key else None
        patterns = [re.compile(rf"\b{re.escape(w)}\b", re.IGNORECASE) for w in target_words]
        wants_non_gem_upgrade = any(
            "upgrade" in str(w).lower() and "now" not in str(w).lower() for w in target_words
        )

        for clean, raw, cx, cy in ocr_items:
            if bounds:
                x1, x2, y1, y2 = bounds
                if not (x1 <= cx <= x2 and y1 <= cy <= y2):
                    continue
            if wants_non_gem_upgrade and re.search(
                r"\b(?:upgrade\s+now|speed\s*up\s+now|finish\s+now|instant\s+finish|complete\s+now|now|gems?|diamonds?)\b",
                f"{clean} {raw}",
                re.IGNORECASE,
            ):
                continue
            if any(pat.search(clean) for pat in patterns):
                if self._invoke_tap_point(cx, cy, bypass_cap=bypass_cap):
                    logger.info(f"[OCR TAP] '{raw}' (matched '{clean}') at ({cx}, {cy})")
                    return True
                return False
        return False

    def get_top_template_matches(
        self, screen: np.ndarray | None, top_n: int = 5
    ) -> list[tuple[str, float, int, int]]:
        """Scores all bundled templates against screen for debug diagnostics."""
        if screen is None:
            return []
        tpl_dir = os.path.join(BUNDLE_DIR, "templates")
        if not os.path.isdir(tpl_dir):
            return []
        scores: list[tuple[str, float, int, int]] = []
        for fname in sorted(os.listdir(tpl_dir)):
            if not fname.lower().endswith(".png"):
                continue
            rel_path = f"templates/{fname}"
            tpl = self._get_template(rel_path)
            if tpl is None or screen.shape[0] < tpl.shape[0] or screen.shape[1] < tpl.shape[1]:
                continue
            res = cv2.matchTemplate(screen, tpl, cv2.TM_CCOEFF_NORMED)
            _, max_val, _, max_loc = cv2.minMaxLoc(res)
            cx = int(max_loc[0] + tpl.shape[1] // 2)
            cy = int(max_loc[1] + tpl.shape[0] // 2)
            scores.append((fname, round(float(max_val), 3), cx, cy))
        scores.sort(key=lambda item: item[1], reverse=True)
        return scores[: max(1, int(top_n))]

    def save_debug_snapshot(
        self,
        screen: np.ndarray | None,
        ocr_items: list[tuple[str, str, int, int]] | None,
        reason: str,
        tap_point: tuple[int, int] | None = None,
        extra: dict | None = None,
    ) -> str | None:
        """Saves an annotated debug PNG + JSON metadata into debug_captures/ (auto-pruned)."""
        if screen is None:
            return None
        try:
            os.makedirs(DEBUG_DIR, exist_ok=True)
            safe_reason = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(reason or "snapshot")).strip("_")[:40] or "snapshot"
            stamp = time.strftime("%Y%m%d_%H%M%S")
            stem = f"{safe_reason}_{stamp}"
            png_path = os.path.join(DEBUG_DIR, f"{stem}.png")
            json_path = os.path.join(DEBUG_DIR, f"{stem}.json")

            annotated = screen.copy()
            for _, raw, cx, cy in (ocr_items or [])[:60]:
                cv2.circle(annotated, (int(cx), int(cy)), 4, (0, 220, 90), -1)
                cv2.putText(
                    annotated,
                    str(raw)[:26],
                    (max(4, int(cx) - 40), max(16, int(cy) - 8)),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.45,
                    (0, 255, 120),
                    1,
                    cv2.LINE_AA,
                )
            if tap_point is not None:
                tx, ty = int(tap_point[0]), int(tap_point[1])
                cv2.drawMarker(annotated, (tx, ty), (0, 0, 255), cv2.MARKER_CROSS, 26, 2)

            cv2.imwrite(png_path, annotated)
            payload = {
                "timestamp": stamp,
                "reason": safe_reason,
                "tap_point": list(tap_point) if tap_point else None,
                "top_templates": [
                    {"name": n, "conf": c, "x": x, "y": y}
                    for n, c, x, y in self.get_top_template_matches(screen, top_n=5)
                ],
                "ocr_items": [
                    {"clean": cl, "raw": rw, "x": int(cx), "y": int(cy)}
                    for cl, rw, cx, cy in (ocr_items or [])[:80]
                ],
                "extra": extra or {},
            }
            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)

            # Prune old captures beyond MAX_DEBUG_CAPTURES pairs
            pngs = sorted(
                (os.path.join(DEBUG_DIR, p) for p in os.listdir(DEBUG_DIR) if p.endswith(".png")),
                key=os.path.getmtime,
            )
            while len(pngs) > MAX_DEBUG_CAPTURES:
                old_png = pngs.pop(0)
                old_json = os.path.splitext(old_png)[0] + ".json"
                for victim in (old_png, old_json):
                    try:
                        if os.path.exists(victim):
                            os.remove(victim)
                    except OSError:
                        pass

            logger.info(f"[DEBUG] Saved snapshot: {os.path.basename(png_path)}")
            return png_path
        except Exception as exc:
            logger.debug(f"[DEBUG] Snapshot write skipped: {exc}")
            return None

    @staticmethod
    def _is_placeholder_text(val: object) -> bool:
        if val is None:
            return True
        s = str(val).strip()
        if not s or s.lower() in ("null", "none", "n/a", "short description", "text or null"):
            return True
        return bool(re.match(r"^<.*>$", s) or s.startswith("</"))

    def _sanitize_vision_response(self, parsed: dict | None) -> dict | None:
        if not isinstance(parsed, dict):
            return None
        screen_state = parsed.get("screen_state")
        clean_state = "" if self._is_placeholder_text(screen_state) else str(screen_state).strip()[:80]
        raw_action = str(parsed.get("action") or "").strip().lower()
        action = "tap" if raw_action == "tap" else "none"
        raw_btn = parsed.get("button_text")
        btn_text = None if self._is_placeholder_text(raw_btn) else str(raw_btn).strip()[:48]
        has_task_flag = isinstance(parsed.get("task_performing"), bool)

        rx, ry = parsed.get("x"), parsed.get("y")
        scaled_x = scaled_y = None
        if isinstance(rx, (int, float)) and isinstance(ry, (int, float)):
            if 0 <= float(rx) <= 960 and 0 <= float(ry) <= 540:
                scaled_x = int((float(rx) / 960.0) * self.screen_w)
                scaled_y = int((float(ry) / 540.0) * self.screen_h)

        if not btn_text and (scaled_x is None or scaled_y is None) and not (has_task_flag and clean_state):
            return None

        out: dict[str, Any] = {
            "screen_state": clean_state or "Unknown popup",
            "action": "tap" if (action == "tap" or btn_text or scaled_x is not None) else "none",
            "button_text": btn_text,
        }
        if has_task_flag:
            out["task_performing"] = bool(parsed["task_performing"])
        if scaled_x is not None and scaled_y is not None:
            out["scaled_x"] = scaled_x
            out["scaled_y"] = scaled_y
        return out

    def ask_ollama_vision(
        self, screen: np.ndarray, instruction: str, force: bool = False
    ) -> dict | None:
        """Queries local Ollama VLM on a 960x540 resized frame and scales coordinates back to 1920x1080."""
        if not getattr(self, "use_vision", True) or screen is None:
            return None
        now = time.time()
        offline_until = float(getattr(self, "_ollama_offline_until", 0.0) or 0.0)
        last_refused = float(getattr(self, "_last_ollama_conn_refused_at", 0.0) or 0.0)
        if (now - last_refused) < 25.0:
            return None
        if not force and offline_until > now:
            return None
        if not callable(getattr(cv2, "resize", None)) or not callable(getattr(cv2, "imencode", None)):
            return None

        small = cv2.resize(screen, (960, 540))
        ok, buf = cv2.imencode(".jpg", small, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
        if not ok:
            return None

        img_b64 = base64.b64encode(buf).decode("utf-8")
        prompt = (
            "You are inspecting a 960x540 screenshot of the mobile game Infinity Kingdom. "
            f"{instruction} "
            "CRITICAL SAFETY: NEVER suggest tapping 'Upgrade Now', yellow/gold gem buttons, gem icons, or spending gems on Castle or any popup. "
            'Return ONLY valid JSON with real values (do NOT copy placeholder words). '
            'Keys: "screen_state" (brief string), "action" ("tap" or "none"), '
            '"x" (integer 0-960 or null), "y" (integer 0-540 or null), "button_text" (exact visible label or null).'
        )

        model_name = getattr(self, "_resolved_vision_model", None) or getattr(self, "vision_model", "moondream")
        payload = json.dumps({
            "model": model_name,
            "prompt": prompt,
            "images": [img_b64],
            "stream": False,
            "format": "json",
        }).encode("utf-8")

        req = urllib.request.Request(
            OLLAMA_URL, data=payload, headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                self._ollama_offline_until = 0.0
                self._last_ollama_conn_refused_at = 0.0
                body = json.loads(resp.read().decode("utf-8"))
                raw_reply = body.get("response", "{}")
                match = re.search(r"\{.*\}", raw_reply, re.DOTALL)
                if not match:
                    return None
                parsed = json.loads(match.group(0))
                cleaned = self._sanitize_vision_response(parsed)
                if cleaned is None:
                    logger.debug(f"[VISION] Rejected placeholder/empty VLM reply: {raw_reply[:160]}")
                return cleaned
        except Exception as e:
            err_txt = str(e).lower()
            is_refused = (
                isinstance(e, ConnectionRefusedError)
                or "10061" in err_txt
                or "refused" in err_txt
            )
            self._ollama_offline_until = time.time() + OLLAMA_OFFLINE_COOLDOWN_SECONDS
            if is_refused:
                self._last_ollama_conn_refused_at = time.time()
                ensure_ollama_running()
            logger.warning(
                f"[VISION] Ollama request skipped/unavailable (cooldown {int(OLLAMA_OFFLINE_COOLDOWN_SECONDS)}s): {e}"
            )
            return None

    @staticmethod
    def _parse_timer_seconds(raw_text: str, allow_mmss: bool = False) -> int | None:
        if not raw_text:
            return None
        match = re.search(r"(?:(\d+)d\s+)?(\d{1,2}):(\d{2}):(\d{2})", raw_text, re.IGNORECASE)
        if match:
            days = int(match.group(1) or 0)
            h, m, s = int(match.group(2)), int(match.group(3)), int(match.group(4))
            if m >= 60 or s >= 60:
                return None
            total_sec = days * 86400 + h * 3600 + m * 60 + s
            if 1 <= total_sec <= 14 * 86400:
                return total_sec
            return None

        if allow_mmss:
            mmss = re.search(r"\b(\d{1,2}):(\d{2})\b", raw_text)
            if mmss:
                m, s = int(mmss.group(1)), int(mmss.group(2))
                if m < 60 and s < 60:
                    total_sec = m * 60 + s
                    if 1 <= total_sec < 3600:
                        return total_sec
        return None

    @staticmethod
    def _is_green_progress_pixel_bgr(b: int, g: int, r: int) -> bool:
        """True if BGR pixel matches Infinity Kingdom's vivid green progress line/bar."""
        if g < 100 or (g - r) < 25 or (g - b) < 25:
            return False
        cmax = max(r, g, b)
        cmin = min(r, g, b)
        return cmax > 0 and (cmax - cmin) * 100 >= cmax * 30

    @classmethod
    def has_green_progress_bar(
        cls,
        screen,
        cx: int,
        cy: int,
        screen_w: int = BASE_WIDTH,
        screen_h: int = BASE_HEIGHT,
    ) -> bool:
        """Detects a horizontal green progress line/bar behind or directly adjacent to (cx, cy).

        Rejects idle rows (cream/parchment/dark backgrounds), sky-blue Upgrade/Train/Research
        buttons, and small scattered green icons.
        """
        if screen is None:
            return False

        is_ndarray = hasattr(screen, "ndim") and getattr(screen, "ndim", 0) == 3
        if is_ndarray:
            h, w = int(screen.shape[0]), int(screen.shape[1])
        else:
            try:
                h = len(screen)
                w = len(screen[0]) if h > 0 else 0
            except TypeError:
                return False

        if h <= 0 or w <= 0:
            return False

        y1 = max(0, int(cy - 0.032 * h))
        y2 = min(h, int(cy + 0.038 * h) + 1)
        x1 = max(0, int(cx - 0.22 * w))
        x2 = min(w, int(cx + 0.16 * w))
        # Building portrait thumbnails sit in the far-left column (< 0.145 * w) and often
        # contain green grass/foliage (e.g. Castle/Lumber Mill); never let 'Time needed'
        # durations to the right borrow portrait foliage pixels as a progress bar.
        if cx >= int(0.16 * w):
            x1 = max(x1, int(0.145 * w))
        # Keep ROI left of far-right action button column when timer sits in the main bar area
        if cx < int(0.74 * w):
            x2 = min(x2, int(0.76 * w))
        if x2 <= x1 or y2 <= y1:
            return False

        min_bar_width = max(32, int(0.022 * w))

        if is_ndarray:
            roi = screen[y1:y2, x1:x2]
            b = roi[:, :, 0].astype(np.int16)
            g = roi[:, :, 1].astype(np.int16)
            r = roi[:, :, 2].astype(np.int16)
            cmax = np.maximum(np.maximum(r, g), b)
            cmin = np.minimum(np.minimum(r, g), b)
            mask = (g >= 100) & ((g - r) >= 25) & ((g - b) >= 25) & ((cmax - cmin) * 100 >= cmax * 30)
            row_counts = mask.sum(axis=1)
            if int((row_counts >= min_bar_width).sum()) >= 4:
                return True
            span_rows = 0
            for row in mask:
                xs = np.flatnonzero(row)
                if xs.size >= 18 and int(xs[-1] - xs[0]) >= min_bar_width:
                    span_rows += 1
                    if span_rows >= 4:
                        return True
            return False

        # Pure-Python fallback for lightweight list-based test frames
        solid_rows = 0
        span_rows = 0
        for yy in range(y1, y2):
            row_pixels = screen[yy]
            green_xs = []
            for xx in range(x1, x2):
                px = row_pixels[xx]
                if cls._is_green_progress_pixel_bgr(int(px[0]), int(px[1]), int(px[2])):
                    green_xs.append(xx)
            count = len(green_xs)
            if count >= min_bar_width:
                solid_rows += 1
                if solid_rows >= 4:
                    return True
            if count >= 18 and (green_xs[-1] - green_xs[0]) >= min_bar_width:
                span_rows += 1
                if span_rows >= 4:
                    return True
        return False

    _STATIC_COST_TIMER_RE = re.compile(
        r"\b(?:time\s*(?:needed|required)|needed\s*:|required\s*:)\b",
        re.IGNORECASE,
    )

    def _is_static_cost_timer_row(
        self,
        ocr_items: list[tuple[str, str, int, int]],
        raw_text: str,
        tx: int,
        ty: int,
    ) -> bool:
        """True when a duration belongs to a static 'Time needed: HH:MM:SS' upgrade cost label."""
        if raw_text and self._STATIC_COST_TIMER_RE.search(raw_text):
            return True
        y_tol = max(12, int(0.048 * self.screen_h))
        max_x = int(0.65 * self.screen_w)
        for clean, raw, cx, cy in ocr_items:
            if cx <= max_x and abs(cy - ty) <= y_tol:
                combined = f"{clean} {raw}".strip()
                if self._STATIC_COST_TIMER_RE.search(combined):
                    return True
        return False

    def _row_has_keyword(
        self,
        ocr_items: list[tuple[str, str, int, int]],
        row_y: int,
        pattern: re.Pattern,
        min_x_norm: float = 0.50,
        y_tol_norm: float = 0.065,
    ) -> bool:
        min_x = int(min_x_norm * self.screen_w)
        y_tol = int(y_tol_norm * self.screen_h)
        for clean, raw, cx, cy in ocr_items:
            if cx >= min_x and abs(cy - row_y) <= y_tol:
                if pattern.search(clean) or pattern.search(raw):
                    return True
        return False

    def extract_active_screen_timers(
        self,
        screen,
        ocr_items: list[tuple[str, str, int, int]],
        idle_button_points: list[tuple[int, int]] | None = None,
        idle_keywords: tuple[str, ...] = ("upgrade", "train", "research"),
    ) -> list[int]:
        """Returns ONLY active countdown timers shown on a green progress bar (or active Speed Up/Free/Help row).

        Explicitly ignores static cost durations ('Time needed: HH:MM:SS') displayed on idle rows.
        """
        active_pat = re.compile(r"\b(speed\s*up|free|help|upgrading|training|healing|researching)\b", re.IGNORECASE)
        idle_pat = re.compile(
            r"\b(" + "|".join(re.escape(k) for k in idle_keywords) + r")\b",
            re.IGNORECASE,
        )
        idle_btn_ys = [by for _, by in (idle_button_points or [])]
        y_btn_tol = int(0.055 * self.screen_h)

        timers: list[int] = []
        for _, raw, tx, ty in ocr_items:
            if not re.search(r"\d{1,2}:\d{2}", raw):
                continue
            if self._is_static_cost_timer_row(ocr_items, raw, tx, ty):
                continue
            has_green = self.has_green_progress_bar(screen, tx, ty, self.screen_w, self.screen_h)
            total_sec = self._parse_timer_seconds(raw, allow_mmss=has_green)
            if total_sec is None:
                continue

            has_idle_btn = any(abs(ty - by) <= y_btn_tol for by in idle_btn_ys) or self._row_has_keyword(
                ocr_items, ty, idle_pat, min_x_norm=0.55, y_tol_norm=0.055
            )
            has_active_cue = self._row_has_keyword(
                ocr_items, ty, active_pat, min_x_norm=0.52, y_tol_norm=0.070
            )
            if has_idle_btn and not has_active_cue:
                continue

            # Green progress line is the primary ground truth; active Speed Up/Free/Help row
            # without an idle action button acts as fallback when progress fill is near 0%.
            if has_green or (has_active_cue and not has_idle_btn):
                timers.append(total_sec)
        return timers

    def identify_building_for_timer(
        self,
        ocr_items: list[tuple[str, str, int, int]],
        timer_y: int,
        upgrade_btn_ys: list[int] | None = None,
    ) -> str | None:
        """Matches an active green-bar timer to the whitelisted building on the same row or directly above it."""
        x2 = int(0.58 * self.screen_w)
        above_tol = int(0.095 * self.screen_h)
        below_tol = int(0.055 * self.screen_h)
        idle_ys = upgrade_btn_ys or []
        idle_row_tol = int(0.045 * self.screen_h)
        candidates: list[tuple[float, str]] = []

        for clean, raw, cx, cy in ocr_items:
            if not (0 <= cx <= x2):
                continue
            dy = cy - timer_y  # negative means building label is above the green progress line
            if not (-above_tol <= dy <= below_tol):
                continue
            canonical = normalize_building_name(clean) or normalize_building_name(raw)
            if not canonical:
                continue
            # Never borrow a building name from a separate lower/upper row that has an idle Upgrade button
            if idle_ys and abs(dy) > int(0.038 * self.screen_h):
                if any(abs(cy - uy) <= idle_row_tol for uy in idle_ys):
                    continue
            # Slightly prefer building names directly above or aligned with the green bar
            penalty = abs(dy) if dy <= 18 else abs(dy) + 25
            candidates.append((penalty, canonical))

        if candidates:
            candidates.sort(key=lambda item: item[0])
            return candidates[0][1]
        return None

    def extract_row_timers(
        self,
        screen,
        ocr_items: list[tuple[str, str, int, int]],
        upgrade_buttons: list[tuple[int, int]] | None = None,
    ) -> tuple[dict[str, int], set[str]]:
        """Extracts ONLY currently upgrading building timers (green progress line) and reports idle buildings.

        Returns:
            (active_building_timers, idle_buildings_seen)
            - active_building_timers: {building_name: remaining_seconds} verified on a green progress bar
              (or Speed Up / Free / Help row with no Upgrade button).
            - idle_buildings_seen: whitelisted buildings observed on screen without an active green bar,
              so stale/false timers (e.g. Castle idle 'Time needed' duration) can be immediately cleared.
        """
        active_pat = re.compile(r"\b(speed\s*up|free|help|upgrading)\b", re.IGNORECASE)
        upgrade_pat = re.compile(r"\bupgrade\b", re.IGNORECASE)

        upgrade_ys: list[int] = [by for _, by in (upgrade_buttons or [])]
        for clean, raw, cx, cy in ocr_items:
            if cx >= int(0.58 * self.screen_w) and (upgrade_pat.search(clean) or upgrade_pat.search(raw)):
                if not any(abs(cy - uy) < 25 for uy in upgrade_ys):
                    upgrade_ys.append(cy)

        y_btn_tol = int(0.055 * self.screen_h)
        row_timers: dict[str, int] = {}
        static_cost_ys: list[int] = []

        for _, raw, tx, ty in ocr_items:
            if not re.search(r"\d{1,2}:\d{2}", raw):
                continue
            if self._is_static_cost_timer_row(ocr_items, raw, tx, ty):
                static_cost_ys.append(ty)
                continue
            has_green = self.has_green_progress_bar(screen, tx, ty, self.screen_w, self.screen_h)
            total_sec = self._parse_timer_seconds(raw, allow_mmss=has_green)
            if total_sec is None:
                continue

            has_upgrade_btn = any(abs(ty - uy) <= y_btn_tol for uy in upgrade_ys)
            has_active_cue = self._row_has_keyword(
                ocr_items, ty, active_pat, min_x_norm=0.52, y_tol_norm=0.070
            )
            if has_upgrade_btn and not has_active_cue:
                continue

            # Reject static upgrade duration costs on idle rows (no green line + Upgrade button)
            if not has_green and not (has_active_cue and not has_upgrade_btn):
                continue

            b_name = self.identify_building_for_timer(ocr_items, ty, upgrade_btn_ys=upgrade_ys)
            if b_name:
                prev = row_timers.get(b_name)
                if prev is None or total_sec < prev:
                    row_timers[b_name] = total_sec

        # Collect whitelisted buildings confirmed idle (seen with Upgrade button, Time needed, or no active bar)
        idle_buildings: set[str] = set()
        for uy in upgrade_ys:
            b_idle = self.identify_building_for_button(ocr_items, uy)
            if b_idle and b_idle not in row_timers:
                idle_buildings.add(b_idle)

        for sy in static_cost_ys:
            b_idle = self.identify_building_for_button(ocr_items, sy)
            if b_idle and b_idle not in row_timers:
                idle_buildings.add(b_idle)

        x1_col, x2_col, _, _ = self.scale_region("building_name_col")
        for clean, raw, cx, cy in ocr_items:
            if x1_col <= cx <= x2_col:
                canonical = normalize_building_name(clean) or normalize_building_name(raw)
                if canonical and canonical not in row_timers:
                    if any(abs(cy - uy) <= y_btn_tol for uy in upgrade_ys) or any(
                        abs(cy - sy) <= y_btn_tol for sy in static_cost_ys
                    ):
                        idle_buildings.add(canonical)
                        continue
                    # Only mark idle if we have a valid frame and this building's row has NO green progress bar
                    if screen is not None and not self.has_green_progress_bar(
                        screen, int(0.50 * self.screen_w), cy + int(0.025 * self.screen_h), self.screen_w, self.screen_h
                    ):
                        idle_buildings.add(canonical)

        return row_timers, idle_buildings

    def _is_gold_gem_button_region(
        self,
        screen: Any,
        cx: int,
        cy: int,
        ocr_items: list[tuple[str, str, int, int]] | None = None,
    ) -> bool:
        """Returns True if (cx, cy) appears to be a yellow 'Upgrade Now' gem button (never tap)."""
        sw = int(getattr(self, "screen_w", BASE_WIDTH) or BASE_WIDTH)
        sh = int(getattr(self, "screen_h", BASE_HEIGHT) or BASE_HEIGHT)
        if int(cx) < int(0.78 * sw):
            return True

        if ocr_items:
            x_tol = int(0.075 * sw)
            y_tol = int(0.055 * sh)
            for clean, raw, ox, oy in ocr_items:
                if abs(int(ox) - int(cx)) <= x_tol and abs(int(oy) - int(cy)) <= y_tol:
                    if re.search(
                        r"\b(?:upgrade\s+now|speed\s*up\s+now|finish\s+now|instant\s+finish|complete\s+now|gems?|diamonds?)\b",
                        f"{clean} {raw}",
                        re.IGNORECASE,
                    ):
                        return True

        if screen is not None:
            dx = max(8, int(0.020 * sw))
            dy = max(6, int(0.016 * sh))
            if hasattr(screen, "shape") and hasattr(screen, "__getitem__"):
                try:
                    fh, fw = int(screen.shape[0]), int(screen.shape[1])
                    x1 = max(0, min(fw - 1, int(cx) - dx))
                    x2 = max(x1 + 1, min(fw, int(cx) + dx + 1))
                    y1 = max(0, min(fh - 1, int(cy) - dy))
                    y2 = max(y1 + 1, min(fh, int(cy) + dy + 1))
                    roi = screen[y1:y2, x1:x2]
                    if hasattr(roi, "ndim") and roi.ndim >= 3 and roi.shape[2] >= 3 and roi.size > 0:
                        b = roi[:, :, 0]
                        g = roi[:, :, 1]
                        r = roi[:, :, 2]
                        gold_mask = (r >= 150) & (g >= 120) & ((r.astype("int16") - b.astype("int16")) >= 45)
                        if float(gold_mask.mean()) >= 0.20:
                            return True
                except Exception:
                    pass
            elif isinstance(screen, list) and screen and isinstance(screen[0], list):
                fh = len(screen)
                fw = len(screen[0])
                x1 = max(0, min(fw - 1, int(cx) - dx))
                x2 = max(x1 + 1, min(fw, int(cx) + dx + 1))
                y1 = max(0, min(fh - 1, int(cy) - dy))
                y2 = max(y1 + 1, min(fh, int(cy) + dy + 1))
                total = 0
                gold_cnt = 0
                for row_px in screen[y1:y2]:
                    for px in row_px[x1:x2]:
                        total += 1
                        b, g, r = int(px[0]), int(px[1]), int(px[2])
                        if r >= 150 and g >= 120 and (r - b) >= 45:
                            gold_cnt += 1
                if total > 0 and (gold_cnt / total) >= 0.20:
                    return True

        return False

    def find_building_upgrade_buttons(
        self,
        screen,
        ocr_items: list[tuple[str, str, int, int]],
    ) -> list[tuple[int, int]]:
        """Locates right-column blue 'Upgrade' buttons via template matching with OCR fallback.

        Strictly excludes yellow 'Upgrade Now' gem buttons via column position (<0.78w),
        OCR text checks, and gold-button pixel detection.
        """
        raw_matches: list[tuple[int, int]] = list(self.find_all_matches(screen, "templates/upgrade_btn.png") or [])
        btns: list[tuple[int, int]] = [
            (int(cx), int(cy))
            for cx, cy in raw_matches
            if not self._is_gold_gem_button_region(screen, int(cx), int(cy), ocr_items)
        ]
        min_x = int(0.78 * self.screen_w)
        min_y = int(0.10 * self.screen_h)
        y_dedupe_tol = max(25, int(0.045 * self.screen_h))

        for clean, raw, cx, cy in ocr_items:
            if cx < min_x or cy < min_y:
                continue
            raw_str = str(raw or "").strip()
            clean_str = str(clean or "").strip()
            if re.search(r"\bnow\b|\bgem|\d", raw_str, re.IGNORECASE):
                continue
            word_only = re.sub(r"[^a-zA-Z\s]", "", raw_str or clean_str).strip()
            if not re.fullmatch(r"upgrade", word_only, re.IGNORECASE):
                continue
            if self._is_gold_gem_button_region(screen, int(cx), int(cy), ocr_items):
                continue
            if not any(abs(cy - by) <= y_dedupe_tol for _, by in btns):
                btns.append((int(cx), int(cy)))

        btns.sort(key=lambda pt: pt[1])
        return btns

    def _has_other_buildings_on_screen(
        self,
        ocr_items: list[tuple[str, str, int, int]],
        exclude_name: str = "Castle",
    ) -> bool:
        """True if OCR detects any building row label other than `exclude_name`."""
        x1, x2, _, _ = self.scale_region("building_name_col")
        min_y = int(0.10 * self.screen_h)
        for clean, raw, cx, cy in ocr_items:
            if x1 <= cx <= x2 and cy >= min_y:
                name = (
                    normalize_building_name(clean)
                    or normalize_building_name(raw)
                    or normalize_extra_building_name(clean)
                    or normalize_extra_building_name(raw)
                )
                if name and name != exclude_name:
                    return True
        return False

    @staticmethod
    def order_building_upgrade_candidates(
        candidates: list[tuple[int, int, str, float]],
    ) -> tuple[list[tuple[int, int, str, float]], list[tuple[int, int, str, float]]]:
        """Separates Castle (top row) from lower buildings sorted strictly top-to-bottom (Line 2 -> bottom)."""
        non_castle = [c for c in candidates if c[2] != "Castle"]
        castle_only = [c for c in candidates if c[2] == "Castle"]
        non_castle.sort(key=lambda item: (item[1], -item[3], item[0]))
        castle_only.sort(key=lambda item: (item[1], item[0]))
        return non_castle, castle_only

    def identify_building_for_button(
        self,
        ocr_items: list[tuple[str, str, int, int]],
        btn_y: int,
        include_extra: bool = False,
    ) -> str | None:
        x1, x2, _, _ = self.scale_region("building_name_col")
        y_tol = int(0.078 * self.screen_h)
        candidates = []

        for clean, raw, cx, cy in ocr_items:
            if x1 <= cx <= x2 and abs(cy - btn_y) < y_tol:
                canonical = normalize_building_name(clean) or normalize_building_name(raw)
                if not canonical and include_extra:
                    canonical = normalize_extra_building_name(clean) or normalize_extra_building_name(raw)
                if canonical:
                    candidates.append((abs(cy - btn_y), canonical))

        if candidates:
            candidates.sort(key=lambda item: item[0])
            return candidates[0][1]
        return None

    def extract_prereq_deltas(
        self,
        popup_ocr: list[tuple[str, str, int, int]],
        blocked_building: str,
        boosted_this_cycle: set[str],
    ) -> tuple[dict[str, float], list[str]]:
        x1, x2, y1, y2 = self.scale_region("popup_prereq_box")
        prereqs: list[str] = []
        building_deltas: dict[str, float] = {}

        for clean, _, cx, cy in popup_ocr:
            if x1 <= cx <= x2 and y1 <= cy <= y2:
                canonical = normalize_building_name(clean)
                if canonical and canonical != blocked_building:
                    if canonical not in prereqs:
                        prereqs.append(canonical)
                    if canonical not in boosted_this_cycle:
                        building_deltas[canonical] = 2.5
                        boosted_this_cycle.add(canonical)
                        logger.info(
                            f"[LEARNED] '{blocked_building}' requires '{canonical}' -> "
                            f"Boosting '{canonical}' priority by +2.5"
                        )
        return building_deltas, prereqs

    def _evaluate_upgrade_tap(
        self,
        before_screen: np.ndarray,
        before_ocr: list[tuple[str, str, int, int]],
        before_btns: list[tuple[int, int]],
        target_y: int,
    ) -> tuple[str, np.ndarray, list[tuple[str, str, int, int]]]:
        after_screen, after_ocr = self.capture_state()
        after_btns = self.find_building_upgrade_buttons(after_screen, after_ocr)

        has_condition_text = any(
            re.search(r"\b(condition|prerequisite|requires)\b", clean, re.IGNORECASE)
            for clean, _, _, _ in after_ocr
        )
        if has_condition_text:
            logger.info("[EVAL] Outcome='blocked_popup' (signal=condition_text)")
            return "blocked_popup", after_screen, after_ocr

        # Check verified upgrade signals (new HH:MM:SS active timer or disappeared Upgrade button)
        # BEFORE treating a close button as a busy/resource popup.
        before_active_timers = self.extract_active_screen_timers(
            before_screen, before_ocr, idle_button_points=before_btns
        )
        after_active_timers = self.extract_active_screen_timers(
            after_screen, after_ocr, idle_button_points=after_btns
        )
        new_timer_appeared = len(after_active_timers) > len(before_active_timers)

        y_tol = int(0.04 * self.screen_h)
        row_btn_still_there = any(abs(by - target_y) < y_tol for _, by in after_btns)
        btn_disappeared = (len(after_btns) < len(before_btns)) and not row_btn_still_there

        if new_timer_appeared or btn_disappeared:
            signal = "new_active_timer" if new_timer_appeared else "upgrade_btn_disappeared"
            logger.info(
                f"[EVAL] Outcome='verified' (signal={signal}; new_timer={new_timer_appeared}, btn_gone={btn_disappeared})"
            )
            return "verified", after_screen, after_ocr

        has_close_btn = len(self.find_all_matches(after_screen, "templates/close_btn.png")) > 0
        px1, px2, py1, py2 = self.scale_region("popup_modal")
        has_busy_or_res_text = any(
            px1 <= cx <= px2
            and py1 <= cy <= py2
            and re.search(
                r"\b(speed\s*up|insufficient|builders?|gems?|replenish|hire|busy|queue)\b",
                f"{clean} {raw}",
                re.IGNORECASE,
            )
            for clean, raw, cx, cy in after_ocr
        )

        if has_close_btn or has_busy_or_res_text:
            signal = "close_btn" if has_close_btn else "popup_busy_or_resources_text"
            logger.info(
                f"[EVAL] Outcome='busy_or_resources' (signal={signal}; close_btn={has_close_btn}, popup_busy_text={has_busy_or_res_text})"
            )
            return "busy_or_resources", after_screen, after_ocr

        logger.info("[EVAL] Outcome='no_effect' (signal=none)")
        return "no_effect", after_screen, after_ocr

    @staticmethod
    def _ocr_screen_signature(ocr_items: list[tuple[str, str, int, int]]) -> str:
        """Builds a stable compact OCR fingerprint for a popup/screen so Vision memory can recall it."""
        tokens: list[str] = []
        for clean, _, _, _ in ocr_items:
            word = re.sub(r"[^a-zA-Z\s]", "", clean).strip().lower()
            if len(word) >= 3 and word not in tokens:
                tokens.append(word)
            if len(tokens) >= 6:
                break
        return " | ".join(tokens)[:80]

    def _try_vision_memory(self, ocr_items: list[tuple[str, str, int, int]]) -> str | None:
        """Recalls a previously learned Vision recovery action; returns matched key if tapped."""
        v_mem = (self.brain or {}).get("vision_memory", {})
        if not isinstance(v_mem, dict) or not v_mem:
            return None
        sig = self._ocr_screen_signature(ocr_items)
        entry = v_mem.get(sig) if sig else None
        if not isinstance(entry, dict):
            for cand_key, candidate in v_mem.items():
                if not isinstance(candidate, dict):
                    continue
                btn_txt = candidate.get("button_text")
                if btn_txt and self.tap_text_ocr(ocr_items, [str(btn_txt)]):
                    self.brain = save_brain(
                        vision_memory_update={cand_key: candidate},
                        telemetry_deltas={"vision_recalls": 1},
                    )
                    logger.info(f"[VISION BRAIN] Recalled learned button '{btn_txt}' from vision_memory.")
                    return cand_key
            return None

        btn_txt = entry.get("button_text")
        if btn_txt and self.tap_text_ocr(ocr_items, [str(btn_txt)]):
            self.brain = save_brain(
                vision_memory_update={sig: entry},
                telemetry_deltas={"vision_recalls": 1},
            )
            logger.info(f"[VISION BRAIN] Recalled '{btn_txt}' for screen '{sig}'.")
            return sig
        sx, sy = entry.get("x"), entry.get("y")
        if isinstance(sx, (int, float)) and isinstance(sy, (int, float)):
            ix, iy = int(sx), int(sy)
            if 0 <= ix < self.screen_w and 0 <= iy < self.screen_h:
                self.tap_point(ix, iy)
                self.brain = save_brain(
                    vision_memory_update={sig: entry},
                    telemetry_deltas={"vision_recalls": 1},
                )
                logger.info(f"[VISION BRAIN] Recalled tap ({ix}, {iy}) for screen '{sig}'.")
                return sig
        return None

    def _remember_vision_recovery(
        self, ocr_items: list[tuple[str, str, int, int]], vision: dict
    ) -> None:
        """Persists a successful Ollama Vision recovery into agent_brain.json['vision_memory']."""
        sig = self._ocr_screen_signature(ocr_items) or str(vision.get("screen_state") or "").strip().lower()
        if not sig:
            return
        entry = {
            "screen_state": str(vision.get("screen_state") or sig)[:80],
            "button_text": str(vision.get("button_text")).strip()[:48] if vision.get("button_text") else None,
            "x": vision.get("scaled_x"),
            "y": vision.get("scaled_y"),
        }
        if entry["button_text"] or (entry["x"] is not None and entry["y"] is not None):
            self.brain = save_brain(vision_memory_update={sig: entry})
            if entry["button_text"]:
                log_learned(
                    f"[LEARNED] Remembered button '{entry['button_text']}' for this popup.",
                    logger_obj=logger,
                )
            else:
                log_learned(
                    f"[LEARNED] Remembered tap for popup '{sig}'.",
                    logger_obj=logger,
                )

    def _capture_first_seen_screen(
        self,
        screen: np.ndarray,
        screen_name: str,
        ocr_items: list[tuple[str, str, int, int]] | None = None,
    ) -> bool:
        """Saves a compressed screenshot the first time a screen name/type is seen."""
        try:
            clean = str(screen_name or "").strip().lower()
            if not clean or clean == "unknown":
                return False
            if mark_first_seen("screen", clean):
                capture_event_photo_async(
                    screen,
                    reason="new-screen",
                    label=clean,
                    kind="screen",
                    note=f"First time seeing screen '{clean}'",
                    source="bot",
                    ocr_items=ocr_items,
                    save_crop=False,
                )
                log_learned("[LEARNED] New screen seen, photo saved.", logger_obj=logger)
                return True
        except Exception as exc:
            logger.debug(f"[PHOTOS] First-seen screen capture skipped: {exc}")
        return False

    def _capture_first_seen_building(
        self,
        screen: np.ndarray,
        building_name: str,
        tap_point: tuple[int, int] | None = None,
        ocr_items: list[tuple[str, str, int, int]] | None = None,
    ) -> bool:
        """Saves a compressed screenshot + crop the first time a building name is seen."""
        try:
            clean = str(building_name or "").strip()
            if not clean:
                return False
            if mark_first_seen("building", clean):
                capture_learned_knowledge_async(
                    screen,
                    label=clean,
                    kind="building",
                    reason="learned-building",
                    note=f"First time seeing building '{clean}'",
                    source="bot",
                    tap_point=tap_point,
                    ocr_items=ocr_items,
                    save_crop=True,
                    use_vision=False,
                )
                return True
        except Exception as exc:
            logger.debug(f"[PHOTOS] First-seen building capture skipped: {exc}")
        return False

    def is_on_city_screen(
        self, screen: Any, ocr_items: list[tuple[str, str, int, int]] | None = None
    ) -> bool:
        """Returns True if HUD templates confirm City view and no blocking popup/modal OCR is visible."""
        if screen is None:
            return False
        for clean, raw, _, _ in (ocr_items or []):
            combined = f"{clean} {raw}".strip()
            if combined and self._NON_CITY_OCR_BLOCKLIST.search(combined):
                return False
        for tpl_chk in self._CITY_HUD_TEMPLATES:
            if self.find_all_matches(screen, tpl_chk):
                return True
        return False

    def _probe_screen_hud_templates(self, screen: Any) -> bool:
        """Probes persistent HUD & escape templates so normal City idle never registers as template-miss."""
        if screen is None or getattr(self, "any_template_matched_this_cycle", False):
            return bool(getattr(self, "any_template_matched_this_cycle", False))
        for tpl_chk in self._CITY_HUD_TEMPLATES + ("templates/close_btn.png", "templates/back_arrow.png", "templates/city_btn.png"):
            if self.find_all_matches(screen, tpl_chk):
                return True
        return False

    def _frames_unchanged(
        self,
        img_a: Any,
        img_b: Any,
        ocr_a: list[tuple[str, str, int, int]] | None = None,
        ocr_b: list[tuple[str, str, int, int]] | None = None,
    ) -> bool:
        """Detects unchanged/frozen screens cleanly on both real numpy frames and test stubs."""
        nd_type = getattr(np, "ndarray", None)
        both_nd = (
            isinstance(nd_type, type)
            and isinstance(img_a, nd_type)
            and isinstance(img_b, nd_type)
        )
        if both_nd:
            try:
                if getattr(img_a, "shape", None) != getattr(img_b, "shape", None):
                    return False
                if callable(getattr(cv2, "absdiff", None)):
                    diff = cv2.absdiff(img_a, img_b)
                    mean_diff = float(diff.mean())
                    if mean_diff <= 1.2:
                        return (ocr_a == ocr_b) if (ocr_a or ocr_b) else True
                    return False
            except Exception:
                pass
        if img_a is None and img_b is None:
            return bool(ocr_a) and ocr_a == ocr_b
        if ocr_a is not None and ocr_b is not None and ocr_a == ocr_b and ocr_a:
            return getattr(img_a, "shape", None) == getattr(img_b, "shape", None)
        return False

    @staticmethod
    def _is_back_arrow_screen_ocr(ocr_items: list[tuple[str, str, int, int]] | None) -> bool:
        """True for full-screen menus using the top-left '<' back arrow (e.g. Mission / Alliance Missions)."""
        for clean, raw, _, _ in (ocr_items or []):
            if re.search(
                r"\b(?:mission|alliance\s*missions|growth\s*mission|building\s*management|level\s*\d+\s*alliance\s*gift)\b",
                f"{clean} {raw}",
                re.IGNORECASE,
            ):
                return True
        return False

    def _exit_overlay_to_city(self) -> None:
        """Closes any open overlay menu (Gifts/Missions/Summon/etc.) back toward City view."""
        exit_screen, exit_ocr = self.capture_state()
        if exit_screen is None:
            if not self.find_and_tap(exit_screen, "templates/close_btn.png"):
                if not self.find_and_tap(exit_screen, "templates/back_arrow.png"):
                    self.find_and_tap(exit_screen, "templates/city_btn.png")
            time.sleep(0.7)
            return

        for attempt in range(3):
            if self._check_on_city_screen(exit_screen, exit_ocr):
                return

            prefer_back = self._is_back_arrow_screen_ocr(exit_ocr)
            order = (
                ("templates/back_arrow.png", "templates/close_btn.png", "templates/city_btn.png")
                if prefer_back
                else ("templates/close_btn.png", "templates/back_arrow.png", "templates/city_btn.png")
            )
            moved = False
            for tpl_path in order:
                if self.find_and_tap(exit_screen, tpl_path):
                    time.sleep(0.7)
                    after_s, after_o = self.capture_state()
                    if self._check_on_city_screen(after_s, after_o):
                        return
                    if not self._frames_unchanged(exit_screen, after_s, exit_ocr, after_o):
                        exit_screen, exit_ocr = after_s, after_o
                        moved = True
                        break
            if moved:
                continue

            dev = getattr(self, "device", None)
            if dev is not None:
                try:
                    record_bot_tap()
                    dev.shell("input keyevent 4")
                    time.sleep(0.8)
                    after_s, after_o = self.capture_state()
                    if any(re.search(r"\b(exit|quit)\b", f"{cl} {rw}", re.IGNORECASE) for cl, rw, _, _ in (after_o or [])):
                        self._invoke_tap_text_ocr(after_o or [], ["Cancel"], bypass_cap=True)
                        time.sleep(0.6)
                    elif self._check_on_city_screen(after_s, after_o):
                        return
                    elif not self._frames_unchanged(exit_screen, after_s, exit_ocr, after_o):
                        exit_screen, exit_ocr = after_s, after_o
                        continue
                except Exception as exc:
                    logger.debug(f"[OVERLAY EXIT] KEYCODE_BACK skipped (attempt {attempt + 1}): {exc}")
            break

    def mark_step_progress(self, page_sig: str | None = None, *, now: float | None = None) -> None:
        """Records verified progress so the 60s Ollama page-inactivity watchdog resets cleanly."""
        cur_now = float(now if now is not None else time.monotonic())
        self._last_task_progress_at = cur_now
        if page_sig is not None:
            self._active_page_sig = page_sig
            self._page_entered_at = cur_now

    def _compute_page_watchdog_sig(
        self, screen: Any, ocr_items: list[tuple[str, str, int, int]] | None, step_name: str = ""
    ) -> str:
        ocr_sig = self._ocr_screen_signature(ocr_items or [])
        if ocr_sig:
            return f"{step_name}:{ocr_sig}" if step_name else ocr_sig
        if screen is not None and self._check_on_city_screen(screen, ocr_items):
            return f"{step_name}:home" if step_name else "home"
        return step_name or "unknown"

    def _return_to_home_screen(
        self,
        screen: Any = None,
        ocr_items: list[tuple[str, str, int, int]] | None = None,
        vision: dict[str, Any] | None = None,
    ) -> bool:
        """Navigates out of any stalled overlay/sub-page cleanly back to the City home screen."""
        if isinstance(vision, dict):
            btn_txt = vision.get("button_text")
            if btn_txt and self._invoke_tap_text_ocr(ocr_items or [], [str(btn_txt)], bypass_cap=True):
                time.sleep(0.9)
            elif vision.get("action") == "tap" and "scaled_x" in vision and "scaled_y" in vision:
                sx, sy = int(vision["scaled_x"]), int(vision["scaled_y"])
                if 0 <= sx < self.screen_w and 0 <= sy < self.screen_h:
                    self._invoke_tap_point(sx, sy, bypass_cap=True)
                    time.sleep(0.9)

        cur_s, cur_o = self.capture_state()
        if self._check_on_city_screen(cur_s, cur_o):
            return True

        self._exit_overlay_to_city()
        cur_s, cur_o = self.capture_state()
        if self._check_on_city_screen(cur_s, cur_o):
            return True

        if bool(self.recover_to_city()):
            return True

        cur_s, cur_o = self.capture_state()
        if cur_s is not None and not self._check_on_city_screen(cur_s, cur_o):
            return bool(self._recover_from_freeze(cur_s, cur_o))
        return False

    def verify_page_progress_or_return_home(
        self,
        screen: Any = None,
        ocr_items: list[tuple[str, str, int, int]] | None = None,
        *,
        step_name: str = "",
        now: float | None = None,
        allow_on_city_sleep: bool = False,
    ) -> bool:
        """
        Verifies via Ollama Vision whenever the bot has remained on a page/step for >= 60s
        without performing an active task. Returns True if healthy/active, or returns False
        after returning the game to the City home screen.
        """
        cur_now = float(now if now is not None else time.monotonic())
        if getattr(self, "_last_task_progress_at", None) is None:
            self._last_task_progress_at = cur_now
        if getattr(self, "_page_entered_at", None) is None:
            self._page_entered_at = cur_now

        sig = self._compute_page_watchdog_sig(screen, ocr_items, step_name=step_name)
        if sig != getattr(self, "_active_page_sig", None):
            self._active_page_sig = sig
            self._page_entered_at = cur_now

        idle_elapsed = cur_now - float(self._last_task_progress_at)
        if idle_elapsed < PAGE_STALL_TIMEOUT_SECONDS:
            return True

        if screen is None and ocr_items is None:
            screen, ocr_items = self.capture_state()
        on_city = self._check_on_city_screen(screen, ocr_items)
        if allow_on_city_sleep and on_city:
            self.mark_step_progress(page_sig="home", now=cur_now)
            return True

        try:
            self._refresh_ollama_availability(force=False)
        except Exception:
            pass

        vision = self.ask_ollama_vision(
            screen,
            f"The bot has been on step '{step_name or sig}' for {int(idle_elapsed)} seconds without finishing a task. "
            "Verify whether the game is sleeping, frozen, or idle on this page with no task performing "
            "(set task_performing=false), or actively performing a valid task (set task_performing=true). "
            "Also suggest any safe back arrow, X close button, or City icon to return to the home screen.",
            force=True,
        )

        if isinstance(vision, dict) and vision.get("task_performing") is True and vision.get("action") == "none":
            logger.info(
                f"[OLLAMA WATCHDOG] Verified task is actively performing on '{vision.get('screen_state')}' — continuing."
            )
            self.mark_step_progress(page_sig=sig, now=cur_now)
            return True

        logger.warning(
            f"[OLLAMA WATCHDOG] No active task performing on '{step_name or sig}' for {int(idle_elapsed)}s — returning to City home screen."
        )
        diary(f"60s page inactivity on '{step_name or sig}' — returned to home screen")
        self._return_to_home_screen(screen=screen, ocr_items=ocr_items, vision=vision)
        self.mark_step_progress(page_sig="home", now=cur_now)
        return False

    def _filter_safe_city_claim_ocr(
        self, ocr_items: list[tuple[str, str, int, int]] | None
    ) -> list[tuple[str, str, int, int]]:
        """Filters out 'Repair Help' and corner chat/profile badges before City Help/Claim/Free OCR taps."""
        safe: list[tuple[str, str, int, int]] = []
        sw = int(getattr(self, "screen_w", BASE_WIDTH) or BASE_WIDTH)
        sh = int(getattr(self, "screen_h", BASE_HEIGHT) or BASE_HEIGHT)
        x_min, x_max = int(0.08 * sw), int(0.92 * sw)
        y_min, y_max = int(0.14 * sh), int(0.88 * sh)
        for clean, raw, cx, cy in (ocr_items or []):
            combined = f"{clean} {raw}".lower()
            if "repair" in combined:
                continue
            if not (x_min <= int(cx) <= x_max and y_min <= int(cy) <= y_max):
                continue
            safe.append((clean, raw, cx, cy))
        return safe

    def _restart_frozen_game(self, reason: str = "game_freeze") -> bool:
        """Force-stops and relaunches Infinity Kingdom when stuck/frozen on the same screen."""
        logger.warning(f"[FREEZE RECOVERY] Restarting {GAME_PACKAGE} ({reason})...")
        diary(f"Game freeze detected ({reason}) — restarting Infinity Kingdom")
        dev = getattr(self, "device", None)
        if dev is not None:
            try:
                dev.shell(f"am force-stop {GAME_PACKAGE}")
                time.sleep(2.5)
            except Exception as exc:
                logger.warning(f"[FREEZE RECOVERY] force-stop error: {exc}")
        ok = self.ensure_game_foreground()
        self._same_screen_count = 0
        self._last_cycle_frame = None
        self._last_cycle_ocr = []
        if ok:
            logger.info("[FREEZE RECOVERY] Infinity Kingdom restarted into foreground.")
        else:
            logger.warning("[FREEZE RECOVERY] Game relaunch pending watchdog reconnect.")
        return ok

    def _recover_from_freeze(
        self,
        screen: Any,
        ocr_items: list[tuple[str, str, int, int]] | None,
        *,
        force_restart: bool = False,
    ) -> bool:
        """Uses Ollama AI immediately to inspect/unfreeze a stuck screen, escalating to app restart if still frozen."""
        logger.warning("[FREEZE] Screen frozen or stalled — invoking Ollama AI agent...")
        try:
            self._refresh_ollama_availability(force=False)
        except Exception:
            pass
        if not force_restart and screen is not None:
            vision = self.ask_ollama_vision(
                screen,
                "The game may be frozen, stuck on a loading banner, or blocked by a modal. "
                "Identify any close, Confirm, Continue, Retry, or menu button to unfreeze the screen.",
                force=True,
            )
            tapped_ai = False
            if vision:
                logger.info(
                    f"[FREEZE AI] Ollama suggested '{vision.get('screen_state')}' -> "
                    f"{vision.get('action')} '{vision.get('button_text')}'"
                )
                btn_txt = vision.get("button_text")
                if btn_txt and self._invoke_tap_text_ocr(ocr_items or [], [str(btn_txt)], bypass_cap=True):
                    tapped_ai = True
                    self._remember_vision_recovery(ocr_items or [], vision)
                elif vision.get("action") == "tap" and "scaled_x" in vision and "scaled_y" in vision:
                    sx, sy = int(vision["scaled_x"]), int(vision["scaled_y"])
                    if 0 <= sx < self.screen_w and 0 <= sy < self.screen_h:
                        if self._invoke_tap_point(sx, sy, bypass_cap=True):
                            tapped_ai = True
                            self._remember_vision_recovery(ocr_items or [], vision)
            if tapped_ai:
                time.sleep(1.5)
                after_s, after_o = self.capture_state()
                if not self._frames_unchanged(screen, after_s, ocr_items, after_o):
                    self._same_screen_count = 0
                    logger.info("[FREEZE AI] Screen responded after Ollama AI tap.")
                    return True

            if self.find_and_tap(screen, "templates/close_btn.png") or self.find_and_tap(
                screen, "templates/back_arrow.png"
            ):
                time.sleep(1.2)
                after_s, after_o = self.capture_state()
                if not self._frames_unchanged(screen, after_s, ocr_items, after_o):
                    self._same_screen_count = 0
                    return True

            dev = getattr(self, "device", None)
            if dev is not None:
                try:
                    record_bot_tap()
                    dev.shell("input keyevent 4")
                    time.sleep(1.2)
                    after_s, after_o = self.capture_state()
                    has_exit_prompt = any(
                        re.search(r"\b(exit|quit)\b", f"{cl} {rw}", re.IGNORECASE)
                        for cl, rw, _, _ in (after_o or [])
                    )
                    if has_exit_prompt:
                        self._invoke_tap_text_ocr(after_o or [], ["Cancel"], bypass_cap=True)
                        time.sleep(0.8)
                    elif not self._frames_unchanged(screen, after_s, ocr_items, after_o):
                        self._same_screen_count = 0
                        return True
                except Exception as exc:
                    logger.debug(f"[FREEZE] KEYCODE_BACK skipped: {exc}")

        return self._restart_frozen_game(reason="frozen_same_screen")

    def recover_to_city(self) -> bool:
        logger.warning("Running 'return to city' recovery (with Brain Memory + Ollama Vision fallback)...")
        self._telemetry_log_action("recover", target="city")
        self.brain = load_brain()
        recovered = False
        prev_frame: Any = None
        prev_ocr: list[tuple[str, str, int, int]] | None = None
        frozen_steps = 0

        for attempt in range(4):
            screen, ocr_items = self.capture_state()
            if self.find_and_tap(screen, "templates/close_btn.png"):
                time.sleep(0.8)
                prev_frame, prev_ocr = screen, ocr_items
                continue
            if self.find_and_tap(screen, "templates/back_arrow.png"):
                time.sleep(0.8)
                prev_frame, prev_ocr = screen, ocr_items
                continue
            if self.find_and_tap(screen, "templates/city_btn.png") or self._invoke_tap_text_ocr(
                ocr_items, ["City", "Territory"], "world_city_toggle", bypass_cap=True
            ):
                recovered = True
                time.sleep(2.0)
                break
            if self._check_on_city_screen(screen, ocr_items):
                logger.info("[RECOVERY] Already cleanly on City screen — exiting recovery immediately.")
                recovered = True
                break
            if self._invoke_tap_text_ocr(ocr_items, ["Confirm", "Reconnect"], "confirm_dialog", bypass_cap=True):
                time.sleep(1.0)
                prev_frame, prev_ocr = screen, ocr_items
                continue

            if attempt > 0 and self._frames_unchanged(prev_frame, screen, prev_ocr, ocr_items):
                frozen_steps += 1
            else:
                frozen_steps = 0
            prev_frame, prev_ocr = screen, ocr_items

            if attempt == 0:
                top_tpls = self.get_top_template_matches(screen, top_n=5)
                if top_tpls:
                    logger.info(
                        "[DEBUG TEMPLATES] "
                        + ", ".join(f"{n}={c:.2f}" for n, c, _, _ in top_tpls)
                    )
                sig = self._ocr_screen_signature(ocr_items)
                if not sig or sig != getattr(self, "_last_unknown_screen_sig", ""):
                    self._last_unknown_screen_sig = sig
                    capture_event_photo_async(
                        screen,
                        reason="unknown-screen",
                        label="recover_to_city",
                        kind="recovery",
                        note="Unknown screen during recovery",
                        source="bot",
                        ocr_items=ocr_items,
                        save_crop=False,
                    )
                    diary("Unknown screen during recovery (photo saved)")
                if getattr(self, "debug", False):
                    self.save_debug_snapshot(screen, ocr_items, reason="recover_to_city")

            # Recall previously learned Vision recovery from agent_brain.json before calling Ollama
            prev_sig = self._ocr_screen_signature(ocr_items)
            recalled_key = self._try_vision_memory(ocr_items)
            if recalled_key:
                time.sleep(1.2)
                _, after_ocr = self.capture_state()
                if prev_sig and self._ocr_screen_signature(after_ocr) == prev_sig:
                    self.brain = save_brain(
                        vision_memory_update={recalled_key: {"_outcome": "failure"}},
                        telemetry_deltas={"vision_failures": 1},
                    )
                    logger.info(f"[VISION BRAIN] Recalled tap did not clear '{recalled_key}'; recorded failure.")
                continue

            # Ask Ollama Vision (bypass cooldown immediately if screen is frozen on same frame)
            vision = self.ask_ollama_vision(
                screen,
                "We are stuck on an unknown popup, event banner, or sub-menu and want to close it "
                "or return to the main City view. Locate the X close button, back arrow, Confirm button, "
                "or City icon if visible.",
                force=(frozen_steps >= 1),
            )
            if vision:
                logger.info(
                    f"[VISION RECOVERY] Screen: '{vision.get('screen_state')}' | "
                    f"Action: {vision.get('action')} | Text: '{vision.get('button_text')}'"
                )
                btn_txt = vision.get("button_text")
                if btn_txt and self._invoke_tap_text_ocr(ocr_items, [str(btn_txt)], bypass_cap=True):
                    self._remember_vision_recovery(ocr_items, vision)
                    capture_learned_knowledge_async(
                        screen,
                        label=str(vision.get("screen_state") or btn_txt),
                        kind="vision_recovery",
                        reason="learned-button",
                        note=f"Dismiss via '{btn_txt}'",
                        source="bot_vision",
                        tap_point=(vision.get("scaled_x"), vision.get("scaled_y")) if "scaled_x" in vision else None,
                        ocr_items=ocr_items,
                        save_crop=True,
                        use_vision=False,
                    )
                    time.sleep(1.2)
                    continue
                if vision.get("action") == "tap" and "scaled_x" in vision and "scaled_y" in vision:
                    sx, sy = vision["scaled_x"], vision["scaled_y"]
                    if 0 <= sx < self.screen_w and 0 <= sy < self.screen_h:
                        self._invoke_tap_point(sx, sy, bypass_cap=True)
                        self._remember_vision_recovery(ocr_items, vision)
                        capture_learned_knowledge_async(
                            screen,
                            label=str(vision.get("screen_state") or "Popup"),
                            kind="vision_recovery",
                            reason="learned-button",
                            note=f"Dismiss tap ({sx}, {sy})",
                            source="bot_vision",
                            tap_point=(sx, sy),
                            ocr_items=ocr_items,
                            save_crop=True,
                            use_vision=False,
                        )
                        logger.info(f"[VISION TAP] Tapped ({sx}, {sy}) suggested by {self.vision_model}.")
                        recovered = True
                        time.sleep(1.2)
                        continue
            else:
                # Deterministic offline fallbacks when templates & Vision are unavailable
                if attempt == 0:
                    safe_x = self.screen_w // 2
                    safe_y = int(self.screen_h * 0.04)
                    logger.info(f"[RECOVERY OFFLINE] Tapping safe top margin ({safe_x}, {safe_y}) to dismiss overlay.")
                    self._invoke_tap_point(safe_x, safe_y, bypass_cap=True)
                    time.sleep(1.0)
                    continue
                if attempt == 1:
                    dev = getattr(self, "device", None)
                    if dev is not None:
                        try:
                            logger.info("[RECOVERY OFFLINE] Sending Android KEYCODE_BACK (keyevent 4).")
                            record_bot_tap()
                            dev.shell("input keyevent 4")
                            time.sleep(1.2)
                            back_screen, back_ocr = self.capture_state()
                            has_exit_prompt = any(
                                re.search(r"\b(exit|quit)\b", f"{cl} {rw}", re.IGNORECASE)
                                for cl, rw, _, _ in (back_ocr or [])
                            )
                            if has_exit_prompt:
                                self._invoke_tap_text_ocr(back_ocr, ["Cancel"], bypass_cap=True)
                                time.sleep(0.8)
                            continue
                        except Exception as exc:
                            logger.debug(f"[RECOVERY OFFLINE] KEYCODE_BACK skipped: {exc}")
            time.sleep(0.8)

        if not recovered:
            try:
                chk_screen, chk_ocr = self.capture_state()
                recovered = self._check_on_city_screen(chk_screen, chk_ocr)
            except Exception:
                pass
        self._session_recoveries = int(getattr(self, "_session_recoveries", 0)) + 1
        diary("Recovered to city" if recovered else "Recovery to city attempted (unconfirmed)")
        return recovered

    def _check_on_city_screen(
        self, screen: Any, ocr_items: list[tuple[str, str, int, int]] | None = None
    ) -> bool:
        try:
            return bool(self.is_on_city_screen(screen, ocr_items))
        except TypeError:
            return bool(self.is_on_city_screen(screen))

    def clear_popups(self, screen: np.ndarray, ocr_items: list[tuple[str, str, int, int]]) -> None:
        self.find_and_tap(screen, "templates/close_btn.png")
        has_gem_or_replenish = any(
            re.search(
                r"\b(?:upgrade\s+now|speed\s*up\s+now|finish\s+now|instant\s+finish|gems?|diamonds?|replenish|shortage)\b",
                f"{cl} {rw}",
                re.IGNORECASE,
            )
            for cl, rw, _, _ in (ocr_items or [])
        )
        words = ["Reconnect"] if has_gem_or_replenish else ["Confirm", "Reconnect"]
        self._invoke_tap_text_ocr(ocr_items, words, "confirm_dialog", bypass_cap=True)

    def claim_alliance_gifts(
        self, screen: np.ndarray, ocr_items: list[tuple[str, str, int, int]]
    ) -> int:
        """Opens the right-side Alliance Gifts icon and claims Activity + Golden Gifts."""
        if not self.find_and_tap(screen, "templates/alliance_gifts_icon.png"):
            return 0

        claimed = 0
        time.sleep(1.0)
        tabs = (
            ("Activity Gifts", "templates/tab_activity_gifts.png", ["Activity Gifts", "Activity"]),
            ("Golden Gifts", "templates/tab_golden_gifts.png", ["Golden Gifts", "Golden"]),
        )
        for tab_label, tab_tpl, tab_ocr in tabs:
            if not self.verify_page_progress_or_return_home(step_name=f"gifts:{tab_label}"):
                return claimed
            tab_screen, tab_ocr_items = self.capture_state()
            if not self.find_and_tap(tab_screen, tab_tpl):
                self.tap_text_ocr(tab_ocr_items, tab_ocr, "left_sidebar_tabs")
            time.sleep(0.8)

            # Prefer Claim All button once per tab when present, then claim individual gift rows
            g_screen, g_ocr = self.capture_state()
            if self.find_and_tap(g_screen, "templates/claim_all_btn.png") or self.tap_text_ocr(
                g_ocr, ["Claim All"], "right_action_btns"
            ):
                claimed += 1
                self.mark_step_progress(page_sig=f"gifts:{tab_label}")
                logger.info(f"[GIFTS] Claimed All in {tab_label}.")
                time.sleep(0.9)
                self.tap(self.screen_w // 2, int(self.screen_h * 0.18))
                time.sleep(0.5)
            else:
                claim_all_y_cutoff = int(0.80 * self.screen_h)
                for _ in range(6):
                    if not self.verify_page_progress_or_return_home(step_name=f"gifts:{tab_label}"):
                        return claimed
                    row_screen, row_ocr = self.capture_state()
                    # Individual row 'Claim' OCR must never match the bottom 'Claim All' button
                    single_row_ocr = [
                        item
                        for item in (row_ocr or [])
                        if "all" not in f"{item[0]} {item[1]}".lower() and int(item[3]) < claim_all_y_cutoff
                    ]
                    tapped = self.find_and_tap(row_screen, "templates/claim_btn.png") or self.tap_text_ocr(
                        single_row_ocr, ["Claim"], "right_action_btns"
                    )
                    if not tapped:
                        break
                    claimed += 1
                    time.sleep(0.6)
                    after_screen, after_ocr = self.capture_state()
                    if self._frames_unchanged(row_screen, after_screen, row_ocr, after_ocr) or (
                        row_ocr and after_ocr == row_ocr
                    ):
                        logger.info(f"[GIFTS] Screen unchanged in {tab_label} — stopping repeated Claim taps.")
                        break
                    self.mark_step_progress(page_sig=f"gifts:{tab_label}")

        self._exit_overlay_to_city()
        if claimed:
            logger.info(f"[GIFTS] Claimed {claimed} Alliance Gift batch(es).")
        return claimed

    def claim_missions_and_chests(
        self, screen: np.ndarray, ocr_items: list[tuple[str, str, int, int]]
    ) -> int:
        """Opens Missions scroll icon, claims Growth + Daily rewards, and opens Alliance Mission Chests."""
        if not self.find_and_tap(screen, "templates/missions_icon.png"):
            return 0

        claimed = 0
        time.sleep(1.0)

        # 1. Growth Mission & Daily tabs: Claim All + Claim rows
        claim_all_y_cutoff = int(0.80 * self.screen_h)
        for tab_label, tab_tpl, tab_ocr in (
            ("Growth Mission", "templates/tab_growth_mission.png", ["Growth Mission", "Growth"]),
            ("Daily", "templates/tab_daily_mission.png", ["Daily"]),
        ):
            if not self.verify_page_progress_or_return_home(step_name=f"missions:{tab_label}"):
                return claimed
            m_screen, m_ocr = self.capture_state()
            if not self.find_and_tap(m_screen, tab_tpl):
                self.tap_text_ocr(m_ocr, tab_ocr, "left_sidebar_tabs")
            time.sleep(0.8)

            cur_screen, cur_ocr = self.capture_state()
            if self.find_and_tap(cur_screen, "templates/claim_all_btn.png") or self.tap_text_ocr(
                cur_ocr, ["Claim All"]
            ):
                claimed += 1
                self.mark_step_progress(page_sig=f"missions:{tab_label}")
                logger.info(f"[MISSIONS] Claimed All in {tab_label}.")
                time.sleep(0.8)
                self.tap(self.screen_w // 2, int(self.screen_h * 0.15))
                time.sleep(0.5)
            else:
                for _ in range(5):
                    if not self.verify_page_progress_or_return_home(step_name=f"missions:{tab_label}"):
                        return claimed
                    row_screen, row_ocr = self.capture_state()
                    single_row_ocr = [
                        item
                        for item in (row_ocr or [])
                        if "all" not in f"{item[0]} {item[1]}".lower() and int(item[3]) < claim_all_y_cutoff
                    ]
                    tapped = self.find_and_tap(row_screen, "templates/claim_btn.png") or self.tap_text_ocr(
                        single_row_ocr, ["Claim"], "right_action_btns"
                    )
                    if not tapped:
                        break
                    claimed += 1
                    time.sleep(0.6)
                    after_screen, after_ocr = self.capture_state()
                    if self._frames_unchanged(row_screen, after_screen, row_ocr, after_ocr) or (
                        row_ocr and after_ocr == row_ocr
                    ):
                        logger.info(f"[MISSIONS] Screen unchanged in {tab_label} — stopping repeated Claim taps.")
                        break
                    self.mark_step_progress(page_sig=f"missions:{tab_label}")

        # 2. Alliance Missions tab: Claim Alliance Gift big chest + milestone chests
        if not self.verify_page_progress_or_return_home(step_name="missions:alliance_missions"):
            return claimed
        am_screen, am_ocr = self.capture_state()
        if self.find_and_tap(am_screen, "templates/tab_alliance_missions.png") or self.tap_text_ocr(
            am_ocr, ["Alliance Missions", "Alliance"], "left_sidebar_tabs"
        ):
            time.sleep(0.8)
            chest_templates = (
                "templates/alliance_big_chest.png",
                "templates/alliance_chest_green.png",
                "templates/alliance_chest_blue.png",
                "templates/alliance_chest_purple.png",
            )
            for chest_tpl in chest_templates:
                if not self.verify_page_progress_or_return_home(step_name="missions:alliance_chests"):
                    return claimed
                c_screen, _ = self.capture_state()
                matches = self.find_all_matches(c_screen, chest_tpl, threshold=0.80)
                if not matches:
                    continue
                for cx, cy in matches[:4]:
                    self.tap(cx, cy)
                    claimed += 1
                    self.mark_step_progress(page_sig="missions:alliance_chests")
                    time.sleep(0.7)
                    # Dismiss reward confirmation popup if opened
                    self.tap(self.screen_w // 2, int(self.screen_h * 0.15))
                    time.sleep(0.4)

        self._exit_overlay_to_city()
        if claimed:
            logger.info(f"[MISSIONS] Claimed {claimed} mission/chest reward(s).")
        return claimed

    def claim_free_summon(
        self, screen: np.ndarray, ocr_items: list[tuple[str, str, int, int]]
    ) -> int:
        """
        Enters Hall of Immortals when the free summon crystal bubble appears and
        claims ONLY free attempts (never spends Philosopher's Stones or Gems).
        """
        opened = self.find_and_tap(screen, "templates/hall_of_immortals_free_bubble.png")
        if not opened:
            return 0

        summons = 0
        time.sleep(1.4)
        for _ in range(5):
            h_screen, h_ocr = self.capture_state()
            tapped_free = self.find_and_tap(h_screen, "templates/hall_of_immortals_free_btn.png")
            if not tapped_free:
                # Strict exact-'Free' OCR guard (never matches 'Next Free Attempt' or paid buttons)
                for norm, _, cx, cy in h_ocr:
                    if (norm or "").strip().lower() == "free" and cy >= int(self.screen_h * 0.70):
                        self.tap(cx, cy)
                        tapped_free = True
                        break
            if not tapped_free:
                break

            summons += 1
            logger.info(f"[SUMMON] Claimed free Hall of Immortals summon #{summons}!")
            time.sleep(1.8)
            post_screen, post_ocr = self.capture_state()
            if not self.tap_text_ocr(post_ocr, ["Skip", "Confirm", "Continue"]):
                self.tap(self.screen_w // 2, int(self.screen_h * 0.85))
            time.sleep(1.0)
            # Clear secondary reward summary overlay if still present
            after_screen, after_ocr = self.capture_state()
            self.tap_text_ocr(after_ocr, ["Confirm", "Continue", "Back"])
            time.sleep(0.6)

        exit_screen, _ = self.capture_state()
        if not self.find_and_tap(exit_screen, "templates/back_arrow.png"):
            self.find_and_tap(exit_screen, "templates/close_btn.png")
        time.sleep(0.8)
        return summons

    def check_dragon_upgrade(
        self, screen: np.ndarray, ocr_items: list[tuple[str, str, int, int]]
    ) -> int:
        """Opens Dragon Cave when the dragon upgrade bubble appears and upgrades the active dragon."""
        if not self.find_and_tap(screen, "templates/dragon_cave_bubble.png"):
            return 0

        upgrades = 0
        time.sleep(1.4)
        for _ in range(3):
            d_screen, d_ocr = self.capture_state()
            if self.find_and_tap(d_screen, "templates/dragon_upgrade_btn.png") or self.tap_text_ocr(
                d_ocr, ["Upgrade"], "right_action_btns"
            ):
                upgrades += 1
                logger.info(f"[DRAGON] Upgraded Dragon in Dragon Cave (#{upgrades})!")
                time.sleep(1.0)
                # Dismiss level-up / insufficient popup cleanly
                pop_screen, pop_ocr = self.capture_state()
                if any("insufficient" in (n or "").lower() or "not enough" in (n or "").lower() for n, _, _, _ in pop_ocr):
                    self.find_and_tap(pop_screen, "templates/close_btn.png")
                    break
                self.tap_text_ocr(pop_ocr, ["Confirm", "Continue"])
                time.sleep(0.5)
            else:
                break

        exit_screen, _ = self.capture_state()
        if not self.find_and_tap(exit_screen, "templates/back_arrow.png"):
            self.find_and_tap(exit_screen, "templates/close_btn.png")
        time.sleep(0.8)
        return upgrades

    def check_city_claims(self, screen: np.ndarray, ocr_items: list[tuple[str, str, int, int]]) -> None:
        logger.info("--- 1. Checking City Claims, Gifts, Missions, Free Summon & Dragon ---")
        helped = False
        if self.find_and_tap(screen, "templates/alliance_help.png"):
            helped = True
            time.sleep(0.6)
            screen, ocr_items = self.capture_state()
        if self.find_and_tap(screen, "templates/free_claim_btn.png"):
            helped = True
            time.sleep(0.6)
            screen, ocr_items = self.capture_state()
        safe_ocr = self._filter_safe_city_claim_ocr(ocr_items)
        if self.tap_text_ocr(safe_ocr, ["Help", "Claim", "Free"]):
            helped = True
            time.sleep(0.6)
            screen, ocr_items = self.capture_state()

        if self.claim_alliance_gifts(screen, ocr_items) > 0:
            helped = True
            screen, ocr_items = self.capture_state()

        if self.claim_missions_and_chests(screen, ocr_items) > 0:
            helped = True
            screen, ocr_items = self.capture_state()

        if self.claim_free_summon(screen, ocr_items) > 0:
            helped = True
            screen, ocr_items = self.capture_state()

        if self.check_dragon_upgrade(screen, ocr_items) > 0:
            helped = True
            self.brain = save_brain(building_deltas={"Dragon Cave": 0.5})
            screen, ocr_items = self.capture_state()

        if helped:
            self.brain = save_brain(task_deltas={"Alliance Help": 0.5})
        due_daily = list(getattr(self, "_due_daily_tasks", []) or [])
        if due_daily and (helped or self.is_on_city_screen(screen, ocr_items)):
            self._get_daily_scheduler().mark_all_completed()
            logger.info(f"[SCHEDULER] Completed daily reset tasks: {', '.join(due_daily)}")
            self._due_daily_tasks = []
        time.sleep(0.6)

    @staticmethod
    def compute_effective_building_priority(b_name: str, brain: dict | None) -> float:
        """Adds bounded prerequisite-chain boost when high-priority buildings depend on b_name."""
        if not isinstance(brain, dict):
            return 0.0
        scores = brain.get("building_scores", {})
        base = float(scores.get(b_name, 0.0))
        prereqs_map = brain.get("prerequisites", {})
        dep_bonus = 0.0
        if isinstance(prereqs_map, dict):
            for dependent, req_list in prereqs_map.items():
                if dependent == b_name or not isinstance(req_list, list):
                    continue
                if b_name in req_list and float(scores.get(dependent, 0.0)) >= 7.0:
                    dep_bonus += 0.5
        return round(min(12.0, base + min(2.0, dep_bonus)), 2)

    def _attempt_building_upgrade(
        self,
        *,
        screen: np.ndarray,
        ocr_items: list[tuple[str, str, int, int]],
        upgrade_buttons: list[tuple[int, int]],
        b_name: str,
        score: float,
        base_score: float,
        ux: int,
        uy: int,
        page: int,
        boosted_this_cycle: set[str],
        detected_timers: dict[str, int],
        observed_idle_buildings: set[str],
        upgrades_this_cycle: int,
        shortest_timer: int | None,
    ) -> tuple[str, np.ndarray, list[tuple[str, str, int, int]], list[tuple[int, int]], int, int | None, bool]:
        """Executes a single building Upgrade tap, evaluates outcome, updates brain, and checks builder queue state."""
        queues_full = False
        after_btns: list[tuple[int, int]] = []
        if self._is_gold_gem_button_region(screen, ux, uy, ocr_items):
            logger.warning(
                f"[SAFETY BLOCKED] Skipping '{b_name}' tap at ({ux}, {uy}) — detected yellow 'Upgrade Now' gem button."
            )
            return "gem_blocked", screen, ocr_items, upgrade_buttons, upgrades_this_cycle, shortest_timer, queues_full
        logger.info(f"[ACTION] Trying '{b_name}' (priority: {score}) at ({ux}, {uy})...")
        t_upgrade_start = time.monotonic()
        upgrade_action_id = self._telemetry_log_action(
            "upgrade",
            target=b_name,
            params={"priority": score, "x": ux, "y": uy, "page": page},
        )
        tapped = self._invoke_tap_point(ux, uy)
        if tapped is False:
            logger.warning(
                f"[SAFETY BLOCKED] Aborted '{b_name}' upgrade tap at ({ux}, {uy}) to prevent spending gems."
            )
            return "gem_blocked", screen, ocr_items, upgrade_buttons, upgrades_this_cycle, shortest_timer, queues_full
        time.sleep(1.5)

        outcome, after_screen, after_ocr = self._evaluate_upgrade_tap(
            screen, ocr_items, upgrade_buttons, uy
        )
        upgrade_elapsed = time.monotonic() - t_upgrade_start

        if outcome == "verified":
            after_btns = self.find_building_upgrade_buttons(after_screen, after_ocr)
            after_row_timers, _ = self.extract_row_timers(
                after_screen, after_ocr, upgrade_buttons=after_btns
            )
            detected_timers.update(after_row_timers)
            verified_timer = after_row_timers.get(b_name)
            if verified_timer is None:
                # Fallback: pick green-bar timer on the tapped row if building label shifted
                y_tol = int(0.078 * self.screen_h)
                for _, raw_t, tx, ty in after_ocr:
                    if abs(ty - uy) < y_tol and not self._is_static_cost_timer_row(after_ocr, raw_t, tx, ty):
                        has_green = self.has_green_progress_bar(
                            after_screen, tx, ty, self.screen_w, self.screen_h
                        )
                        parsed_t = self._parse_timer_seconds(raw_t, allow_mmss=has_green)
                        if parsed_t is not None and (
                            has_green or not any(abs(ty - aby) <= int(0.05 * self.screen_h) for _, aby in after_btns)
                        ):
                            verified_timer = parsed_t
                            break
            self._telemetry_log_outcome(
                upgrade_action_id,
                True,
                upgrade_elapsed,
                f"verified timer={verified_timer or 0}s",
            )
            timer_update = {b_name: verified_timer} if (verified_timer and normalize_building_name(b_name)) else None
            if verified_timer:
                detected_timers[b_name] = verified_timer
                observed_idle_buildings.discard(b_name)
                if shortest_timer is None or verified_timer < shortest_timer:
                    shortest_timer = verified_timer
            unlocked_deps = {
                dep: 0.0
                for dep, reqs in (self.brain.get("prerequisites", {}) or {}).items()
                if isinstance(reqs, list) and b_name in reqs and dep in (self.brain.get("cooldowns", {}) or {})
            }
            idle_since = getattr(self, "_builder_idle_since", None)
            idle_secs = max(0.0, time.time() - idle_since) if idle_since else 0.0
            verified_reward = compute_progress_reward(
                "verified",
                verified_timer_sec=verified_timer or 600,
                idle_builder_seconds=idle_secs,
            )
            self._builder_idle_since = None
            reward_note = f"Upgrade verified ({verified_reward:+.2f})"
            self.brain = save_brain(
                building_deltas={b_name: verified_reward} if b_name in BUILDING_WHITELIST else None,
                stat_deltas={"upgrades_started": 1},
                cooldowns_update=unlocked_deps or None,
                active_timers_update=timer_update,
                learned_events_append=[
                    {"name": b_name, "kind": "building", "note": reward_note}
                ],
            )
            if unlocked_deps:
                logger.info(
                    f"[UNLOCKED] '{b_name}' upgraded -> cleared cooldowns for dependents: {sorted(unlocked_deps)}"
                )
            new_score = self.brain["building_scores"].get(b_name, score)
            self._last_completed_action = f"upgrade:{b_name}"
            logger.info(f"[REWARD] Verified upgrade for '{b_name}' ({verified_reward:+.2f})! New score: {new_score}")
            diary(f"Upgrade started: {b_name} (verified)")
            self._capture_first_seen_building(
                after_screen, b_name, tap_point=(ux, uy), ocr_items=after_ocr
            )
            time.sleep(0.8)
            help_screen, help_ocr = self.capture_state()
            help_btns = self.find_building_upgrade_buttons(help_screen, help_ocr)
            help_timers, _ = self.extract_row_timers(
                help_screen, help_ocr, upgrade_buttons=help_btns
            )
            detected_timers.update(help_timers)
            self.find_and_tap(help_screen, "templates/alliance_help.png")
            time.sleep(0.8)
            self.mark_step_progress(page_sig="buildings")
            upgrades_this_cycle += 1

        elif outcome == "blocked_popup":
            prereq_deltas, prereq_list = self.extract_prereq_deltas(
                after_ocr, b_name, boosted_this_cycle
            )
            self._telemetry_log_outcome(upgrade_action_id, False, upgrade_elapsed, f"blocked_popup prereqs={prereq_list}")
            learned_prereqs = [
                {"name": p_name, "kind": "building", "note": f"Needed by {b_name} (+2.5)"}
                for p_name in prereq_deltas
            ]
            self.brain = save_brain(
                building_deltas=prereq_deltas,
                prerequisites_update={b_name: prereq_list} if (prereq_list and b_name in BUILDING_WHITELIST) else None,
                cooldowns_update={b_name: time.time() + BLOCKED_COOLDOWN_SECONDS} if b_name in BUILDING_WHITELIST else None,
                learned_events_append=learned_prereqs or None,
            )
            score_note = (
                f"score unchanged: {base_score}, effective priority: {score}"
                if score != base_score
                else f"score unchanged: {base_score}"
            )
            logger.info(
                f"[COOLDOWN SET] '{b_name}' blocked by prerequisites; skipped for 30m ({score_note})."
            )
            if prereq_list:
                req_text = (
                    " and ".join(prereq_list)
                    if len(prereq_list) == 2
                    else ", ".join(prereq_list)
                )
                log_learned(f"[LEARNED] {b_name} needs {req_text} first.", logger_obj=logger)
            prereq_label = learned_prereqs[0]["name"] if learned_prereqs else b_name
            prereq_note = learned_prereqs[0]["note"] if learned_prereqs else f"{b_name} prerequisite popup"
            capture_learned_knowledge_async(
                after_screen,
                label=prereq_label,
                kind="popup",
                reason="prerequisite-popup",
                note=prereq_note,
                source="bot_prereq",
                ocr_items=after_ocr,
                save_crop=True,
                use_vision=False,
            )
            self.find_and_tap(after_screen, "templates/close_btn.png")
            time.sleep(1.0)

        elif outcome == "busy_or_resources":
            self._telemetry_log_outcome(upgrade_action_id, False, upgrade_elapsed, "busy_or_resources")
            logger.info(
                f"[INFO] '{b_name}' opened busy-builder or resource modal; closing without penalty."
            )
            self.find_and_tap(after_screen, "templates/close_btn.png")
            time.sleep(1.0)
            px1, px2, py1, py2 = self.scale_region("popup_modal")
            modal_busy_builder = any(
                px1 <= cx <= px2
                and py1 <= cy <= py2
                and re.search(
                    r"\b(speed\s*up|builders?|hire|busy|queue)\b",
                    f"{clean} {raw}",
                    re.IGNORECASE,
                )
                for clean, raw, cx, cy in after_ocr
            )
            modal_insufficient_res = any(
                px1 <= cx <= px2
                and py1 <= cy <= py2
                and re.search(r"\b(insufficient|replenish|lack)\b", f"{clean} {raw}", re.IGNORECASE)
                for clean, raw, cx, cy in after_ocr
            )
            if modal_busy_builder or (not modal_insufficient_res and upgrades_this_cycle >= 1):
                queues_full = True

        else:
            self._telemetry_log_outcome(upgrade_action_id, False, upgrade_elapsed, "no_effect")
            capture_event_photo_async(
                after_screen,
                reason="upgrade-failed",
                label=b_name,
                kind="building",
                note=f"Upgrade {outcome}",
                source="bot",
                tap_point=(ux, uy),
                ocr_items=after_ocr,
                save_crop=True,
            )
            diary(f"Upgrade failed: {b_name} (no effect; photo saved)")
            if getattr(self, "debug", False):
                self.save_debug_snapshot(
                    after_screen,
                    after_ocr,
                    reason=f"no_effect_{b_name}",
                    tap_point=(ux, uy),
                    extra={"building": b_name, "priority": score},
                )
            idle_since = getattr(self, "_builder_idle_since", None)
            idle_secs = max(0.0, time.time() - idle_since) if idle_since else 0.0
            penalty_delta = compute_progress_reward("no_effect", idle_builder_seconds=idle_secs)
            self.brain = save_brain(
                building_deltas={b_name: penalty_delta} if b_name in BUILDING_WHITELIST else None
            )
            new_score = self.brain["building_scores"].get(b_name, score)
            logger.info(f"[PENALTY] Tap had no effect on '{b_name}' ({penalty_delta:+.2f}). Score -> {new_score}")
            time.sleep(0.8)

        return outcome, after_screen, after_ocr, after_btns, upgrades_this_cycle, shortest_timer, queues_full

    def check_buildings(self, city_screen: np.ndarray) -> int | None:
        logger.info("--- 2. Checking Building Management (RL Agent) ---")
        shortest_timer: int | None = None
        boosted_this_cycle: set[str] = set()
        logged_cooldowns: set[str] = set()
        blocked_names_cycle: set[str] = set()
        detected_timers: dict[str, int] = {}
        observed_idle_buildings: set[str] = set()

        if not self.find_and_tap(city_screen, "templates/builder_menu.png"):
            return None

        time.sleep(1.5)
        self.brain = load_brain()
        upgrades_this_cycle = 0
        queues_full = False
        deferred_castle_seen = False
        castle_done = False
        swipes_down = 0
        prev_page_sig: tuple | None = None

        # Phase 1: Always upgrade below-Castle buildings first (Line 2 -> bottom across pages),
        # filling ALL free builder slots (1, 2, 3, or 4) until queues are full or no lower targets remain.
        for page in range(4):
            attempted_failed_rows_on_page: set[tuple[str, int]] = set()
            attempted_exact_on_page: set[tuple[str, int, int]] = set()
            page_iters = 0
            page_has_other_buildings = False
            cur_page_sig: tuple | None = None

            while page_iters < 8:
                page_iters += 1
                screen, ocr_items = self.capture_state()
                if not self.verify_page_progress_or_return_home(screen, ocr_items, step_name="buildings"):
                    return shortest_timer
                if page == 0 and page_iters == 1:
                    self._capture_first_seen_screen(screen, "builder_menu", ocr_items)
                upgrade_buttons = self.find_building_upgrade_buttons(screen, ocr_items)

                # Only capture active upgrading timers shown on a green progress line
                page_active_timers, page_idle = self.extract_row_timers(
                    screen, ocr_items, upgrade_buttons=upgrade_buttons
                )
                detected_timers.update(page_active_timers)
                observed_idle_buildings.update(page_idle)
                observed_idle_buildings.difference_update(detected_timers.keys())

                active_page_secs = list(page_active_timers.values()) or self.extract_active_screen_timers(
                    screen, ocr_items, idle_button_points=upgrade_buttons
                )
                if active_page_secs:
                    page_min = min(active_page_secs)
                    if shortest_timer is None or page_min < shortest_timer:
                        shortest_timer = page_min

                page_has_other_buildings = page_has_other_buildings or self._has_other_buildings_on_screen(
                    ocr_items, exclude_name="Castle"
                )
                if page_iters == 1:
                    x1_col, x2_col, _, _ = self.scale_region("building_name_col")
                    col_labels = tuple(
                        (str(raw or clean), cy)
                        for clean, raw, cx, cy in ocr_items
                        if x1_col <= cx <= x2_col
                    )
                    cur_page_sig = (col_labels, tuple(upgrade_buttons))
                    if page > 0 and prev_page_sig is not None and cur_page_sig == prev_page_sig:
                        break

                if not upgrade_buttons:
                    break

                now = time.time()
                cooldowns = self.brain.get("cooldowns", {})
                row_bucket_h = max(1.0, 0.08 * self.screen_h)

                eligible_candidates: list[tuple[int, int, str, float]] = []
                for ux, uy in upgrade_buttons:
                    b_name = self.identify_building_for_button(ocr_items, uy, include_extra=True)
                    if not b_name:
                        continue
                    self._capture_first_seen_building(
                        screen, b_name, tap_point=(ux, uy), ocr_items=ocr_items
                    )

                    row_bucket = int(round(uy / row_bucket_h))
                    if (
                        b_name in blocked_names_cycle
                        or (b_name, row_bucket) in attempted_failed_rows_on_page
                        or (b_name, ux, uy) in attempted_exact_on_page
                    ):
                        continue
                    if b_name == "Castle" and castle_done:
                        continue

                    cd_until = cooldowns.get(b_name, 0.0)
                    if now < cd_until:
                        if b_name not in logged_cooldowns:
                            remaining_min = int((cd_until - now) / 60) + 1
                            logger.info(f"[COOLDOWN] Skipping '{b_name}' ({remaining_min}m remaining).")
                            logged_cooldowns.add(b_name)
                        blocked_names_cycle.add(b_name)
                        continue

                    if b_name in BUILDING_WHITELIST:
                        base_score = self.brain["building_scores"].get(b_name, 0.0)
                        score = self.compute_effective_building_priority(b_name, self.brain)
                        try:
                            tie_bonus = compute_pattern_tiebreaker_bonus(
                                getattr(self, "_last_completed_action", None),
                                f"upgrade:{b_name}",
                            )
                            score = round(score + min(MAX_PATTERN_TIEBREAKER_BONUS, max(0.0, tie_bonus)), 4)
                        except Exception:
                            pass
                        if base_score <= -3.0 and random.random() > 0.15:
                            logger.info(f"[SKIP] '{b_name}' (score: {base_score})")
                            blocked_names_cycle.add(b_name)
                            continue
                    else:
                        base_score = 6.0
                        score = 6.0

                    eligible_candidates.append((ux, uy, b_name, score))

                if not eligible_candidates:
                    break

                non_castle_ordered, castle_ordered = self.order_building_upgrade_candidates(
                    eligible_candidates
                )

                if non_castle_ordered:
                    if castle_ordered and not castle_done:
                        deferred_castle_seen = True
                    ux, uy, b_name, score = non_castle_ordered[0]
                elif castle_ordered and not castle_done:
                    if page == 0 and swipes_down == 0 and not page_has_other_buildings:
                        ux, uy, b_name, score = castle_ordered[0]
                    else:
                        deferred_castle_seen = True
                        logger.info(
                            "[PRIORITY] Deferring 'Castle' until lower buildings are checked first."
                        )
                        break
                else:
                    break

                base_score = self.brain["building_scores"].get(b_name, 6.0)
                (
                    outcome,
                    after_screen,
                    after_ocr,
                    after_btns,
                    upgrades_this_cycle,
                    shortest_timer,
                    queues_full,
                ) = self._attempt_building_upgrade(
                    screen=screen,
                    ocr_items=ocr_items,
                    upgrade_buttons=upgrade_buttons,
                    b_name=b_name,
                    score=score,
                    base_score=base_score,
                    ux=ux,
                    uy=uy,
                    page=page,
                    boosted_this_cycle=boosted_this_cycle,
                    detected_timers=detected_timers,
                    observed_idle_buildings=observed_idle_buildings,
                    upgrades_this_cycle=upgrades_this_cycle,
                    shortest_timer=shortest_timer,
                )

                row_bucket = int(round(uy / row_bucket_h))
                if b_name == "Castle":
                    castle_done = True
                if outcome == "verified":
                    if after_btns == upgrade_buttons and len(after_ocr) == len(ocr_items):
                        attempted_exact_on_page.add((b_name, ux, uy))
                    if upgrades_this_cycle >= MAX_BUILDERS_PER_CYCLE:
                        break
                elif outcome == "blocked_popup":
                    blocked_names_cycle.add(b_name)
                elif outcome == "gem_blocked":
                    attempted_exact_on_page.add((b_name, ux, uy))
                else:
                    if queues_full:
                        break
                    attempted_failed_rows_on_page.add((b_name, row_bucket))
                    attempted_exact_on_page.add((b_name, ux, uy))

            if cur_page_sig is not None:
                prev_page_sig = cur_page_sig

            if upgrades_this_cycle >= MAX_BUILDERS_PER_CYCLE or queues_full:
                break

            if page < 3:
                if not upgrade_buttons and not page_has_other_buildings and castle_done:
                    break
                if page > 0 and not upgrade_buttons and not page_has_other_buildings:
                    break
                self.swipe_down_list()
                swipes_down += 1

        # Phase 2: All lower buildings finished/checked — if builders are STILL idle, upgrade Castle last!
        if (
            deferred_castle_seen
            and not castle_done
            and not queues_full
            and upgrades_this_cycle < MAX_BUILDERS_PER_CYCLE
            and "Castle" not in blocked_names_cycle
        ):
            cooldowns = self.brain.get("cooldowns", {})
            now = time.time()
            if now < cooldowns.get("Castle", 0.0):
                remaining_min = int((cooldowns.get("Castle", 0.0) - now) / 60) + 1
                if "Castle" not in logged_cooldowns:
                    logger.info(f"[COOLDOWN] Skipping 'Castle' ({remaining_min}m remaining).")
            else:
                if swipes_down > 0:
                    logger.info("[PRIORITY] Returning to top row for deferred 'Castle' upgrade...")
                    for _ in range(swipes_down):
                        self.swipe_up_list()
                screen, ocr_items = self.capture_state()
                upgrade_buttons = self.find_building_upgrade_buttons(screen, ocr_items)
                for ux, uy in upgrade_buttons:
                    b_name = self.identify_building_for_button(ocr_items, uy, include_extra=True)
                    if b_name == "Castle":
                        base_score = self.brain["building_scores"].get("Castle", 10.0)
                        score = self.compute_effective_building_priority("Castle", self.brain)
                        (
                            _outcome,
                            _after_screen,
                            _after_ocr,
                            _after_btns,
                            upgrades_this_cycle,
                            shortest_timer,
                            queues_full,
                        ) = self._attempt_building_upgrade(
                            screen=screen,
                            ocr_items=ocr_items,
                            upgrade_buttons=upgrade_buttons,
                            b_name="Castle",
                            score=score,
                            base_score=base_score,
                            ux=ux,
                            uy=uy,
                            page=0,
                            boosted_this_cycle=boosted_this_cycle,
                            detected_timers=detected_timers,
                            observed_idle_buildings=observed_idle_buildings,
                            upgrades_this_cycle=upgrades_this_cycle,
                            shortest_timer=shortest_timer,
                        )
                        break

        # Sync active green-bar timers AND clear stale timers for buildings observed idle
        existing_timers = self.brain.get("active_timers", {})
        timer_updates: dict[str, int] = dict(detected_timers)
        cleared_buildings: list[str] = []
        for idle_b in observed_idle_buildings:
            if idle_b not in detected_timers and idle_b in existing_timers:
                timer_updates[idle_b] = 0
                cleared_buildings.append(idle_b)

        if detected_timers:
            self._builder_idle_since = None
        elif upgrades_this_cycle == 0 and getattr(self, "_builder_idle_since", None) is None:
            self._builder_idle_since = time.time()

        if timer_updates:
            if detected_timers:
                logger.info(f"[TIMERS] Active green-bar upgrades: {detected_timers}")
            if cleared_buildings:
                logger.info(f"[TIMERS] Cleared idle/finished building timers: {sorted(cleared_buildings)}")
            self.brain = save_brain(active_timers_update=timer_updates)

        exit_screen, _ = self.capture_state()
        if self.find_and_tap(exit_screen, "templates/close_btn.png"):
            time.sleep(0.6)
            exit_screen, _ = self.capture_state()
        self.find_and_tap(exit_screen, "templates/back_arrow.png")
        time.sleep(1.0)
        return shortest_timer

    def check_military_and_hospital(self, city_screen: np.ndarray) -> int | None:
        logger.info("--- 3. Checking Troop Training & Hospital Healing ---")
        if not self.find_and_tap(city_screen, "templates/military_menu.png"):
            return None

        time.sleep(1.5)
        screen, mil_ocr = self.capture_state()
        self._capture_first_seen_screen(screen, "military_menu", mil_ocr)
        self.find_and_tap(screen, "templates/train_tab.png")
        time.sleep(1.0)

        military_timers: dict[str, int] = {}
        saw_idle_train = False

        for _ in range(5):
            screen, ocr_items = self.capture_state()
            if self.find_and_tap(screen, "templates/complete_btn.png") or self.tap_text_ocr(
                ocr_items, ["Collect", "Complete"], "right_action_btns"
            ):
                self.brain = save_brain(task_deltas={"Collect Troops": 0.5})
                logger.info("Collected trained troops!")
                time.sleep(1.2)
            else:
                break

        pending_train_action: tuple[int | None, float] | None = None
        for _ in range(5):
            screen, ocr_items = self.capture_state()
            train_btns = self.find_all_matches(screen, "templates/train_btn.png")
            train_timers = self.extract_active_screen_timers(
                screen, ocr_items, idle_button_points=train_btns, idle_keywords=("train",)
            )
            if train_timers:
                military_timers["Train Troops"] = min(train_timers)
            if pending_train_action is not None:
                p_id, p_t0 = pending_train_action
                self._telemetry_log_outcome(p_id, True, time.monotonic() - p_t0, f"train_timers={train_timers}")
                pending_train_action = None

            t_train_start = time.monotonic()
            if self.find_and_tap(screen, "templates/train_btn.png") or self.tap_text_ocr(
                ocr_items, ["Train"], "right_action_btns"
            ):
                t_act_id = self._telemetry_log_action("train", target="Train Troops", params={"before_timers": train_timers})
                pending_train_action = (t_act_id, t_train_start)
                self.brain = save_brain(
                    task_deltas={"Train Troops": 0.5},
                    stat_deltas={"troops_trained": 1},
                )
                self.mark_step_progress(page_sig="military:train")
                logger.info("Started new troop training queue!")
                diary("Troops trained")
                time.sleep(1.2)
            else:
                if train_btns and not train_timers:
                    saw_idle_train = True
                break

        screen, ocr_items = self.capture_state()
        train_btns = self.find_all_matches(screen, "templates/train_btn.png")
        train_timers = self.extract_active_screen_timers(
            screen, ocr_items, idle_button_points=train_btns, idle_keywords=("train",)
        )
        if pending_train_action is not None:
            p_id, p_t0 = pending_train_action
            self._telemetry_log_outcome(p_id, True, time.monotonic() - p_t0, f"train_timers={train_timers}")
            pending_train_action = None
        if train_timers:
            military_timers["Train Troops"] = min(train_timers)
        elif saw_idle_train and "Train Troops" not in military_timers:
            military_timers["Train Troops"] = 0

        if self.find_and_tap(screen, "templates/heal_tab.png") or self.tap_text_ocr(
            ocr_items, ["Heal"], "heal_tab_left"
        ):
            time.sleep(1.2)
            heal_screen, heal_ocr = self.capture_state()
            heal_timers = self.extract_active_screen_timers(
                heal_screen, heal_ocr, idle_keywords=("heal",)
            )
            if heal_timers:
                military_timers["Heal Wounded"] = min(heal_timers)
            t_heal_start = time.monotonic()
            if self.tap_text_ocr(heal_ocr, ["Heal", "Collect", "Complete"], "right_action_btns"):
                heal_act_id = self._telemetry_log_action("heal", target="Heal Wounded", params={"before_timers": heal_timers})
                self.brain = save_brain(
                    task_deltas={"Heal Wounded": 0.5},
                    stat_deltas={"healing_cycles": 1},
                )
                logger.info("Healed/Collected wounded troops!")
                diary("Wounded troops healed")
                time.sleep(1.0)
                help_screen, help_ocr = self.capture_state()
                post_heal_timers = self.extract_active_screen_timers(
                    help_screen, help_ocr, idle_keywords=("heal",)
                )
                if post_heal_timers:
                    military_timers["Heal Wounded"] = min(post_heal_timers)
                self._telemetry_log_outcome(heal_act_id, True, time.monotonic() - t_heal_start, f"post_timers={post_heal_timers}")
                self.find_and_tap(help_screen, "templates/alliance_help.png")

        if military_timers:
            self.brain = save_brain(active_timers_update=military_timers)

        back_screen, _ = self.capture_state()
        self.find_and_tap(back_screen, "templates/back_arrow.png")
        time.sleep(1.0)
        pos = [v for v in military_timers.values() if v and v > 0]
        return min(pos) if pos else None

    def _tap_research_help_bubble(
        self, screen: np.ndarray, ocr_items: list[tuple[str, str, int, int]]
    ) -> bool:
        """Taps the Alliance Help handshake bubble shown on an active research box."""
        if self.find_and_tap(screen, "templates/research_help_bubble.png", threshold=0.78):
            logger.info("[RESEARCH] Requested Alliance Help via research handshake bubble!")
            return True
        if self.find_and_tap(screen, "templates/alliance_help.png", threshold=0.80):
            logger.info("[RESEARCH] Requested Alliance Help!")
            return True
        if self.tap_text_ocr(ocr_items, ["Help"]):
            logger.info("[RESEARCH] Requested Alliance Help via OCR!")
            return True
        return False

    def _enter_research_category(
        self,
        screen: np.ndarray,
        ocr_items: list[tuple[str, str, int, int]],
        category: dict[str, Any],
    ) -> bool:
        """Opens an unlocked Academy category banner (Production / Troops) or switches sidebar tab."""
        # Inside Academy Hall (bookcases): tap unlocked banner (never grey locked Immortal/Defense)
        if self.find_and_tap(screen, category["banner_template"], threshold=0.76):
            logger.info(f"[RESEARCH] Opened Academy '{category['name']}' bookcase.")
            time.sleep(1.0)
            return True
        # Inside Tech Tree sidebar: switch to unlocked tab if visible (or recognize already-active tab)
        if self.find_and_tap(screen, category["tab_template"], threshold=0.76):
            logger.info(f"[RESEARCH] Switched to '{category['name']}' research tab.")
            time.sleep(0.9)
            return True
        active_tpl = category.get("active_tab_template")
        if active_tpl and self.find_all_matches(screen, active_tpl, threshold=0.76):
            logger.info(f"[RESEARCH] Already on '{category['name']}' research tab.")
            return True
        if self.tap_text_ocr(ocr_items, category["ocr"]):
            logger.info(f"[RESEARCH] Selected '{category['name']}' research category via OCR.")
            time.sleep(1.0)
            return True
        return False

    def _try_start_research_on_current_tree(
        self, max_scrolls: int = 3
    ) -> tuple[bool, int | None]:
        """
        Scans the visible Research Tree page (and scrolls right up to `max_scrolls` times)
        to pick an OPEN, unmaxed, non-grey tech box, start research, and tap Alliance Help.
        Returns (started_or_already_active, live_timer_seconds).
        """
        tried_names: set[str] = set()

        for page_idx in range(max_scrolls + 1):
            tree_screen, tree_ocr = self.capture_state()
            if not self.verify_page_progress_or_return_home(tree_screen, tree_ocr, step_name="research_tree"):
                return False, None

            # If a research is ALREADY running on this tree, tap Help bubble & record live timer
            running_timer = extract_research_tree_timer(tree_ocr)
            if self._tap_research_help_bubble(tree_screen, tree_ocr):
                time.sleep(0.6)
                tree_screen, tree_ocr = self.capture_state()
                running_timer = running_timer or extract_research_tree_timer(tree_ocr)
            if running_timer:
                logger.info(f"[RESEARCH] Research already active on tree ({running_timer}s left).")
                return True, running_timer

            arrow_pts = self.find_all_matches(
                tree_screen, "templates/research_open_arrow.png", threshold=0.78
            )
            candidates = select_open_research_candidates(
                tree_ocr,
                arrow_points=arrow_pts,
                screen=tree_screen,
                screen_w=self.screen_w,
                screen_h=self.screen_h,
            )

            for cand in candidates:
                cname = cand["name"]
                if cname in tried_names:
                    continue
                tried_names.add(cname)

                logger.info(
                    f"[RESEARCH] Inspecting open box '{cname}' ({cand['current']}/{cand['max']}) at ({cand['x']}, {cand['y']})."
                )
                self.tap(cand["x"], cand["y"])
                time.sleep(1.0)

                modal_screen, modal_ocr = self.capture_state()
                modal_joined = " ".join(
                    f"{n or ''} {r or ''}".lower() for n, r, _, _ in (modal_ocr or [])
                )

                # If this box needs a previous research/building or lacks resources, close and try next open box
                has_research_btn = bool(
                    self.find_all_matches(modal_screen, "templates/research_btn_label.png", threshold=0.78)
                    or self.find_all_matches(modal_screen, "templates/research_btn.png", threshold=0.78)
                    or any(str(n or r or "").strip().lower() == "research" for n, r, _, _ in modal_ocr)
                )
                if not has_research_btn and any(
                    phrase in modal_joined for phrase in _RESEARCH_BLOCKED_POPUP_PHRASES
                ):
                    logger.info(
                        f"[RESEARCH] '{cname}' requires prerequisite/resources; closing and checking other open boxes."
                    )
                    capture_event_photo_async(
                        modal_screen,
                        reason="prerequisite-popup",
                        label=cname,
                        kind="popup",
                        note="Research prerequisite popup",
                        source="bot",
                        ocr_items=modal_ocr,
                        save_crop=True,
                    )
                    self.find_and_tap(modal_screen, "templates/close_btn.png")
                    time.sleep(0.6)
                    continue

                t_res_start = time.monotonic()
                started = (
                    self.find_and_tap(modal_screen, "templates/research_btn_label.png", threshold=0.78)
                    or self.find_and_tap(modal_screen, "templates/research_btn.png", threshold=0.78)
                    or self.tap_text_ocr(modal_ocr, ["Research"])
                )
                if started:
                    time.sleep(1.1)
                    after_screen, after_ocr = self.capture_state()
                    after_joined = " ".join(
                        f"{n or ''} {r or ''}".lower() for n, r, _, _ in (after_ocr or [])
                    )
                    if any(p in after_joined for p in ("insufficient", "not enough", "upgrade academy", "prerequisite")):
                        logger.info(
                            f"[RESEARCH] Cannot start '{cname}' (insufficient resources or unmet prerequisite); closing."
                        )
                        capture_event_photo_async(
                            after_screen,
                            reason="prerequisite-popup",
                            label=cname,
                            kind="popup",
                            note="Research prerequisite popup",
                            source="bot",
                            ocr_items=after_ocr,
                            save_crop=True,
                        )
                        self.find_and_tap(after_screen, "templates/close_btn.png")
                        time.sleep(0.6)
                        continue

                    res_act_id = self._telemetry_log_action(
                        "research", target=cname, params={"level": f"{cand['current']}/{cand['max']}"}
                    )
                    self.brain = save_brain(
                        task_deltas={"Academy Research": 0.5},
                        stat_deltas={"research_started": 1},
                    )
                    self.mark_step_progress(page_sig="research_tree")
                    logger.info(f"[RESEARCH] Started Academy research: '{cname}'!")
                    diary(f"Research started: {cname}")

                    # Immediately tap the Alliance Help handshake bubble after pressing Research!
                    self._tap_research_help_bubble(after_screen, after_ocr)
                    time.sleep(0.6)
                    timer_screen, timer_ocr = self.capture_state()
                    post_timer = extract_research_tree_timer(timer_ocr)
                    if not post_timer:
                        post_btns = self.find_all_matches(timer_screen, "templates/research_btn.png")
                        post_timers = self.extract_active_screen_timers(
                            timer_screen, timer_ocr, idle_button_points=post_btns, idle_keywords=("research",)
                        )
                        post_timer = min(post_timers) if post_timers else None
                    self._telemetry_log_outcome(
                        res_act_id, True, time.monotonic() - t_res_start, f"tech={cname}, timer={post_timer}"
                    )
                    return True, post_timer

                # Dismiss any unexpected popup before moving to next candidate
                self.find_and_tap(modal_screen, "templates/close_btn.png")
                time.sleep(0.5)

            # No startable open box on this viewport -> scroll horizontally right to find newly opened boxes
            if page_idx < max_scrolls:
                logger.info(f"[RESEARCH] Scrolling Research Tree right (page {page_idx + 1}/{max_scrolls})...")
                self.swipe_research_tree_right()

        return False, None

    def check_academy_research(self, city_screen: np.ndarray) -> int | None:
        logger.info("--- 4. Checking Academy Research ---")
        opened = self.find_and_tap(city_screen, "templates/academy_research_bubble.png", threshold=0.78) or self.find_and_tap(
            city_screen, "templates/research_menu.png", threshold=0.78
        )
        if not opened:
            return None

        time.sleep(1.4)
        screen, ocr_items = self.capture_state()
        self._capture_first_seen_screen(screen, "research_menu", ocr_items)

        # 1. Claim finished research or tap existing Help handshake bubble immediately
        if self.tap_text_ocr(ocr_items, ["Complete", "Claim", "Collect"]):
            time.sleep(1.0)
            screen, ocr_items = self.capture_state()

        if self._tap_research_help_bubble(screen, ocr_items):
            time.sleep(0.7)
            screen, ocr_items = self.capture_state()

        research_timer: int | None = extract_research_tree_timer(ocr_items)
        if not research_timer:
            research_btns = self.find_all_matches(screen, "templates/research_btn.png")
            existing_timers = self.extract_active_screen_timers(
                screen, ocr_items, idle_button_points=research_btns, idle_keywords=("research",)
            )
            if existing_timers:
                research_timer = min(existing_timers)

        # 2. Rotate through unlocked research categories (Production, Troops — skips grey locked Immortal/Defense)
        if not research_timer:
            start_idx = int(getattr(self, "_research_cat_idx", 0)) % len(RESEARCH_TREE_CATEGORIES)
            ordered_cats = [
                RESEARCH_TREE_CATEGORIES[(start_idx + offset) % len(RESEARCH_TREE_CATEGORIES)]
                for offset in range(len(RESEARCH_TREE_CATEGORIES))
            ]
            self._research_cat_idx = (start_idx + 1) % len(RESEARCH_TREE_CATEGORIES)

            for cat in ordered_cats:
                cur_screen, cur_ocr = self.capture_state()
                if not self._enter_research_category(cur_screen, cur_ocr, cat):
                    continue
                done_or_active, found_timer = self._try_start_research_on_current_tree(max_scrolls=3)
                if found_timer:
                    research_timer = found_timer
                if done_or_active:
                    break

        if research_timer:
            self.brain = save_brain(active_timers_update={"Academy Research": research_timer})
        elif "Academy Research" in self.brain.get("active_timers", {}):
            self.brain = save_brain(active_timers_update={"Academy Research": 0})

        # 3. Cleanly exit Tech Tree + Academy Hall back to City view
        for _ in range(2):
            exit_screen, _ = self.capture_state()
            if self.find_and_tap(exit_screen, "templates/close_btn.png"):
                time.sleep(0.5)
                continue
            if self.find_and_tap(exit_screen, "templates/back_arrow.png"):
                time.sleep(0.8)
            else:
                break
        return research_timer if (research_timer and research_timer > 0) else None

    def choose_next_daily_resource(self) -> dict[str, Any]:
        """Cycles daily through all 4 resource types: Farm, Logging Camp, Stone Deposit, Iron."""
        idx = int(getattr(self, "_daily_resource_idx", 0)) % len(DAILY_RESOURCE_TYPES)
        spec = DAILY_RESOURCE_TYPES[idx]
        self._daily_resource_idx = (idx + 1) % len(DAILY_RESOURCE_TYPES)
        return spec

    def _ensure_ungathered_only_checked(
        self, search_screen: np.ndarray, search_ocr: list[tuple[str, str, int, int]]
    ) -> bool:
        """
        Ensures 'Search Ungathered Targets Only' is checked in the World Resource Search
        panel so the bot never targets resource tiles occupied by other players.
        """
        matches = self.find_all_matches(
            search_screen, "templates/search_ungathered_only.png", threshold=0.78
        )
        if matches:
            cx, cy = matches[0]
            # Tap the circular checkbox on the left side of the matched box
            self.tap(max(10, cx - 120), cy)
            logger.info("[FARMING] Enabled 'Search Ungathered Targets Only' filter.")
            time.sleep(0.4)
            return True
        return False

    def _locate_and_tap_world_target(
        self, target_keywords: list[str], action_word: str
    ) -> bool:
        _, map_ocr = self.capture_state()
        if not self.tap_text_ocr(map_ocr, target_keywords, "world_map_center"):
            logger.info(f"[WORLD] Target {target_keywords} not detected in map viewport; skipping.")
            return False

        time.sleep(1.2)
        panel_screen, panel_ocr = self.capture_state()

        if action_word == "Attack":
            engaged = self.find_and_tap(panel_screen, "templates/attack_btn.png") or self.tap_text_ocr(
                panel_ocr, ["Attack"]
            )
        else:
            # Strict Anti-Occupied Guard: NEVER gather/attack a resource tile owned by another player
            occupied, reason = is_resource_node_occupied(panel_ocr)
            if occupied:
                logger.warning(
                    f"[FARMING SAFETY] Skipping resource node — tile appears occupied or unsafe ({reason})."
                )
                self.find_and_tap(panel_screen, "templates/close_btn.png")
                return False
            engaged = self.find_and_tap(panel_screen, "templates/gather_btn.png") or self.tap_text_ocr(
                panel_ocr, ["Gather"]
            )

        if not engaged:
            logger.info(f"[WORLD] '{action_word}' button not found after selecting target; skipping.")
            return False

        time.sleep(1.2)
        march_screen, march_ocr = self.capture_state()
        if action_word != "Attack" and is_pvp_or_occupied_warning(march_ocr):
            logger.warning(
                "[FARMING SAFETY] Aborting gather — PvP / already-occupied warning dialog detected!"
            )
            if not self.tap_text_ocr(march_ocr, ["Cancel"]):
                self.find_and_tap(march_screen, "templates/close_btn.png")
            return False

        if action_word != "Attack":
            if self.find_and_tap(march_screen, "templates/gather_confirm_btn.png", threshold=0.78):
                return True
            return self.tap_text_ocr(march_ocr, ["Gather", "March", "Deploy", "Send"])

        return self.tap_text_ocr(march_ocr, ["March", "Deploy", "Send"])

    def choose_world_activity(self, rng_value: float | None = None) -> str:
        """Selects 'gnome' or 'resource' weighted by learned brain task_scores."""
        override = getattr(self, "_planner_world_override", None)
        if override in ("gnome", "resource"):
            self._planner_world_override = None
            return override
        task_scores = (self.brain or {}).get("task_scores", {})
        prev_act = getattr(self, "_last_completed_action", None)
        gnome_score = float(task_scores.get("Gnome Hunting", 7.0))
        res_score = float(task_scores.get("Resource Gathering", 7.5))
        try:
            gnome_score += compute_pattern_tiebreaker_bonus(prev_act, "gnome_hunt")
            res_score += compute_pattern_tiebreaker_bonus(prev_act, "gather")
        except Exception:
            pass
        # Shift base 0.35 probability smoothly with score differential, clamped to [0.15, 0.85]
        if rng_value is not None:
            gnome_prob = max(0.15, min(0.85, 0.35 + (gnome_score - res_score) * 0.08))
            return "gnome" if rng_value < gnome_prob else "resource"
        pairs = sorted([(gnome_score, "gnome"), (res_score, "resource")], key=lambda it: -it[0])
        chosen_pair, _ = select_epsilon_greedy(pairs, epsilon=EPSILON_EXPLORE)
        return chosen_pair[1]

    def get_task_execution_plan(self, rng_value: float | None = None) -> list[str]:
        """Orders cycle stages from learned brain task_scores and skips heavily penalized tasks."""
        task_scores = (self.brain or {}).get("task_scores", {})
        b_scores = (self.brain or {}).get("building_scores", {})
        top_building = max((float(v) for v in b_scores.values()), default=8.0)
        prev_act = getattr(self, "_last_completed_action", None)

        def _stage_bonus(actions: tuple[str, ...]) -> float:
            try:
                return max((compute_pattern_tiebreaker_bonus(prev_act, a) for a in actions), default=0.0)
            except Exception:
                return 0.0

        stage_scores = [
            ("city_claims", float(task_scores.get("Alliance Help", 10.0)) + _stage_bonus(("alliance_help",)), 0),
            ("buildings", top_building, 1),
            (
                "military",
                max(
                    float(task_scores.get("Collect Troops", 9.5)) + _stage_bonus(("collect",)),
                    float(task_scores.get("Train Troops", 9.0)) + _stage_bonus(("train",)),
                    float(task_scores.get("Heal Wounded", 8.0)) + _stage_bonus(("heal",)),
                ),
                2,
            ),
            ("research", float(task_scores.get("Academy Research", 8.5)) + _stage_bonus(("research",)), 3),
            (
                "world",
                max(
                    float(task_scores.get("Resource Gathering", 7.5)) + _stage_bonus(("gather",)),
                    float(task_scores.get("Gnome Hunting", 7.0)) + _stage_bonus(("gnome_hunt",)),
                ),
                4,
            ),
        ]
        stage_scores.sort(key=lambda item: (-item[1], item[2]))

        plan: list[str] = []
        for stage, score, _ in stage_scores:
            roll = random.random() if rng_value is None else rng_value
            if score <= -3.0 and roll > 0.15:
                logger.info(f"[SKIP TASK] Skipping '{stage}' stage (learned score: {score:.2f})")
                continue
            plan.append(stage)
        if rng_value is None and len(plan) > 2:
            # Epsilon-greedy stage ordering exploration (keep 'city_claims' first if present)
            head = ["city_claims"] if plan[0] == "city_claims" else []
            rest = plan[1:] if head else list(plan)
            picked, explored_stage = select_epsilon_greedy(rest, epsilon=EPSILON_EXPLORE)
            if explored_stage:
                rest = [picked] + [s for s in rest if s != picked]
                plan = head + rest
        return plan

    def _extract_march_return_timers(
        self, ocr_items: list[tuple[str, str, int, int]]
    ) -> list[int]:
        x_max = int(0.30 * self.screen_w)
        y_min = int(0.12 * self.screen_h)
        y_max = int(0.65 * self.screen_h)
        timers: list[int] = []
        for _, raw, cx, cy in ocr_items:
            if cx <= x_max and y_min <= cy <= y_max:
                secs = self._parse_timer_seconds(raw, allow_mmss=True)
                if secs and secs > 0:
                    timers.append(secs)
        return sorted(timers)

    def farm_world_and_gnomes(
        self, city_screen: np.ndarray, city_ocr: list[tuple[str, str, int, int]]
    ) -> int | None:
        logger.info("--- 5. Checking World Map (Resource Farming & Gnome Hunting) ---")
        entered_world = self.find_and_tap(city_screen, "templates/world_btn.png") or self.tap_text_ocr(
            city_ocr, ["World"], "world_city_toggle"
        )
        if not entered_world:
            return None

        time.sleep(2.5)
        world_screen, world_ocr = self.capture_state()
        self._capture_first_seen_screen(world_screen, "world_map", world_ocr)
        march_timers = self._extract_march_return_timers(world_ocr)
        if self.find_and_tap(world_screen, "templates/free_claim_btn.png"):
            time.sleep(0.6)
            world_screen, world_ocr = self.capture_state()
            march_timers = self._extract_march_return_timers(world_ocr) or march_timers

        if self.find_and_tap(world_screen, "templates/search_btn.png"):
            time.sleep(1.2)
            search_screen, search_ocr = self.capture_state()
            do_gnome_hunt = self.choose_world_activity() == "gnome"

            if do_gnome_hunt and self.tap_text_ocr(search_ocr, ["Gnome", "Gnomes"], "world_search_panel"):
                logger.info("[WORLD] Searching for Gnome camp...")
                time.sleep(0.8)
                btn_screen, btn_ocr = self.capture_state()
                if self.find_and_tap(btn_screen, "templates/world_search_confirm_btn.png") or self.tap_text_ocr(
                    btn_ocr, ["Search"], "world_search_panel"
                ):
                    time.sleep(2.0)
                    t_march_start = time.monotonic()
                    march_act_id = self._telemetry_log_action("march", target="Gnome Hunting", params={"activity": "gnome"})
                    march_sent = self._locate_and_tap_world_target(["Gnome", "Lv"], "Attack")
                    self._telemetry_log_outcome(
                        march_act_id,
                        bool(march_sent),
                        time.monotonic() - t_march_start,
                        "dispatched" if march_sent else "target_or_march_not_found",
                    )
                    if march_sent:
                        self.brain = save_brain(
                            task_deltas={"Gnome Hunting": 0.5},
                            stat_deltas={"gnomes_hunted": 1},
                        )
                        logger.info("[GNOME HUNT] Dispatched march to attack Gnome!")
                        diary("Gnome hunted")
                        time.sleep(1.0)
            else:
                res_spec = self.choose_next_daily_resource()
                resource_label = res_spec["name"]
                logger.info(
                    f"[WORLD] Searching for ungathered {resource_label} ({res_spec['resource']}) node..."
                )
                self._ensure_ungathered_only_checked(search_screen, search_ocr)
                search_screen, search_ocr = self.capture_state()
                selected_res = self.find_and_tap(search_screen, res_spec["template"]) or self.tap_text_ocr(
                    search_ocr, res_spec["ocr"], "world_search_panel"
                )
                if selected_res:
                    time.sleep(0.8)
                    btn_screen, btn_ocr = self.capture_state()
                    if self.find_and_tap(btn_screen, "templates/world_search_confirm_btn.png") or self.tap_text_ocr(
                        btn_ocr, ["Search"], "world_search_panel"
                    ):
                        time.sleep(2.0)
                        node_keywords = list(res_spec["ocr"]) + ["Farm", "Logging", "Stone", "Iron", "Lv"]
                        t_march_start = time.monotonic()
                        march_act_id = self._telemetry_log_action(
                            "march",
                            target=resource_label,
                            params={"activity": "resource", "resource": res_spec["resource"]},
                        )
                        march_sent = self._locate_and_tap_world_target(node_keywords, "Gather")
                        self._telemetry_log_outcome(
                            march_act_id,
                            bool(march_sent),
                            time.monotonic() - t_march_start,
                            f"gather_{res_spec['resource'].lower()}" if march_sent else "target_or_march_not_found",
                        )
                        if march_sent:
                            self.brain = save_brain(
                                task_deltas={"Resource Gathering": 0.5},
                                stat_deltas={"resources_farmed": 1},
                            )
                            logger.info(
                                f"[FARMING] Dispatched march to gather ungathered {resource_label}!"
                            )
                            diary(f"Resources gathered: {resource_label} ({res_spec['resource']})")
                            time.sleep(1.0)

        time.sleep(1.0)
        return_screen, return_ocr = self.capture_state()
        post_marches = self._extract_march_return_timers(return_ocr)
        if post_marches:
            march_timers = post_marches
        self._last_march_timers = march_timers
        if self.find_and_tap(return_screen, "templates/close_btn.png"):
            time.sleep(0.6)
            return_screen, return_ocr = self.capture_state()
        if not self.find_and_tap(return_screen, "templates/city_btn.png"):
            self.tap_text_ocr(return_ocr, ["City", "Territory"], "world_city_toggle")
        time.sleep(2.5)
        return min(march_timers) if march_timers else None

    def _log_human_pause_countdown(self, now: float | None = None) -> int:
        """Logs the reducing 60s human-intervention resume countdown line."""
        is_paused, rem, _ = get_human_pause_remaining_seconds(now=now)
        if is_paused and rem > 0.0:
            rem_s = max(1, min(int(HUMAN_PAUSE_WINDOW_SECONDS), int(rem + 0.999)))
        else:
            started = getattr(self, "_human_pause_started_mono", None)
            if started is None:
                started = time.monotonic()
                self._human_pause_started_mono = started
            elapsed = max(0.0, time.monotonic() - float(started))
            rem_s = max(1, min(int(HUMAN_PAUSE_WINDOW_SECONDS), int((HUMAN_PAUSE_WINDOW_SECONDS - elapsed) + 0.999)))
        if rem_s != getattr(self, "_last_pause_timer_logged", None):
            self._last_pause_timer_logged = rem_s
            logger.info(f"[PAUSED TIMER] Bot start in {rem_s}s (resets on your tap).")
        return rem_s

    def _interruptible_sleep(self, total_seconds: float) -> bool:
        """
        Sleeps up to `total_seconds` in 5-second increments so if the user taps
        during a cycle wait, the bot yields immediately and restores 60s after
        the user stops playing. Returns True if interrupted by human play.
        """
        remaining = max(0.0, float(total_seconds))
        while remaining > 0.0:
            chunk = min(5.0, remaining)
            time.sleep(chunk)
            remaining -= chunk
            if remaining <= 0.0:
                break
            paused, _ = should_pause_for_human_play()
            if paused:
                if not getattr(self, "_was_paused_for_human", False):
                    logger.info("[PAUSED] You are playing - bot stepped aside.")
                    self._was_paused_for_human = True
                    self._last_pause_timer_logged = None
                    self._human_pause_started_mono = time.monotonic()
                    self._log_human_pause_countdown()
                return True
        return False

    def run(self) -> None:
        if not getattr(self, "_current_diary_date", None):
            self._current_diary_date = date_str_for()
        self._was_paused_for_human = bool(getattr(self, "_was_paused_for_human", False))
        self._last_full_task_restore_ts = float(getattr(self, "_last_full_task_restore_ts", 0.0) or 0.0)
        self._same_screen_count = int(getattr(self, "_same_screen_count", 0) or 0)
        try:
            while True:
                try:
                    today_str = date_str_for()
                    if today_str != self._current_diary_date:
                        append_diary_summary(
                            date_str=self._current_diary_date,
                            reason="Midnight rollover",
                            brain=getattr(self, "brain", None),
                            recoveries=int(getattr(self, "_session_recoveries", 0)),
                        )
                        self._session_recoveries = 0
                        self._current_diary_date = today_str
                    cfg = self._sync_reliability_settings()
                    self.brain = load_brain()

                    paused, _pause_reason = should_pause_for_human_play()
                    if paused:
                        if not self._was_paused_for_human:
                            logger.info("[PAUSED] You are playing - bot stepped aside.")
                            self._was_paused_for_human = True
                            self._last_pause_timer_logged = None
                            self._human_pause_started_mono = time.monotonic()
                        self._log_human_pause_countdown()
                        try:
                            reflect_daily(last_active_ts=getattr(self, "_last_bot_action_ts", None))
                        except Exception as exc:
                            logger.debug(f"[REFLECT] Pause reflection skipped: {exc}")
                        time.sleep(5)
                        continue

                    if self._was_paused_for_human:
                        self._was_paused_for_human = False
                        self._last_pause_timer_logged = None
                        self._human_pause_started_mono = None
                        logger.info("[RESUME] You stopped playing - bot is playing again.")
                        self.recover_to_city()

                    if not self.ensure_game_foreground():
                        time.sleep(15)
                        continue

                    # Keep Ollama AI model resolution fresh whenever Ollama planner or vision is enabled
                    if getattr(self, "use_vision", True) or self.is_ollama_planner_enabled():
                        try:
                            self._refresh_ollama_availability(force=False)
                        except Exception:
                            pass

                    sched_state = self._get_daily_scheduler().refresh_schedule()
                    self._due_daily_tasks = list(sched_state.get("due_tasks") or [])
                    if sched_state.get("reset_occurred") or self._due_daily_tasks:
                        logger.info(
                            f"[SCHEDULER] Server day {sched_state['reset_key']} — due daily tasks: "
                            f"{self._due_daily_tasks}"
                        )

                    self.any_template_matched_this_cycle = False
                    self._cycle_matched_templates = {}
                    cur_cycles = int((self.brain or {}).get("stats", {}).get("cycles", 0)) + 1
                    last_decay = int((self.brain or {}).get("telemetry", {}).get("last_decay_cycle", 0))
                    do_decay = (cur_cycles - last_decay) >= DECAY_INTERVAL_CYCLES
                    self.brain = save_brain(stat_deltas={"cycles": 1}, apply_decay=do_decay)
                    if do_decay:
                        logger.info(f"[ADAPTIVE] Applied periodic score decay toward defaults (cycle {cur_cycles}).")

                    city_screen, city_ocr = self.capture_state()
                    prev_frame = getattr(self, "_last_cycle_frame", None)
                    prev_ocr = getattr(self, "_last_cycle_ocr", None)
                    if prev_frame is not None and self._frames_unchanged(prev_frame, city_screen, prev_ocr, city_ocr):
                        self._same_screen_count = int(getattr(self, "_same_screen_count", 0)) + 1
                    else:
                        self._same_screen_count = 0
                        self.mark_step_progress(page_sig="cycle_frame")
                    self._last_cycle_frame = city_screen
                    self._last_cycle_ocr = list(city_ocr) if isinstance(city_ocr, list) else []

                    self.clear_popups(city_screen, city_ocr)
                    self.verify_page_progress_or_return_home(
                        city_screen,
                        city_ocr,
                        step_name="cycle_start",
                        allow_on_city_sleep=(self._same_screen_count < FREEZE_THRESHOLD_CYCLES),
                    )

                    game_state = build_game_state(
                        ocr_items=city_ocr,
                        matched_templates=self._cycle_matched_templates,
                        screen=city_screen,
                        brain=self.brain,
                        march_timers=getattr(self, "_last_march_timers", None),
                        screen_w=self.screen_w,
                        screen_h=self.screen_h,
                    )
                    self.last_game_state = game_state
                    self.current_state_id = self._telemetry_log_state(game_state)
                    if getattr(game_state, "screen_type", "unknown") == "unknown":
                        sig = self._ocr_screen_signature(city_ocr)
                        if not sig or sig != getattr(self, "_last_unknown_screen_sig", ""):
                            self._last_unknown_screen_sig = sig
                            capture_event_photo_async(
                                city_screen,
                                reason="unknown-screen",
                                label="unknown",
                                kind="screen",
                                note="Unknown screen detected",
                                source="bot",
                                ocr_items=city_ocr,
                                save_crop=False,
                            )
                            log_learned("[LEARNED] New screen seen, photo saved.", logger_obj=logger)
                    else:
                        self._last_unknown_screen_sig = ""
                        self._capture_first_seen_screen(
                            city_screen, str(game_state.screen_type), city_ocr
                        )

                    next_builder_timer: int | None = None
                    queue_candidates: list[int] = []
                    next_march_return: int | None = None
                    stage_plan, _ = self.select_planner_stage_order(game_state)

                    # Every 5 minutes (300s), restore & run ALL 5 task stages without skipping
                    now_restore = time.time()
                    if (now_restore - float(getattr(self, "_last_full_task_restore_ts", 0.0) or 0.0)) >= TASK_RESTORE_INTERVAL_SECONDS:
                        for req_stage in ("city_claims", "buildings", "military", "research", "world"):
                            if req_stage not in stage_plan:
                                stage_plan.append(req_stage)
                        self._last_full_task_restore_ts = now_restore

                    if getattr(self, "_due_daily_tasks", None) and "city_claims" in stage_plan:
                        stage_plan = ["city_claims"] + [s for s in stage_plan if s != "city_claims"]
                    for stage in stage_plan:
                        if stage == "city_claims":
                            city_screen, city_ocr = self.capture_state()
                            self.check_city_claims(city_screen, city_ocr)
                        elif stage == "buildings":
                            city_screen, _ = self.capture_state()
                            next_builder_timer = self.check_buildings(city_screen)
                        elif stage == "military":
                            city_screen, _ = self.capture_state()
                            mil_timer = self.check_military_and_hospital(city_screen)
                            if mil_timer and mil_timer > 0:
                                queue_candidates.append(mil_timer)
                        elif stage == "research":
                            city_screen, _ = self.capture_state()
                            res_timer = self.check_academy_research(city_screen)
                            if res_timer and res_timer > 0:
                                queue_candidates.append(res_timer)
                        elif stage == "world":
                            city_screen, city_ocr = self.capture_state()
                            march_ret = self.farm_world_and_gnomes(city_screen, city_ocr)
                            if march_ret and march_ret > 0:
                                next_march_return = march_ret

                    if not self.any_template_matched_this_cycle:
                        self._probe_screen_hud_templates(city_screen)

                    cb = self._get_circuit_breaker()
                    alerts = self._get_alert_manager()
                    stuck_thresh = float(cfg.get("stuck_alert_minutes", 30)) * 60.0
                    last_prog = float(getattr(self, "_last_progress_ts", time.time()) or time.time())
                    if (time.time() - last_prog) > stuck_thresh:
                        alerts.send_alert(
                            "stuck_over_30m",
                            "Bot Stuck >30 Minutes",
                            f"No verified progress for {int((time.time() - last_prog) // 60)} minutes.",
                        )

                    if self.any_template_matched_this_cycle:
                        self.consecutive_idle_cycles = 0
                        cb.record_healthy_cycle()
                        self._last_progress_ts = time.time()
                        # Even if HUD templates match, recover via Ollama AI + app restart when pixel+OCR stayed frozen >= 2 cycles
                        if (
                            self._same_screen_count >= FREEZE_THRESHOLD_CYCLES
                            and isinstance(getattr(np, "ndarray", None), type)
                            and isinstance(city_screen, np.ndarray)
                        ):
                            self._recover_from_freeze(city_screen, city_ocr)
                    else:
                        self.consecutive_idle_cycles += 1
                        self.brain = save_brain(telemetry_deltas={"template_miss_cycles": 1})
                        logger.warning(
                            f"No known templates matched this cycle ({self.consecutive_idle_cycles}/1) — invoking Vision recovery immediately..."
                        )
                        if self.consecutive_idle_cycles >= 1:
                            recovered = bool(self.recover_to_city())
                            cb_state = cb.record_recovery(recovered)
                            if cb_state["consecutive_3_alert"]:
                                alerts.send_alert(
                                    "consecutive_recoveries_3",
                                    "3 Consecutive Recoveries Triggered",
                                    f"consecutive_recoveries={cb_state['consecutive_recoveries']}, "
                                    f"failed_recoveries={cb_state['failed_recoveries']}",
                                )
                            if cb_state["tripped"] and cb.enabled:
                                logger.error(
                                    f"[CIRCUIT BREAKER] Stop on repeated failure: {cb_state['failed_recoveries']}/"
                                    f"{cb.max_failed_recoveries} failed recoveries. Stopping bot."
                                )
                                alerts.send_alert(
                                    "circuit_breaker_stopped",
                                    "Circuit Breaker Stopped Bot",
                                    f"Stopped after {cb_state['failed_recoveries']}/{cb.max_failed_recoveries} failed recoveries.",
                                    force=True,
                                )
                                self._stopped_by_circuit_breaker = True
                                break
                            if (not cb.enabled) and cb_state["failed_recoveries"] >= max(2, int(cb.max_failed_recoveries)):
                                logger.warning(
                                    f"[24/7 RECOVERY] {cb_state['failed_recoveries']} failed recoveries on frozen/unknown screen — escalating to Ollama AI + game restart."
                                )
                                self._recover_from_freeze(city_screen, city_ocr, force_restart=True)
                                cb.failed_recoveries = 0
                            elif self._same_screen_count >= FREEZE_THRESHOLD_CYCLES and not recovered:
                                self._recover_from_freeze(city_screen, city_ocr)
                            self.consecutive_idle_cycles = 0
                            continue  # Immediately start a fresh cycle after recovering!

                    try:
                        detect_and_store_skills_from_history()
                    except Exception as exc:
                        logger.debug(f"[SKILLS] Detection skipped: {exc}")

                    try:
                        reflect_daily(last_active_ts=getattr(self, "_last_bot_action_ts", None))
                    except Exception as exc:
                        logger.debug(f"[REFLECT] Cycle reflection skipped: {exc}")

                    next_queue_timer = min(queue_candidates) if queue_candidates else None
                    sleep_seconds, soonest_secs, wake_source = compute_wakeup_sleep(
                        next_builder_timer=next_builder_timer,
                        next_queue_timer=next_queue_timer,
                        next_march_return=next_march_return,
                        brain=self.brain,
                        max_sleep=TASK_RESTORE_INTERVAL_SECONDS,
                        fallback_sleep=TASK_RESTORE_INTERVAL_SECONDS,
                    )
                    if soonest_secs is not None:
                        logger.info(
                            f"[WAKEUP] Next {wake_source} timer: {soonest_secs}s -> "
                            f"sleeping {int(sleep_seconds)}s (max {TASK_RESTORE_INTERVAL_SECONDS}s).\n"
                        )
                    else:
                        logger.info(
                            f"[WAKEUP] No active timers; sleeping {int(sleep_seconds)}s (max {TASK_RESTORE_INTERVAL_SECONDS}s).\n"
                        )

                    # Never sleep on a lingering overlay (e.g. Mission / Alliance Gifts); return to City home first
                    pre_sleep_screen, pre_sleep_ocr = self.capture_state()
                    if pre_sleep_screen is not None and not self._check_on_city_screen(pre_sleep_screen, pre_sleep_ocr):
                        healthy_pre_sleep = self.verify_page_progress_or_return_home(
                            pre_sleep_screen,
                            pre_sleep_ocr,
                            step_name="pre_sleep_home_check",
                            allow_on_city_sleep=True,
                        )
                        if healthy_pre_sleep:
                            has_overlay_signal = (
                                self._is_back_arrow_screen_ocr(pre_sleep_ocr)
                                or any(
                                    self._NON_CITY_OCR_BLOCKLIST.search(f"{cl} {rw}")
                                    for cl, rw, _, _ in (pre_sleep_ocr or [])
                                )
                                or bool(self.find_all_matches(pre_sleep_screen, "templates/back_arrow.png"))
                                or self.has_any_close_button(pre_sleep_screen)
                            )
                            if has_overlay_signal:
                                self._exit_overlay_to_city()

                    self._interruptible_sleep(sleep_seconds)
                    self.mark_step_progress(page_sig="home")

                except UserTookOver:
                    self._was_paused_for_human = True
                    logger.info("[PAUSED] You are playing - bot stepped aside.")
                    time.sleep(5)
                    continue
                except KeyboardInterrupt:
                    logger.info("Bot stopped by user.")
                    break
                except Exception as e:
                    logger.exception(f"Error encountered: {e}")
                    time.sleep(10)
        finally:
            diary("Bot stopped")
            append_diary_summary(
                date_str=getattr(self, "_current_diary_date", None) or date_str_for(),
                reason="Bot stopped",
                brain=getattr(self, "brain", None),
                recoveries=int(getattr(self, "_session_recoveries", 0)),
            )


if __name__ == "__main__":
    enforce_single_instance(BOT_PID_FILE)
    atexit.register(release_single_instance, BOT_PID_FILE)
    try:
        parser = argparse.ArgumentParser(description="Infinity Kingdom Autonomous RL/OCR/Vision Bot")
        parser.add_argument(
            "--reset-brain",
            action="store_true",
            help="Reset agent_brain.json from agent_brain.default.json before starting.",
        )
        parser.add_argument(
            "--vision-model",
            default="moondream",
            help="Local Ollama vision model name for recovery/eyes (default: moondream).",
        )
        parser.add_argument(
            "--no-vision",
            action="store_true",
            help="Disable Ollama Vision fallback.",
        )
        parser.add_argument(
            "--debug",
            action="store_true",
            help="Enable verbose debug logging and diagnostic screen captures.",
        )
        args = parser.parse_args()

        if args.reset_brain:
            reset_brain()
            logger.info("Reset agent_brain.json to default priorities.")

        agent = IKAutomationAgent(
            vision_model=args.vision_model,
            use_vision=not args.no_vision,
            debug=args.debug,
        )
        agent.run()
    finally:
        release_single_instance(BOT_PID_FILE)