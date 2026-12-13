import cv2
import json
import os
import re
import numpy as np
import random
import time
from ppadb.client import Client as AdbClient
from rapidocr_onnxruntime import RapidOCR

BRAIN_FILE = "agent_brain.json"
ocr = RapidOCR()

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
        "Iron Mine": 2.5
    },
    "task_scores": {
        "Alliance Help": 10.0,
        "Collect Troops": 9.5,
        "Train Troops": 9.0,
        "Academy Research": 8.5,
        "Heal Wounded": 8.0,
        "Resource Gathering": 7.5,
        "Gnome Hunting": 7.0
    },
    "prerequisites": {},
    "stats": {
        "upgrades_started": 0,
        "troops_trained": 0,
        "research_started": 0,
        "healing_cycles": 0,
        "resources_farmed": 0,
        "gnomes_hunted": 0,
        "cycles": 0
    }
}

def load_brain():
    if os.path.exists(BRAIN_FILE):
        with open(BRAIN_FILE, "r") as f:
            data = json.load(f)
            for k, v in DEFAULT_BRAIN.items():
                if isinstance(v, dict):
                    data.setdefault(k, {})
                    for sub_k, sub_v in v.items():
                        data[k].setdefault(sub_k, sub_v)
                else:
                    data.setdefault(k, v)
            return data
    return DEFAULT_BRAIN.copy()

def save_brain(brain):
    with open(BRAIN_FILE, "w") as f:
        json.dump(brain, f, indent=2)

brain = load_brain()

# Connect to BlueStacks via ADB
client = AdbClient(host="127.0.0.1", port=5037)
devices = client.devices()

if not devices:
    print("No BlueStacks device found! Run adb connect first.")
    exit()

device = devices[0]
print(f"Connected to {device.serial} - Starting Full Autonomous Infinity Kingdom Agent...")

def get_screen():
    raw_png = device.screencap()
    img_array = np.frombuffer(raw_png, np.uint8)
    return cv2.imdecode(img_array, cv2.IMREAD_COLOR)

def tap_point(x, y):
    rx = x + random.randint(-5, 5)
    ry = y + random.randint(-5, 5)
    device.shell(f"input tap {rx} {ry}")

def swipe_down_list():
    device.shell("input swipe 960 800 960 350 400")
    time.sleep(1.2)

def read_screen_text(screen):
    """Returns [(clean_text, raw_text, cx, cy), ...] with digits/timers stripped in clean_text."""
    result, _ = ocr(screen)
    items = []
    if result:
        for box, text, conf in result:
            if float(conf) >= 0.65:
                xs = [pt[0] for pt in box]
                ys = [pt[1] for pt in box]
                cx = int(sum(xs) / 4)
                cy = int(sum(ys) / 4)
                raw = text.strip()
                # Strip timers/numbers so dynamic buttons like "Train 00:12:30" match cleanly as "Train"
                clean = re.sub(r"[\d:]+", "", raw).strip()
                items.append((clean, raw, cx, cy))
    return items

def tap_text_ocr(target_words, screen=None, region_x=None, region_y=None):
    """Finds and taps any button matching target_words, ignoring timers/numbers on the button."""
    if screen is None:
        screen = get_screen()
    items = read_screen_text(screen)
    for clean, raw, cx, cy in items:
        if region_x and not (region_x[0] <= cx <= region_x[1]):
            continue
        if region_y and not (region_y[0] <= cy <= region_y[1]):
            continue
        if any(word.lower() in clean.lower() for word in target_words):
            tap_point(cx, cy)
            print(f"[OCR TAP] '{raw}' (matched '{clean}') at ({cx}, {cy})")
            return True
    return False

def extract_shortest_timer_seconds(ocr_items):
    """Parses HH:MM:SS timers from raw OCR strings and returns the shortest duration in seconds."""
    timers = []
    for _, raw, _, _ in ocr_items:
        match = re.search(r"(\d{1,2}):(\d{2}):(\d{2})", raw)
        if match:
            h, m, s = map(int, match.groups())
            total_sec = h * 3600 + m * 60 + s
            if 30 <= total_sec <= 86400:
                timers.append(total_sec)
    return min(timers) if timers else None

def find_and_tap(template_path, threshold=0.82):
    """Matches button visuals with threshold=0.82 so small timer/number changes on buttons don't block taps."""
    screen = get_screen()
    template = cv2.imread(template_path, cv2.IMREAD_COLOR)
    if template is None:
        return False

    res = cv2.matchTemplate(screen, template, cv2.TM_CCOEFF_NORMED)
    _, max_val, _, max_loc = cv2.minMaxLoc(res)

    if max_val >= threshold:
        h, w = template.shape[:2]
        center_x = max_loc[0] + w // 2
        center_y = max_loc[1] + h // 2
        tap_point(center_x, center_y)
        print(f"Tapped {template_path} at ({center_x}, {center_y}) [conf: {max_val:.2f}]")
        return True
    return False

def find_all_matches(screen, template_path, threshold=0.82):
    template = cv2.imread(template_path, cv2.IMREAD_COLOR)
    if template is None:
        return []
    
    res = cv2.matchTemplate(screen, template, cv2.TM_CCOEFF_NORMED)
    loc = np.where(res >= threshold)
    h, w = template.shape[:2]
    
    points = []
    for pt in zip(*loc[::-1]):
        center_x = pt[0] + w // 2
        center_y = pt[1] + h // 2
        if not any(abs(center_x - px) < 25 and abs(center_y - py) < 25 for px, py in points):
            points.append((center_x, center_y))
            
    points.sort(key=lambda p: p[1])
    return points

def identify_building_for_button(ocr_items, btn_y):
    candidates = []
    for clean, raw, cx, cy in ocr_items:
        if cx < 900 and abs(cy - btn_y) < 85 and len(clean) >= 3:
            if not any(word in clean.lower() for word in ["time", "needed", "level", "upgrade", "management"]):
                candidates.append((abs(cy - btn_y), clean))
    if candidates:
        candidates.sort(key=lambda x: x[0])
        return candidates[0][1]
    return f"Unknown_Row_{btn_y}"

def learn_from_popup(blocked_building):
    popup_screen = get_screen()
    items = read_screen_text(popup_screen)
    prereqs = []
    for clean, raw, cx, cy in items:
        if 300 < cy < 650 and cx < 850 and len(clean) >= 3:
            if not any(w in clean.lower() for w in ["level", "wood", "stone", "iron", "condition", blocked_building.lower()]):
                prereqs.append(clean)
                old_score = brain["building_scores"].get(clean, 0.0)
                brain["building_scores"][clean] = round(old_score + 2.5, 2)
                print(f"[LEARNED] '{blocked_building}' requires '{clean}' -> Boosted '{clean}' priority to {brain['building_scores'][clean]}")

    if prereqs:
        brain["prerequisites"][blocked_building] = prereqs

def clear_popups():
    """Closes any stray pop-ups or system reconnect prompts."""
    find_and_tap("templates/close_btn.png")
    tap_text_ocr(["Confirm", "Reconnect"], region_x=(650, 1270), region_y=(550, 850))

def check_city_claims():
    print("--- 1. Checking City Claims & Alliance Help ---")
    find_and_tap("templates/alliance_help.png")
    time.sleep(0.5)
    find_and_tap("templates/free_claim_btn.png")
    tap_text_ocr(["Help", "Claim", "Free"])
    time.sleep(0.8)

def check_buildings():
    print("--- 2. Checking Building Management (RL Agent) ---")
    shortest_timer = None

    if find_and_tap("templates/builder_menu.png"):
        time.sleep(1.5)
        upgrades_this_cycle = 0

        for page in range(4):
            screen = get_screen()
            ocr_items = read_screen_text(screen)
            timer = extract_shortest_timer_seconds(ocr_items)
            if timer and (shortest_timer is None or timer < shortest_timer):
                shortest_timer = timer

            upgrade_buttons = find_all_matches(screen, "templates/upgrade_btn.png")
            scored_targets = []
            for ux, uy in upgrade_buttons:
                b_name = identify_building_for_button(ocr_items, uy)
                score = brain["building_scores"].get(b_name, 0.0)
                if score == 0.0:
                    for known_b, known_s in brain["building_scores"].items():
                        if b_name.lower() in known_b.lower() or known_b.lower() in b_name.lower():
                            score = known_s
                            break
                scored_targets.append((score, b_name, ux, uy))

            scored_targets.sort(key=lambda item: item[0], reverse=True)

            for score, b_name, ux, uy in scored_targets:
                if score <= -3.0 and random.random() > 0.15:
                    print(f"[SKIP] '{b_name}' (score: {score})")
                    continue

                print(f"[ACTION] Trying '{b_name}' (priority: {score}) at ({ux}, {uy})...")
                tap_point(ux, uy)
                time.sleep(1.5)

                popup_check = get_screen()
                if len(find_all_matches(popup_check, "templates/close_btn.png")) > 0:
                    brain["building_scores"][b_name] = round(score - 1.5, 2)
                    learn_from_popup(b_name)
                    save_brain(brain)
                    find_and_tap("templates/close_btn.png")
                    time.sleep(1.2)
                    continue
                else:
                    brain["building_scores"][b_name] = round(score + 1.5, 2)
                    brain["stats"]["upgrades_started"] += 1
                    save_brain(brain)
                    print(f"[REWARD] Upgrade started for '{b_name}'! New score: {brain['building_scores'][b_name]}")
                    time.sleep(1)
                    find_and_tap("templates/alliance_help.png")
                    time.sleep(1)
                    upgrades_this_cycle += 1
                    # Supports up to 2 builder queues per cycle
                    if upgrades_this_cycle >= 2:
                        break

            if upgrades_this_cycle >= 2:
                break

            if page < 3:
                swipe_down_list()

        find_and_tap("templates/close_btn.png")
        time.sleep(0.8)
        find_and_tap("templates/back_arrow.png")
        time.sleep(1)

    return shortest_timer

def check_military_and_hospital():
    print("--- 3. Checking Troop Training & Hospital Healing ---")
    if find_and_tap("templates/military_menu.png"):
        time.sleep(1.5)

        # A. Troop Training Tab
        find_and_tap("templates/train_tab.png")
        time.sleep(1)

        while find_and_tap("templates/complete_btn.png") or tap_text_ocr(["Collect", "Complete"], region_x=(1300, 1850)):
            print("Collected trained troops!")
            time.sleep(1.2)

        while find_and_tap("templates/train_btn.png") or tap_text_ocr(["Train"], region_x=(1300, 1850)):
            brain["stats"]["troops_trained"] += 1
            save_brain(brain)
            print("Started new troop training queue!")
            time.sleep(1.2)

        # B. Hospital Healing Tab
        if find_and_tap("templates/heal_tab.png") or tap_text_ocr(["Heal"], region_x=(40, 350)):
            time.sleep(1.2)
            if tap_text_ocr(["Heal", "Collect", "Complete"], region_x=(1200, 1850)):
                brain["stats"]["healing_cycles"] += 1
                save_brain(brain)
                print("Healed/Collected wounded troops!")
                time.sleep(1)
                find_and_tap("templates/alliance_help.png")

        find_and_tap("templates/back_arrow.png")
        time.sleep(1)

def check_academy_research():
    print("--- 4. Checking Academy Research ---")
    if find_and_tap("templates/research_menu.png"):
        time.sleep(1.5)
        # Claim any finished research
        tap_text_ocr(["Complete", "Claim", "Collect"])
        time.sleep(1)

        # Tap an available tech node or Research button
        if find_and_tap("templates/research_btn.png") or tap_text_ocr(["Research"], region_x=(1100, 1850)):
            brain["stats"]["research_started"] += 1
            save_brain(brain)
            print("[RESEARCH] Started new Academy technology research!")
            time.sleep(1)
            find_and_tap("templates/alliance_help.png")

        find_and_tap("templates/close_btn.png")
        time.sleep(0.8)
        find_and_tap("templates/back_arrow.png")
        time.sleep(1)

def farm_world_and_gnomes():
    """Switches to World Map using world_btn.png + search_btn.png, farms resources or hunts Gnomes via OCR."""
    print("--- 5. Checking World Map (Resource Farming & Gnome Hunting) ---")
    if find_and_tap("templates/world_btn.png") or tap_text_ocr(["World"], region_x=(20, 260), region_y=(850, 1060)):
        time.sleep(2.5)
        find_and_tap("templates/free_claim_btn.png")

        if find_and_tap("templates/search_btn.png"):
            time.sleep(1.2)

            # 65% chance to farm Resource Nodes, 35% chance to hunt Gnomes (no gnome_icon.png needed!)
            do_gnome_hunt = random.random() < 0.35

            if do_gnome_hunt and tap_text_ocr(["Gnome", "Gnomes"], region_y=(600, 1060)):
                print("[WORLD] Searching for Gnome camp...")
                time.sleep(1)
                if tap_text_ocr(["Search"], region_y=(600, 1060)):
                    time.sleep(2)
                    tap_point(960, 540)  # Tap found Gnome camp in center of screen
                    time.sleep(1.2)
                    if find_and_tap("templates/attack_btn.png") or tap_text_ocr(["Attack"]):
                        time.sleep(1.2)
                        if tap_text_ocr(["March", "Deploy", "Send"]):
                            brain["stats"]["gnomes_hunted"] += 1
                            save_brain(brain)
                            print("[GNOME HUNT] Dispatched march to attack Gnome!")
                            time.sleep(1)
            else:
                resource_choice = random.choice(["Wood", "Stone", "Iron", "Food"])
                print(f"[WORLD] Searching for {resource_choice} node...")
                if tap_text_ocr([resource_choice], region_y=(600, 1060)):
                    time.sleep(1)
                    if tap_text_ocr(["Search"], region_y=(600, 1060)):
                        time.sleep(2)
                        tap_point(960, 540)  # Tap found Resource node in center of screen
                        time.sleep(1.2)
                        if tap_text_ocr(["Gather"]):
                            time.sleep(1.2)
                            if tap_text_ocr(["March", "Deploy", "Send"]):
                                brain["stats"]["resources_farmed"] += 1
                                save_brain(brain)
                                print(f"[FARMING] Dispatched march to gather {resource_choice}!")
                                time.sleep(1)

        # Return cleanly back to City screen
        time.sleep(1)
        find_and_tap("templates/close_btn.png")
        time.sleep(0.5)
        if not find_and_tap("templates/city_btn.png"):
            tap_text_ocr(["City", "Territory"], region_x=(20, 260), region_y=(850, 1060))
        time.sleep(2.5)

while True:
    try:
        brain["stats"]["cycles"] += 1
        save_brain(brain)

        clear_popups()
        check_city_claims()
        next_builder_timer = check_buildings()
        check_military_and_hospital()
        check_academy_research()
        farm_world_and_gnomes()

        if next_builder_timer:
            sleep_seconds = max(120, min(next_builder_timer + 10, 480))
            print(f"[SMART SLEEP] Shortest builder timer: {next_builder_timer}s. Sleeping {int(sleep_seconds)}s...\n")
        else:
            sleep_seconds = random.uniform(180, 360)
            print(f"Sleeping for {int(sleep_seconds)} seconds...\n")

        time.sleep(sleep_seconds)

    except KeyboardInterrupt:
        print("Bot stopped by user.")
        break
    except Exception as e:
        print(f"Error encountered: {e}")
        time.sleep(10)