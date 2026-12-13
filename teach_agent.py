import cv2
import json
import os
import re
import time
import numpy as np
from ppadb.client import Client as AdbClient
from rapidocr_onnxruntime import RapidOCR

BRAIN_FILE = "agent_brain.json"
ocr = RapidOCR()

def load_brain():
    if os.path.exists(BRAIN_FILE):
        with open(BRAIN_FILE, "r") as f:
            data = json.load(f)
            data.setdefault("building_scores", {})
            data.setdefault("task_scores", {})
            data.setdefault("prerequisites", {})
            data.setdefault("stats", {"upgrades_started": 0, "troops_trained": 0, "cycles": 0})
            return data
    return {
        "building_scores": {},
        "task_scores": {},
        "prerequisites": {},
        "stats": {"upgrades_started": 0, "troops_trained": 0, "cycles": 0}
    }

def save_brain(brain):
    with open(BRAIN_FILE, "w") as f:
        json.dump(brain, f, indent=2)

client = AdbClient(host="127.0.0.1", port=5037)
devices = client.devices()
if not devices:
    print("No BlueStacks device found!")
    exit()
device = devices[0]

def get_screen_and_touch_bounds():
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

def analyze_human_tap(px, py):
    raw_png = device.screencap()
    img_array = np.frombuffer(raw_png, np.uint8)
    screen = cv2.imdecode(img_array, cv2.IMREAD_COLOR)

    result, _ = ocr(screen)
    if not result:
        return

    items = []
    for box, text, conf in result:
        if float(conf) >= 0.65:
            cx = int(sum(pt[0] for pt in box) / 4)
            cy = int(sum(pt[1] for pt in box) / 4)
            items.append((text.strip(), cx, cy))

    brain = load_brain()

    # 1. Check if you tapped an 'Upgrade' button
    tapped_upgrade = any(
        "upgrade" in t.lower() and abs(cx - px) < 140 and abs(cy - py) < 60
        for t, cx, cy in items
    )

    if tapped_upgrade:
        candidates = [
            (abs(cy - py), t)
            for t, cx, cy in items
            if cx < 900 and abs(cy - py) < 85
            and not any(w in t.lower() for w in ["time", "needed", "level", "upgrade", "management"])
        ]
        if candidates:
            candidates.sort(key=lambda x: x[0])
            building_name = candidates[0][1]
            old_score = brain["building_scores"].get(building_name, 0.0)
            brain["building_scores"][building_name] = round(old_score + 2.5, 2)
            save_brain(brain)
            print(f"[LEARNED BUILDING] '{building_name}' -> Priority: {brain['building_scores'][building_name]}")
            return

    # 2. Check if you tapped troop training / collecting / other named tasks
    nearest = sorted(items, key=lambda it: abs(it[1] - px) + abs(it[2] - py))
    if nearest and (abs(nearest[0][1] - px) + abs(nearest[0][2] - py)) < 150:
        label = nearest[0][0]
        if len(label) >= 3 and not label.isdigit():
            old_task_score = brain["task_scores"].get(label, 0.0)
            brain["task_scores"][label] = round(old_task_score + 1.0, 2)
            save_brain(brain)
            print(f"[LEARNED TASK] '{label}' at ({px}, {py}) -> Count/Score: {brain['task_scores'][label]}")

width, height, max_x, max_y = get_screen_and_touch_bounds()
print(f"Watching your gameplay on {device.serial} ({width}x{height})... Press Ctrl+C to stop.")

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
                    # Debounce: ignore duplicate touch events within 1.5 seconds
                    if now - last_tap_time >= 1.5:
                        last_tap_time = now
                        px = int((raw_x / max_x) * width)
                        py = int((raw_y / max_y) * height)
                        analyze_human_tap(px, py)
                    raw_x, raw_y = None, None
    except KeyboardInterrupt:
        pass
    finally:
        connection.close()

try:
    device.shell("getevent -l", handler=handle_touch_stream)
except KeyboardInterrupt:
    print("\nStopped watching gameplay. Saved to agent_brain.json!")