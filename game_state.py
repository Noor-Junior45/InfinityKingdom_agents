from dataclasses import asdict, dataclass, field
from contextlib import contextmanager
import ctypes
import ctypes.wintypes
import datetime
import json
import os
import re
import sqlite3
import threading
import time
from typing import Any, Iterator

from brain_lock import (
    BUILDING_WHITELIST,
    DECISION_TYPES,
    get_data_dir,
    sync_autonomy_from_shadow_stats,
)

_DEFAULT_DATA_DIR = get_data_dir()
DATA_DIR = _DEFAULT_DATA_DIR
_DEFAULT_DB_FILE = os.path.join(_DEFAULT_DATA_DIR, "game_state.db")
DB_FILE = _DEFAULT_DB_FILE

RETENTION_DAYS = 90
RETENTION_SECONDS = RETENTION_DAYS * 86400
USER_ACTIVITY_PAUSE_SECONDS = 600
MAX_CYCLE_WAKEUP_SECONDS = 600
SHADOW_PREDICTION_INTERVAL_SECONDS = 300.0
ROLLING_AGREEMENT_WINDOW = 50

_DB_LOCK = threading.RLock()
_RESOURCE_NAMES = ("food", "wood", "stone", "iron", "gold", "gems")


@dataclass
class GameState:
    timestamp: float = field(default_factory=time.time)
    builder_slots: list[dict[str, Any]] = field(default_factory=list)
    resources: dict[str, int] = field(default_factory=dict)
    resources_near_cap: list[str] = field(default_factory=list)
    march_slots_free: int = 0
    troop_queues: dict[str, dict[str, Any]] = field(default_factory=dict)
    alliance_help_available: bool = False
    open_prerequisites: dict[str, list[str]] = field(default_factory=dict)
    screen_type: str = "unknown"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _resolve_db_path(db_path: str | None = None) -> str:
    if db_path:
        return str(db_path)
    if DB_FILE != _DEFAULT_DB_FILE:
        return DB_FILE
    if DATA_DIR != _DEFAULT_DATA_DIR:
        return os.path.join(DATA_DIR, "game_state.db")
    return os.path.join(get_data_dir(), "game_state.db")


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS states (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp REAL NOT NULL,
            screen_type TEXT NOT NULL,
            builder_slots TEXT NOT NULL,
            resources TEXT NOT NULL,
            resources_near_cap TEXT NOT NULL,
            march_slots_free INTEGER NOT NULL,
            troop_queues TEXT NOT NULL,
            alliance_help_available INTEGER NOT NULL,
            open_prerequisites TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_states_timestamp ON states(timestamp);

        CREATE TABLE IF NOT EXISTS actions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp REAL NOT NULL,
            state_id INTEGER REFERENCES states(id) ON DELETE SET NULL,
            action TEXT NOT NULL,
            target TEXT NOT NULL,
            params TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'bot',
            decision_type TEXT NOT NULL DEFAULT '',
            "match" INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_actions_timestamp ON actions(timestamp);

        CREATE TABLE IF NOT EXISTS outcomes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp REAL NOT NULL,
            action_id INTEGER NOT NULL REFERENCES actions(id) ON DELETE CASCADE,
            verified INTEGER NOT NULL,
            seconds_to_result REAL NOT NULL,
            notes TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_outcomes_timestamp ON outcomes(timestamp);
        CREATE INDEX IF NOT EXISTS idx_outcomes_action_id ON outcomes(action_id);

        CREATE TABLE IF NOT EXISTS shadow_comparisons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp REAL NOT NULL,
            decision_type TEXT NOT NULL,
            prediction_action_id INTEGER REFERENCES actions(id) ON DELETE SET NULL,
            human_action_id INTEGER REFERENCES actions(id) ON DELETE CASCADE,
            predicted_action TEXT NOT NULL,
            human_action TEXT NOT NULL,
            "match" INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_shadow_comp_type_ts ON shadow_comparisons(decision_type, timestamp);

        CREATE TABLE IF NOT EXISTS decision_type_stats (
            decision_type TEXT PRIMARY KEY,
            total INTEGER NOT NULL DEFAULT 0,
            matches INTEGER NOT NULL DEFAULT 0,
            rolling_agreement_pct REAL NOT NULL DEFAULT 0.0,
            updated_at REAL NOT NULL DEFAULT 0.0
        );

        CREATE TABLE IF NOT EXISTS planner_decisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp REAL NOT NULL,
            state_id INTEGER REFERENCES states(id) ON DELETE SET NULL,
            chosen TEXT NOT NULL,
            reason TEXT NOT NULL,
            confidence REAL NOT NULL,
            fallback_used INTEGER NOT NULL,
            model TEXT NOT NULL DEFAULT '',
            latency_ms INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_planner_decisions_ts ON planner_decisions(timestamp);

        CREATE TABLE IF NOT EXISTS patterns_sequence (
            prev_action TEXT NOT NULL,
            next_action TEXT NOT NULL,
            count INTEGER NOT NULL DEFAULT 0,
            last_seen REAL NOT NULL DEFAULT 0.0,
            PRIMARY KEY (prev_action, next_action)
        );
        CREATE INDEX IF NOT EXISTS idx_patterns_seq_prev ON patterns_sequence(prev_action, count DESC);

        CREATE TABLE IF NOT EXISTS patterns_time (
            action TEXT NOT NULL,
            hour INTEGER NOT NULL,
            count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (action, hour)
        );

        CREATE TABLE IF NOT EXISTS patterns_popup (
            popup_kind TEXT NOT NULL,
            next_action TEXT NOT NULL,
            count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (popup_kind, next_action)
        );

        CREATE TABLE IF NOT EXISTS patterns_favorites (
            action TEXT PRIMARY KEY,
            target TEXT NOT NULL DEFAULT '',
            count INTEGER NOT NULL DEFAULT 0,
            first_after_pause_count INTEGER NOT NULL DEFAULT 0,
            last_seen REAL NOT NULL DEFAULT 0.0
        );

        CREATE TABLE IF NOT EXISTS patterns_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS patterns_announced (
            pattern_key TEXT NOT NULL,
            day_str TEXT NOT NULL,
            announced_at REAL NOT NULL DEFAULT 0.0,
            PRIMARY KEY (pattern_key, day_str)
        );
        """
    )
    existing_cols = {row[1] for row in conn.execute("PRAGMA table_info(actions)").fetchall()}
    if "source" not in existing_cols:
        conn.execute("ALTER TABLE actions ADD COLUMN source TEXT NOT NULL DEFAULT 'bot'")
    if "decision_type" not in existing_cols:
        conn.execute("ALTER TABLE actions ADD COLUMN decision_type TEXT NOT NULL DEFAULT ''")
    if "match" not in existing_cols:
        conn.execute('ALTER TABLE actions ADD COLUMN "match" INTEGER')
    conn.execute("CREATE INDEX IF NOT EXISTS idx_actions_source_ts ON actions(source, timestamp)")
    for dtype in DECISION_TYPES:
        conn.execute(
            "INSERT OR IGNORE INTO decision_type_stats (decision_type, total, matches, rolling_agreement_pct, updated_at) VALUES (?, 0, 0, 0.0, 0.0)",
            (dtype,),
        )


@contextmanager
def _db_connection(db_path: str | None = None) -> Iterator[sqlite3.Connection]:
    resolved = _resolve_db_path(db_path)
    parent = os.path.dirname(os.path.abspath(resolved))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with _DB_LOCK:
        last_exc: Exception | None = None
        conn: sqlite3.Connection | None = None
        for attempt in range(4):
            try:
                conn = sqlite3.connect(resolved, timeout=15.0, check_same_thread=False)
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA busy_timeout = 5000")
                conn.execute("PRAGMA journal_mode = WAL")
                conn.execute("PRAGMA foreign_keys = ON")
                _ensure_schema(conn)
                break
            except sqlite3.OperationalError as exc:
                last_exc = exc
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:
                        pass
                    conn = None
                if "locked" in str(exc).lower() and attempt < 3:
                    time.sleep(0.05 * (attempt + 1))
                    continue
                raise
        if conn is None:
            raise last_exc or RuntimeError("Failed to open telemetry SQLite connection")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def init_db(db_path: str | None = None) -> str:
    resolved = _resolve_db_path(db_path)
    with _db_connection(resolved):
        pass
    return resolved


def _prune_conn(conn: sqlite3.Connection, cutoff_ts: float) -> dict[str, int]:
    """
    Prunes old bot-telemetry rows only.
    NEVER deletes human actions (source='human'), outcomes linked to human actions,
    shadow_comparisons, or any learned pattern tables (patterns_*).
    """
    cur_pd = conn.execute("DELETE FROM planner_decisions WHERE timestamp < ?", (cutoff_ts,))
    cur_o = conn.execute(
        """
        DELETE FROM outcomes
        WHERE (timestamp < ? OR action_id IN (SELECT id FROM actions WHERE timestamp < ? AND source != 'human'))
          AND action_id NOT IN (SELECT id FROM actions WHERE source = 'human')
        """,
        (cutoff_ts, cutoff_ts),
    )
    cur_a = conn.execute(
        "DELETE FROM actions WHERE timestamp < ? AND source != 'human'",
        (cutoff_ts,),
    )
    cur_s = conn.execute("DELETE FROM states WHERE timestamp < ?", (cutoff_ts,))
    return {
        "planner_decisions": int(cur_pd.rowcount or 0),
        "shadow_comparisons": 0,
        "outcomes": int(cur_o.rowcount or 0),
        "actions": int(cur_a.rowcount or 0),
        "states": int(cur_s.rowcount or 0),
    }


def prune_old_rows(
    retention_days: float = RETENTION_DAYS,
    now: float | None = None,
    db_path: str | None = None,
) -> dict[str, int]:
    cur_now = float(now if now is not None else time.time())
    cutoff = cur_now - max(0.0, float(retention_days)) * 86400.0
    with _db_connection(db_path) as conn:
        return _prune_conn(conn, cutoff)


def log_state(
    state: GameState | dict[str, Any],
    db_path: str | None = None,
    prune: bool = True,
    now: float | None = None,
) -> int:
    data = state.to_dict() if isinstance(state, GameState) else dict(state or {})
    ts = float(data.get("timestamp") or (now if now is not None else time.time()))
    cutoff = float(now if now is not None else time.time()) - RETENTION_SECONDS
    with _db_connection(db_path) as conn:
        if prune:
            _prune_conn(conn, cutoff)
        cur = conn.execute(
            """
            INSERT INTO states (
                timestamp,
                screen_type,
                builder_slots,
                resources,
                resources_near_cap,
                march_slots_free,
                troop_queues,
                alliance_help_available,
                open_prerequisites
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ts,
                str(data.get("screen_type") or "unknown"),
                json.dumps(data.get("builder_slots") or []),
                json.dumps(data.get("resources") or {}),
                json.dumps(data.get("resources_near_cap") or []),
                int(data.get("march_slots_free") or 0),
                json.dumps(data.get("troop_queues") or {}),
                1 if data.get("alliance_help_available") else 0,
                json.dumps(data.get("open_prerequisites") or {}),
            ),
        )
        return int(cur.lastrowid)


def action_to_decision_type(canonical_action: str) -> str:
    """Maps canonical action strings to one of ('builders', 'troops', 'research', 'world') or ''."""
    act = str(canonical_action or "").strip().lower()
    if act.startswith("upgrade:") or act == "upgrade":
        return "builders"
    if act in ("train", "heal", "collect"):
        return "troops"
    if act == "research":
        return "research"
    if act in ("gather", "gnome_hunt"):
        return "world"
    return ""


def log_action(
    action: str,
    target: str = "",
    params: dict[str, Any] | str | None = None,
    state_id: int | None = None,
    source: str = "bot",
    decision_type: str | None = None,
    match: bool | None = None,
    db_path: str | None = None,
    timestamp: float | None = None,
) -> int:
    ts = float(timestamp if timestamp is not None else time.time())
    if isinstance(params, str):
        params_json = params
    else:
        params_json = json.dumps(params if params is not None else {})
    dtype = action_to_decision_type(action) if decision_type is None else str(decision_type or "")
    match_val = None if match is None else (1 if match else 0)
    with _db_connection(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO actions (timestamp, state_id, action, target, params, source, decision_type, "match")
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (ts, state_id, str(action or ""), str(target or ""), params_json, str(source or "bot"), dtype, match_val),
        )
        return int(cur.lastrowid)


def log_outcome(
    action_id: int,
    verified: bool,
    seconds_to_result: float = 0.0,
    notes: str = "",
    db_path: str | None = None,
    timestamp: float | None = None,
) -> int:
    ts = float(timestamp if timestamp is not None else time.time())
    with _db_connection(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO outcomes (timestamp, action_id, verified, seconds_to_result, notes)
            VALUES (?, ?, ?, ?, ?)
            """,
            (ts, int(action_id), 1 if verified else 0, float(seconds_to_result), str(notes or "")),
        )
        return int(cur.lastrowid)


def get_table_counts(db_path: str | None = None) -> dict[str, int]:
    with _db_connection(db_path) as conn:
        return {
            table: int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            for table in ("states", "actions", "outcomes")
        }


def _parse_compact_number(raw: str) -> int | None:
    if not raw or ":" in raw:
        return None
    cleaned = raw.strip().replace(",", "")
    m = re.search(r"(?<![\d.])(\d+(?:\.\d+)?)\s*([kmb])?\b", cleaned, re.IGNORECASE)
    if not m:
        return None
    val = float(m.group(1))
    suffix = (m.group(2) or "").lower()
    scale = {"k": 1_000, "m": 1_000_000, "b": 1_000_000_000}.get(suffix, 1)
    result = int(round(val * scale))
    return result if result >= 0 else None


def _is_red_hud_text(screen: Any, cx: int, cy: int) -> bool:
    if screen is None or not hasattr(screen, "shape") or len(screen.shape) < 3:
        return False
    h, w = int(screen.shape[0]), int(screen.shape[1])
    x1, x2 = max(0, cx - 24), min(w, cx + 24)
    y1, y2 = max(0, cy - 12), min(h, cy + 12)
    if x2 <= x1 or y2 <= y1:
        return False
    patch = screen[y1:y2, x1:x2]
    b_mean = float(patch[:, :, 0].mean())
    g_mean = float(patch[:, :, 1].mean())
    r_mean = float(patch[:, :, 2].mean())
    return r_mean >= 170.0 and (r_mean - g_mean) >= 65.0 and (r_mean - b_mean) >= 65.0


def _infer_screen_type(
    ocr_items: list[tuple[str, str, int, int]],
    matched_templates: dict[str, list[Any]] | list[str] | set[str] | None,
) -> str:
    if isinstance(matched_templates, dict):
        tpls = {os.path.basename(str(k)).lower() for k, pts in matched_templates.items() if pts}
    elif matched_templates:
        tpls = {os.path.basename(str(k)).lower() for k in matched_templates}
    else:
        tpls = set()

    text_blob = " ".join((clean or raw or "") for clean, raw, _, _ in ocr_items).lower()
    if "close_btn.png" in tpls and re.search(r"\b(condition|prerequisite|requires|speed\s*up|confirm|reconnect)\b", text_blob):
        return "popup"
    if tpls & {"builder_menu.png", "world_btn.png", "military_menu.png", "research_menu.png"}:
        return "city"
    if "city_btn.png" in tpls or "attack_btn.png" in tpls or re.search(r"\b(gnome|gather|territory)\b", text_blob):
        return "world_map"
    if "upgrade_btn.png" in tpls or re.search(r"\b(temporary builders|upgrade)\b", text_blob):
        return "building_menu"
    if "train_btn.png" in tpls or "heal_tab.png" in tpls or "complete_btn.png" in tpls:
        return "military"
    if "research_btn.png" in tpls or re.search(r"\b(academy|technology)\b", text_blob):
        return "academy"
    if "alliance_help.png" in tpls:
        return "city"
    return "unknown"


def _remaining_brain_timers(brain: dict[str, Any] | None, now: float) -> dict[str, int]:
    out: dict[str, int] = {}
    if not isinstance(brain, dict):
        return out
    for name, info in (brain.get("active_timers") or {}).items():
        if not isinstance(info, dict):
            continue
        duration = int(info.get("duration") or 0)
        started_at = float(info.get("started_at") or now)
        rem = int(round(started_at + duration - now))
        if rem > 0:
            out[str(name)] = rem
    return out


def build_game_state(
    ocr_items: list[tuple[str, str, int, int]] | None = None,
    matched_templates: dict[str, list[Any]] | list[str] | set[str] | None = None,
    screen: Any = None,
    brain: dict[str, Any] | None = None,
    active_timers: dict[str, int] | None = None,
    march_timers: list[int] | None = None,
    screen_type: str | None = None,
    screen_w: int = 1920,
    screen_h: int = 1080,
    timestamp: float | None = None,
) -> GameState:
    now = float(timestamp if timestamp is not None else time.time())
    items = list(ocr_items or [])
    merged_timers = _remaining_brain_timers(brain, now)
    for k, v in (active_timers or {}).items():
        if int(v or 0) > 0:
            merged_timers[str(k)] = int(v)

    building_set = set(BUILDING_WHITELIST)
    active_building_secs = sorted(secs for name, secs in merged_timers.items() if name in building_set and secs > 0)
    builder_slots = [{"idle": False, "seconds_left": secs} for secs in active_building_secs]
    while len(builder_slots) < 2:
        builder_slots.append({"idle": True, "seconds_left": 0})

    troop_queues: dict[str, dict[str, Any]] = {}
    has_wounded_ocr = any(
        re.search(r"\bwounded\b", f"{clean} {raw}", re.IGNORECASE)
        and (re.search(r"\b[1-9]\d*\b", raw) or not re.search(r"\b0\b", raw))
        for clean, raw, _, _ in items
    )
    for q_name in ("Train Troops", "Heal Wounded", "Academy Research"):
        secs = max(0, int(merged_timers.get(q_name, 0)))
        q_entry: dict[str, Any] = {"idle": secs <= 0, "seconds_left": secs}
        if q_name == "Heal Wounded" and has_wounded_ocr:
            q_entry["has_wounded"] = True
        troop_queues[q_name] = q_entry

    resources: dict[str, int] = {}
    resources_near_cap: list[str] = []
    top_hud_y = int(0.12 * screen_h)
    top_items = sorted(
        [(clean, raw, int(cx), int(cy)) for clean, raw, cx, cy in items if int(cy) <= top_hud_y],
        key=lambda item: item[2],
    )
    hud_slot_candidates: list[tuple[int, str, int, int, int]] = []
    for clean, raw, cx, cy in top_items:
        label_src = f"{clean} {raw}".lower()
        matched_res = next((r for r in _RESOURCE_NAMES if re.search(rf"\b{r}\b", label_src)), None)
        num = _parse_compact_number(raw)
        is_cap = bool(re.search(r"\b(full|max|cap|overflow)\b", label_src)) or _is_red_hud_text(screen, cx, cy)
        if matched_res and num is not None:
            resources[matched_res] = num
            if is_cap and matched_res not in resources_near_cap:
                resources_near_cap.append(matched_res)
        elif num is not None and cx >= int(0.32 * screen_w):
            hud_slot_candidates.append((cx, raw, num, cy, 1 if is_cap else 0))

    if not resources and hud_slot_candidates:
        default_order = ("food", "wood", "stone", "iron", "gold", "gems")
        for idx, (_cx, _raw, num, _cy, is_cap_flag) in enumerate(hud_slot_candidates[: len(default_order)]):
            r_name = default_order[idx]
            resources[r_name] = num
            if is_cap_flag and r_name not in resources_near_cap:
                resources_near_cap.append(r_name)

    march_free: int | None = None
    for clean, raw, cx, _cy in items:
        ctx = f"{clean} {raw}".lower()
        if ("march" in ctx or "legion" in ctx or cx <= int(0.28 * screen_w)) and "/" in raw:
            m = re.search(r"(\d+)\s*/\s*(\d+)", raw)
            if m:
                used, total = int(m.group(1)), int(m.group(2))
                if 1 <= total <= 6 and used <= total:
                    march_free = max(0, total - used)
                    break
    if march_free is None:
        active_marches = len([t for t in (march_timers or []) if int(t or 0) > 0])
        march_free = max(0, 3 - active_marches)

    if isinstance(matched_templates, dict):
        help_tpl = bool(matched_templates.get("templates/alliance_help.png") or matched_templates.get("alliance_help.png"))
    elif matched_templates:
        help_tpl = any("alliance_help" in str(t).lower() for t in matched_templates)
    else:
        help_tpl = False
    help_ocr = any(re.search(r"\bhelp\b", clean or raw, re.IGNORECASE) for clean, raw, cx, _ in items if cx >= int(0.45 * screen_w))
    alliance_help_available = bool(help_tpl or help_ocr)

    open_prerequisites: dict[str, list[str]] = {}
    if isinstance(brain, dict):
        prereqs = brain.get("prerequisites") or {}
        cooldowns = brain.get("cooldowns") or {}
        for b_name, req_list in prereqs.items():
            if not isinstance(req_list, list) or not req_list:
                continue
            cd_until = float(cooldowns.get(b_name, 0.0) or 0.0)
            if cd_until > now or not cooldowns:
                open_prerequisites[str(b_name)] = [str(r) for r in req_list]

    resolved_screen = screen_type or _infer_screen_type(items, matched_templates)
    return GameState(
        timestamp=now,
        builder_slots=builder_slots,
        resources=resources,
        resources_near_cap=resources_near_cap,
        march_slots_free=march_free,
        troop_queues=troop_queues,
        alliance_help_available=alliance_help_available,
        open_prerequisites=open_prerequisites,
        screen_type=resolved_screen,
    )


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.wintypes.UINT),
        ("dwTime", ctypes.wintypes.DWORD),
    ]


def get_user_idle_seconds() -> float | None:
    """Returns seconds since last mouse/keyboard input on Windows via GetLastInputInfo, else None."""
    if os.name != "nt":
        return None
    try:
        user32 = getattr(ctypes.windll, "user32", None)
        kernel32 = getattr(ctypes.windll, "kernel32", None)
        if user32 is None or kernel32 is None:
            return None
        lii = _LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
        if not user32.GetLastInputInfo(ctypes.byref(lii)):
            return None
        tick_ms = int(kernel32.GetTickCount()) & 0xFFFFFFFF
        idle_ms = (tick_ms - (int(lii.dwTime) & 0xFFFFFFFF)) & 0xFFFFFFFF
        return max(0.0, idle_ms / 1000.0)
    except Exception:
        return None


def read_activity_pause_enabled(config_path: str | None = None) -> bool:
    """Reads the pause_on_user_active toggle from launcher_config.json (default True)."""
    cfg = config_path or os.path.join(DATA_DIR if DATA_DIR != _DEFAULT_DATA_DIR else get_data_dir(), "launcher_config.json")
    if not os.path.exists(cfg):
        return True
    try:
        with open(cfg, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            return bool(raw.get("pause_on_user_active", True))
    except Exception:
        pass
    return True


def should_pause_for_user_activity(
    threshold_seconds: float = USER_ACTIVITY_PAUSE_SECONDS,
    idle_seconds: float | None = None,
    enabled: bool | None = None,
    config_path: str | None = None,
) -> tuple[bool, float | None]:
    """Returns (True, idle_seconds) if activity-aware pause is enabled and user was active within threshold."""
    is_enabled = read_activity_pause_enabled(config_path) if enabled is None else bool(enabled)
    if not is_enabled:
        return False, None
    idle = get_user_idle_seconds() if idle_seconds is None else idle_seconds
    if idle is None:
        return False, None
    return (float(idle) < float(threshold_seconds)), float(idle)


def compute_wakeup_sleep(
    next_builder_timer: int | None = None,
    next_queue_timer: int | None = None,
    next_march_return: int | None = None,
    brain: dict[str, Any] | None = None,
    now: float | None = None,
    max_sleep: int = MAX_CYCLE_WAKEUP_SECONDS,
    fallback_sleep: int = 300,
) -> tuple[float, int | None, str]:
    """Computes event-driven wakeup sleep: min(builder, queue, march) + 10s, capped at 10 minutes (600s)."""
    cur_now = float(now if now is not None else time.time())
    remaining = _remaining_brain_timers(brain, cur_now)
    building_set = set(BUILDING_WHITELIST)

    builder_candidates = [int(next_builder_timer)] if next_builder_timer and int(next_builder_timer) > 0 else []
    builder_candidates.extend(secs for k, secs in remaining.items() if k in building_set and secs > 0)

    queue_candidates = [int(next_queue_timer)] if next_queue_timer and int(next_queue_timer) > 0 else []
    queue_candidates.extend(
        secs for k, secs in remaining.items() if k in ("Train Troops", "Heal Wounded", "Academy Research") and secs > 0
    )

    march_candidates = [int(next_march_return)] if next_march_return and int(next_march_return) > 0 else []

    sources: list[tuple[int, str]] = []
    if builder_candidates:
        sources.append((min(builder_candidates), "builder"))
    if queue_candidates:
        sources.append((min(queue_candidates), "queue"))
    if march_candidates:
        sources.append((min(march_candidates), "march"))

    if sources:
        soonest_secs, source_label = min(sources, key=lambda item: item[0])
        sleep_secs = float(min(int(soonest_secs) + 10, int(max_sleep)))
        return sleep_secs, int(soonest_secs), source_label

    return float(min(int(fallback_sleep), int(max_sleep))), None, "idle_fallback"


def compute_shadow_predictions(
    brain: dict[str, Any] | None,
    state: GameState | dict[str, Any] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Computes what the bot's RL planner would do next across types without acting."""
    cur_now = float(now if now is not None else time.time())
    b = brain if isinstance(brain, dict) else {}
    b_scores = b.get("building_scores") or {}
    t_scores = b.get("task_scores") or {}
    prereqs = b.get("prerequisites") or {}
    cooldowns = b.get("cooldowns") or {}
    active_timers = _remaining_brain_timers(b, cur_now)

    # 1. Best building (respecting cooldowns, active upgrades, and prerequisite chain boosts)
    building_cands: list[tuple[float, str]] = []
    for b_name in BUILDING_WHITELIST:
        if active_timers.get(b_name, 0) > 0:
            continue
        if float(cooldowns.get(b_name, 0.0) or 0.0) > cur_now:
            continue
        base = float(b_scores.get(b_name, 0.0))
        if base <= -3.0:
            continue
        dep_bonus = 0.0
        for dep, reqs in prereqs.items():
            if dep != b_name and isinstance(reqs, list) and b_name in reqs and float(b_scores.get(dep, 0.0)) >= 7.0:
                dep_bonus += 0.5
        eff = round(min(12.0, base + min(2.0, dep_bonus)), 2)
        building_cands.append((eff, b_name))
    building_cands.sort(key=lambda it: (-it[0], BUILDING_WHITELIST.index(it[1])))
    top_building = building_cands[0][1] if building_cands else "Castle"
    top_building_score = building_cands[0][0] if building_cands else float(b_scores.get("Castle", 10.0))

    # 2. Best troops action
    troop_options = [
        ("collect", "Collect Troops", float(t_scores.get("Collect Troops", 9.5))),
        ("train", "Train Troops", float(t_scores.get("Train Troops", 9.0))),
        ("heal", "Heal Wounded", float(t_scores.get("Heal Wounded", 8.0))),
    ]
    eligible_troop = [
        (sc, act, tgt)
        for act, tgt, sc in troop_options
        if sc > -3.0 and (act == "collect" or active_timers.get(tgt, 0) <= 0)
    ]
    if not eligible_troop:
        eligible_troop = [(sc, act, tgt) for act, tgt, sc in troop_options]
    eligible_troop.sort(key=lambda it: -it[0])
    troop_score, troop_act, _troop_tgt = eligible_troop[0]

    # 3. Best research action
    res_score = float(t_scores.get("Academy Research", 8.5))
    res_act = "research"

    # 4. Best world action
    gather_score = float(t_scores.get("Resource Gathering", 7.5))
    gnome_score = float(t_scores.get("Gnome Hunting", 7.0))
    if gnome_score > gather_score:
        world_act, world_score = "gnome_hunt", gnome_score
    else:
        world_act, world_score = "gather", gather_score

    per_type = {
        "builders": f"upgrade:{top_building}",
        "troops": troop_act,
        "research": res_act,
        "world": world_act,
    }
    stage_order = [
        (top_building_score, 0, "builders", per_type["builders"], top_building),
        (troop_score, 1, "troops", per_type["troops"], "Train Troops" if troop_act == "train" else ("Heal Wounded" if troop_act == "heal" else "Collect Troops")),
        (res_score, 2, "research", per_type["research"], "Academy Research"),
        (world_score, 3, "world", per_type["world"], "Gnome Hunting" if world_act == "gnome_hunt" else "Resource Gathering"),
    ]
    stage_order.sort(key=lambda it: (-it[0], it[1]))
    best_score, _, best_type, best_action, best_target = stage_order[0]
    return {
        "action": best_action,
        "target": best_target,
        "decision_type": best_type,
        "score": best_score,
        "per_type": per_type,
        "screen_type": (state.screen_type if isinstance(state, GameState) else (state or {}).get("screen_type", "unknown")),
    }


def record_shadow_prediction(
    brain: dict[str, Any] | None,
    state: GameState | dict[str, Any] | None = None,
    state_id: int | None = None,
    now: float | None = None,
    min_interval_seconds: float | None = None,
    db_path: str | None = None,
) -> int | None:
    """Computes planner prediction without acting and stores source='shadow_prediction'."""
    ts = float(now if now is not None else time.time())
    pred = compute_shadow_predictions(brain, state=state, now=ts)
    with _db_connection(db_path) as conn:
        if min_interval_seconds is not None and min_interval_seconds > 0:
            row = conn.execute(
                "SELECT MAX(timestamp) FROM actions WHERE source = 'shadow_prediction'"
            ).fetchone()
            last_ts = float(row[0]) if (row and row[0] is not None) else 0.0
            if (ts - last_ts) < float(min_interval_seconds):
                return None
        cur = conn.execute(
            """
            INSERT INTO actions (timestamp, state_id, action, target, params, source, decision_type, "match")
            VALUES (?, ?, ?, ?, ?, 'shadow_prediction', ?, NULL)
            """,
            (
                ts,
                state_id,
                pred["action"],
                pred["target"],
                json.dumps({"per_type": pred["per_type"], "score": pred["score"], "screen_type": pred["screen_type"]}),
                pred["decision_type"],
            ),
        )
        return int(cur.lastrowid)


def _refresh_decision_type_stat(conn: sqlite3.Connection, decision_type: str, now_ts: float) -> dict[str, Any]:
    if decision_type not in DECISION_TYPES:
        return {"total": 0, "matches": 0, "rolling_agreement_pct": 0.0, "updated_at": now_ts}
    agg = conn.execute(
        'SELECT COUNT(*), COALESCE(SUM("match"), 0) FROM shadow_comparisons WHERE decision_type = ?',
        (decision_type,),
    ).fetchone()
    total = int(agg[0] or 0)
    matches = int(agg[1] or 0)
    recent_rows = conn.execute(
        'SELECT "match" FROM shadow_comparisons WHERE decision_type = ? ORDER BY timestamp DESC, id DESC LIMIT ?',
        (decision_type, ROLLING_AGREEMENT_WINDOW),
    ).fetchall()
    recent_vals = [int(r[0]) for r in recent_rows]
    rolling_pct = round(100.0 * sum(recent_vals) / len(recent_vals), 2) if recent_vals else 0.0
    conn.execute(
        """
        INSERT INTO decision_type_stats (decision_type, total, matches, rolling_agreement_pct, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(decision_type) DO UPDATE SET
            total = excluded.total,
            matches = excluded.matches,
            rolling_agreement_pct = excluded.rolling_agreement_pct,
            updated_at = excluded.updated_at
        """,
        (decision_type, total, matches, rolling_pct, now_ts),
    )
    return {
        "total": total,
        "matches": matches,
        "rolling_agreement_pct": rolling_pct,
        "updated_at": now_ts,
    }


def get_decision_type_stats(
    decision_type: str | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    """Reads per-decision-type shadow stats (total, matches, rolling 50-sample agreement %)."""
    with _db_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT decision_type, total, matches, rolling_agreement_pct, updated_at FROM decision_type_stats"
        ).fetchall()
        stats = {
            dtype: {"total": 0, "matches": 0, "rolling_agreement_pct": 0.0, "updated_at": 0.0}
            for dtype in DECISION_TYPES
        }
        for r in rows:
            dt = str(r["decision_type"])
            stats[dt] = {
                "total": int(r["total"]),
                "matches": int(r["matches"]),
                "rolling_agreement_pct": float(r["rolling_agreement_pct"]),
                "updated_at": float(r["updated_at"]),
            }
    if decision_type is not None:
        return stats.get(
            decision_type,
            {"total": 0, "matches": 0, "rolling_agreement_pct": 0.0, "updated_at": 0.0},
        )
    return stats


def record_human_action_and_compare(
    canonical_action: str,
    target: str = "",
    decision_type: str | None = None,
    params: dict[str, Any] | None = None,
    state_id: int | None = None,
    db_path: str | None = None,
    timestamp: float | None = None,
    sync_brain: bool = True,
) -> dict[str, Any]:
    """Stores a human action (source='human'), compares with latest prediction, and updates rolling stats."""
    ts = float(timestamp if timestamp is not None else time.time())
    dtype = action_to_decision_type(canonical_action) if decision_type is None else str(decision_type or "")
    params_obj = dict(params or {})

    is_match: bool | None = None
    predicted_action: str | None = None
    pred_id: int | None = None
    updated_stats: dict[str, Any] | None = None

    with _db_connection(db_path) as conn:
        pred_row = conn.execute(
            """
            SELECT id, action, params, decision_type
            FROM actions
            WHERE source = 'shadow_prediction'
            ORDER BY timestamp DESC, id DESC
            LIMIT 1
            """
        ).fetchone()
        if pred_row is not None:
            pred_id = int(pred_row["id"])
            try:
                pred_params = json.loads(pred_row["params"] or "{}")
            except Exception:
                pred_params = {}
            per_type = pred_params.get("per_type") if isinstance(pred_params, dict) else None
            if isinstance(per_type, dict) and dtype in per_type:
                predicted_action = str(per_type[dtype])
            else:
                predicted_action = str(pred_row["action"] or "")
            is_match = (str(canonical_action).strip() == predicted_action)

        match_int = None if is_match is None else (1 if is_match else 0)
        cur = conn.execute(
            """
            INSERT INTO actions (timestamp, state_id, action, target, params, source, decision_type, "match")
            VALUES (?, ?, ?, ?, ?, 'human', ?, ?)
            """,
            (ts, state_id, str(canonical_action), str(target or ""), json.dumps(params_obj), dtype, match_int),
        )
        human_action_id = int(cur.lastrowid)

        if is_match is not None and dtype in DECISION_TYPES:
            conn.execute(
                """
                INSERT INTO shadow_comparisons (
                    timestamp, decision_type, prediction_action_id, human_action_id, predicted_action, human_action, "match"
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (ts, dtype, pred_id, human_action_id, str(predicted_action or ""), str(canonical_action), int(match_int)),
            )
            updated_stats = _refresh_decision_type_stat(conn, dtype, ts)

    all_stats = get_decision_type_stats(db_path=db_path) if (sync_brain and is_match is not None and dtype in DECISION_TYPES) else None
    if all_stats is not None:
        sync_autonomy_from_shadow_stats(all_stats)

    return {
        "human_action_id": human_action_id,
        "prediction_action_id": pred_id,
        "predicted_action": predicted_action,
        "decision_type": dtype,
        "match": is_match,
        "stats": updated_stats,
    }


def log_planner_decision(
    chosen: str,
    reason: str = "",
    confidence: float = 0.0,
    fallback_used: bool = False,
    state_id: int | None = None,
    model: str = "",
    latency_ms: int = 0,
    db_path: str | None = None,
    timestamp: float | None = None,
) -> int:
    """Persists an Ollama/fallback planner decision to SQLite planner_decisions."""
    ts = float(timestamp if timestamp is not None else time.time())
    with _db_connection(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO planner_decisions (
                timestamp, state_id, chosen, reason, confidence, fallback_used, model, latency_ms
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ts,
                state_id,
                str(chosen or ""),
                str(reason or "")[:200],
                float(confidence),
                1 if fallback_used else 0,
                str(model or ""),
                max(0, int(latency_ms)),
            ),
        )
        return int(cur.lastrowid)


def get_recent_outcomes(limit: int = 10, db_path: str | None = None) -> list[dict[str, Any]]:
    """Returns up to `limit` most recent action+outcome rows for planner prompt context."""
    lim = max(1, int(limit))
    with _db_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT a.action, a.target, o.verified, o.seconds_to_result, o.notes, o.timestamp
            FROM outcomes o
            JOIN actions a ON a.id = o.action_id
            ORDER BY o.timestamp DESC, o.id DESC
            LIMIT ?
            """,
            (lim,),
        ).fetchall()
        return [
            {
                "action": str(r["action"]),
                "target": str(r["target"]),
                "verified": bool(r["verified"]),
                "seconds_to_result": float(r["seconds_to_result"]),
                "notes": str(r["notes"]),
                "timestamp": float(r["timestamp"]),
            }
            for r in rows
        ]


METRIC_SPECS: tuple[tuple[str, str, bool], ...] = (
    ("builder_idle_pct", "Builder Idle %", False),
    ("upgrades_per_day", "Upgrades / Day", True),
    ("resources_wasted_at_cap", "Resources Wasted @ Cap", False),
    ("blocked_rate", "Blocked Rate %", False),
    ("recoveries_per_day", "Recoveries / Day", False),
    ("planner_fallback_rate", "Planner Fallback %", False),
)


def _day_key(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(float(ts)))


def compute_daily_metrics(
    days: int = 7,
    now: float | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    """Computes daily 7-day trend & summary metrics from SQLite telemetry tables."""
    num_days = max(1, int(days))
    cur_now = float(now if now is not None else time.time())
    lt = time.localtime(cur_now)
    today_midnight = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, lt.tm_wday, lt.tm_yday, lt.tm_isdst))
    start_ts = today_midnight - (num_days - 1) * 86400.0

    buckets: list[dict[str, Any]] = []
    bucket_by_date: dict[str, dict[str, Any]] = {}
    for i in range(num_days):
        d_start = start_ts + i * 86400.0
        d_key = _day_key(d_start + 43200.0)
        b = {
            "date": d_key,
            "day_start_ts": d_start,
            "day_end_ts": d_start + 86400.0,
            "_slots_total": 0,
            "_slots_idle": 0,
            "upgrades_per_day": 0,
            "resources_wasted_at_cap": 0,
            "_upg_outcomes": 0,
            "_upg_blocked": 0,
            "recoveries_per_day": 0,
            "_planner_total": 0,
            "_planner_fallback": 0,
        }
        buckets.append(b)
        bucket_by_date[d_key] = b

    last_learning_ts: float | None = None
    with _db_connection(db_path) as conn:
        st_rows = conn.execute(
            "SELECT timestamp, screen_type, builder_slots, resources_near_cap FROM states WHERE timestamp >= ?",
            (start_ts,),
        ).fetchall()
        for r in st_rows:
            b = bucket_by_date.get(_day_key(float(r["timestamp"])))
            if b is None:
                continue
            try:
                slots = json.loads(r["builder_slots"] or "[]")
            except Exception:
                slots = []
            if isinstance(slots, list):
                for sl in slots:
                    if isinstance(sl, dict):
                        b["_slots_total"] += 1
                        if sl.get("idle"):
                            b["_slots_idle"] += 1
            try:
                caps = json.loads(r["resources_near_cap"] or "[]")
            except Exception:
                caps = []
            if isinstance(caps, list):
                b["resources_wasted_at_cap"] += len(caps)

        act_rows = conn.execute(
            """
            SELECT a.timestamp, a.action, a.source, o.verified, o.notes
            FROM actions a
            LEFT JOIN outcomes o ON o.action_id = a.id
            WHERE a.timestamp >= ? AND a.source != 'shadow_prediction'
            """,
            (start_ts,),
        ).fetchall()
        for r in act_rows:
            b = bucket_by_date.get(_day_key(float(r["timestamp"])))
            if b is None:
                continue
            act = str(r["action"] or "").lower()
            src_name = str(r["source"] or "").lower()
            notes = str(r["notes"] or "").lower()
            if act == "recover" or src_name == "bot_vision":
                b["recoveries_per_day"] += 1
            if act == "upgrade" or act.startswith("upgrade:"):
                if r["verified"] is not None:
                    b["_upg_outcomes"] += 1
                    if int(r["verified"]) == 1:
                        b["upgrades_per_day"] += 1
                    elif "blocked" in notes:
                        b["_upg_blocked"] += 1

        pd_rows = conn.execute(
            "SELECT timestamp, fallback_used FROM planner_decisions WHERE timestamp >= ?",
            (start_ts,),
        ).fetchall()
        for r in pd_rows:
            b = bucket_by_date.get(_day_key(float(r["timestamp"])))
            if b is None:
                continue
            b["_planner_total"] += 1
            if int(r["fallback_used"]):
                b["_planner_fallback"] += 1

        meta_exists = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='memory_meta'"
        ).fetchone()
        if meta_exists:
            row_m = conn.execute(
                "SELECT MAX(CAST(value AS REAL)) FROM memory_meta WHERE key IN ('last_learning_update_at', 'last_reflection_at')"
            ).fetchone()
            if row_m and row_m[0] is not None and float(row_m[0]) > 0:
                last_learning_ts = float(row_m[0])

    daily_rows: list[dict[str, Any]] = []
    tot_slots, tot_idle = 0, 0
    tot_upg, tot_wasted = 0, 0
    tot_upg_out, tot_blocked = 0, 0
    tot_recov = 0
    tot_plan, tot_fb = 0, 0

    for b in buckets:
        idle_pct = round(100.0 * b["_slots_idle"] / b["_slots_total"], 1) if b["_slots_total"] else 0.0
        blk_rate = round(100.0 * b["_upg_blocked"] / b["_upg_outcomes"], 1) if b["_upg_outcomes"] else 0.0
        fb_rate = round(100.0 * b["_planner_fallback"] / b["_planner_total"], 1) if b["_planner_total"] else 0.0

        tot_slots += b["_slots_total"]
        tot_idle += b["_slots_idle"]
        tot_upg += b["upgrades_per_day"]
        tot_wasted += b["resources_wasted_at_cap"]
        tot_upg_out += b["_upg_outcomes"]
        tot_blocked += b["_upg_blocked"]
        tot_recov += b["recoveries_per_day"]
        tot_plan += b["_planner_total"]
        tot_fb += b["_planner_fallback"]

        daily_rows.append(
            {
                "date": b["date"],
                "day_start_ts": b["day_start_ts"],
                "day_end_ts": b["day_end_ts"],
                "builder_idle_pct": idle_pct,
                "upgrades_per_day": int(b["upgrades_per_day"]),
                "resources_wasted_at_cap": int(b["resources_wasted_at_cap"]),
                "blocked_rate": blk_rate,
                "recoveries_per_day": int(b["recoveries_per_day"]),
                "planner_fallback_rate": fb_rate,
            }
        )

    summary = {
        "builder_idle_pct": round(100.0 * tot_idle / tot_slots, 1) if tot_slots else 0.0,
        "upgrades_per_day": round(tot_upg / float(num_days), 2),
        "resources_wasted_at_cap": tot_wasted,
        "blocked_rate": round(100.0 * tot_blocked / tot_upg_out, 1) if tot_upg_out else 0.0,
        "recoveries_per_day": round(tot_recov / float(num_days), 2),
        "planner_fallback_rate": round(100.0 * tot_fb / tot_plan, 1) if tot_plan else 0.0,
        "last_learning_ts": last_learning_ts,
    }
    regressions = detect_metric_regressions(daily_rows, last_learning_ts=last_learning_ts)
    return {"daily": daily_rows, "summary": summary, "regressions": regressions}


def detect_metric_regressions(
    daily_rows: list[dict[str, Any]],
    last_learning_ts: float | None = None,
) -> list[dict[str, Any]]:
    """Detects metrics that worsen for 3 consecutive days after a learning update."""
    if not daily_rows or len(daily_rows) < 4:
        return []

    rows = list(daily_rows)
    if last_learning_ts is not None:
        anchor_idx = 0
        for idx, r in enumerate(rows):
            if float(r.get("day_end_ts", 0.0)) >= float(last_learning_ts):
                anchor_idx = max(0, idx - 1)
                break
        else:
            return []
        rows = rows[anchor_idx:]
        if len(rows) < 4:
            return []

    regressions: list[dict[str, Any]] = []
    for key, label, higher_is_better in METRIC_SPECS:
        streak = 0
        for i in range(1, len(rows)):
            prev_v = float(rows[i - 1].get(key, 0.0))
            cur_v = float(rows[i].get(key, 0.0))
            if float(rows[i].get("day_end_ts", 0.0)) < float(last_learning_ts or 0.0):
                streak = 0
                continue
            worsened = (cur_v < prev_v) if higher_is_better else (cur_v > prev_v)
            if worsened:
                streak += 1
                if streak >= 3:
                    recent_slice = rows[i - 3 : i + 1]
                    regressions.append(
                        {
                            "metric": key,
                            "label": label,
                            "recent_values": [r.get(key) for r in recent_slice],
                            "dates": [r.get("date") for r in recent_slice],
                            "message": f"{label} worsened for 3 consecutive days ({recent_slice[0].get(key)} -> {recent_slice[-1].get(key)})",
                        }
                    )
                    break
            else:
                streak = 0
    return regressions


# --- Persistent Human Pattern Learning (never deleted or pruned) ---

PATTERN_SEQUENCE_MAX_GAP_SECONDS = 600.0   # < 10 minutes between consecutive actions
PATTERN_PAUSE_MIN_SECONDS = 1800.0         # >= 30 minutes pause before first action
PATTERN_PENDING_POPUP_WINDOW_SECONDS = 120.0
PATTERN_ANNOUNCE_THRESHOLD = 3

_ACTION_HUMAN_PHRASES: dict[str, tuple[str, str]] = {
    "train": ("Train Troops", "train troops"),
    "heal": ("Heal Wounded", "heal wounded"),
    "collect": ("Collect Troops", "collect troops"),
    "research": ("Academy Research", "start research"),
    "gather": ("Resource Gathering", "gather resources"),
    "gnome_hunt": ("Gnome Hunting", "hunt gnomes"),
    "alliance_help": ("Alliance Help", "send alliance help"),
}


def detect_popup_kind_from_ocr(ocr_items: list[Any] | None) -> str | None:
    """Detects condition/prerequisite/requires popups in pre-tap OCR items."""
    if not ocr_items:
        return None
    parts: list[str] = []
    for item in ocr_items:
        if isinstance(item, str):
            parts.append(item)
        elif isinstance(item, (tuple, list)) and item:
            parts.append(str(item[0] or ""))
            if len(item) >= 2 and isinstance(item[1], str):
                parts.append(item[1])
    joined = " ".join(parts).lower()
    if not joined.strip():
        return None
    if re.search(r"\b(?:upgrade|building)\s+condition\b", joined) or re.search(r"\bcondition\b", joined):
        return "upgrade_condition"
    if re.search(r"\bprerequisite\b", joined):
        return "prerequisite"
    if re.search(r"\brequires?\b|\brequired\b", joined):
        return "requires"
    return None


def format_action_for_pattern_log(action: str) -> tuple[str, str]:
    """Returns (short_label, readable_verb_phrase) for a canonical action string."""
    act = str(action or "").strip()
    if act.startswith("upgrade:"):
        b_name = act.split(":", 1)[1].strip() or "Building"
        return b_name, f"upgrade {b_name}"
    if act in _ACTION_HUMAN_PHRASES:
        return _ACTION_HUMAN_PHRASES[act]
    pretty = act.replace("_", " ").strip() or "act"
    return pretty, pretty


def record_pending_popup(
    popup_kind: str,
    *,
    timestamp: float | None = None,
    db_path: str | None = None,
) -> None:
    """Stores a recently seen popup kind so the user's next learned action links to it."""
    kind = str(popup_kind or "").strip()
    if not kind:
        return
    ts = float(timestamp if timestamp is not None else time.time())
    with _db_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO patterns_meta (key, value) VALUES ('pending_popup_kind', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (kind,),
        )
        conn.execute(
            "INSERT INTO patterns_meta (key, value) VALUES ('pending_popup_ts', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (str(ts),),
        )


def _try_mark_pattern_announced(
    conn: sqlite3.Connection,
    pattern_key: str,
    day_str: str,
    ts: float,
) -> bool:
    """Returns True if pattern_key has not been announced yet today, and marks it announced."""
    cur = conn.execute(
        "INSERT OR IGNORE INTO patterns_announced (pattern_key, day_str, announced_at) VALUES (?, ?, ?)",
        (pattern_key, day_str, ts),
    )
    return bool(cur.rowcount and cur.rowcount > 0)


def record_learned_pattern(
    action: str,
    *,
    target: str = "",
    ocr_items: list[Any] | None = None,
    popup_kind: str | None = None,
    timestamp: float | None = None,
    db_path: str | None = None,
    announce_threshold: int = PATTERN_ANNOUNCE_THRESHOLD,
) -> dict[str, Any]:
    """
    Incrementally updates all persistent pattern tables on every learned human action:
      1. patterns_sequence (consecutive actions < 10 minutes apart)
      2. patterns_time (local hour of day)
      3. patterns_popup (action taken on/after a condition/prerequisite/requires popup)
      4. patterns_favorites (count per building/task + first action after a 30+ minute pause)
    Never deletes any rows. Returns summary dict including any new once-per-day announcements.
    """
    clean_action = str(action or "").strip()
    if not clean_action:
        return {"action": "", "announcements": []}

    ts = float(timestamp if timestamp is not None else time.time())
    local_dt = datetime.datetime.fromtimestamp(ts)
    local_hour = int(local_dt.hour)
    day_str = local_dt.strftime("%Y-%m-%d")
    thresh = max(1, int(announce_threshold))

    detected_popup = str(popup_kind).strip() if popup_kind else detect_popup_kind_from_ocr(ocr_items)
    announcements: list[str] = []

    seq_prev: str | None = None
    seq_count = 0
    used_popup: str | None = None
    popup_count = 0
    fav_count = 0
    first_after_pause = False
    first_after_pause_count = 0

    with _db_connection(db_path) as conn:
        meta_rows = conn.execute("SELECT key, value FROM patterns_meta").fetchall()
        meta = {str(r["key"]): str(r["value"]) for r in meta_rows}

        prev_action = meta.get("last_human_action", "").strip()
        try:
            prev_ts = float(meta.get("last_human_ts", "0") or 0.0)
        except ValueError:
            prev_ts = 0.0

        pending_popup = meta.get("pending_popup_kind", "").strip()
        try:
            pending_popup_ts = float(meta.get("pending_popup_ts", "0") or 0.0)
        except ValueError:
            pending_popup_ts = 0.0

        # 1. Order: consecutive actions < 10 minutes apart
        if prev_action and prev_ts > 0.0 and 0.0 <= (ts - prev_ts) < PATTERN_SEQUENCE_MAX_GAP_SECONDS:
            seq_prev = prev_action
            conn.execute(
                """
                INSERT INTO patterns_sequence (prev_action, next_action, count, last_seen)
                VALUES (?, ?, 1, ?)
                ON CONFLICT(prev_action, next_action) DO UPDATE SET
                    count = count + 1,
                    last_seen = excluded.last_seen
                """,
                (prev_action, clean_action, ts),
            )
            row = conn.execute(
                "SELECT count FROM patterns_sequence WHERE prev_action = ? AND next_action = ?",
                (prev_action, clean_action),
            ).fetchone()
            seq_count = int(row["count"]) if row else 1
            if seq_count >= thresh and _try_mark_pattern_announced(
                conn, f"seq:{prev_action}->{clean_action}", day_str, ts
            ):
                prev_label, _ = format_action_for_pattern_log(prev_action)
                _, next_phrase = format_action_for_pattern_log(clean_action)
                announcements.append(
                    f"Learner: after {prev_label} you usually {next_phrase} ({seq_count} times)"
                )

        # 2. Time of day (local hour 0..23)
        conn.execute(
            """
            INSERT INTO patterns_time (action, hour, count)
            VALUES (?, ?, 1)
            ON CONFLICT(action, hour) DO UPDATE SET count = count + 1
            """,
            (clean_action, local_hour),
        )

        # 3. After a condition/prerequisite/requires popup
        if detected_popup:
            used_popup = detected_popup
        elif pending_popup and pending_popup_ts > 0.0 and 0.0 <= (ts - pending_popup_ts) <= PATTERN_PENDING_POPUP_WINDOW_SECONDS:
            used_popup = pending_popup

        if used_popup:
            conn.execute(
                """
                INSERT INTO patterns_popup (popup_kind, next_action, count)
                VALUES (?, ?, 1)
                ON CONFLICT(popup_kind, next_action) DO UPDATE SET count = count + 1
                """,
                (used_popup, clean_action),
            )
            row = conn.execute(
                "SELECT count FROM patterns_popup WHERE popup_kind = ? AND next_action = ?",
                (used_popup, clean_action),
            ).fetchone()
            popup_count = int(row["count"]) if row else 1
            if popup_count >= thresh and _try_mark_pattern_announced(
                conn, f"popup:{used_popup}->{clean_action}", day_str, ts
            ):
                _, next_phrase = format_action_for_pattern_log(clean_action)
                popup_label = used_popup.replace("_", " ")
                announcements.append(
                    f"Learner: after a {popup_label} popup you usually {next_phrase} ({popup_count} times)"
                )
            # Clear pending popup marker without DELETE
            conn.execute(
                "INSERT INTO patterns_meta (key, value) VALUES ('pending_popup_kind', '') "
                "ON CONFLICT(key) DO UPDATE SET value = ''"
            )

        # 4. Favorites & first action after 30+ minute pause
        first_after_pause = bool(prev_ts > 0.0 and (ts - prev_ts) >= PATTERN_PAUSE_MIN_SECONDS)
        pause_inc = 1 if first_after_pause else 0
        tgt_label = str(target or "").strip() or format_action_for_pattern_log(clean_action)[0]
        conn.execute(
            """
            INSERT INTO patterns_favorites (action, target, count, first_after_pause_count, last_seen)
            VALUES (?, ?, 1, ?, ?)
            ON CONFLICT(action) DO UPDATE SET
                target = CASE WHEN excluded.target != '' THEN excluded.target ELSE target END,
                count = count + 1,
                first_after_pause_count = first_after_pause_count + excluded.first_after_pause_count,
                last_seen = excluded.last_seen
            """,
            (clean_action, tgt_label, pause_inc, ts),
        )
        fav_row = conn.execute(
            "SELECT count, first_after_pause_count FROM patterns_favorites WHERE action = ?",
            (clean_action,),
        ).fetchone()
        if fav_row:
            fav_count = int(fav_row["count"])
            first_after_pause_count = int(fav_row["first_after_pause_count"])
        if first_after_pause and first_after_pause_count >= thresh and _try_mark_pattern_announced(
            conn, f"pause:{clean_action}", day_str, ts
        ):
            _, next_phrase = format_action_for_pattern_log(clean_action)
            announcements.append(
                f"Learner: after a break you usually {next_phrase} first ({first_after_pause_count} times)"
            )

        # Update last human action state (upsert only, never delete)
        conn.execute(
            "INSERT INTO patterns_meta (key, value) VALUES ('last_human_action', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (clean_action,),
        )
        conn.execute(
            "INSERT INTO patterns_meta (key, value) VALUES ('last_human_ts', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (str(ts),),
        )

    return {
        "action": clean_action,
        "hour": local_hour,
        "sequence_prev": seq_prev,
        "sequence_count": seq_count,
        "popup_kind": used_popup,
        "popup_count": popup_count,
        "favorite_count": fav_count,
        "first_after_pause": first_after_pause,
        "first_after_pause_count": first_after_pause_count,
        "announcements": announcements,
    }


def get_pattern_hint(
    previous_action: str | None,
    *,
    limit: int = 5,
    db_path: str | None = None,
) -> list[dict[str, Any]]:
    """
    Returns the most likely next actions observed after `previous_action`, ordered by
    highest count first (then most recent last_seen, then action name). Never raises.
    """
    prev = str(previous_action or "").strip()
    if not prev:
        return []
    try:
        cap = max(1, int(limit))
        with _db_connection(db_path) as conn:
            rows = conn.execute(
                """
                SELECT next_action, count, last_seen
                FROM patterns_sequence
                WHERE prev_action = ?
                ORDER BY count DESC, last_seen DESC, next_action ASC
                LIMIT ?
                """,
                (prev, cap),
            ).fetchall()
        return [
            {
                "action": str(r["next_action"]),
                "count": int(r["count"]),
                "last_seen": float(r["last_seen"]),
            }
            for r in rows
        ]
    except Exception:
        return []
