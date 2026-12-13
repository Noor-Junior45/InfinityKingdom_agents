import logging
import os
import random
import re
import sys
import time
import cv2
import numpy as np
from ppadb.client import Client as AdbClient
from rapidocr_onnxruntime import RapidOCR

from brain_lock import (
    BUILDING_WHITELIST,
    clamp_score,
    load_brain,
    normalize_building_name,
    save_brain,
)

# --- Configuration & Base Resolution Constants (1920x1080) ---
GAME_PACKAGE = "com.gtarcade.ioe.global"
BASE_WIDTH = 1920
BASE_HEIGHT = 1080
LOG_FILE = "ik_agent.log"

# Normalized UI Regions (x_min, x_max, y_min, y_max) relative to 1920x1080
REGIONS = {
    "building_name_col": (0.0, 0.47, 0.0, 1.0),
    "popup_prereq_box": (0.15, 0.45, 0.27, 0.62),
    "confirm_dialog": (0.33, 0.67, 0.50, 0.80),
    "right_action_btns": (0.62, 0.97, 0.0, 1.0),
    "heal_tab_left": (0.02, 0.19, 0.0, 1.0),
    "world_city_toggle": (0.01, 0.14, 0.78, 0.98),
    "world_search_panel": (0.0, 1.0, 0.55, 0.98),
    "world_map_center": (0.25, 0.75, 0.22, 0.78),
}


def setup_logging() -> logging.Logger:
    logger = logging.getLogger("IKAgent")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
        fh = logging.FileHandler(LOG_FILE, encoding="utf-8")
        fh.setFormatter(fmt)
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        logger.addHandler(fh)
        logger.addHandler(sh)
    return logger


logger = setup_logging()


class IKAutomationAgent:
    def __init__(self, host: str = "127.0.0.1", port: int = 5037):
        self.ocr = RapidOCR()
        self.brain = load_brain()
        self.template_cache: dict[str, np.ndarray] = {}
        self.screen_w = BASE_WIDTH
        self.screen_h = BASE_HEIGHT
        self.consecutive_idle_cycles = 0
        self.any_template_matched_this_cycle = False

        client = AdbClient(host=host, port=port)
        devices = client.devices()
        if not devices:
            logger.error("No BlueStacks ADB device found! Enable ADB in BlueStacks and connect first.")
            sys.exit(1)

        self.device = devices[0]
        self._verify_resolution()
        logger.info(f"Connected to {self.device.serial} ({self.screen_w}x{self.screen_h}) - Agent Ready.")

    def _verify_resolution(self) -> None:
        wm_out = self.device.shell("wm size")
        match = re.search(r"(\d+)x(\d+)", wm_out)
        if not match:
            logger.error(f"Could not read screen resolution from 'wm size': {wm_out.strip()}")
            sys.exit(1)

        w, h = int(match.group(1)), int(match.group(2))
        if (w, h) != (BASE_WIDTH, BASE_HEIGHT):
            logger.error(
                f"Unsupported resolution {w}x{h}. Please set BlueStacks display resolution to "
                f"1920x1080 (Landscape) and restart the agent."
            )
            sys.exit(1)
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

    def ensure_game_foreground(self) -> bool:
        """Checks mCurrentFocus and launches Infinity Kingdom if it is not in the foreground."""
        focus_out = self.device.shell("dumpsys window | grep mCurrentFocus")
        if GAME_PACKAGE in focus_out:
            return True

        logger.warning(f"Infinity Kingdom not in foreground ({focus_out.strip()}). Launching {GAME_PACKAGE}...")
        self.device.shell(f"monkey -p {GAME_PACKAGE} -c android.intent.category.LAUNCHER 1")
        time.sleep(12)
        focus_after = self.device.shell("dumpsys window | grep mCurrentFocus")
        if GAME_PACKAGE in focus_after:
            logger.info("Infinity Kingdom launched and active.")
            return True

        logger.error("Failed to bring Infinity Kingdom to foreground.")
        return False

    def capture_state(self) -> tuple[np.ndarray, list[tuple[str, str, int, int]]]:
        """Captures one screenshot and runs OCR once per screen state."""
        raw_png = self.device.screencap()
        img_array = np.frombuffer(raw_png, np.uint8)
        screen = cv2.imdecode(img_array, cv2.IMREAD_COLOR)
        ocr_items = self.run_ocr(screen)
        return screen, ocr_items

    def run_ocr(self, screen: np.ndarray) -> list[tuple[str, str, int, int]]:
        """Returns [(clean_text, raw_text, cx, cy), ...] with timers stripped in clean_text."""
        result, _ = self.ocr(screen)
        items = []
        if result:
            for box, text, conf in result:
                if float(conf) >= 0.65:
                    xs = [pt[0] for pt in box]
                    ys = [pt[1] for pt in box]
                    cx = int(sum(xs) / 4)
                    cy = int(sum(ys) / 4)
                    raw = text.strip()
                    clean = re.sub(r"[\d:]+", "", raw).strip()
                    items.append((clean, raw, cx, cy))
        return items

    def _get_template(self, template_path: str) -> np.ndarray | None:
        if template_path not in self.template_cache:
            tpl = cv2.imread(template_path, cv2.IMREAD_COLOR)
            if tpl is None:
                logger.warning(f"Missing template file: {template_path}")
                return None
            self.template_cache[template_path] = tpl
        return self.template_cache[template_path]

    def tap_point(self, x: int, y: int) -> None:
        rx = max(0, min(self.screen_w - 1, x + random.randint(-5, 5)))
        ry = max(0, min(self.screen_h - 1, y + random.randint(-5, 5)))
        self.device.shell(f"input tap {rx} {ry}")

    def swipe_down_list(self) -> None:
        x, y1 = self.scale_point(0.50, 0.74)
        _, y2 = self.scale_point(0.50, 0.32)
        self.device.shell(f"input swipe {x} {y1} {x} {y2} 400")
        time.sleep(1.2)

    def find_and_tap(
        self, screen: np.ndarray, template_path: str, threshold: float = 0.82
    ) -> bool:
        if screen is None:
            return False
        template = self._get_template(template_path)
        if template is None:
            return False
        if screen.shape[0] < template.shape[0] or screen.shape[1] < template.shape[1]:
            logger.warning(f"Skipping {template_path}: template larger than screen frame.")
            return False

        res = cv2.matchTemplate(screen, template, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(res)

        if max_val >= threshold:
            self.any_template_matched_this_cycle = True
            h, w = template.shape[:2]
            cx = max_loc[0] + w // 2
            cy = max_loc[1] + h // 2
            self.tap_point(cx, cy)
            logger.info(f"Tapped {template_path} at ({cx}, {cy}) [conf: {max_val:.2f}]")
            return True
        return False

    def find_all_matches(
        self, screen: np.ndarray, template_path: str, threshold: float = 0.82
    ) -> list[tuple[int, int]]:
        template = self._get_template(template_path)
        if template is None:
            return []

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
        points.sort(key=lambda p: p[1])
        return points

    def tap_text_ocr(
        self,
        ocr_items: list[tuple[str, str, int, int]],
        target_words: list[str],
        region_key: str | None = None,
    ) -> bool:
        """Word-boundary OCR matching so 'Train' never falsely triggers on 'Training Ground'."""
        bounds = self.scale_region(region_key) if region_key else None
        patterns = [re.compile(rf"\b{re.escape(w)}\b", re.IGNORECASE) for w in target_words]

        for clean, raw, cx, cy in ocr_items:
            if bounds:
                x1, x2, y1, y2 = bounds
                if not (x1 <= cx <= x2 and y1 <= cy <= y2):
                    continue
            if any(pat.search(clean) for pat in patterns):
                self.tap_point(cx, cy)
                logger.info(f"[OCR TAP] '{raw}' (matched '{clean}') at ({cx}, {cy})")
                return True
        return False

    @staticmethod
    def extract_timers_seconds(ocr_items: list[tuple[str, str, int, int]]) -> list[int]:
        timers = []
        for _, raw, _, _ in ocr_items:
            match = re.search(r"(\d{1,2}):(\d{2}):(\d{2})", raw)
            if match:
                h, m, s = map(int, match.groups())
                total_sec = h * 3600 + m * 60 + s
                if 30 <= total_sec <= 86400:
                    timers.append(total_sec)
        return timers

    def identify_building_for_button(
        self, ocr_items: list[tuple[str, str, int, int]], btn_y: int
    ) -> str | None:
        x1, x2, _, _ = self.scale_region("building_name_col")
        y_tol = int(0.078 * self.screen_h)
        candidates = []

        for clean, _, cx, cy in ocr_items:
            if x1 <= cx <= x2 and abs(cy - btn_y) < y_tol:
                canonical = normalize_building_name(clean)
                if canonical:
                    candidates.append((abs(cy - btn_y), canonical))

        if candidates:
            candidates.sort(key=lambda item: item[0])
            return candidates[0][1]
        return None

    def learn_from_popup(
        self,
        popup_ocr: list[tuple[str, str, int, int]],
        blocked_building: str,
        boosted_this_cycle: set[str],
    ) -> None:
        x1, x2, y1, y2 = self.scale_region("popup_prereq_box")
        prereqs: list[str] = []

        for clean, _, cx, cy in popup_ocr:
            if x1 <= cx <= x2 and y1 <= cy <= y2:
                canonical = normalize_building_name(clean)
                if canonical and canonical != blocked_building:
                    if canonical not in prereqs:
                        prereqs.append(canonical)
                    # Never add +2.5 to a prerequisite more than once per cycle
                    if canonical not in boosted_this_cycle:
                        old_score = self.brain["building_scores"].get(canonical, 0.0)
                        new_score = clamp_score(old_score + 2.5)
                        self.brain["building_scores"][canonical] = new_score
                        boosted_this_cycle.add(canonical)
                        logger.info(
                            f"[LEARNED] '{blocked_building}' requires '{canonical}' -> "
                            f"Boosted '{canonical}' priority to {new_score}"
                        )

        if prereqs:
            self.brain["prerequisites"][blocked_building] = prereqs

    def _verify_upgrade_started(
        self,
        before_ocr: list[tuple[str, str, int, int]],
        before_btn_count: int,
        target_y: int,
    ) -> tuple[bool, np.ndarray, list[tuple[str, str, int, int]]]:
        """Confirms upgrade succeeded via a new HH:MM:SS timer or disappeared Upgrade button."""
        after_screen, after_ocr = self.capture_state()
        after_btns = self.find_all_matches(after_screen, "templates/upgrade_btn.png")

        # If Upgrade Condition pop-up opened, it definitely did not start
        if self.find_all_matches(after_screen, "templates/close_btn.png"):
            return False, after_screen, after_ocr

        before_timers = self.extract_timers_seconds(before_ocr)
        after_timers = self.extract_timers_seconds(after_ocr)
        new_timer_appeared = len(after_timers) > len(before_timers)

        y_tol = int(0.04 * self.screen_h)
        row_btn_still_there = any(abs(by - target_y) < y_tol for _, by in after_btns)
        btn_disappeared = (len(after_btns) < before_btn_count) and not row_btn_still_there

        return (new_timer_appeared or btn_disappeared), after_screen, after_ocr

    def recover_to_city(self) -> None:
        """Recovery routine when no known template is detected for 3 consecutive cycles."""
        logger.warning("No known templates detected for 3 cycles. Running 'return to city' recovery...")
        for _ in range(4):
            screen, ocr_items = self.capture_state()
            if self.find_and_tap(screen, "templates/close_btn.png"):
                time.sleep(0.8)
                continue
            if self.find_and_tap(screen, "templates/back_arrow.png"):
                time.sleep(0.8)
                continue
            if self.find_and_tap(screen, "templates/city_btn.png") or self.tap_text_ocr(
                ocr_items, ["City", "Territory"], "world_city_toggle"
            ):
                time.sleep(2.0)
                break
            self.tap_text_ocr(ocr_items, ["Confirm", "Reconnect"], "confirm_dialog")
            time.sleep(0.8)

    def clear_popups(self, screen: np.ndarray, ocr_items: list[tuple[str, str, int, int]]) -> None:
        self.find_and_tap(screen, "templates/close_btn.png")
        self.tap_text_ocr(ocr_items, ["Confirm", "Reconnect"], "confirm_dialog")

    def check_city_claims(self, screen: np.ndarray, ocr_items: list[tuple[str, str, int, int]]) -> None:
        logger.info("--- 1. Checking City Claims & Alliance Help ---")
        if self.find_and_tap(screen, "templates/alliance_help.png"):
            time.sleep(0.6)
            screen, ocr_items = self.capture_state()
        if self.find_and_tap(screen, "templates/free_claim_btn.png"):
            time.sleep(0.6)
            screen, ocr_items = self.capture_state()
        self.tap_text_ocr(ocr_items, ["Help", "Claim", "Free"])
        time.sleep(0.6)

    def check_buildings(self, city_screen: np.ndarray) -> int | None:
        logger.info("--- 2. Checking Building Management (RL Agent) ---")
        shortest_timer: int | None = None
        boosted_this_cycle: set[str] = set()

        if not self.find_and_tap(city_screen, "templates/builder_menu.png"):
            return None

        time.sleep(1.5)
        upgrades_this_cycle = 0

        for page in range(4):
            screen, ocr_items = self.capture_state()
            timers = self.extract_timers_seconds(ocr_items)
            if timers:
                page_min = min(timers)
                if shortest_timer is None or page_min < shortest_timer:
                    shortest_timer = page_min

            upgrade_buttons = self.find_all_matches(screen, "templates/upgrade_btn.png")
            scored_targets: list[tuple[float, str, int, int]] = []

            for ux, uy in upgrade_buttons:
                b_name = self.identify_building_for_button(ocr_items, uy)
                if not b_name:
                    logger.debug(f"Ignored unrecognized building row at y={uy}")
                    continue
                score = self.brain["building_scores"].get(b_name, 0.0)
                scored_targets.append((score, b_name, ux, uy))

            scored_targets.sort(key=lambda item: item[0], reverse=True)

            for score, b_name, ux, uy in scored_targets:
                if score <= -3.0 and random.random() > 0.15:
                    logger.info(f"[SKIP] '{b_name}' (score: {score})")
                    continue

                logger.info(f"[ACTION] Trying '{b_name}' (priority: {score}) at ({ux}, {uy})...")
                self.tap_point(ux, uy)
                time.sleep(1.5)

                verified, after_screen, after_ocr = self._verify_upgrade_started(
                    ocr_items, len(upgrade_buttons), uy
                )

                if verified:
                    new_score = clamp_score(score + 1.5)
                    self.brain["building_scores"][b_name] = new_score
                    self.brain["stats"]["upgrades_started"] += 1
                    save_brain(self.brain)
                    logger.info(f"[REWARD] Verified upgrade for '{b_name}'! New score: {new_score}")
                    time.sleep(0.8)
                    help_screen, _ = self.capture_state()
                    self.find_and_tap(help_screen, "templates/alliance_help.png")
                    time.sleep(0.8)
                    upgrades_this_cycle += 1
                    if upgrades_this_cycle >= 2:
                        break
                else:
                    new_score = clamp_score(score - 1.5)
                    self.brain["building_scores"][b_name] = new_score
                    self.learn_from_popup(after_ocr, b_name, boosted_this_cycle)
                    save_brain(self.brain)
                    logger.info(f"[PENALTY] Upgrade unverified/blocked for '{b_name}'. Score -> {new_score}")
                    self.find_and_tap(after_screen, "templates/close_btn.png")
                    time.sleep(1.0)

            if upgrades_this_cycle >= 2:
                break

            if page < 3:
                self.swipe_down_list()

        exit_screen, _ = self.capture_state()
        if self.find_and_tap(exit_screen, "templates/close_btn.png"):
            time.sleep(0.6)
            exit_screen, _ = self.capture_state()
        self.find_and_tap(exit_screen, "templates/back_arrow.png")
        time.sleep(1.0)
        return shortest_timer

    def check_military_and_hospital(self, city_screen: np.ndarray) -> None:
        logger.info("--- 3. Checking Troop Training & Hospital Healing ---")
        if not self.find_and_tap(city_screen, "templates/military_menu.png"):
            return

        time.sleep(1.5)
        screen, ocr_items = self.capture_state()
        self.find_and_tap(screen, "templates/train_tab.png")
        time.sleep(1.0)

        # Collect completed troops (bounded to max_iterations=5)
        for _ in range(5):
            screen, ocr_items = self.capture_state()
            if self.find_and_tap(screen, "templates/complete_btn.png") or self.tap_text_ocr(
                ocr_items, ["Collect", "Complete"], "right_action_btns"
            ):
                logger.info("Collected trained troops!")
                time.sleep(1.2)
            else:
                break

        # Start idle training queues (bounded to max_iterations=5, exact word-boundary 'Train')
        for _ in range(5):
            screen, ocr_items = self.capture_state()
            if self.find_and_tap(screen, "templates/train_btn.png") or self.tap_text_ocr(
                ocr_items, ["Train"], "right_action_btns"
            ):
                self.brain["stats"]["troops_trained"] += 1
                save_brain(self.brain)
                logger.info("Started new troop training queue!")
                time.sleep(1.2)
            else:
                break

        # Hospital Healing Tab
        screen, ocr_items = self.capture_state()
        if self.find_and_tap(screen, "templates/heal_tab.png") or self.tap_text_ocr(
            ocr_items, ["Heal"], "heal_tab_left"
        ):
            time.sleep(1.2)
            heal_screen, heal_ocr = self.capture_state()
            if self.tap_text_ocr(heal_ocr, ["Heal", "Collect", "Complete"], "right_action_btns"):
                self.brain["stats"]["healing_cycles"] += 1
                save_brain(self.brain)
                logger.info("Healed/Collected wounded troops!")
                time.sleep(1.0)
                help_screen, _ = self.capture_state()
                self.find_and_tap(help_screen, "templates/alliance_help.png")

        back_screen, _ = self.capture_state()
        self.find_and_tap(back_screen, "templates/back_arrow.png")
        time.sleep(1.0)

    def check_academy_research(self, city_screen: np.ndarray) -> None:
        logger.info("--- 4. Checking Academy Research ---")
        if not self.find_and_tap(city_screen, "templates/research_menu.png"):
            return

        time.sleep(1.5)
        screen, ocr_items = self.capture_state()
        if self.tap_text_ocr(ocr_items, ["Complete", "Claim", "Collect"]):
            time.sleep(1.0)
            screen, ocr_items = self.capture_state()

        if self.find_and_tap(screen, "templates/research_btn.png") or self.tap_text_ocr(
            ocr_items, ["Research"], "right_action_btns"
        ):
            self.brain["stats"]["research_started"] += 1
            save_brain(self.brain)
            logger.info("[RESEARCH] Started new Academy technology research!")
            time.sleep(1.0)
            help_screen, _ = self.capture_state()
            self.find_and_tap(help_screen, "templates/alliance_help.png")

        exit_screen, _ = self.capture_state()
        if self.find_and_tap(exit_screen, "templates/close_btn.png"):
            time.sleep(0.6)
            exit_screen, _ = self.capture_state()
        self.find_and_tap(exit_screen, "templates/back_arrow.png")
        time.sleep(1.0)

    def _locate_and_tap_world_target(
        self, target_keywords: list[str], action_word: str
    ) -> bool:
        """Uses OCR/template detection in the map center instead of a blind tap."""
        map_screen, map_ocr = self.capture_state()
        # First try tapping the target label/level tag in the center viewport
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
            engaged = self.tap_text_ocr(panel_ocr, ["Gather"])

        if not engaged:
            logger.info(f"[WORLD] '{action_word}' button not found after selecting target; skipping.")
            return False

        time.sleep(1.2)
        march_screen, march_ocr = self.capture_state()
        return self.tap_text_ocr(march_ocr, ["March", "Deploy", "Send"])

    def farm_world_and_gnomes(self, city_screen: np.ndarray, city_ocr: list[tuple[str, str, int, int]]) -> None:
        logger.info("--- 5. Checking World Map (Resource Farming & Gnome Hunting) ---")
        entered_world = self.find_and_tap(city_screen, "templates/world_btn.png") or self.tap_text_ocr(
            city_ocr, ["World"], "world_city_toggle"
        )
        if not entered_world:
            return

        time.sleep(2.5)
        world_screen, _ = self.capture_state()
        if self.find_and_tap(world_screen, "templates/free_claim_btn.png"):
            time.sleep(0.6)
            world_screen, _ = self.capture_state()

        if self.find_and_tap(world_screen, "templates/search_btn.png"):
            time.sleep(1.2)
            search_screen, search_ocr = self.capture_state()
            do_gnome_hunt = random.random() < 0.35

            if do_gnome_hunt and self.tap_text_ocr(search_ocr, ["Gnome", "Gnomes"], "world_search_panel"):
                logger.info("[WORLD] Searching for Gnome camp...")
                time.sleep(0.8)
                _, btn_ocr = self.capture_state()
                if self.tap_text_ocr(btn_ocr, ["Search"], "world_search_panel"):
                    time.sleep(2.0)
                    if self._locate_and_tap_world_target(["Gnome", "Lv"], "Attack"):
                        self.brain["stats"]["gnomes_hunted"] += 1
                        save_brain(self.brain)
                        logger.info("[GNOME HUNT] Dispatched march to attack Gnome!")
                        time.sleep(1.0)
            else:
                resource_choice = random.choice(["Wood", "Stone", "Iron", "Food"])
                logger.info(f"[WORLD] Searching for {resource_choice} node...")
                if self.tap_text_ocr(search_ocr, [resource_choice], "world_search_panel"):
                    time.sleep(0.8)
                    _, btn_ocr = self.capture_state()
                    if self.tap_text_ocr(btn_ocr, ["Search"], "world_search_panel"):
                        time.sleep(2.0)
                        node_keywords = [resource_choice, "Farm", "Sawmill", "Quarry", "Mine", "Lv"]
                        if self._locate_and_tap_world_target(node_keywords, "Gather"):
                            self.brain["stats"]["resources_farmed"] += 1
                            save_brain(self.brain)
                            logger.info(f"[FARMING] Dispatched march to gather {resource_choice}!")
                            time.sleep(1.0)

        # Return cleanly to City view
        time.sleep(1.0)
        return_screen, return_ocr = self.capture_state()
        if self.find_and_tap(return_screen, "templates/close_btn.png"):
            time.sleep(0.6)
            return_screen, return_ocr = self.capture_state()
        if not self.find_and_tap(return_screen, "templates/city_btn.png"):
            self.tap_text_ocr(return_ocr, ["City", "Territory"], "world_city_toggle")
        time.sleep(2.5)

    def run(self) -> None:
        while True:
            try:
                if not self.ensure_game_foreground():
                    time.sleep(15)
                    continue

                self.any_template_matched_this_cycle = False
                self.brain = load_brain()  # Reload latest updates from teach_agent.py if any
                self.brain["stats"]["cycles"] += 1
                save_brain(self.brain)

                city_screen, city_ocr = self.capture_state()
                self.clear_popups(city_screen, city_ocr)

                city_screen, city_ocr = self.capture_state()
                self.check_city_claims(city_screen, city_ocr)

                city_screen, city_ocr = self.capture_state()
                next_builder_timer = self.check_buildings(city_screen)

                city_screen, _ = self.capture_state()
                self.check_military_and_hospital(city_screen)

                city_screen, _ = self.capture_state()
                self.check_academy_research(city_screen)

                city_screen, city_ocr = self.capture_state()
                self.farm_world_and_gnomes(city_screen, city_ocr)

                if self.any_template_matched_this_cycle:
                    self.consecutive_idle_cycles = 0
                else:
                    self.consecutive_idle_cycles += 1
                    logger.warning(
                        f"No known templates matched this cycle ({self.consecutive_idle_cycles}/3)."
                    )
                    if self.consecutive_idle_cycles >= 3:
                        self.recover_to_city()
                        self.consecutive_idle_cycles = 0

                if next_builder_timer:
                    sleep_seconds = max(120, min(next_builder_timer + 10, 480))
                    logger.info(
                        f"[SMART SLEEP] Shortest builder timer: {next_builder_timer}s. "
                        f"Sleeping {int(sleep_seconds)}s...\n"
                    )
                else:
                    sleep_seconds = random.uniform(180, 360)
                    logger.info(f"Sleeping for {int(sleep_seconds)} seconds...\n")

                time.sleep(sleep_seconds)

            except KeyboardInterrupt:
                logger.info("Bot stopped by user.")
                break
            except Exception as e:
                logger.exception(f"Error encountered: {e}")
                time.sleep(10)


if __name__ == "__main__":
    agent = IKAutomationAgent()
    agent.run()