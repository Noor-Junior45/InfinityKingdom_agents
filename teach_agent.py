import collections
import json
import logging
import math
import os
import queue
import re
import threading
import time
from typing import Any, Callable
import cv2
import numpy as np
from ppadb.client import Client as AdbClient
from rapidocr_onnxruntime import RapidOCR

from brain_lock import (
    enforce_single_instance,
    get_data_dir,
    load_brain,
    normalize_building_name,
    normalize_extra_building_name,
    normalize_task_name,
    save_brain,
)
from knowledge_capture import (
    capture_learned_knowledge_async,
    check_photos_folder_size_warning,
)
try:
    from data_store import (
        append_diary_summary,
        date_str_for,
        diary,
        log_learned,
    )
except Exception:
    append_diary_summary = None  # type: ignore[assignment]
    date_str_for = lambda *_a, **_kw: time.strftime("%Y-%m-%d")  # type: ignore[assignment]
    diary = None  # type: ignore[assignment]
    log_learned = None  # type: ignore[assignment]

from game_state import (
    SHADOW_PREDICTION_INTERVAL_SECONDS,
    USER_ACTIVITY_PAUSE_SECONDS,
    detect_popup_kind_from_ocr,
    get_user_idle_seconds,
    record_human_action_and_compare,
    record_learned_pattern,
    record_pending_popup,
    record_shadow_prediction,
)

GAME_PACKAGE = "com.gtarcade.ioe.global"
_DEFAULT_DATA_DIR = get_data_dir()
DATA_DIR = _DEFAULT_DATA_DIR
LOG_FILE = os.path.join(DATA_DIR, "teach_agent.log")
PID_LOCK_FILE = os.path.join(DATA_DIR, "teach_agent.pid")

FRAME_BUFFER_SIZE = 4
FRAME_CAPTURE_INTERVAL_SECONDS = 0.7
FRAME_CAPTURE_ACTIVE_INTERVAL_SECONDS = 0.7
FRAME_CAPTURE_IDLE_INTERVAL_SECONDS = 3.0
FRAME_CAPTURE_HUMAN_WINDOW_SECONDS = 60.0
FRAME_CAPTURE_BOT_COOLDOWN_SECONDS = 10.0
BOT_TAP_IGNORE_SECONDS = 1.5
HEARTBEAT_INTERVAL_SECONDS = 5.0
MAX_TAP_DURATION_SECONDS = 0.35
MAX_TAP_MOVE_WIDTH_RATIO = 0.03
FALLBACK_SYN_MIN_INTERVAL_SECONDS = 1.5

logger = logging.getLogger("TeachAgent")
logger.setLevel(logging.INFO)
logger.propagate = False
if not logger.handlers:
    os.makedirs(DATA_DIR, exist_ok=True)
    fh = logging.FileHandler(LOG_FILE, encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
    logger.addHandler(fh)

ocr = None
tap_queue: queue.Queue = queue.Queue(maxsize=16)
_LAST_TOUCH_ACTIVITY_TS = 0.0
_CURRENT_DIARY_DATE = date_str_for()
_ACTIVE_DEVICE_LOCK = threading.Lock()
_ACTIVE_DEVICE: Any = None
_HUMAN_ACTIVITY_LOCK = threading.Lock()
_LAST_HUMAN_TAP_TS = 0.0
_IGNORED_BOT_TAP_LOCK = threading.Lock()
_IGNORED_BOT_TAP_COUNT = 0

CANONICAL_TASK_ACTIONS: dict[str, tuple[str, str]] = {
    "Train Troops": ("train", "troops"),
    "Heal Wounded": ("heal", "troops"),
    "Collect Troops": ("collect", "troops"),
    "Academy Research": ("research", "research"),
    "Resource Gathering": ("gather", "world"),
    "Gnome Hunting": ("gnome_hunt", "world"),
    "Alliance Help": ("alliance_help", ""),
}


def _resolve_runtime_data_dir(data_dir: str | None = None) -> str:
    if data_dir is not None:
        return str(data_dir)
    if DATA_DIR != _DEFAULT_DATA_DIR:
        return DATA_DIR
    return get_data_dir()


def get_human_activity_path(data_dir: str | None = None) -> str:
    return os.path.join(_resolve_runtime_data_dir(data_dir), "human_activity.json")


def get_bot_activity_path(data_dir: str | None = None) -> str:
    return os.path.join(_resolve_runtime_data_dir(data_dir), "bot_activity.json")


def read_bot_activity(data_dir: str | None = None) -> float:
    """Reads last_bot_tap_ts from bot_activity.json, returning 0.0 if missing/unreadable."""
    path = get_bot_activity_path(data_dir)
    if not os.path.exists(path):
        return 0.0
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        if isinstance(raw, dict):
            val = float(raw.get("last_bot_tap_ts", 0.0) or 0.0)
            return val if val > 0.0 else 0.0
    except Exception:
        pass
    return 0.0


def write_human_activity(
    *,
    last_human_tap_ts: float | None = None,
    heartbeat_ts: float | None = None,
    data_dir: str | None = None,
) -> dict[str, float]:
    """
    Atomically writes get_data_dir()/human_activity.json with
    {"last_human_tap_ts": ..., "heartbeat_ts": ...} via temp file + os.replace.
    """
    global _LAST_HUMAN_TAP_TS
    now_val = float(heartbeat_ts if heartbeat_ts is not None else time.time())
    path = get_human_activity_path(data_dir)

    with _HUMAN_ACTIVITY_LOCK:
        existing_tap = _LAST_HUMAN_TAP_TS if data_dir is None else 0.0
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    raw = json.load(fh)
                if isinstance(raw, dict):
                    existing_tap = max(existing_tap, float(raw.get("last_human_tap_ts", 0.0) or 0.0))
            except Exception:
                pass

        tap_val = existing_tap
        if last_human_tap_ts is not None:
            tap_val = max(existing_tap, float(last_human_tap_ts))
            if data_dir is None:
                _LAST_HUMAN_TAP_TS = tap_val

        payload = {
            "last_human_tap_ts": round(tap_val, 3),
            "heartbeat_ts": round(now_val, 3),
        }
        try:
            parent = os.path.dirname(os.path.abspath(path))
            if parent:
                os.makedirs(parent, exist_ok=True)
            tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(payload, fh)
            os.replace(tmp, path)
        except Exception as exc:
            logger.debug(f"[ACTIVITY] Failed to write human_activity.json: {exc}")
        return payload


def get_ignored_bot_tap_count() -> int:
    with _IGNORED_BOT_TAP_LOCK:
        return _IGNORED_BOT_TAP_COUNT


def reset_ignored_bot_tap_count() -> None:
    global _IGNORED_BOT_TAP_COUNT
    with _IGNORED_BOT_TAP_LOCK:
        _IGNORED_BOT_TAP_COUNT = 0


def should_ignore_bot_tap(
    tap_ts: float | None = None,
    *,
    last_bot_tap_ts: float | None = None,
    data_dir: str | None = None,
    ignore_window: float = BOT_TAP_IGNORE_SECONDS,
) -> bool:
    """
    Returns True if a detected touch occurred within `ignore_window` (default 1.5s)
    of the bot's last tap in bot_activity.json. Increments the ignored counter and logs at DEBUG.
    """
    global _IGNORED_BOT_TAP_COUNT
    cur_ts = float(tap_ts if tap_ts is not None else time.time())
    bot_ts = float(last_bot_tap_ts) if last_bot_tap_ts is not None else read_bot_activity(data_dir)
    if bot_ts > 0.0 and abs(cur_ts - bot_ts) <= float(ignore_window):
        with _IGNORED_BOT_TAP_LOCK:
            _IGNORED_BOT_TAP_COUNT += 1
            cnt = _IGNORED_BOT_TAP_COUNT
        logger.debug(
            f"[BOT TAP IGNORED] Ignored touch within {ignore_window:.1f}s of bot tap "
            f"(delta={cur_ts - bot_ts:.3f}s, ignored_count={cnt})."
        )
        return True
    return False


def process_detected_touch(
    px: int,
    py: int,
    tap_ts: float,
    *,
    data_dir: str | None = None,
    last_bot_tap_ts: float | None = None,
) -> bool:
    """
    Filters out bot-originated taps (1.5s ignore window) and records real human taps
    immediately to human_activity.json. Returns True if the tap is a real human tap.
    """
    global _LAST_TOUCH_ACTIVITY_TS
    if should_ignore_bot_tap(tap_ts, last_bot_tap_ts=last_bot_tap_ts, data_dir=data_dir):
        return False
    _LAST_TOUCH_ACTIVITY_TS = float(tap_ts)
    write_human_activity(last_human_tap_ts=float(tap_ts), heartbeat_ts=time.time(), data_dir=data_dir)
    return True


def compute_frame_capture_interval(
    *,
    now: float | None = None,
    last_human_tap_ts: float | None = None,
    last_bot_tap_ts: float | None = None,
    data_dir: str | None = None,
) -> float:
    """
    Adaptive pre-tap screenshot interval:
      - 3.0s whenever the bot tapped in the last 10 seconds
      - 0.7s only within 60 seconds after a real human tap
      - 3.0s otherwise
    """
    cur_now = float(now if now is not None else time.time())
    bot_ts = float(last_bot_tap_ts) if last_bot_tap_ts is not None else read_bot_activity(data_dir)
    if bot_ts > 0.0 and 0.0 <= (cur_now - bot_ts) < FRAME_CAPTURE_BOT_COOLDOWN_SECONDS:
        return FRAME_CAPTURE_IDLE_INTERVAL_SECONDS

    human_ts = float(last_human_tap_ts) if last_human_tap_ts is not None else float(_LAST_HUMAN_TAP_TS or _LAST_TOUCH_ACTIVITY_TS)
    if human_ts > 0.0 and 0.0 <= (cur_now - human_ts) < FRAME_CAPTURE_HUMAN_WINDOW_SECONDS:
        return FRAME_CAPTURE_ACTIVE_INTERVAL_SECONDS
    return FRAME_CAPTURE_IDLE_INTERVAL_SECONDS


def _emit_diary_or_log(message: str, *, now: float | None = None) -> None:
    """Writes a readable line via daily diary() if available, otherwise logs to teach_agent.log."""
    written = False
    if callable(diary):
        try:
            written = bool(diary(message, now=now))
        except Exception:
            written = False
    if not written:
        logger.info(message)


def _emit_learned_line(message: str, *, now: float | None = None) -> None:
    """Writes a deduplicated '[LEARNED] ...' line to Live Logs (teach_agent.log) and daily diary."""
    if callable(log_learned):
        try:
            log_learned(message, logger_obj=logger, now=now)
            return
        except Exception:
            pass
    line = message if str(message).upper().startswith("[LEARNED]") else f"[LEARNED] {message}"
    logger.info(line)
    _emit_diary_or_log(line, now=now)


class PreTapFrameBuffer:
    """
    Captures screenshots roughly every 0.7s while the game is in foreground into a
    rolling deque of the last 4 frames with timestamps. Never allows >1 ADB capture in flight.
    """

    def __init__(
        self,
        maxlen: int = FRAME_BUFFER_SIZE,
        interval_sec: float = FRAME_CAPTURE_INTERVAL_SECONDS,
        now_fn: Callable[[], float] | None = None,
    ) -> None:
        self._maxlen = max(1, int(maxlen))
        self.interval_sec = max(0.05, float(interval_sec))
        self._now_fn = now_fn or time.time
        self._frames: collections.deque[tuple[float, Any]] = collections.deque(maxlen=self._maxlen)
        self._buf_lock = threading.Lock()
        self._capture_lock = threading.Lock()

    def push_frame(self, frame: Any, timestamp: float | None = None) -> float:
        ts = float(timestamp if timestamp is not None else self._now_fn())
        with self._buf_lock:
            self._frames.append((ts, frame))
        return ts

    def clear(self) -> None:
        with self._buf_lock:
            self._frames.clear()

    def __len__(self) -> int:
        with self._buf_lock:
            return len(self._frames)

    def get_frame_before(self, tap_ts: float) -> Any | None:
        """Returns the newest buffered frame captured strictly before `tap_ts`, or None."""
        cutoff = float(tap_ts)
        with self._buf_lock:
            for ts, frame in reversed(self._frames):
                if ts < cutoff:
                    return frame
        return None

    def capture_once(self, device: Any) -> bool:
        """Captures one frame if the game is foreground and no other capture is currently in flight."""
        if device is None:
            return False
        if not self._capture_lock.acquire(blocking=False):
            return False
        try:
            focus = device.shell("dumpsys window | grep mCurrentFocus")
            if GAME_PACKAGE not in str(focus or ""):
                return False
            raw_png = device.screencap()
            if not raw_png:
                return False
            img_array = np.frombuffer(raw_png, np.uint8)
            screen = cv2.imdecode(img_array, cv2.IMREAD_COLOR)
            if screen is None:
                return False
            # Stamp after screencap completes so any frame with ts < tap_ts is strictly pre-tap
            self.push_frame(screen, timestamp=self._now_fn())
            return True
        except Exception as exc:
            logger.debug(f"[FRAME BUFFER] Capture skipped: {exc}")
            return False
        finally:
            self._capture_lock.release()


_FRAME_BUFFER = PreTapFrameBuffer()


class TouchStreamParser:
    """
    Parses ADB `getevent -l` lines and emits only real taps (duration < 0.35s and
    movement < 3% of screen width) using BTN_TOUCH / ABS_MT_TRACKING_ID.
    Ignores swipes/scrolls/long-presses (logged at DEBUG).
    Falls back to legacy SYN_REPORT behavior if no tracking events are ever observed.
    """

    def __init__(
        self,
        width: int,
        height: int,
        max_x: int = 32767,
        max_y: int = 32767,
        *,
        max_tap_duration: float = MAX_TAP_DURATION_SECONDS,
        max_move_ratio: float = MAX_TAP_MOVE_WIDTH_RATIO,
        fallback_min_interval: float = FALLBACK_SYN_MIN_INTERVAL_SECONDS,
    ) -> None:
        self.width = max(1, int(width))
        self.height = max(1, int(height))
        self.max_x = max(1, int(max_x))
        self.max_y = max(1, int(max_y))
        self.max_tap_duration = float(max_tap_duration)
        self.max_move_px = float(max_move_ratio) * float(self.width)
        self.fallback_min_interval = float(fallback_min_interval)

        self.saw_tracking_events = False
        self._touch_active = False
        self._down_ts: float | None = None
        self._start_x: int | None = None
        self._start_y: int | None = None
        self._cur_x: int | None = None
        self._cur_y: int | None = None
        self._max_disp = 0.0

        # Fallback state when driver emits neither BTN_TOUCH nor ABS_MT_TRACKING_ID
        self._raw_x: int | None = None
        self._raw_y: int | None = None
        self._last_fallback_tap_ts = 0.0

    def _scale_x(self, raw_x: int) -> int:
        return int((raw_x / self.max_x) * self.width)

    def _scale_y(self, raw_y: int) -> int:
        return int((raw_y / self.max_y) * self.height)

    def _update_displacement(self) -> None:
        if (
            self._touch_active
            and self._start_x is not None
            and self._start_y is not None
            and self._cur_x is not None
            and self._cur_y is not None
        ):
            dist = math.hypot(self._cur_x - self._start_x, self._cur_y - self._start_y)
            if dist > self._max_disp:
                self._max_disp = dist

    def _on_touch_down(self, ts: float) -> None:
        self.saw_tracking_events = True
        if self._touch_active:
            # Already active (e.g. ABS_MT_TRACKING_ID followed immediately by BTN_TOUCH DOWN)
            return
        self._touch_active = True
        self._down_ts = ts
        self._start_x = None
        self._start_y = None
        self._max_disp = 0.0

    def _on_touch_up(self, ts: float) -> tuple[int, int, float] | None:
        self.saw_tracking_events = True
        if not self._touch_active:
            return None
        down_ts = self._down_ts if self._down_ts is not None else ts
        start_x = self._start_x if self._start_x is not None else self._cur_x
        start_y = self._start_y if self._start_y is not None else self._cur_y
        end_x = self._cur_x if self._cur_x is not None else start_x
        end_y = self._cur_y if self._cur_y is not None else start_y
        max_disp = self._max_disp

        # Reset gesture state before evaluating
        self._touch_active = False
        self._down_ts = None
        self._start_x = None
        self._start_y = None
        self._max_disp = 0.0
        self._raw_x = None
        self._raw_y = None

        if start_x is None or start_y is None or end_x is None or end_y is None:
            return None

        duration = max(0.0, ts - down_ts)
        dist = max(max_disp, math.hypot(end_x - start_x, end_y - start_y))
        if duration < self.max_tap_duration and dist < self.max_move_px:
            return end_x, end_y, down_ts

        logger.debug(
            f"[TOUCH] Ignored non-tap gesture (duration={duration:.3f}s, dist={dist:.1f}px, "
            f"limits=<{self.max_tap_duration:.2f}s & <{self.max_move_px:.1f}px)."
        )
        return None

    def feed_line(self, line: str, timestamp: float | None = None) -> tuple[int, int, float] | None:
        """
        Feeds one line from `getevent -l`.
        Returns (px, py, tap_ts) when a real tap finishes (or fallback SYN_REPORT fires), else None.
        """
        ts = float(timestamp if timestamp is not None else time.time())
        text = str(line or "").strip()
        if not text:
            return None
        parts = text.split()
        val_tok = parts[-1] if parts else ""

        if "ABS_MT_TRACKING_ID" in text:
            low_val = val_tok.lower()
            if low_val in ("ffffffff", "0xffffffff", "-1"):
                return self._on_touch_up(ts)
            self._on_touch_down(ts)
            return None

        if "BTN_TOUCH" in text:
            up_val = val_tok.upper()
            if up_val in ("UP", "0", "00000000"):
                return self._on_touch_up(ts)
            if up_val in ("DOWN", "1", "00000001"):
                self._on_touch_down(ts)
            return None

        if "ABS_MT_POSITION_X" in text:
            try:
                raw_x = int(val_tok, 16)
            except ValueError:
                return None
            self._raw_x = raw_x
            px = self._scale_x(raw_x)
            self._cur_x = px
            if self._touch_active and self._start_x is None:
                self._start_x = px
            self._update_displacement()
            return None

        if "ABS_MT_POSITION_Y" in text:
            try:
                raw_y = int(val_tok, 16)
            except ValueError:
                return None
            self._raw_y = raw_y
            py = self._scale_y(raw_y)
            self._cur_y = py
            if self._touch_active and self._start_y is None:
                self._start_y = py
            self._update_displacement()
            return None

        if "SYN_REPORT" in text and not self.saw_tracking_events:
            if self._raw_x is not None and self._raw_y is not None:
                px = self._scale_x(self._raw_x)
                py = self._scale_y(self._raw_y)
                self._raw_x = None
                self._raw_y = None
                if (ts - self._last_fallback_tap_ts) >= self.fallback_min_interval:
                    self._last_fallback_tap_ts = ts
                    return px, py, ts
        return None


def classify_human_tap_action(
    items: list[tuple[str, int, int]],
    px: int,
    py: int,
    width: int,
    height: int,
    *,
    include_whitelist_flag: bool = False,
) -> tuple[str, str, str] | tuple[str, str, str, bool] | None:
    """
    Maps a human tap's OCR context to (canonical_action, target, decision_type),
    or (canonical_action, target, decision_type, is_whitelisted) when include_whitelist_flag=True.
    """
    if not items:
        return None
    x_tol_btn = int(0.073 * width)
    y_tol_btn = int(0.056 * height)
    x_col_max = int(0.47 * width)
    y_tol_row = int(0.078 * height)

    tapped_upgrade = any(
        re.search(r"\bupgrade\b", t, re.IGNORECASE)
        and abs(cx - px) < x_tol_btn
        and abs(cy - py) < y_tol_btn
        for t, cx, cy in items
    )
    if tapped_upgrade:
        candidates: list[tuple[int, str, bool]] = []
        for t, cx, cy in items:
            if cx < x_col_max and abs(cy - py) < y_tol_row:
                extra = normalize_extra_building_name(t)
                if extra:
                    candidates.append((abs(cy - py), extra, False))
                    continue
                canonical = normalize_building_name(t)
                if canonical:
                    candidates.append((abs(cy - py), canonical, True))
        if candidates:
            candidates.sort(key=lambda it: it[0])
            _, b_name, is_whitelisted = candidates[0]
            if include_whitelist_flag:
                return f"upgrade:{b_name}", b_name, "builders", is_whitelisted
            return f"upgrade:{b_name}", b_name, "builders"

    nearest = sorted(items, key=lambda it: abs(it[1] - px) + abs(it[2] - py))
    max_dist = int(0.08 * width)
    if nearest and (abs(nearest[0][1] - px) + abs(nearest[0][2] - py)) < max_dist:
        canonical_task = normalize_task_name(nearest[0][0])
        if canonical_task:
            act_name, dtype = CANONICAL_TASK_ACTIONS.get(
                canonical_task, (canonical_task.lower().replace(" ", "_"), "")
            )
            if include_whitelist_flag:
                return act_name, canonical_task, dtype, True
            return act_name, canonical_task, dtype
    return None


def _record_human_shadow_telemetry(
    canonical_action: str,
    target: str,
    decision_type: str,
    px: int,
    py: int,
    *,
    ocr_items: list[tuple[str, int, int]] | None = None,
    tap_ts: float | None = None,
    db_path: str | None = None,
) -> None:
    try:
        res = record_human_action_and_compare(
            canonical_action,
            target=target,
            decision_type=decision_type,
            params={"x": px, "y": py},
            db_path=db_path,
            timestamp=tap_ts,
        )
        if res.get("match") is not None:
            logger.info(
                f"[SHADOW] Human '{canonical_action}' vs predicted '{res.get('predicted_action')}' -> match={res.get('match')}"
            )
    except Exception as exc:
        logger.debug(f"[SHADOW] Failed to record human action: {exc}")

    try:
        pat_res = record_learned_pattern(
            canonical_action,
            target=target,
            ocr_items=ocr_items,
            timestamp=tap_ts,
            db_path=db_path,
        )
        for line in pat_res.get("announcements") or []:
            _emit_learned_line(line, now=tap_ts)
    except Exception as exc:
        logger.debug(f"[PATTERN] Failed to update learned pattern tables: {exc}")


def run_shadow_prediction_tick(
    brain: dict | None = None,
    now: float | None = None,
    idle_seconds: float | None = None,
    last_touch_ts: float | None = None,
    min_interval_seconds: float = SHADOW_PREDICTION_INTERVAL_SECONDS,
    db_path: str | None = None,
) -> int | None:
    """Records a shadow prediction every 5m while the user is active (without acting)."""
    cur_now = float(now if now is not None else time.time())
    idle = get_user_idle_seconds() if idle_seconds is None else idle_seconds
    touch_ts = _LAST_TOUCH_ACTIVITY_TS if last_touch_ts is None else float(last_touch_ts)
    recently_touched = touch_ts > 0 and (cur_now - touch_ts) < USER_ACTIVITY_PAUSE_SECONDS
    user_active = recently_touched or (idle is not None and float(idle) < USER_ACTIVITY_PAUSE_SECONDS)
    if not user_active:
        return None
    cur_brain = brain if isinstance(brain, dict) else load_brain()
    pred_id = record_shadow_prediction(
        cur_brain,
        now=cur_now,
        min_interval_seconds=min_interval_seconds,
        db_path=db_path,
    )
    if pred_id is not None:
        logger.info(f"[SHADOW PREDICT] Stored 5-minute planner prediction (id={pred_id}).")
    return pred_id


def _get_ocr():
    global ocr
    if ocr is None:
        ocr = RapidOCR()
    return ocr


def wait_for_game():
    while True:
        try:
            client = AdbClient(host="127.0.0.1", port=5037)
            devices = client.devices()
            if devices:
                dev = devices[0]
                focus = dev.shell("dumpsys window | grep mCurrentFocus")
                if GAME_PACKAGE in focus:
                    return dev
        except Exception:
            pass
        time.sleep(10)


def get_screen_and_touch_bounds(device):
    wm_out = device.shell("wm size")
    m = re.search(r"(\d+)x(\d+)", wm_out)
    width, height = (int(m.group(1)), int(m.group(2))) if m else (1920, 1080)

    ev_out = device.shell("getevent -il")
    max_x, max_y = 32767, 32767
    for line in ev_out.splitlines():
        if "ABS_MT_POSITION_X" in line:
            mx = re.search(r"max\s+(\d+)", line)
            if mx:
                max_x = int(mx.group(1))
        elif "ABS_MT_POSITION_Y" in line:
            my = re.search(r"max\s+(\d+)", line)
            if my:
                max_y = int(my.group(1))
    return width, height, max_x, max_y


def _select_screen_for_tap(
    device: Any,
    tap_ts: float | None = None,
    frame_buffer: PreTapFrameBuffer | None = None,
    pre_tap_frame: Any = None,
) -> Any | None:
    """
    Returns the newest buffered pre-tap frame strictly before `tap_ts`, or falls back
    to capturing a live screenshot from `device` if no earlier frame exists.
    """
    if pre_tap_frame is not None:
        return pre_tap_frame

    buf = frame_buffer if frame_buffer is not None else _FRAME_BUFFER
    if tap_ts is not None and buf is not None:
        buffered = buf.get_frame_before(tap_ts)
        if buffered is not None:
            return buffered

    if device is None:
        return None
    if GAME_PACKAGE not in str(device.shell("dumpsys window | grep mCurrentFocus") or ""):
        return None

    raw_png = device.screencap()
    if not raw_png:
        return None
    img_array = np.frombuffer(raw_png, np.uint8)
    return cv2.imdecode(img_array, cv2.IMREAD_COLOR)


def analyze_human_tap(
    device: Any,
    px: int,
    py: int,
    width: int,
    height: int,
    *,
    tap_ts: float | None = None,
    frame_buffer: PreTapFrameBuffer | None = None,
    pre_tap_frame: Any = None,
    db_path: str | None = None,
) -> tuple[str, str, str, bool] | None:
    """
    Analyzes a human tap using the pre-tap frame (falling back to live screencap),
    classifies it via classify_human_tap_action(), applies existing score rules
    (+2.5 whitelisted building, +1.0 task), records shadow telemetry and persistent
    SQLite patterns, and saves automatic local knowledge photos.
    """
    screen = _select_screen_for_tap(
        device,
        tap_ts=tap_ts,
        frame_buffer=frame_buffer,
        pre_tap_frame=pre_tap_frame,
    )
    if screen is None:
        return None

    result, _ = _get_ocr()(screen)
    if not result:
        return None

    items: list[tuple[str, int, int]] = []
    for box, text, conf in result:
        if float(conf) >= 0.65:
            cx = int(sum(pt[0] for pt in box) / 4)
            cy = int(sum(pt[1] for pt in box) / 4)
            items.append((text.strip(), cx, cy))

    classified = classify_human_tap_action(
        items, px, py, width, height, include_whitelist_flag=True
    )
    if classified is None:
        # Even if this tap itself wasn't a direct upgrade/task (e.g. dismissing or tapping 'Go' on a popup),
        # remember condition/prerequisite/requires popups so the user's next learned action links to them.
        popup_kind = detect_popup_kind_from_ocr(items)
        if popup_kind:
            try:
                record_pending_popup(popup_kind, timestamp=tap_ts, db_path=db_path)
            except Exception as exc:
                logger.debug(f"[PATTERN] Pending popup capture skipped: {exc}")
        return None

    canonical_action, target_name, decision_type, is_whitelisted = classified  # type: ignore[misc]

    if canonical_action.startswith("upgrade:"):
        updated = save_brain(
            building_deltas={target_name: 2.5} if is_whitelisted else None,
            learned_events_append=[
                {"name": target_name, "kind": "building", "note": "Learned from your play (+2.5)"}
            ],
        )
        if is_whitelisted:
            new_score = updated["building_scores"].get(target_name, 0.0)
            _emit_learned_line(
                f"[LEARNED] You upgraded {target_name}. Priority is now {float(new_score):.1f}.",
                now=tap_ts,
            )
        else:
            _emit_learned_line(f"[LEARNED] You upgraded {target_name}.", now=tap_ts)
        _record_human_shadow_telemetry(
            canonical_action,
            target_name,
            decision_type,
            px,
            py,
            ocr_items=items,
            tap_ts=tap_ts,
            db_path=db_path,
        )
        capture_learned_knowledge_async(
            screen,
            label=target_name,
            kind="building",
            reason="learned-building",
            note="Learned from your play (+2.5)",
            source="teach_agent",
            tap_point=(px, py),
            ocr_items=[(t, t, cx, cy) for t, cx, cy in items],
            save_crop=True,
            use_vision=False,
        )
        return canonical_action, target_name, decision_type, is_whitelisted

    updated = save_brain(
        task_deltas={target_name: 1.0},
        learned_events_append=[
            {"name": target_name, "kind": "task", "note": "Learned from your play (+1.0)"}
        ],
    )
    new_score = updated["task_scores"].get(target_name, 0.0)
    _emit_learned_line(
        f"[LEARNED] You pressed {target_name}. Score is now {float(new_score):.1f}.",
        now=tap_ts,
    )
    _record_human_shadow_telemetry(
        canonical_action,
        target_name,
        decision_type,
        px,
        py,
        ocr_items=items,
        tap_ts=tap_ts,
        db_path=db_path,
    )
    capture_learned_knowledge_async(
        screen,
        label=target_name,
        kind="task",
        reason="learned-button",
        note="Learned from your play (+1.0)",
        source="teach_agent",
        tap_point=(px, py),
        ocr_items=[(t, t, cx, cy) for t, cx, cy in items],
        save_crop=True,
        use_vision=False,
    )
    return canonical_action, target_name, decision_type, is_whitelisted


def _frame_buffer_worker() -> None:
    """Continuously maintains the rolling 4-frame pre-tap buffer with adaptive 0.7s / 3.0s cadence."""
    while True:
        with _ACTIVE_DEVICE_LOCK:
            dev = _ACTIVE_DEVICE
        if dev is not None:
            _FRAME_BUFFER.capture_once(dev)
        time.sleep(compute_frame_capture_interval())


def _human_activity_heartbeat_worker() -> None:
    """Updates human_activity.json heartbeat_ts every 5 seconds while the Learner is running."""
    while True:
        write_human_activity(heartbeat_ts=time.time())
        time.sleep(HEARTBEAT_INTERVAL_SECONDS)


def _tap_worker() -> None:
    global _LAST_TOUCH_ACTIVITY_TS
    while True:
        item = tap_queue.get()
        if len(item) >= 6:
            device, px, py, width, height, tap_ts = item[:6]
        else:
            device, px, py, width, height = item[:5]
            tap_ts = time.time()
        _LAST_TOUCH_ACTIVITY_TS = float(tap_ts)
        try:
            analyze_human_tap(device, px, py, width, height, tap_ts=tap_ts, frame_buffer=_FRAME_BUFFER)
        except Exception as e:
            logger.error(f"Tap analysis error: {e}")
        finally:
            tap_queue.task_done()


def _shadow_prediction_worker() -> None:
    global _CURRENT_DIARY_DATE
    while True:
        try:
            today_str = date_str_for()
            if today_str != _CURRENT_DIARY_DATE:
                if callable(append_diary_summary):
                    append_diary_summary(date_str=_CURRENT_DIARY_DATE, reason="Midnight rollover")
                _CURRENT_DIARY_DATE = today_str
        except Exception as e:
            logger.debug(f"[DIARY] Midnight summary skipped: {e}")
        try:
            run_shadow_prediction_tick()
        except Exception as e:
            logger.debug(f"[SHADOW] Periodic prediction skipped: {e}")
        time.sleep(30)


if __name__ == "__main__":
    enforce_single_instance(PID_LOCK_FILE)
    check_photos_folder_size_warning(logger)
    _CURRENT_DIARY_DATE = date_str_for()
    _emit_diary_or_log("Learner started")
    write_human_activity(heartbeat_ts=time.time())
    _get_ocr()
    brain = load_brain()
    logger.info(
        f"Brain loaded ({len(brain.get('building_scores', {}))} buildings, "
        f"{len(brain.get('task_scores', {}))} tasks, {len(brain.get('learned_events', []))} learned events)."
    )
    threading.Thread(target=_human_activity_heartbeat_worker, daemon=True).start()
    threading.Thread(target=_frame_buffer_worker, daemon=True).start()
    threading.Thread(target=_tap_worker, daemon=True).start()
    threading.Thread(target=_shadow_prediction_worker, daemon=True).start()
    logger.info("Background Auto-Learner started. Waiting for Infinity Kingdom...")

    try:
        while True:
            try:
                device = wait_for_game()
                width, height, max_x, max_y = get_screen_and_touch_bounds(device)
                with _ACTIVE_DEVICE_LOCK:
                    _ACTIVE_DEVICE = device
                _FRAME_BUFFER.clear()
                logger.info(f"Attached to {device.serial} ({width}x{height}). Watching gameplay silently...")

                touch_parser = TouchStreamParser(width, height, max_x, max_y)

                def handle_touch_stream(connection):
                    stream_buf = ""
                    try:
                        while True:
                            data = connection.read(1024)
                            if not data:
                                break
                            stream_buf += data.decode("utf-8", errors="ignore")
                            while "\n" in stream_buf:
                                line, stream_buf = stream_buf.split("\n", 1)
                                tap_evt = touch_parser.feed_line(line)
                                if tap_evt is not None:
                                    px, py, tap_ts = tap_evt
                                    if not process_detected_touch(px, py, tap_ts):
                                        continue
                                    try:
                                        tap_queue.put_nowait((device, px, py, width, height, tap_ts))
                                    except queue.Full:
                                        pass
                    finally:
                        connection.close()

                device.shell("getevent -l", handler=handle_touch_stream)
                with _ACTIVE_DEVICE_LOCK:
                    _ACTIVE_DEVICE = None
                logger.info("Disconnected from BlueStacks/game. Waiting for next session...")
                time.sleep(5)
            except KeyboardInterrupt:
                logger.info("Auto-learner stopped by user.")
                break
            except Exception as e:
                with _ACTIVE_DEVICE_LOCK:
                    _ACTIVE_DEVICE = None
                logger.error(f"Auto-learner error: {e}")
                time.sleep(10)
    finally:
        with _ACTIVE_DEVICE_LOCK:
            _ACTIVE_DEVICE = None
        _emit_diary_or_log("Learner stopped")
        if callable(append_diary_summary):
            append_diary_summary(date_str=_CURRENT_DIARY_DATE, reason="Learner stopped")