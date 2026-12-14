import base64
import json
import logging
import os
import re
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

import cv2

from brain_lock import get_data_dir

DATA_DIR = get_data_dir()
KNOWLEDGE_DIR = os.path.join(DATA_DIR, "knowledge_base")
CROPS_DIR = os.path.join(KNOWLEDGE_DIR, "crops")
FRAMES_DIR = os.path.join(KNOWLEDGE_DIR, "frames")
INDEX_FILE = os.path.join(KNOWLEDGE_DIR, "knowledge_index.json")
MAX_KNOWLEDGE_ITEMS = 200
OLLAMA_URL = "http://127.0.0.1:11434/api/generate"

_INDEX_LOCK = threading.Lock()
_logger = logging.getLogger("IKKnowledge")


def _ensure_dirs() -> None:
    os.makedirs(CROPS_DIR, exist_ok=True)
    os.makedirs(FRAMES_DIR, exist_ok=True)


_IGNORED_INDEX_FIELDS = frozenset({"synced_to_github", "github_repo", "github_branch"})


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", str(text or "item")).strip("_").lower()
    return slug[:36] or "item"


def load_knowledge_index() -> list[dict[str, Any]]:
    _ensure_dirs()
    if not os.path.exists(INDEX_FILE):
        return []
    try:
        with open(INDEX_FILE, "r", encoding="utf-8") as f:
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
    _ensure_dirs()
    tmp = f"{INDEX_FILE}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(entries, f, indent=2)
    os.replace(tmp, INDEX_FILE)


def get_knowledge_stats() -> dict[str, int]:
    entries = load_knowledge_index()
    return {
        "total": len(entries),
    }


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
        small = cv2.resize(frame_bgr, (960, 540))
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

    # Match label in OCR items if present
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


def _prune_old_entries(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len(entries) <= MAX_KNOWLEDGE_ITEMS:
        return entries
    remove_cnt = len(entries) - MAX_KNOWLEDGE_ITEMS
    for old in entries[:remove_cnt]:
        for key in ("crop_file", "frame_file", "meta_file"):
            rel = old.get(key)
            if rel:
                target = os.path.join(KNOWLEDGE_DIR, str(rel))
                try:
                    if os.path.exists(target):
                        os.remove(target)
                except OSError:
                    pass
    return entries[remove_cnt:]


def capture_learned_knowledge(
    frame_bgr: Any,
    label: str,
    kind: str = "building",
    note: str = "",
    source: str = "bot",
    tap_point: tuple[int, int] | None = None,
    ocr_items: list[tuple[str, str, int, int]] | None = None,
    vision_model: str = "moondream",
    use_vision: bool = True,
) -> dict[str, Any] | None:
    """
    Captures & crops a photo when the agent learns something new, enriches it with
    optional Ollama Vision knowledge, and stores crop + frame + metadata on device.
    """
    if frame_bgr is None or not str(label or "").strip():
        return None
    clean_label = str(label).strip()[:64]
    clean_note = str(note or "").strip()[:140]
    now = time.time()

    with _INDEX_LOCK:
        existing = load_knowledge_index()
        # Deduplicate rapid repeats for identical (label, note) within 60s
        for prev in reversed(existing[-15:]):
            if (
                str(prev.get("name", "")).lower() == clean_label.lower()
                and str(prev.get("note", "")).lower() == clean_note.lower()
                and (now - float(prev.get("ts", 0.0))) < 60.0
            ):
                return prev

    vision_info = (
        ask_ollama_knowledge_crop(
            frame_bgr, label=clean_label, kind=kind, note=clean_note, model=vision_model
        )
        if use_vision
        else None
    )
    ollama_box = vision_info.get("crop_box") if isinstance(vision_info, dict) else None
    summary = (
        vision_info.get("summary")
        if isinstance(vision_info, dict) and vision_info.get("summary")
        else f"{kind.title()} '{clean_label}': {clean_note or 'learned event'}"
    )

    x1, y1, x2, y2 = compute_crop_box(
        frame_bgr.shape,
        tap_point=tap_point,
        ocr_items=ocr_items,
        label=clean_label,
        ollama_box=ollama_box,
    )
    crop_img = frame_bgr[y1:y2, x1:x2]
    if crop_img is None or crop_img.size == 0:
        return None

    _ensure_dirs()
    stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime(now))
    slug = _slugify(clean_label)
    item_id = f"{slug}_{stamp}_{int((now % 1) * 1000):03d}"

    crop_rel = f"crops/{item_id}.png"
    frame_rel = f"frames/{item_id}.jpg"
    meta_rel = f"crops/{item_id}.json"

    crop_abs = os.path.join(KNOWLEDGE_DIR, crop_rel)
    frame_abs = os.path.join(KNOWLEDGE_DIR, frame_rel)
    meta_abs = os.path.join(KNOWLEDGE_DIR, meta_rel)

    cv2.imwrite(crop_abs, crop_img)
    annotated = frame_bgr.copy()
    cv2.rectangle(annotated, (x1, y1), (x2, y2), (34, 197, 94), 3)
    cv2.putText(
        annotated,
        f"{clean_label} ({kind})",
        (max(8, x1), max(24, y1 - 10)),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.7,
        (34, 197, 94),
        2,
        cv2.LINE_AA,
    )
    resized_frame = cv2.resize(annotated, (960, 540))
    cv2.imwrite(frame_abs, resized_frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85])

    entry: dict[str, Any] = {
        "id": item_id,
        "name": clean_label,
        "kind": str(kind or "building"),
        "note": clean_note,
        "source": str(source or "bot"),
        "vision_summary": summary,
        "crop_box": [int(x1), int(y1), int(x2), int(y2)],
        "crop_file": crop_rel,
        "frame_file": frame_rel,
        "meta_file": meta_rel,
        "ts": now,
    }
    with open(meta_abs, "w", encoding="utf-8") as f:
        json.dump(entry, f, indent=2)

    with _INDEX_LOCK:
        entries = load_knowledge_index()
        entries.append(entry)
        entries = _prune_old_entries(entries)
        _save_knowledge_index(entries)

    _logger.info(f"[KNOWLEDGE] Saved crop {crop_rel} ({summary})")
    return entry


def capture_learned_knowledge_async(*args: Any, **kwargs: Any) -> None:
    """Runs capture_learned_knowledge on a daemon thread so bot/learner loops stay fast."""
    frame = args[0] if args else kwargs.get("frame_bgr")
    frame_copy = frame.copy() if frame is not None and hasattr(frame, "copy") else frame
    new_args = (frame_copy, *args[1:]) if args else args
    if not args and "frame_bgr" in kwargs:
        kwargs = dict(kwargs)
        kwargs["frame_bgr"] = frame_copy

    def worker() -> None:
        try:
            capture_learned_knowledge(*new_args, **kwargs)
        except Exception:
            pass

    threading.Thread(target=worker, daemon=True).start()


def read_knowledge_prefs() -> dict[str, bool]:
    """Reads local knowledge capture preference from launcher_config.json."""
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
