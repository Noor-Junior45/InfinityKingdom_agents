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
            kc_prefs = read_github_sync_prefs()
            if kc_prefs.get("knowledge_capture", True):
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
            kc_prefs = read_github_sync_prefs()
            if kc_prefs.get("knowledge_capture", True):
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
    while True:
        device, px, py, width, height = tap_queue.get()
        try:
            analyze_human_tap(device, px, py, width, height)
        except Exception as e:
            logger.error(f"Tap analysis error: {e}")
        finally:
            tap_queue.task_done()


if __name__ == "__main__":
    enforce_single_instance(PID_LOCK_FILE)
    _get_ocr()
    brain = load_brain()
    logger.info(
        f"Brain loaded ({len(brain.get('building_scores', {}))} buildings, "
        f"{len(brain.get('task_scores', {}))} tasks, {len(brain.get('learned_events', []))} learned events)."
    )
    threading.Thread(target=_tap_worker, daemon=True).start()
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