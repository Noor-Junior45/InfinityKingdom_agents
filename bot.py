import argparse
import base64
import json
import logging
import os
import random
import re
import sys
import time
import urllib.request
import cv2
import numpy as np
from ppadb.client import Client as AdbClient
from rapidocr_onnxruntime import RapidOCR

from brain_lock import (
    enforce_single_instance,
    get_bundle_dir,
    get_data_dir,
    load_brain,
    normalize_building_name,
    reset_brain,
    save_brain,
)

# --- Configuration & Base Resolution Constants (1920x1080) ---
GAME_PACKAGE = "com.gtarcade.ioe.global"
BASE_WIDTH = 1920
BASE_HEIGHT = 1080
BUNDLE_DIR = get_bundle_dir()
DATA_DIR = get_data_dir()
LOG_FILE = os.path.join(DATA_DIR, "ik_agent.log")
BOT_PID_FILE = os.path.join(DATA_DIR, "bot.pid")
BLOCKED_COOLDOWN_SECONDS = 30 * 60
OLLAMA_URL = "http://127.0.0.1:11434/api/generate"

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
    logger.propagate = False
    if not logger.handlers:
        log_parent = os.path.dirname(os.path.abspath(LOG_FILE))
        if log_parent:
            os.makedirs(log_parent, exist_ok=True)
        fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
        fh = logging.FileHandler(LOG_FILE, encoding="utf-8")
        fh.setFormatter(fmt)
        logger.addHandler(fh)
        if sys.stdout is not None:
            sh = logging.StreamHandler(sys.stdout)
            sh.setFormatter(fmt)
            logger.addHandler(sh)
    return logger


logger = setup_logging()


class IKAutomationAgent:
    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 5037,
        vision_model: str = "moondream",
        use_vision: bool = True,
    ):
        self.ocr = RapidOCR()
        self.brain = load_brain()
        self.template_cache: dict[str, np.ndarray] = {}
        self.screen_w = BASE_WIDTH
        self.screen_h = BASE_HEIGHT
        self.consecutive_idle_cycles = 0
        self.any_template_matched_this_cycle = False
        self.vision_model = vision_model
        self.use_vision = use_vision

        client = AdbClient(host=host, port=port)
        devices = client.devices()
        if not devices:
            logger.error("No BlueStacks ADB device found! Enable ADB in BlueStacks and connect first.")
            sys.exit(1)

        self.device = devices[0]
        self._verify_resolution()
        logger.info(
            f"Connected to {self.device.serial} ({self.screen_w}x{self.screen_h}) - "
            f"Agent Ready (Ollama Vision: {'ON [' + self.vision_model + ']' if self.use_vision else 'OFF'})."
        )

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
        raw_png = self.device.screencap()
        img_array = np.frombuffer(raw_png, np.uint8)
        screen = cv2.imdecode(img_array, cv2.IMREAD_COLOR)
        if screen is None:
            return None, []
        ocr_items = self.run_ocr(screen)
        return screen, ocr_items

    def run_ocr(self, screen: np.ndarray) -> list[tuple[str, str, int, int]]:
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

    @staticmethod
    def _resolve_template_path(template_path: str) -> str:
        if os.path.isabs(template_path):
            return template_path
        bundled = os.path.join(BUNDLE_DIR, template_path)
        if os.path.exists(bundled):
            return bundled
        return template_path

    def _get_template(self, template_path: str) -> np.ndarray | None:
        if template_path not in self.template_cache:
            resolved_path = self._resolve_template_path(template_path)
            tpl = None
            if os.path.exists(resolved_path):
                try:
                    raw = np.fromfile(resolved_path, dtype=np.uint8)
                    if raw.size > 0:
                        tpl = cv2.imdecode(raw, cv2.IMREAD_COLOR)
                except OSError:
                    tpl = None
            if tpl is None:
                logger.warning(f"Missing template file: {resolved_path}")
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
        if screen is None:
            return []
        template = self._get_template(template_path)
        if template is None:
            return []
        if screen.shape[0] < template.shape[0] or screen.shape[1] < template.shape[1]:
            logger.warning(f"Skipping {template_path}: template larger than screen frame.")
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

    def ask_ollama_vision(self, screen: np.ndarray, instruction: str) -> dict | None:
        """Queries local Ollama VLM on a 960x540 resized frame and scales coordinates back to 1920x1080."""
        if not self.use_vision or screen is None:
            return None

        small = cv2.resize(screen, (960, 540))
        ok, buf = cv2.imencode(".jpg", small, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
        if not ok:
            return None

        img_b64 = base64.b64encode(buf).decode("utf-8")
        prompt = (
            "You are inspecting a 960x540 screenshot of the mobile game Infinity Kingdom. "
            f"{instruction} "
            'Respond ONLY with raw JSON: {"screen_state": "<short description>", '
            '"action": "<tap|none>", "x": <0-960 or null>, "y": <0-540 or null>, "button_text": "<text or null>"}'
        )

        payload = json.dumps({
            "model": self.vision_model,
            "prompt": prompt,
            "images": [img_b64],
            "stream": False,
            "format": "json",
        }).encode("utf-8")

        req = urllib.request.Request(
            OLLAMA_URL, data=payload, headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                raw_reply = body.get("response", "{}")
                match = re.search(r"\{.*\}", raw_reply, re.DOTALL)
                if not match:
                    return None
                parsed = json.loads(match.group(0))
                # Scale coordinates from 960x540 back to native screen resolution
                if isinstance(parsed.get("x"), (int, float)) and isinstance(parsed.get("y"), (int, float)):
                    parsed["scaled_x"] = int((parsed["x"] / 960.0) * self.screen_w)
                    parsed["scaled_y"] = int((parsed["y"] / 540.0) * self.screen_h)
                return parsed
        except Exception as e:
            logger.warning(f"[VISION] Ollama request skipped/unavailable: {e}")
            return None

    @staticmethod
    def _parse_timer_seconds(raw_text: str) -> int | None:
        if not raw_text:
            return None
        match = re.search(r"(?:(\d+)d\s+)?(\d{1,2}):(\d{2}):(\d{2})", raw_text, re.IGNORECASE)
        if not match:
            return None
        days = int(match.group(1) or 0)
        h, m, s = int(match.group(2)), int(match.group(3)), int(match.group(4))
        total_sec = days * 86400 + h * 3600 + m * 60 + s
        if 30 <= total_sec <= 7 * 86400:
            return total_sec
        return None

    @classmethod
    def extract_timers_seconds(cls, ocr_items: list[tuple[str, str, int, int]]) -> list[int]:
        timers = []
        for _, raw, _, _ in ocr_items:
            total_sec = cls._parse_timer_seconds(raw)
            if total_sec is not None:
                timers.append(total_sec)
        return timers

    def extract_row_timers(self, ocr_items: list[tuple[str, str, int, int]]) -> dict[str, int]:
        """Associates visible HH:MM:SS / Xd HH:MM:SS timers with whitelisted buildings on the same row."""
        row_timers: dict[str, int] = {}
        for _, raw, _, cy in ocr_items:
            total_sec = self._parse_timer_seconds(raw)
            if total_sec is None:
                continue
            b_name = self.identify_building_for_button(ocr_items, cy)
            if b_name:
                prev = row_timers.get(b_name)
                if prev is None or total_sec < prev:
                    row_timers[b_name] = total_sec
        return row_timers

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
        before_ocr: list[tuple[str, str, int, int]],
        before_btn_count: int,
        target_y: int,
    ) -> tuple[str, np.ndarray, list[tuple[str, str, int, int]]]:
        after_screen, after_ocr = self.capture_state()
        after_btns = self.find_all_matches(after_screen, "templates/upgrade_btn.png")

        has_close_btn = len(self.find_all_matches(after_screen, "templates/close_btn.png")) > 0
        has_condition_text = any(
            re.search(r"\b(condition|prerequisite|requires)\b", clean, re.IGNORECASE)
            for clean, _, _, _ in after_ocr
        )
        has_busy_or_res_text = any(
            re.search(r"\b(speed\s*up|insufficient|builder|gems|replenish)\b", clean, re.IGNORECASE)
            for clean, _, _, _ in after_ocr
        )

        if has_condition_text:
            return "blocked_popup", after_screen, after_ocr

        if has_close_btn or has_busy_or_res_text:
            return "busy_or_resources", after_screen, after_ocr

        before_timers = self.extract_timers_seconds(before_ocr)
        after_timers = self.extract_timers_seconds(after_ocr)
        new_timer_appeared = len(after_timers) > len(before_timers)

        y_tol = int(0.04 * self.screen_h)
        row_btn_still_there = any(abs(by - target_y) < y_tol for _, by in after_btns)
        btn_disappeared = (len(after_btns) < before_btn_count) and not row_btn_still_there

        if new_timer_appeared or btn_disappeared:
            return "verified", after_screen, after_ocr

        return "no_effect", after_screen, after_ocr

    def recover_to_city(self) -> None:
        logger.warning("Running 'return to city' recovery (with Ollama Vision fallback)...")
        for attempt in range(4):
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
            if self.tap_text_ocr(ocr_items, ["Confirm", "Reconnect"], "confirm_dialog"):
                time.sleep(1.0)
                continue

            # Ask Ollama Vision what is blocking the screen and where to tap to close/return
            vision = self.ask_ollama_vision(
                screen,
                "We are stuck on an unknown popup, event banner, or sub-menu and want to close it "
                "or return to the main City view. Locate the X close button, back arrow, Confirm button, "
                "or City icon if visible.",
            )
            if vision:
                logger.info(
                    f"[VISION RECOVERY] Screen: '{vision.get('screen_state')}' | "
                    f"Action: {vision.get('action')} | Text: '{vision.get('button_text')}'"
                )
                btn_txt = vision.get("button_text")
                if btn_txt and self.tap_text_ocr(ocr_items, [str(btn_txt)]):
                    time.sleep(1.2)
                    continue
                if vision.get("action") == "tap" and "scaled_x" in vision and "scaled_y" in vision:
                    sx, sy = vision["scaled_x"], vision["scaled_y"]
                    if 0 <= sx < self.screen_w and 0 <= sy < self.screen_h:
                        self.tap_point(sx, sy)
                        logger.info(f"[VISION TAP] Tapped ({sx}, {sy}) suggested by {self.vision_model}.")
                        time.sleep(1.2)
                        continue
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
        logged_cooldowns: set[str] = set()
        detected_timers: dict[str, int] = {}

        if not self.find_and_tap(city_screen, "templates/builder_menu.png"):
            return None

        time.sleep(1.5)
        self.brain = load_brain()
        upgrades_this_cycle = 0
        queues_full = False

        for page in range(4):
            attempted_on_page: set[str] = set()

            while True:
                screen, ocr_items = self.capture_state()
                timers = self.extract_timers_seconds(ocr_items)
                if timers:
                    page_min = min(timers)
                    if shortest_timer is None or page_min < shortest_timer:
                        shortest_timer = page_min
                detected_timers.update(self.extract_row_timers(ocr_items))

                upgrade_buttons = self.find_all_matches(screen, "templates/upgrade_btn.png")
                if not upgrade_buttons:
                    break

                now = time.time()
                cooldowns = self.brain.get("cooldowns", {})

                scored_targets: list[tuple[float, str, int, int]] = []
                for ux, uy in upgrade_buttons:
                    b_name = self.identify_building_for_button(ocr_items, uy)
                    if not b_name or b_name in attempted_on_page:
                        continue

                    cd_until = cooldowns.get(b_name, 0.0)
                    if now < cd_until:
                        if b_name not in logged_cooldowns:
                            remaining_min = int((cd_until - now) / 60) + 1
                            logger.info(f"[COOLDOWN] Skipping '{b_name}' ({remaining_min}m remaining).")
                            logged_cooldowns.add(b_name)
                        attempted_on_page.add(b_name)
                        continue

                    score = self.brain["building_scores"].get(b_name, 0.0)
                    if score <= -3.0 and random.random() > 0.15:
                        logger.info(f"[SKIP] '{b_name}' (score: {score})")
                        attempted_on_page.add(b_name)
                        continue

                    scored_targets.append((score, b_name, ux, uy))

                if not scored_targets:
                    break

                scored_targets.sort(key=lambda item: item[0], reverse=True)
                score, b_name, ux, uy = scored_targets[0]
                attempted_on_page.add(b_name)

                logger.info(f"[ACTION] Trying '{b_name}' (priority: {score}) at ({ux}, {uy})...")
                self.tap_point(ux, uy)
                time.sleep(1.5)

                outcome, after_screen, after_ocr = self._evaluate_upgrade_tap(
                    ocr_items, len(upgrade_buttons), uy
                )

                if outcome == "verified":
                    after_row_timers = self.extract_row_timers(after_ocr)
                    detected_timers.update(after_row_timers)
                    verified_timer = after_row_timers.get(b_name)
                    if verified_timer is None:
                        # Fallback: pick timer on the tapped row if building label shifted
                        y_tol = int(0.078 * self.screen_h)
                        for _, raw_t, _, ty in after_ocr:
                            if abs(ty - uy) < y_tol:
                                parsed_t = self._parse_timer_seconds(raw_t)
                                if parsed_t is not None:
                                    verified_timer = parsed_t
                                    break
                    timer_update = {b_name: verified_timer} if verified_timer else None
                    if verified_timer:
                        detected_timers[b_name] = verified_timer
                        if shortest_timer is None or verified_timer < shortest_timer:
                            shortest_timer = verified_timer
                    self.brain = save_brain(
                        building_deltas={b_name: 1.5},
                        stat_deltas={"upgrades_started": 1},
                        active_timers_update=timer_update,
                        learned_events_append=[
                            {"name": b_name, "kind": "building", "note": "Upgrade verified (+1.5)"}
                        ],
                    )
                    new_score = self.brain["building_scores"].get(b_name, score)
                    logger.info(f"[REWARD] Verified upgrade for '{b_name}'! New score: {new_score}")
                    time.sleep(0.8)
                    help_screen, help_ocr = self.capture_state()
                    detected_timers.update(self.extract_row_timers(help_ocr))
                    self.find_and_tap(help_screen, "templates/alliance_help.png")
                    time.sleep(0.8)
                    upgrades_this_cycle += 1
                    if upgrades_this_cycle >= 2:
                        break

                elif outcome == "blocked_popup":
                    prereq_deltas, prereq_list = self.extract_prereq_deltas(
                        after_ocr, b_name, boosted_this_cycle
                    )
                    learned_prereqs = [
                        {"name": p_name, "kind": "building", "note": f"Needed by {b_name} (+2.5)"}
                        for p_name in prereq_deltas
                    ]
                    self.brain = save_brain(
                        building_deltas=prereq_deltas,
                        prerequisites_update={b_name: prereq_list} if prereq_list else None,
                        cooldowns_update={b_name: time.time() + BLOCKED_COOLDOWN_SECONDS},
                        learned_events_append=learned_prereqs or None,
                    )
                    logger.info(
                        f"[COOLDOWN SET] '{b_name}' blocked by prerequisites; skipped for 30m (score unchanged: {score})."
                    )
                    self.find_and_tap(after_screen, "templates/close_btn.png")
                    time.sleep(1.0)

                elif outcome == "busy_or_resources":
                    logger.info(
                        f"[INFO] '{b_name}' opened busy-builder or resource modal; closing without penalty."
                    )
                    self.find_and_tap(after_screen, "templates/close_btn.png")
                    time.sleep(1.0)
                    if any(re.search(r"\b(speed\s*up|builder)\b", c, re.IGNORECASE) for c, _, _, _ in after_ocr):
                        queues_full = True
                        break

                else:
                    self.brain = save_brain(building_deltas={b_name: -1.5})
                    new_score = self.brain["building_scores"].get(b_name, score)
                    logger.info(f"[PENALTY] Tap had no effect on '{b_name}'. Score -> {new_score}")
                    time.sleep(0.8)

            if upgrades_this_cycle >= 2 or queues_full:
                break

            if page < 3:
                self.swipe_down_list()

        if detected_timers:
            self.brain = save_brain(active_timers_update=detected_timers)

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
        screen, _ = self.capture_state()
        self.find_and_tap(screen, "templates/train_tab.png")
        time.sleep(1.0)

        military_timers: dict[str, int] = {}

        for _ in range(5):
            screen, ocr_items = self.capture_state()
            if self.find_and_tap(screen, "templates/complete_btn.png") or self.tap_text_ocr(
                ocr_items, ["Collect", "Complete"], "right_action_btns"
            ):
                logger.info("Collected trained troops!")
                time.sleep(1.2)
            else:
                break

        for _ in range(5):
            screen, ocr_items = self.capture_state()
            train_timers = self.extract_timers_seconds(ocr_items)
            if train_timers:
                military_timers["Train Troops"] = min(train_timers)
            if self.find_and_tap(screen, "templates/train_btn.png") or self.tap_text_ocr(
                ocr_items, ["Train"], "right_action_btns"
            ):
                self.brain = save_brain(stat_deltas={"troops_trained": 1})
                logger.info("Started new troop training queue!")
                time.sleep(1.2)
            else:
                break

        screen, ocr_items = self.capture_state()
        train_timers = self.extract_timers_seconds(ocr_items)
        if train_timers:
            military_timers["Train Troops"] = min(train_timers)
        if self.find_and_tap(screen, "templates/heal_tab.png") or self.tap_text_ocr(
            ocr_items, ["Heal"], "heal_tab_left"
        ):
            time.sleep(1.2)
            _, heal_ocr = self.capture_state()
            heal_timers = self.extract_timers_seconds(heal_ocr)
            if heal_timers:
                military_timers["Heal Wounded"] = min(heal_timers)
            if self.tap_text_ocr(heal_ocr, ["Heal", "Collect", "Complete"], "right_action_btns"):
                self.brain = save_brain(stat_deltas={"healing_cycles": 1})
                logger.info("Healed/Collected wounded troops!")
                time.sleep(1.0)
                help_screen, help_ocr = self.capture_state()
                post_heal_timers = self.extract_timers_seconds(help_ocr)
                if post_heal_timers:
                    military_timers["Heal Wounded"] = min(post_heal_timers)
                self.find_and_tap(help_screen, "templates/alliance_help.png")

        if military_timers:
            self.brain = save_brain(active_timers_update=military_timers)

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

        research_timer: int | None = None
        existing_timers = self.extract_timers_seconds(ocr_items)
        if existing_timers:
            research_timer = min(existing_timers)

        if self.find_and_tap(screen, "templates/research_btn.png") or self.tap_text_ocr(
            ocr_items, ["Research"], "right_action_btns"
        ):
            self.brain = save_brain(stat_deltas={"research_started": 1})
            logger.info("[RESEARCH] Started new Academy technology research!")
            time.sleep(1.0)
            help_screen, help_ocr = self.capture_state()
            post_timers = self.extract_timers_seconds(help_ocr)
            if post_timers:
                research_timer = min(post_timers)
            self.find_and_tap(help_screen, "templates/alliance_help.png")

        if research_timer:
            self.brain = save_brain(active_timers_update={"Academy Research": research_timer})

        exit_screen, _ = self.capture_state()
        if self.find_and_tap(exit_screen, "templates/close_btn.png"):
            time.sleep(0.6)
            exit_screen, _ = self.capture_state()
        self.find_and_tap(exit_screen, "templates/back_arrow.png")
        time.sleep(1.0)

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
            engaged = self.tap_text_ocr(panel_ocr, ["Gather"])

        if not engaged:
            logger.info(f"[WORLD] '{action_word}' button not found after selecting target; skipping.")
            return False

        time.sleep(1.2)
        _, march_ocr = self.capture_state()
        return self.tap_text_ocr(march_ocr, ["March", "Deploy", "Send"])

    def farm_world_and_gnomes(
        self, city_screen: np.ndarray, city_ocr: list[tuple[str, str, int, int]]
    ) -> None:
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
            _, search_ocr = self.capture_state()
            do_gnome_hunt = random.random() < 0.35

            if do_gnome_hunt and self.tap_text_ocr(search_ocr, ["Gnome", "Gnomes"], "world_search_panel"):
                logger.info("[WORLD] Searching for Gnome camp...")
                time.sleep(0.8)
                _, btn_ocr = self.capture_state()
                if self.tap_text_ocr(btn_ocr, ["Search"], "world_search_panel"):
                    time.sleep(2.0)
                    if self._locate_and_tap_world_target(["Gnome", "Lv"], "Attack"):
                        self.brain = save_brain(stat_deltas={"gnomes_hunted": 1})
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
                            self.brain = save_brain(stat_deltas={"resources_farmed": 1})
                            logger.info(f"[FARMING] Dispatched march to gather {resource_choice}!")
                            time.sleep(1.0)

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
                self.brain = save_brain(stat_deltas={"cycles": 1})

                city_screen, city_ocr = self.capture_state()
                self.clear_popups(city_screen, city_ocr)

                city_screen, city_ocr = self.capture_state()
                self.check_city_claims(city_screen, city_ocr)

                city_screen, _ = self.capture_state()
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
                        f"No known templates matched this cycle ({self.consecutive_idle_cycles}/1) — invoking Vision recovery immediately..."
                    )
                    if self.consecutive_idle_cycles >= 1:
                        self.recover_to_city()
                        self.consecutive_idle_cycles = 0
                        continue  # Immediately start a fresh cycle after recovering!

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
    enforce_single_instance(BOT_PID_FILE)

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
    args = parser.parse_args()

    if args.reset_brain:
        reset_brain()
        logger.info("Reset agent_brain.json to default priorities.")

    agent = IKAutomationAgent(
        vision_model=args.vision_model,
        use_vision=not args.no_vision,
    )
    agent.run()