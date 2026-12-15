import base64
import json
import logging
import os
import queue
import re
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

import cv2

from brain_lock import get_data_dir

DATA_DIR = get_data_dir()
_DEFAULT_DATA_DIR = DATA_DIR
PHOTOS_DIR = os.path.join(DATA_DIR, "photos")
_DEFAULT_PHOTOS_DIR = PHOTOS_DIR

KNOWLEDGE_DIR = os.path.join(DATA_DIR, "knowledge_base")
_DEFAULT_KNOWLEDGE_DIR = KNOWLEDGE_DIR
CROPS_DIR = os.path.join(KNOWLEDGE_DIR, "crops")
FRAMES_DIR = os.path.join(KNOWLEDGE_DIR, "frames")
INDEX_FILE = os.path.join(KNOWLEDGE_DIR, "knowledge_index.json")
_DEFAULT_INDEX_FILE = INDEX_FILE
SEEN_FILE = os.path.join(KNOWLEDGE_DIR, "seen_entities.json")
_DEFAULT_SEEN_FILE = SEEN_FILE

PHOTO_FULL_SIZE = (960, 540)
PHOTO_JPEG_QUALITY = 70
MAX_CROP_WIDTH = 480
MAX_CROP_HEIGHT = 320
MAX_PHOTOS_PER_DAY = 50
DUPLICATE_WINDOW_SECONDS = 60.0
DUPLICATE_AHASH_MAX_DISTANCE = 5
PHOTOS_SIZE_WARN_BYTES = 5 * 1024 * 1024 * 1024  # 5 GB

OLLAMA_URL = "http://127.0.0.1:11434/api/generate"

_INDEX_LOCK = threading.Lock()
_CAPTURE_LOCK = threading.Lock()
_SEEN_LOCK = threading.Lock()
_WORKER_LOCK = threading.Lock()
_PHOTO_QUEUE: queue.Queue = queue.Queue(maxsize=32)
_WORKER_STARTED = False

_LAST_SAVED_AHASH: int | None = None
_LAST_SAVED_TS: float = 0.0
_SEEN_CACHE_MEM: dict[str, set[str]] = {}

_logger = logging.getLogger("IKKnowledge")

_IGNORED_INDEX_FIELDS = frozenset({"synced_to_github", "github_repo", "github_branch"})

_KIND_TO_DEFAULT_REASON: dict[str, str] = {
    "building": "learned-building",
    "task": "learned-button",
    "button": "learned-button",
    "vision_recovery": "learned-button",
    "popup": "prerequisite-popup",
    "prereq": "prerequisite-popup",
    "recovery": "unknown-screen",
    "unknown": "unknown-screen",
    "screen": "new-screen",
    "upgrade_failed": "upgrade-failed",
}


def get_photos_dir() -> str:
    """Returns the root local photos directory (get_data_dir()/photos)."""
    if PHOTOS_DIR != _DEFAULT_PHOTOS_DIR:
        return PHOTOS_DIR
    return os.path.join(DATA_DIR, "photos")


def get_daily_photos_dir(ts: float | None = None, photos_dir: str | None = None) -> str:
    """Returns the YYYY-MM-DD daily subfolder under photos/."""
    root = photos_dir if photos_dir is not None else get_photos_dir()
    day_str = time.strftime("%Y-%m-%d", time.localtime(time.time() if ts is None else float(ts)))
    return os.path.join(root, day_str)


def _get_knowledge_dir() -> str:
    if KNOWLEDGE_DIR != _DEFAULT_KNOWLEDGE_DIR:
        return KNOWLEDGE_DIR
    return os.path.join(DATA_DIR, "knowledge_base")


def _get_index_file() -> str:
    if INDEX_FILE != _DEFAULT_INDEX_FILE:
        return INDEX_FILE
    return os.path.join(_get_knowledge_dir(), "knowledge_index.json")


def _get_seen_file() -> str:
    if SEEN_FILE != _DEFAULT_SEEN_FILE:
        return SEEN_FILE
    return os.path.join(_get_knowledge_dir(), "seen_entities.json")


def _ensure_dirs(photos_dir: str | None = None) -> None:
    os.makedirs(_get_knowledge_dir(), exist_ok=True)
    os.makedirs(photos_dir if photos_dir is not None else get_photos_dir(), exist_ok=True)


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", str(text or "item")).strip("_").lower()
    return slug[:36] or "item"


def slugify_reason(reason: str) -> str:
    """Normalizes an event reason into a short lowercase hyphenated filename slug."""
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", str(reason or "event")).strip("-").lower()
    return slug[:32] or "event"


def reset_capture_state() -> None:
    """Clears in-memory duplicate guard and seen-entity cache (used by tests)."""
    global _LAST_SAVED_AHASH, _LAST_SAVED_TS
    with _CAPTURE_LOCK:
        _LAST_SAVED_AHASH = None
        _LAST_SAVED_TS = 0.0
    with _SEEN_LOCK:
        _SEEN_CACHE_MEM.clear()


def load_knowledge_index() -> list[dict[str, Any]]:
    idx_file = _get_index_file()
    if not os.path.exists(idx_file):
        return []
    try:
        with open(idx_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            return []
        return [
            {k: v for k, v in e.items() if k not in _IGNORED_INDEX_FIELDS}
            for e in data
            if isinstance(e, dict)
        ]
    except Exception:
        return []


def _save_knowledge_index(entries: list[dict[str, Any]]) -> None:
    idx_file = _get_index_file()
    parent = os.path.dirname(idx_file)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = f"{idx_file}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(entries, f, indent=2)
    os.replace(tmp, idx_file)


def get_knowledge_stats() -> dict[str, int]:
    entries = load_knowledge_index()
    return {
        "total": len(entries),
    }


def count_photos_in_dir(day_dir: str) -> int:
    """Counts saved files inside a daily photos folder."""
    if not day_dir or not os.path.isdir(day_dir):
        return 0
    try:
        return sum(
            1
            for name in os.listdir(day_dir)
            if os.path.isfile(os.path.join(day_dir, name))
        )
    except OSError:
        return 0


def get_photos_folder_size_bytes(photos_dir: str | None = None) -> int:
    """Returns total size in bytes of the local photos folder without deleting anything."""
    root = photos_dir if photos_dir is not None else get_photos_dir()
    if not root or not os.path.isdir(root):
        return 0
    total = 0
    try:
        for dirpath, _, filenames in os.walk(root):
            for fname in filenames:
                fpath = os.path.join(dirpath, fname)
                try:
                    total += os.path.getsize(fpath)
                except OSError:
                    pass
    except Exception as exc:
        _logger.debug(f"[PHOTOS] Failed to measure photos folder size: {exc}")
    return total


def check_photos_folder_size_warning(
    log: logging.Logger | None = None,
    photos_dir: str | None = None,
    limit_bytes: int | None = None,
) -> str | None:
    """
    Checks photos folder size at startup. If larger than limit_bytes (default 5 GB),
    writes ONE WARNING line to the log and returns the message. Never deletes any photo.
    """
    try:
        root = photos_dir if photos_dir is not None else get_photos_dir()
        threshold = PHOTOS_SIZE_WARN_BYTES if limit_bytes is None else int(limit_bytes)
        total_bytes = get_photos_folder_size_bytes(root)
        if total_bytes > threshold:
            size_gb = total_bytes / float(1024 ** 3)
            limit_gb = threshold / float(1024 ** 3)
            msg = (
                f"[PHOTOS] Local photos folder '{root}' is {size_gb:.2f} GB "
                f"(exceeds {limit_gb:.1f} GB). Photos are never auto-deleted; "
                f"archive or clean up manually if needed."
            )
            target_log = log if log is not None else _logger
            target_log.warning(msg)
            return msg
    except Exception as exc:
        _logger.debug(f"[PHOTOS] Startup folder size check skipped: {exc}")
    return None


def _pixel_to_luma(px: Any) -> float:
    if isinstance(px, (int, float)):
        return float(px)
    try:
        if len(px) >= 3:
            # BGR or RGB average luminance
            return (float(px[0]) + float(px[1]) + float(px[2])) / 3.0
        if len(px) > 0:
            return float(px[0])
    except Exception:
        pass
    return 0.0


def compute_average_hash(frame_bgr: Any, hash_size: int = 8) -> int | None:
    """
    Computes a small average-hash (default 8x8 = 64 bits) of an image for near-duplicate
    detection. Works with OpenCV/NumPy arrays and falls back to pure-Python grid sampling.
    """
    if frame_bgr is None:
        return None
    size = max(2, int(hash_size))
    try:
        # Fast path: numpy-like array with ndim & shape
        if hasattr(frame_bgr, "ndim") and hasattr(frame_bgr, "shape") and len(frame_bgr.shape) >= 2:
            if frame_bgr.ndim == 3 and hasattr(cv2, "cvtColor") and hasattr(cv2, "COLOR_BGR2GRAY"):
                gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
            elif frame_bgr.ndim == 3 and hasattr(frame_bgr, "mean"):
                gray = frame_bgr.mean(axis=2)
            else:
                gray = frame_bgr

            small = None
            if hasattr(cv2, "resize"):
                try:
                    cand = cv2.resize(gray, (size, size))
                    if hasattr(cand, "shape") and tuple(cand.shape[:2]) == (size, size):
                        small = cand
                except Exception:
                    small = None

            if small is not None and hasattr(small, "reshape"):
                flat = [float(v) for v in small.reshape(-1)]
            else:
                gh, gw = int(gray.shape[0]), int(gray.shape[1])
                if gh <= 0 or gw <= 0:
                    return None
                flat = []
                for gy in range(size):
                    sy = min(gh - 1, int((gy + 0.5) * gh / size))
                    for gx in range(size):
                        sx = min(gw - 1, int((gx + 0.5) * gw / size))
                        flat.append(_pixel_to_luma(gray[sy][sx]))
        else:
            # Pure-Python sequence fallback (e.g. list-of-lists or stub frame exposing .pixels)
            grid = getattr(frame_bgr, "pixels", frame_bgr)
            if not isinstance(grid, (list, tuple)) or not grid:
                return None
            first_row = grid[0]
            if not isinstance(first_row, (list, tuple)) or not first_row:
                return None
            gh = len(grid)
            gw = len(first_row)
            flat = []
            for gy in range(size):
                sy = min(gh - 1, int((gy + 0.5) * gh / size))
                row = grid[sy]
                for gx in range(size):
                    sx = min(gw - 1, int((gx + 0.5) * gw / size))
                    flat.append(_pixel_to_luma(row[sx]))

        if not flat:
            return None
        avg = sum(flat) / float(len(flat))
        bits = 0
        for idx, val in enumerate(flat):
            if val >= avg:
                bits |= 1 << idx
        return bits
    except Exception as exc:
        _logger.debug(f"[PHOTOS] Average hash computation skipped: {exc}")
        return None


def hamming_distance(hash_a: int, hash_b: int) -> int:
    """Returns bit-level Hamming distance between two integer hashes."""
    return (int(hash_a) ^ int(hash_b)).bit_count()


def mark_first_seen(category: str, name: str, seen_file: str | None = None) -> bool:
    """
    Records (category, name) the first time it is observed.
    Returns True on first sighting and False on subsequent sightings.
    """
    cat = str(category or "").strip().lower()
    key = str(name or "").strip().lower()
    if not cat or not key:
        return False
    try:
        path = seen_file if seen_file is not None else _get_seen_file()
        with _SEEN_LOCK:
            cache_key = f"{path}::{cat}"
            if cache_key not in _SEEN_CACHE_MEM:
                loaded_set: set[str] = set()
                if os.path.exists(path):
                    try:
                        with open(path, "r", encoding="utf-8") as fh:
                            raw = json.load(fh)
                        if isinstance(raw, dict) and isinstance(raw.get(cat), list):
                            loaded_set = {str(x).strip().lower() for x in raw[cat] if str(x).strip()}
                    except Exception:
                        loaded_set = set()
                _SEEN_CACHE_MEM[cache_key] = loaded_set

            seen_set = _SEEN_CACHE_MEM[cache_key]
            if key in seen_set:
                return False

            seen_set.add(key)
            # Persist lightweight seen-keys file outside photos/YYYY-MM-DD/
            try:
                data: dict[str, list[str]] = {}
                if os.path.exists(path):
                    with open(path, "r", encoding="utf-8") as fh:
                        prev = json.load(fh)
                    if isinstance(prev, dict):
                        for k, v in prev.items():
                            if isinstance(v, list):
                                data[str(k)] = [str(item) for item in v]
                data[cat] = sorted(seen_set)
                parent = os.path.dirname(path)
                if parent:
                    os.makedirs(parent, exist_ok=True)
                tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(data, fh, indent=2)
                os.replace(tmp, path)
            except Exception as exc:
                _logger.debug(f"[PHOTOS] Could not persist seen cache: {exc}")
            return True
    except Exception as exc:
        _logger.debug(f"[PHOTOS] mark_first_seen failed: {exc}")
        return False


def ask_ollama_knowledge_crop(
    frame_bgr: Any,
    label: str,
    kind: str,
    note: str = "",
    model: str = "moondream",
    timeout: float = 12.0,
) -> dict[str, Any] | None:
    """Asks local Ollama Vision for a tight 960x540 crop box + short knowledge summary."""
    if frame_bgr is None:
        return None
    try:
        small = cv2.resize(frame_bgr, PHOTO_FULL_SIZE)
        ok, buf = cv2.imencode(".jpg", small, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
        if not ok:
            return None
        img_b64 = base64.b64encode(buf).decode("utf-8")
        prompt = (
            "You are inspecting a 960x540 screenshot from Infinity Kingdom. "
            f"The agent just learned {kind} '{label}' ({note}). "
            "Locate the UI icon, row, or popup for this element and return ONLY valid JSON with real values: "
            '{"x": 100, "y": 100, "w": 160, "h": 90, "summary": "brief visual description"}'
        )
        payload = json.dumps(
            {
                "model": model,
                "prompt": prompt,
                "images": [img_b64],
                "stream": False,
                "format": "json",
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            OLLAMA_URL, data=payload, headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        raw_reply = body.get("response", "{}")
        match = re.search(r"\{.*\}", raw_reply, re.DOTALL)
        if not match:
            return None
        parsed = json.loads(match.group(0))
        if not isinstance(parsed, dict):
            return None

        rx, ry, rw, rh = parsed.get("x"), parsed.get("y"), parsed.get("w"), parsed.get("h")
        summary = str(parsed.get("summary") or "").strip()[:140]
        if summary.startswith("<") or summary.lower() in ("null", "none", "brief visual description"):
            summary = ""

        h_src, w_src = frame_bgr.shape[:2]
        crop_box: tuple[int, int, int, int] | None = None
        if all(isinstance(v, (int, float)) for v in (rx, ry, rw, rh)):
            fx, fy, fw, fh = float(rx), float(ry), float(rw), float(rh)
            if 0 <= fx < 960 and 0 <= fy < 540 and fw >= 16 and fh >= 16:
                x1 = max(0, int((fx / 960.0) * w_src))
                y1 = max(0, int((fy / 540.0) * h_src))
                x2 = min(w_src, int(((fx + fw) / 960.0) * w_src))
                y2 = min(h_src, int(((fy + fh) / 540.0) * h_src))
                if (x2 - x1) >= 32 and (y2 - y1) >= 32:
                    crop_box = (x1, y1, x2, y2)

        if not crop_box and not summary:
            return None
        return {"crop_box": crop_box, "summary": summary}
    except Exception:
        return None


def compute_crop_box(
    frame_shape: tuple[int, ...],
    tap_point: tuple[int, int] | None = None,
    ocr_items: list[tuple[str, str, int, int]] | None = None,
    label: str = "",
    ollama_box: tuple[int, int, int, int] | None = None,
) -> tuple[int, int, int, int]:
    """Computes a bounded (x1, y1, x2, y2) crop around the learned UI element."""
    h, w = int(frame_shape[0]), int(frame_shape[1])
    if ollama_box is not None:
        x1, y1, x2, y2 = ollama_box
        x1 = max(0, min(w - 32, int(x1)))
        y1 = max(0, min(h - 32, int(y1)))
        x2 = max(x1 + 32, min(w, int(x2)))
        y2 = max(y1 + 32, min(h, int(y2)))
        return (x1, y1, x2, y2)

    if tap_point is not None:
        px, py = int(tap_point[0]), int(tap_point[1])
        half_w = max(90, int(0.11 * w))
        half_h = max(60, int(0.08 * h))
        x1 = max(0, px - half_w)
        y1 = max(0, py - half_h)
        x2 = min(w, px + half_w)
        y2 = min(h, py + half_h)
        return (x1, y1, max(x1 + 32, x2), max(y1 + 32, y2))

    target_low = str(label or "").strip().lower()
    if target_low and ocr_items:
        for clean, raw, cx, cy in ocr_items:
            if target_low in clean.lower() or target_low in raw.lower():
                half_w = max(120, int(0.14 * w))
                half_h = max(70, int(0.09 * h))
                x1 = max(0, int(cx) - half_w)
                y1 = max(0, int(cy) - half_h)
                x2 = min(w, int(cx) + half_w)
                y2 = min(h, int(cy) + half_h)
                return (x1, y1, max(x1 + 32, x2), max(y1 + 32, y2))

    # Fallback: center 50% of frame
    return (int(w * 0.25), int(h * 0.25), int(w * 0.75), int(h * 0.75))


def _allocate_unique_photo_path(day_dir: str, time_prefix: str, reason_slug: str, suffix: str = "") -> str:
    """Returns a non-colliding HH-MM-SS_<reason>[suffix].jpg path inside day_dir (never overwrites)."""
    base = f"{time_prefix}_{reason_slug}{suffix}"
    candidate = os.path.join(day_dir, f"{base}.jpg")
    if not os.path.exists(candidate):
        return candidate
    idx = 2
    while True:
        candidate = os.path.join(day_dir, f"{base}-{idx}.jpg")
        if not os.path.exists(candidate):
            return candidate
        idx += 1


def _resize_crop_if_large(crop_img: Any) -> Any:
    """Keeps saved crops compact while preserving aspect ratio."""
    try:
        shape = getattr(crop_img, "shape", None)
        if not shape or len(shape) < 2:
            return crop_img
        ch, cw = int(shape[0]), int(shape[1])
        if cw <= MAX_CROP_WIDTH and ch <= MAX_CROP_HEIGHT:
            return crop_img
        scale = min(MAX_CROP_WIDTH / float(cw), MAX_CROP_HEIGHT / float(ch))
        nw = max(32, int(round(cw * scale)))
        nh = max(32, int(round(ch * scale)))
        return cv2.resize(crop_img, (nw, nh))
    except Exception:
        return crop_img


def _save_photo_bundle(
    frame_bgr: Any,
    reason: str,
    label: str = "",
    kind: str = "event",
    note: str = "",
    source: str = "bot",
    tap_point: tuple[int, int] | None = None,
    ocr_items: list[tuple[str, str, int, int]] | None = None,
    save_crop: bool = False,
    vision_model: str = "moondream",
    use_vision: bool = False,
    now: float | None = None,
    photos_dir: str | None = None,
) -> dict[str, Any] | None:
    """
    Core local photo saver:
    - Always ON (ignores legacy knowledge_capture / consent flags).
    - Saves into get_data_dir()/photos/YYYY-MM-DD/HH-MM-SS_<reason>.jpg.
    - Full screenshot resized to 960x540, JPEG quality 70; optional crop as small JPEG quality 70.
    - Enforces 60-second average-hash duplicate guard and 50 photos/day cap.
    - Never deletes any photo and never performs network uploads.
    """
    global _LAST_SAVED_AHASH, _LAST_SAVED_TS
    if frame_bgr is None:
        return None
    try:
        ts = float(time.time() if now is None else now)
        reason_slug = slugify_reason(reason)
        clean_label = str(label or reason_slug).strip()[:64] or reason_slug
        clean_note = str(note or "").strip()[:140]
        photos_root = photos_dir if photos_dir is not None else get_photos_dir()
        day_dir = get_daily_photos_dir(ts, photos_dir=photos_root)

        # Optional local-only vision crop hint (OFF by default; never called unless explicitly requested)
        ollama_box = None
        summary = f"{str(kind or 'event').title()} '{clean_label}': {clean_note or reason_slug}"
        if use_vision:
            vision_info = ask_ollama_knowledge_crop(
                frame_bgr, label=clean_label, kind=kind, note=clean_note, model=vision_model
            )
            if isinstance(vision_info, dict):
                ollama_box = vision_info.get("crop_box")
                if vision_info.get("summary"):
                    summary = str(vision_info["summary"])

        ahash = compute_average_hash(frame_bgr)

        with _CAPTURE_LOCK:
            os.makedirs(day_dir, exist_ok=True)
            existing_count = count_photos_in_dir(day_dir)
            if existing_count >= MAX_PHOTOS_PER_DAY:
                _logger.debug(
                    f"[PHOTOS] Daily cap reached ({existing_count}/{MAX_PHOTOS_PER_DAY}) in {day_dir}; skipping."
                )
                return None

            # 60-second average-hash duplicate guard
            if (
                ahash is not None
                and _LAST_SAVED_AHASH is not None
                and 0.0 <= (ts - _LAST_SAVED_TS) < DUPLICATE_WINDOW_SECONDS
                and hamming_distance(ahash, _LAST_SAVED_AHASH) <= DUPLICATE_AHASH_MAX_DISTANCE
            ):
                _logger.debug(
                    f"[PHOTOS] Skipping near-duplicate '{reason_slug}' within {int(DUPLICATE_WINDOW_SECONDS)}s "
                    f"(dist={hamming_distance(ahash, _LAST_SAVED_AHASH)})."
                )
                return None

            time_prefix = time.strftime("%H-%M-%S", time.localtime(ts))
            frame_abs = _allocate_unique_photo_path(day_dir, time_prefix, reason_slug)
            jpeg_params = [int(cv2.IMWRITE_JPEG_QUALITY), PHOTO_JPEG_QUALITY]

            resized_frame = cv2.resize(frame_bgr, PHOTO_FULL_SIZE)
            ok_frame = cv2.imwrite(frame_abs, resized_frame, jpeg_params)
            if not ok_frame:
                _logger.debug(f"[PHOTOS] cv2.imwrite failed for {frame_abs}")
                return None

            crop_abs: str | None = None
            crop_box: list[int] | None = None
            if save_crop and (existing_count + 1) < MAX_PHOTOS_PER_DAY:
                frame_shape = getattr(frame_bgr, "shape", None)
                if frame_shape and len(frame_shape) >= 2:
                    x1, y1, x2, y2 = compute_crop_box(
                        frame_shape,
                        tap_point=tap_point,
                        ocr_items=ocr_items,
                        label=clean_label,
                        ollama_box=ollama_box,
                    )
                    crop_img = frame_bgr[y1:y2, x1:x2]
                    crop_size = getattr(crop_img, "size", 1 if crop_img is not None else 0)
                    if crop_img is not None and crop_size:
                        small_crop = _resize_crop_if_large(crop_img)
                        cand_crop_abs = _allocate_unique_photo_path(
                            day_dir, time_prefix, reason_slug, suffix="-crop"
                        )
                        if cv2.imwrite(cand_crop_abs, small_crop, jpeg_params):
                            crop_abs = cand_crop_abs
                            crop_box = [int(x1), int(y1), int(x2), int(y2)]

            _LAST_SAVED_AHASH = ahash
            _LAST_SAVED_TS = ts

        rel_frame = os.path.relpath(frame_abs, photos_root).replace("\\", "/")
        rel_crop = os.path.relpath(crop_abs, photos_root).replace("\\", "/") if crop_abs else None
        item_id = os.path.splitext(os.path.basename(frame_abs))[0]

        entry: dict[str, Any] = {
            "id": item_id,
            "name": clean_label,
            "reason": reason_slug,
            "kind": str(kind or "event"),
            "note": clean_note,
            "source": str(source or "bot"),
            "vision_summary": summary,
            "crop_box": crop_box,
            "photo_path": frame_abs,
            "crop_path": crop_abs,
            "frame_file": rel_frame,
            "crop_file": rel_crop,
            "ahash": ahash,
            "ts": ts,
        }

        try:
            with _INDEX_LOCK:
                entries = load_knowledge_index()
                entries.append(entry)
                _save_knowledge_index(entries)
        except Exception as exc:
            _logger.debug(f"[PHOTOS] Index update skipped: {exc}")

        _logger.info(f"[KNOWLEDGE] Saved photo {rel_frame}" + (f" + {rel_crop}" if rel_crop else ""))
        return entry
    except Exception as exc:
        _logger.debug(f"[PHOTOS] Capture failed for reason='{reason}': {exc}")
        return None


def capture_event_photo(
    frame_bgr: Any,
    reason: str,
    label: str = "",
    kind: str = "event",
    note: str = "",
    source: str = "bot",
    tap_point: tuple[int, int] | None = None,
    ocr_items: list[tuple[str, str, int, int]] | None = None,
    save_crop: bool = False,
    now: float | None = None,
    photos_dir: str | None = None,
) -> dict[str, Any] | None:
    """Saves an automatic local event photo (never checks consent/settings, zero network calls)."""
    return _save_photo_bundle(
        frame_bgr=frame_bgr,
        reason=reason,
        label=label,
        kind=kind,
        note=note,
        source=source,
        tap_point=tap_point,
        ocr_items=ocr_items,
        save_crop=save_crop,
        use_vision=False,
        now=now,
        photos_dir=photos_dir,
    )


def capture_learned_knowledge(
    frame_bgr: Any,
    label: str,
    kind: str = "building",
    note: str = "",
    source: str = "bot",
    tap_point: tuple[int, int] | None = None,
    ocr_items: list[tuple[str, str, int, int]] | None = None,
    vision_model: str = "moondream",
    use_vision: bool = False,
    reason: str | None = None,
    save_crop: bool = True,
    now: float | None = None,
    photos_dir: str | None = None,
) -> dict[str, Any] | None:
    """
    Captures a compressed full screenshot + small JPEG crop when the agent or learner
    learns something new. Always ON locally; ignores legacy knowledge_capture setting.
    """
    if frame_bgr is None or not str(label or "").strip():
        return None
    resolved_reason = reason or _KIND_TO_DEFAULT_REASON.get(str(kind or "").lower(), "learned-button")
    return _save_photo_bundle(
        frame_bgr=frame_bgr,
        reason=resolved_reason,
        label=label,
        kind=kind,
        note=note,
        source=source,
        tap_point=tap_point,
        ocr_items=ocr_items,
        save_crop=save_crop,
        vision_model=vision_model,
        use_vision=use_vision,
        now=now,
        photos_dir=photos_dir,
    )


def _photo_worker_loop() -> None:
    while True:
        fn, args, kwargs = _PHOTO_QUEUE.get()
        try:
            fn(*args, **kwargs)
        except Exception as exc:
            _logger.debug(f"[PHOTOS] Background photo worker error: {exc}")
        finally:
            _PHOTO_QUEUE.task_done()


def _ensure_photo_worker() -> None:
    global _WORKER_STARTED
    if _WORKER_STARTED:
        return
    with _WORKER_LOCK:
        if not _WORKER_STARTED:
            threading.Thread(target=_photo_worker_loop, name="IKPhotoWorker", daemon=True).start()
            _WORKER_STARTED = True


def _enqueue_photo_job(fn: Any, args: tuple[Any, ...], kwargs: dict[str, Any]) -> None:
    try:
        frame = args[0] if args else kwargs.get("frame_bgr")
        frame_copy = frame.copy() if frame is not None and hasattr(frame, "copy") else frame
        new_args = (frame_copy, *args[1:]) if args else args
        new_kwargs = dict(kwargs)
        if not args and "frame_bgr" in new_kwargs:
            new_kwargs["frame_bgr"] = frame_copy
        _ensure_photo_worker()
        _PHOTO_QUEUE.put_nowait((fn, new_args, new_kwargs))
    except queue.Full:
        _logger.debug("[PHOTOS] Background photo queue full; dropping event photo.")
    except Exception as exc:
        _logger.debug(f"[PHOTOS] Failed to enqueue photo job: {exc}")


def capture_event_photo_async(*args: Any, **kwargs: Any) -> None:
    """Queues capture_event_photo onto the non-blocking background worker."""
    _enqueue_photo_job(capture_event_photo, args, kwargs)


def capture_learned_knowledge_async(*args: Any, **kwargs: Any) -> None:
    """Queues capture_learned_knowledge onto the non-blocking background worker."""
    _enqueue_photo_job(capture_learned_knowledge, args, kwargs)


def read_knowledge_prefs() -> dict[str, bool]:
    """
    Reads legacy knowledge_capture preference from launcher_config.json for UI compatibility.
    Note: local photo capture is always ON and ignores this setting.
    """
    cfg_path = os.path.join(DATA_DIR, "launcher_config.json")
    raw: dict[str, Any] = {}
    if os.path.exists(cfg_path):
        try:
            raw = json.loads(Path(cfg_path).read_text(encoding="utf-8"))
        except Exception:
            raw = {}
    return {
        "knowledge_capture": bool(raw.get("knowledge_capture", False)) if isinstance(raw, dict) else False,
    }
