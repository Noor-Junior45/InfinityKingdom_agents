import argparse
import base64
import json
import os
import re
import urllib.request
import cv2

from brain_lock import (
    BRAIN_FILE,
    BUILDING_WHITELIST,
    EXTRA_LEARNED_BUILDINGS,
    TASK_WHITELIST,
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

OLLAMA_URL = "http://127.0.0.1:11434/api/generate"


def ask_ollama_vision(frame_bgr, model: str) -> dict | None:
    """Sends a resized frame to local Ollama Vision and parses structured JSON."""
    # Resize to 960x540 so local inference stays fast (~1-2 seconds)
    small = cv2.resize(frame_bgr, (960, 540))
    ok, buf = cv2.imencode(".jpg", small, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
    if not ok:
        return None

    img_b64 = base64.b64encode(buf).decode("utf-8")
    prompt = (
        "You are watching a gameplay frame from the mobile strategy game Infinity Kingdom. "
        "Identify if the player is actively upgrading a building or performing a task. "
        f"Valid buildings: {', '.join(BUILDING_WHITELIST + EXTRA_LEARNED_BUILDINGS)}. "
        f"Valid tasks: {', '.join(TASK_WHITELIST)}. "
        'Respond ONLY with raw JSON: {"building": "<name or null>", "task": "<name or null>", "reason": "<short note>"}'
    )

    payload = json.dumps({
        "model": model,
        "prompt": prompt,
        "images": [img_b64],
        "stream": False,
        "format": "json",
    }).encode("utf-8")

    req = urllib.request.Request(OLLAMA_URL, data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            raw_reply = body.get("response", "{}")
            match = re.search(r"\{.*\}", raw_reply, re.DOTALL)
            return json.loads(match.group(0)) if match else None
    except Exception as e:
        print(f"[Ollama Error] {e}")
        return None


def apply_video_insight(insight: dict | None) -> tuple[str | None, str | None, dict | None]:
    """Applies a structured video insight to agent_brain.json (scores + Progress Log learned_events)."""
    if not isinstance(insight, dict):
        return None, None, None

    b_raw = insight.get("building")
    t_raw = insight.get("task")

    extra_b = normalize_extra_building_name(str(b_raw)) if b_raw else None
    core_b = None if extra_b else (normalize_building_name(str(b_raw)) if b_raw else None)
    b_name = extra_b or core_b
    t_norm = normalize_task_name(str(t_raw)) if t_raw else None

    if not b_name and not t_norm:
        return None, None, None

    learned_events: list[dict[str, object]] = []
    if b_name:
        note = "Learned from video (+1.5)" if core_b else "New building from video"
        learned_events.append({"name": b_name, "kind": "building", "note": note})
    if t_norm:
        learned_events.append({"name": t_norm, "kind": "task", "note": "Learned from video (+1.0)"})

    updated = save_brain(
        building_deltas={core_b: 1.5} if core_b else None,
        task_deltas={t_norm: 1.0} if t_norm else None,
        learned_events_append=learned_events,
    )
    return b_name, t_norm, updated


def learn_from_video(video_path: str, model: str = "moondream", sample_seconds: float = 3.0) -> None:
    get_data_dir()
    load_brain()  # Ensure agent_brain.json is initialized before applying video insights
    resolved_video = os.path.abspath(video_path) if not os.path.isabs(video_path) else video_path
    cap = cv2.VideoCapture(resolved_video)
    if not cap.isOpened():
        print(f"Could not open video: {video_path}")
        return

    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    frame_step = max(1, int(fps * sample_seconds))
    frame_idx = 0
    prev_gray = None
    learned_count = 0

    print(f"Watching '{video_path}' with Ollama ({model})...")

    while True:
        ret, frame = cap.read()
        if not ret:
            break

        if frame_idx % frame_step == 0:
            gray = cv2.cvtColor(cv2.resize(frame, (320, 180)), cv2.COLOR_BGR2GRAY)
            # Skip static/unchanged frames to save CPU/GPU time
            if prev_gray is not None:
                diff = cv2.absdiff(prev_gray, gray).mean()
                if diff < 4.0:
                    frame_idx += 1
                    continue
            prev_gray = gray

            insight = ask_ollama_vision(frame, model)
            b_norm, t_norm, _ = apply_video_insight(insight)
            if b_norm or t_norm:
                learned_count += 1
                kc_prefs = read_github_sync_prefs()
                if kc_prefs.get("knowledge_capture", False):
                    capture_learned_knowledge_async(
                        frame,
                        label=b_norm or t_norm,
                        kind="building" if b_norm else "task",
                        note=str((insight or {}).get("reason") or "Learned from video"),
                        source="learn_from_video",
                        vision_model=model,
                        use_vision=True,
                        auto_sync=kc_prefs.get("enabled", False),
                    )
                print(
                    f"[Frame {frame_idx}] Learned -> Building: {b_norm}, Task: {t_norm} "
                    f"({(insight or {}).get('reason', '')})"
                )

        frame_idx += 1

    cap.release()
    print(f"Finished watching video! Applied {learned_count} learned updates to {BRAIN_FILE}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Teach IK-Agent from gameplay video using Ollama Vision")
    parser.add_argument("video", help="Path to gameplay recording (.mp4 / .mkv)")
    parser.add_argument("--model", default="moondream", help="Ollama vision model name (e.g., moondream, qwen2.5vl:3b)")
    parser.add_argument("--interval", type=float, default=3.0, help="Seconds between analyzed frames")
    args = parser.parse_args()

    learn_from_video(args.video, model=args.model, sample_seconds=args.interval)