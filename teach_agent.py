import logging
import os
import queue
import re
import threading
import time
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
    read_github_sync_prefs,
)
from game_state import (
    SHADOW_PREDICTION_INTERVAL_SECONDS,
    USER_ACTIVITY_PAUSE_SECONDS,
    get_user_idle_seconds,
    record_human_action_and_compare,
    record_shadow_prediction,
)

GAME_PACKAGE = "com.gtarcade.ioe.global"
DATA_DIR = get_data_dir()
LOG_FILE = os.path.join(DATA_DIR, "teach_agent.log")
PID_LOCK_FILE = os.path.join(DATA_DIR, "teach_agent.pid")

logger = logging.getLogger("TeachAgent")
logger.setLevel(logging.INFO)
logger.propagate = False
if not logger.handlers:
    os.makedirs(DATA_DIR, exist_ok=True)
    fh = logging.FileHandler(LOG_FILE, encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
    logger.addHandler(fh)

ocr = None
tap_queue: queue.Queue = queue.Queue(maxsize=1)
_LAST_TOUCH_ACTIVITY_TS = 0.0

CANONICAL_TASK_ACTIONS: dict[str, tuple[str, str]] = {
    "Train Troops": ("train", "troops"),
    "Heal Wounded": ("heal", "troops"),
    "Collect Troops": ("collect", "troops"),
    "Academy Research": ("research", "research"),
    "Resource Gathering": ("gather", "world"),
    "Gnome Hunting": ("gnome_hunt", "world"),
    "Alliance Help": ("alliance_help", ""),
}


def classify_human_tap_action(
    items: list[tuple[str, int, int]],
    px: int,
    py: int,
    width: int,
    height: int,
) -> tuple[str, str, str] | None:
    """Maps a human tap's OCR context to (canonical_action, target, decision_type)."""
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
        candidates: list[tuple[int, str]] = []
        for t, cx, cy in items:
            if cx < x_col_max and abs(cy - py) < y_tol_row:
                b_name = normalize_extra_building_name(t) or normalize_building_name(t)
                if b_name:
                    candidates.append((abs(cy - py), b_name))
        if candidates:
            candidates.sort(key=lambda it: it[0])
            b_name = candidates[0][1]
            return f"upgrade:{b_name}", b_name, "builders"

    nearest = sorted(items, key=lambda it: abs(it[1] - px) + abs(it[2] - py))
    max_dist = int(0.08 * width)
    if nearest and (abs(nearest[0][1] - px) + abs(nearest[0][2] - py)) < max_dist:
        canonical_task = normalize_task_name(nearest[0][0])
        if canonical_task and canonical_task in CANONICAL_TASK_ACTIONS:
            act_name, dtype = CANONICAL_TASK_ACTIONS[canonical_task]
            return act_name, canonical_task, dtype
    return None


def _record_human_shadow_telemetry(canonical_action: str, target: str, decision_type: str, px: int, py: int) -> None:
    try:
        res = record_human_action_and_compare(
            canonical_action,
            target=target,
            decision_type=decision_type,
            params={"x": px, "y": py},
        )
        if res.get("match") is not None:
            logger.info(
                f"[SHADOW] Human '{canonical_action}' vs predicted '{res.get('predicted_action')}' -> match={res.get('match')}"
            )
    except Exception as exc:
        logger.debug(f"[SHADOW] Failed to record human action: {exc}")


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


def analyze_human_tap(device, px: int, py: int, width: int, height: int) -> None:
    if GAME_PACKAGE not in device.shell("dumpsys window | grep mCurrentFocus"):
        return

    raw_png = device.screencap()
    img_array = np.frombuffer(raw_png, np.uint8)
    screen = cv2.imdecode(img_array, cv2.IMREAD_COLOR)
    if screen is None:
        return

    result, _ = _get_ocr()(screen)
    if not result:
        return

    items = []
    for box, text, conf in result:
        if float(conf) >= 0.65:
            cx = int(sum(pt[0] for pt in box) / 4)
            cy = int(sum(pt[1] for pt in box) / 4)
            items.append((text.strip(), cx, cy))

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
        candidates = []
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
            candidates.sort(key=lambda x: x[0])
            _, building_name, is_whitelisted = candidates[0]
            updated = save_brain(
                building_deltas={building_name: 2.5} if is_whitelisted else None,
                learned_events_append=[
                    {"name": building_name, "kind": "building", "note": "Learned from your play (+2.5)"}
                ],
            )
            if is_whitelisted:
                new_score = updated["building_scores"].get(building_name, 0.0)
                logger.info(f"[LEARNED BUILDING] '{building_name}' -> Priority: {new_score}")
            else:
                logger.info(f"[LEARNED BUILDING] Distinct building '{building_name}' recorded.")
            _record_human_shadow_telemetry(f"upgrade:{building_name}", building_name, "builders", px, py)
            kc_prefs = read_github_sync_prefs()
            if kc_prefs.get("knowledge_capture", False):
                capture_learned_knowledge_async(
                    screen,
                    label=building_name,
                    kind="building",
                    note="Learned from your play (+2.5)",
                    source="teach_agent",
                    tap_point=(px, py),
                    ocr_items=[(t, t, cx, cy) for t, cx, cy in items],
                    use_vision=True,
                    auto_sync=kc_prefs.get("enabled", False),
                )
            return

    nearest = sorted(items, key=lambda it: abs(it[1] - px) + abs(it[2] - py))
    max_dist = int(0.08 * width)
    if nearest and (abs(nearest[0][1] - px) + abs(nearest[0][2] - py)) < max_dist:
        canonical_task = normalize_task_name(nearest[0][0])
        if canonical_task:
            updated = save_brain(
                task_deltas={canonical_task: 1.0},
                learned_events_append=[
                    {"name": canonical_task, "kind": "task", "note": "Learned from your play (+1.0)"}
                ],
            )
            new_score = updated["task_scores"].get(canonical_task, 0.0)
            logger.info(f"[LEARNED TASK] '{canonical_task}' at ({px}, {py}) -> Score: {new_score}")
            mapped = classify_human_tap_action(items, px, py, width, height)
            if mapped:
                act_name, tgt_name, dtype = mapped
            else:
                act_name, dtype = CANONICAL_TASK_ACTIONS.get(canonical_task, (canonical_task.lower().replace(" ", "_"), ""))
                tgt_name = canonical_task
            _record_human_shadow_telemetry(act_name, tgt_name, dtype, px, py)
            kc_prefs = read_github_sync_prefs()
            if kc_prefs.get("knowledge_capture", False):
                capture_learned_knowledge_async(
                    screen,
                    label=canonical_task,
                    kind="task",
                    note="Learned from your play (+1.0)",
                    source="teach_agent",
                    tap_point=(px, py),
                    ocr_items=[(t, t, cx, cy) for t, cx, cy in items],
                    use_vision=True,
                    auto_sync=kc_prefs.get("enabled", False),
                )


def _tap_worker() -> None:
    global _LAST_TOUCH_ACTIVITY_TS
    while True:
        device, px, py, width, height = tap_queue.get()
        _LAST_TOUCH_ACTIVITY_TS = time.time()
        try:
            from reliability import resolve_operation_mode

            m_info = resolve_operation_mode(idle_seconds=0.0)
            if m_info.get("switched"):
                logger.info(f"[MODE] Human touch detected -> switched to '{m_info['mode']}'.")
        except Exception:
            pass
        try:
            analyze_human_tap(device, px, py, width, height)
        except Exception as e:
            logger.error(f"Tap analysis error: {e}")
        finally:
            tap_queue.task_done()


def _shadow_prediction_worker() -> None:
    while True:
        try:
            run_shadow_prediction_tick()
        except Exception as e:
            logger.debug(f"[SHADOW] Periodic prediction skipped: {e}")
        time.sleep(30)


if __name__ == "__main__":
    enforce_single_instance(PID_LOCK_FILE)
    _get_ocr()
    brain = load_brain()
    logger.info(
        f"Brain loaded ({len(brain.get('building_scores', {}))} buildings, "
        f"{len(brain.get('task_scores', {}))} tasks, {len(brain.get('learned_events', []))} learned events)."
    )
    threading.Thread(target=_tap_worker, daemon=True).start()
    threading.Thread(target=_shadow_prediction_worker, daemon=True).start()
    logger.info("Background Auto-Learner started. Waiting for Infinity Kingdom...")

    while True:
        try:
            device = wait_for_game()
            width, height, max_x, max_y = get_screen_and_touch_bounds(device)
            logger.info(f"Attached to {device.serial} ({width}x{height}). Watching gameplay silently...")

            raw_x = None
            raw_y = None
            last_tap_time = 0.0
            buffer = ""

            def handle_touch_stream(connection):
                global raw_x, raw_y, last_tap_time, buffer
                try:
                    while True:
                        data = connection.read(1024)
                        if not data:
                            break
                        buffer += data.decode("utf-8", errors="ignore")
                        while "\n" in buffer:
                            line, buffer = buffer.split("\n", 1)
                            if "ABS_MT_POSITION_X" in line:
                                raw_x = int(line.split()[-1], 16)
                            elif "ABS_MT_POSITION_Y" in line:
                                raw_y = int(line.split()[-1], 16)
                            elif "SYN_REPORT" in line and raw_x is not None and raw_y is not None:
                                now = time.time()
                                if now - last_tap_time >= 1.5:
                                    last_tap_time = now
                                    px = int((raw_x / max_x) * width)
                                    py = int((raw_y / max_y) * height)
                                    try:
                                        tap_queue.put_nowait((device, px, py, width, height))
                                    except queue.Full:
                                        pass
                                raw_x, raw_y = None, None
                finally:
                    connection.close()

            device.shell("getevent -l", handler=handle_touch_stream)
            logger.info("Disconnected from BlueStacks/game. Waiting for next session...")
            time.sleep(5)
        except Exception as e:
            logger.error(f"Auto-learner error: {e}")
            time.sleep(10)