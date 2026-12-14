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
from knowledge_capture import (
    capture_learned_knowledge_async,
    read_github_sync_prefs,
)

# --- Configuration & Base Resolution Constants (1920x1080) ---
GAME_PACKAGE = "com.gtarcade.ioe.global"
BASE_WIDTH = 1920
BASE_HEIGHT = 1080
BUNDLE_DIR = get_bundle_dir()
DATA_DIR = get_data_dir()
LOG_FILE = os.path.join(DATA_DIR, "ik_agent.log")
BOT_PID_FILE = os.path.join(DATA_DIR, "bot.pid")
DEBUG_DIR = os.path.join(DATA_DIR, "debug_captures")
MAX_DEBUG_CAPTURES = 20
DECAY_INTERVAL_CYCLES = 25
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
        debug: bool = False,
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

        client = AdbClient(host=host, port=port)
        devices = client.devices()
        if not devices:
            logger.error("No BlueStacks ADB device found! Enable ADB in BlueStacks and connect first.")
            sys.exit(1)

        self.device = devices[0]
        self._verify_resolution()
        logger.info(
            f"Connected to {self.device.serial} ({self.screen_w}x{self.screen_h}) - "
            f"Agent Ready (Ollama Vision: {'ON [' + self.vision_model + ']' if self.use_vision else 'OFF'}"
            f"{', Debug: ON' if self.debug else ''})."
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

        rx, ry = parsed.get("x"), parsed.get("y")
        scaled_x = scaled_y = None
        if isinstance(rx, (int, float)) and isinstance(ry, (int, float)):
            if 0 <= float(rx) <= 960 and 0 <= float(ry) <= 540:
                scaled_x = int((float(rx) / 960.0) * self.screen_w)
                scaled_y = int((float(ry) / 540.0) * self.screen_h)

        if not btn_text and (scaled_x is None or scaled_y is None):
            return None

        out = {
            "screen_state": clean_state or "Unknown popup",
            "action": "tap" if (action == "tap" or btn_text or scaled_x is not None) else "none",
            "button_text": btn_text,
        }
        if scaled_x is not None and scaled_y is not None:
            out["scaled_x"] = scaled_x
            out["scaled_y"] = scaled_y
        return out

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
            'Return ONLY valid JSON with real values (do NOT copy placeholder words). '
            'Keys: "screen_state" (brief string), "action" ("tap" or "none"), '
            '"x" (integer 0-960 or null), "y" (integer 0-540 or null), "button_text" (exact visible label or null).'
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
                cleaned = self._sanitize_vision_response(parsed)
                if cleaned is None:
                    logger.debug(f"[VISION] Rejected placeholder/empty VLM reply: {raw_reply[:160]}")
                return cleaned
        except Exception as e:
            logger.warning(f"[VISION] Ollama request skipped/unavailable: {e}")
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

    @classmethod
    def extract_timers_seconds(cls, ocr_items: list[tuple[str, str, int, int]]) -> list[int]:
        timers = []
        for _, raw, _, _ in ocr_items:
            total_sec = cls._parse_timer_seconds(raw)
            if total_sec is not None:
                timers.append(total_sec)
        return timers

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

        Explicitly ignores static cost durations displayed next to blue Upgrade/Train/Research buttons.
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

        for clean, _, cx, cy in ocr_items:
            if not (0 <= cx <= x2):
                continue
            dy = cy - timer_y  # negative means building label is above the green progress line
            if not (-above_tol <= dy <= below_tol):
                continue
            canonical = normalize_building_name(clean)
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
              so stale/false timers (e.g. Castle idle cost duration) can be immediately cleared.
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

        for _, raw, tx, ty in ocr_items:
            if not re.search(r"\d{1,2}:\d{2}", raw):
                continue
            has_green = self.has_green_progress_bar(screen, tx, ty, self.screen_w, self.screen_h)
            total_sec = self._parse_timer_seconds(raw, allow_mmss=has_green)
            if total_sec is None:
                continue

            has_upgrade_btn = any(abs(ty - uy) <= y_btn_tol for uy in upgrade_ys)
            has_active_cue = self._row_has_keyword(
                ocr_items, ty, active_pat, min_x_norm=0.52, y_tol_norm=0.070
            )

            # Reject static upgrade duration costs on idle rows (no green line + Upgrade button)
            if not has_green and not (has_active_cue and not has_upgrade_btn):
                continue

            b_name = self.identify_building_for_timer(ocr_items, ty, upgrade_btn_ys=upgrade_ys)
            if b_name:
                prev = row_timers.get(b_name)
                if prev is None or total_sec < prev:
                    row_timers[b_name] = total_sec

        # Collect whitelisted buildings confirmed idle (seen with Upgrade button or in building column without active bar)
        idle_buildings: set[str] = set()
        for uy in upgrade_ys:
            b_idle = self.identify_building_for_button(ocr_items, uy)
            if b_idle and b_idle not in row_timers:
                idle_buildings.add(b_idle)

        x1_col, x2_col, _, _ = self.scale_region("building_name_col")
        for clean, _, cx, cy in ocr_items:
            if x1_col <= cx <= x2_col:
                canonical = normalize_building_name(clean)
                if canonical and canonical not in row_timers:
                    # Only mark idle if we have a valid frame and this building's row has NO green progress bar
                    if screen is not None and not self.has_green_progress_bar(
                        screen, int(0.50 * self.screen_w), cy + int(0.025 * self.screen_h), self.screen_w, self.screen_h
                    ):
                        idle_buildings.add(canonical)

        return row_timers, idle_buildings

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
        before_screen: np.ndarray,
        before_ocr: list[tuple[str, str, int, int]],
        before_btns: list[tuple[int, int]],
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
            return "verified", after_screen, after_ocr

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
            logger.info(f"[VISION LEARNED] Stored recovery for '{sig}' in agent_brain.json.")

    def recover_to_city(self) -> None:
        logger.warning("Running 'return to city' recovery (with Brain Memory + Ollama Vision fallback)...")
        self.brain = load_brain()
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

            if attempt == 0:
                top_tpls = self.get_top_template_matches(screen, top_n=5)
                if top_tpls:
                    logger.info(
                        "[DEBUG TEMPLATES] "
                        + ", ".join(f"{n}={c:.2f}" for n, c, _, _ in top_tpls)
                    )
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
                    self._remember_vision_recovery(ocr_items, vision)
                    if read_github_sync_prefs().get("knowledge_capture", True):
                        capture_learned_knowledge_async(
                            screen,
                            label=str(vision.get("screen_state") or btn_txt),
                            kind="vision_recovery",
                            note=f"Dismiss via '{btn_txt}'",
                            source="bot_vision",
                            tap_point=(vision.get("scaled_x"), vision.get("scaled_y")) if "scaled_x" in vision else None,
                            ocr_items=ocr_items,
                            vision_model=self.vision_model,
                            use_vision=self.use_vision,
                            auto_sync=read_github_sync_prefs().get("enabled", False),
                        )
                    time.sleep(1.2)
                    continue
                if vision.get("action") == "tap" and "scaled_x" in vision and "scaled_y" in vision:
                    sx, sy = vision["scaled_x"], vision["scaled_y"]
                    if 0 <= sx < self.screen_w and 0 <= sy < self.screen_h:
                        self.tap_point(sx, sy)
                        self._remember_vision_recovery(ocr_items, vision)
                        if read_github_sync_prefs().get("knowledge_capture", True):
                            capture_learned_knowledge_async(
                                screen,
                                label=str(vision.get("screen_state") or "Popup"),
                                kind="vision_recovery",
                                note=f"Dismiss tap ({sx}, {sy})",
                                source="bot_vision",
                                tap_point=(sx, sy),
                                ocr_items=ocr_items,
                                vision_model=self.vision_model,
                                use_vision=self.use_vision,
                                auto_sync=read_github_sync_prefs().get("enabled", False),
                            )
                        logger.info(f"[VISION TAP] Tapped ({sx}, {sy}) suggested by {self.vision_model}.")
                        time.sleep(1.2)
                        continue
            time.sleep(0.8)

    def clear_popups(self, screen: np.ndarray, ocr_items: list[tuple[str, str, int, int]]) -> None:
        self.find_and_tap(screen, "templates/close_btn.png")
        self.tap_text_ocr(ocr_items, ["Confirm", "Reconnect"], "confirm_dialog")

    def check_city_claims(self, screen: np.ndarray, ocr_items: list[tuple[str, str, int, int]]) -> None:
        logger.info("--- 1. Checking City Claims & Alliance Help ---")
        helped = False
        if self.find_and_tap(screen, "templates/alliance_help.png"):
            helped = True
            time.sleep(0.6)
            screen, ocr_items = self.capture_state()
        if self.find_and_tap(screen, "templates/free_claim_btn.png"):
            time.sleep(0.6)
            screen, ocr_items = self.capture_state()
        if self.tap_text_ocr(ocr_items, ["Help", "Claim", "Free"]):
            helped = True
        if helped:
            self.brain = save_brain(task_deltas={"Alliance Help": 0.5})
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

    def check_buildings(self, city_screen: np.ndarray) -> int | None:
        logger.info("--- 2. Checking Building Management (RL Agent) ---")
        shortest_timer: int | None = None
        boosted_this_cycle: set[str] = set()
        logged_cooldowns: set[str] = set()
        detected_timers: dict[str, int] = {}
        observed_idle_buildings: set[str] = set()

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
                upgrade_buttons = self.find_all_matches(screen, "templates/upgrade_btn.png")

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

                    base_score = self.brain["building_scores"].get(b_name, 0.0)
                    score = self.compute_effective_building_priority(b_name, self.brain)
                    if base_score <= -3.0 and random.random() > 0.15:
                        logger.info(f"[SKIP] '{b_name}' (score: {base_score})")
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
                    screen, ocr_items, upgrade_buttons, uy
                )

                if outcome == "verified":
                    after_btns = self.find_all_matches(after_screen, "templates/upgrade_btn.png")
                    after_row_timers, _ = self.extract_row_timers(
                        after_screen, after_ocr, upgrade_buttons=after_btns
                    )
                    detected_timers.update(after_row_timers)
                    verified_timer = after_row_timers.get(b_name)
                    if verified_timer is None:
                        # Fallback: pick green-bar timer on the tapped row if building label shifted
                        y_tol = int(0.078 * self.screen_h)
                        for _, raw_t, tx, ty in after_ocr:
                            if abs(ty - uy) < y_tol:
                                has_green = self.has_green_progress_bar(
                                    after_screen, tx, ty, self.screen_w, self.screen_h
                                )
                                parsed_t = self._parse_timer_seconds(raw_t, allow_mmss=has_green)
                                if parsed_t is not None and (
                                    has_green or not any(abs(ty - aby) <= int(0.05 * self.screen_h) for _, aby in after_btns)
                                ):
                                    verified_timer = parsed_t
                                    break
                    timer_update = {b_name: verified_timer} if verified_timer else None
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
                    self.brain = save_brain(
                        building_deltas={b_name: 1.5},
                        stat_deltas={"upgrades_started": 1},
                        cooldowns_update=unlocked_deps or None,
                        active_timers_update=timer_update,
                        learned_events_append=[
                            {"name": b_name, "kind": "building", "note": "Upgrade verified (+1.5)"}
                        ],
                    )
                    if unlocked_deps:
                        logger.info(
                            f"[UNLOCKED] '{b_name}' upgraded -> cleared cooldowns for dependents: {sorted(unlocked_deps)}"
                        )
                    new_score = self.brain["building_scores"].get(b_name, score)
                    logger.info(f"[REWARD] Verified upgrade for '{b_name}'! New score: {new_score}")
                    kc_prefs = read_github_sync_prefs()
                    if kc_prefs.get("knowledge_capture", True):
                        capture_learned_knowledge_async(
                            after_screen,
                            label=b_name,
                            kind="building",
                            note="Upgrade verified (+1.5)",
                            source="bot",
                            tap_point=(ux, uy),
                            ocr_items=after_ocr,
                            vision_model=self.vision_model,
                            use_vision=self.use_vision,
                            auto_sync=kc_prefs.get("enabled", False),
                        )
                    time.sleep(0.8)
                    help_screen, help_ocr = self.capture_state()
                    help_btns = self.find_all_matches(help_screen, "templates/upgrade_btn.png")
                    help_timers, _ = self.extract_row_timers(
                        help_screen, help_ocr, upgrade_buttons=help_btns
                    )
                    detected_timers.update(help_timers)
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
                    if learned_prereqs:
                        kc_prefs = read_github_sync_prefs()
                        if kc_prefs.get("knowledge_capture", True):
                            capture_learned_knowledge_async(
                                after_screen,
                                label=learned_prereqs[0]["name"],
                                kind="building",
                                note=learned_prereqs[0]["note"],
                                source="bot_prereq",
                                ocr_items=after_ocr,
                                vision_model=self.vision_model,
                                use_vision=self.use_vision,
                                auto_sync=kc_prefs.get("enabled", False),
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
                    if getattr(self, "debug", False):
                        self.save_debug_snapshot(
                            after_screen,
                            after_ocr,
                            reason=f"no_effect_{b_name}",
                            tap_point=(ux, uy),
                            extra={"building": b_name, "priority": score},
                        )
                    self.brain = save_brain(building_deltas={b_name: -1.5})
                    new_score = self.brain["building_scores"].get(b_name, score)
                    logger.info(f"[PENALTY] Tap had no effect on '{b_name}'. Score -> {new_score}")
                    time.sleep(0.8)

            if upgrades_this_cycle >= 2 or queues_full:
                break

            if page < 3:
                self.swipe_down_list()

        # Sync active green-bar timers AND clear stale timers for buildings observed idle
        existing_timers = self.brain.get("active_timers", {})
        timer_updates: dict[str, int] = dict(detected_timers)
        cleared_buildings: list[str] = []
        for idle_b in observed_idle_buildings:
            if idle_b not in detected_timers and idle_b in existing_timers:
                timer_updates[idle_b] = 0
                cleared_buildings.append(idle_b)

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

    def check_military_and_hospital(self, city_screen: np.ndarray) -> None:
        logger.info("--- 3. Checking Troop Training & Hospital Healing ---")
        if not self.find_and_tap(city_screen, "templates/military_menu.png"):
            return

        time.sleep(1.5)
        screen, _ = self.capture_state()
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

        for _ in range(5):
            screen, ocr_items = self.capture_state()
            train_btns = self.find_all_matches(screen, "templates/train_btn.png")
            train_timers = self.extract_active_screen_timers(
                screen, ocr_items, idle_button_points=train_btns, idle_keywords=("train",)
            )
            if train_timers:
                military_timers["Train Troops"] = min(train_timers)
            if self.find_and_tap(screen, "templates/train_btn.png") or self.tap_text_ocr(
                ocr_items, ["Train"], "right_action_btns"
            ):
                self.brain = save_brain(
                    task_deltas={"Train Troops": 0.5},
                    stat_deltas={"troops_trained": 1},
                )
                logger.info("Started new troop training queue!")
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
            if self.tap_text_ocr(heal_ocr, ["Heal", "Collect", "Complete"], "right_action_btns"):
                self.brain = save_brain(
                    task_deltas={"Heal Wounded": 0.5},
                    stat_deltas={"healing_cycles": 1},
                )
                logger.info("Healed/Collected wounded troops!")
                time.sleep(1.0)
                help_screen, help_ocr = self.capture_state()
                post_heal_timers = self.extract_active_screen_timers(
                    help_screen, help_ocr, idle_keywords=("heal",)
                )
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
        research_btns = self.find_all_matches(screen, "templates/research_btn.png")
        existing_timers = self.extract_active_screen_timers(
            screen, ocr_items, idle_button_points=research_btns, idle_keywords=("research",)
        )
        if existing_timers:
            research_timer = min(existing_timers)

        if self.find_and_tap(screen, "templates/research_btn.png") or self.tap_text_ocr(
            ocr_items, ["Research"], "right_action_btns"
        ):
            self.brain = save_brain(
                task_deltas={"Academy Research": 0.5},
                stat_deltas={"research_started": 1},
            )
            logger.info("[RESEARCH] Started new Academy technology research!")
            time.sleep(1.0)
            help_screen, help_ocr = self.capture_state()
            post_btns = self.find_all_matches(help_screen, "templates/research_btn.png")
            post_timers = self.extract_active_screen_timers(
                help_screen, help_ocr, idle_button_points=post_btns, idle_keywords=("research",)
            )
            if post_timers:
                research_timer = min(post_timers)
            self.find_and_tap(help_screen, "templates/alliance_help.png")

        if research_timer:
            self.brain = save_brain(active_timers_update={"Academy Research": research_timer})
        elif research_btns and "Academy Research" in self.brain.get("active_timers", {}):
            self.brain = save_brain(active_timers_update={"Academy Research": 0})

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

    def choose_world_activity(self, rng_value: float | None = None) -> str:
        """Selects 'gnome' or 'resource' weighted by learned brain task_scores."""
        task_scores = (self.brain or {}).get("task_scores", {})
        gnome_score = float(task_scores.get("Gnome Hunting", 7.0))
        res_score = float(task_scores.get("Resource Gathering", 7.5))
        # Shift base 0.35 probability smoothly with score differential, clamped to [0.15, 0.85]
        gnome_prob = max(0.15, min(0.85, 0.35 + (gnome_score - res_score) * 0.08))
        roll = random.random() if rng_value is None else rng_value
        return "gnome" if roll < gnome_prob else "resource"

    def get_task_execution_plan(self, rng_value: float | None = None) -> list[str]:
        """Orders cycle stages from learned brain task_scores and skips heavily penalized tasks."""
        task_scores = (self.brain or {}).get("task_scores", {})
        b_scores = (self.brain or {}).get("building_scores", {})
        top_building = max((float(v) for v in b_scores.values()), default=8.0)

        stage_scores = [
            ("city_claims", float(task_scores.get("Alliance Help", 10.0)), 0),
            ("buildings", top_building, 1),
            (
                "military",
                max(
                    float(task_scores.get("Collect Troops", 9.5)),
                    float(task_scores.get("Train Troops", 9.0)),
                    float(task_scores.get("Heal Wounded", 8.0)),
                ),
                2,
            ),
            ("research", float(task_scores.get("Academy Research", 8.5)), 3),
            (
                "world",
                max(
                    float(task_scores.get("Resource Gathering", 7.5)),
                    float(task_scores.get("Gnome Hunting", 7.0)),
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
        return plan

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
            do_gnome_hunt = self.choose_world_activity() == "gnome"

            if do_gnome_hunt and self.tap_text_ocr(search_ocr, ["Gnome", "Gnomes"], "world_search_panel"):
                logger.info("[WORLD] Searching for Gnome camp...")
                time.sleep(0.8)
                _, btn_ocr = self.capture_state()
                if self.tap_text_ocr(btn_ocr, ["Search"], "world_search_panel"):
                    time.sleep(2.0)
                    if self._locate_and_tap_world_target(["Gnome", "Lv"], "Attack"):
                        self.brain = save_brain(
                            task_deltas={"Gnome Hunting": 0.5},
                            stat_deltas={"gnomes_hunted": 1},
                        )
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
                            self.brain = save_brain(
                                task_deltas={"Resource Gathering": 0.5},
                                stat_deltas={"resources_farmed": 1},
                            )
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
                cur_cycles = int((self.brain or {}).get("stats", {}).get("cycles", 0)) + 1
                last_decay = int((self.brain or {}).get("telemetry", {}).get("last_decay_cycle", 0))
                do_decay = (cur_cycles - last_decay) >= DECAY_INTERVAL_CYCLES
                self.brain = save_brain(stat_deltas={"cycles": 1}, apply_decay=do_decay)
                if do_decay:
                    logger.info(f"[ADAPTIVE] Applied periodic score decay toward defaults (cycle {cur_cycles}).")

                city_screen, city_ocr = self.capture_state()
                self.clear_popups(city_screen, city_ocr)

                next_builder_timer: int | None = None
                for stage in self.get_task_execution_plan():
                    if stage == "city_claims":
                        city_screen, city_ocr = self.capture_state()
                        self.check_city_claims(city_screen, city_ocr)
                    elif stage == "buildings":
                        city_screen, _ = self.capture_state()
                        next_builder_timer = self.check_buildings(city_screen)
                    elif stage == "military":
                        city_screen, _ = self.capture_state()
                        self.check_military_and_hospital(city_screen)
                    elif stage == "research":
                        city_screen, _ = self.capture_state()
                        self.check_academy_research(city_screen)
                    elif stage == "world":
                        city_screen, city_ocr = self.capture_state()
                        self.farm_world_and_gnomes(city_screen, city_ocr)

                if self.any_template_matched_this_cycle:
                    self.consecutive_idle_cycles = 0
                else:
                    self.consecutive_idle_cycles += 1
                    self.brain = save_brain(telemetry_deltas={"template_miss_cycles": 1})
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