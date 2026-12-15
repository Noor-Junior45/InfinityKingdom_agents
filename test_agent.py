import argparse
import json
import os
import re
import sys
import time
import unittest
from typing import Any

try:
    import cv2
except ImportError:  # pragma: no cover - optional in minimal test envs
    cv2 = None  # type: ignore[assignment]

try:
    import numpy as np
except ImportError:  # pragma: no cover - optional in minimal test envs
    np = None  # type: ignore[assignment]

from brain_lock import (
    BUILDING_WHITELIST,
    TASK_WHITELIST,
    get_bundle_dir,
    get_data_dir,
    load_brain,
)


def audit_templates(bundle_dir: str | None = None, bot_script: str | None = None) -> dict[str, Any]:
    """Audits all templates/*.png for readability, 1920x1080 bounds, and bot.py references."""
    b_dir = bundle_dir or get_bundle_dir()
    tpl_dir = os.path.join(b_dir, "templates")
    b_script = bot_script or os.path.join(b_dir, "bot.py")

    if not os.path.isdir(tpl_dir):
        return {
            "ok": False,
            "total": 0,
            "oversized": [],
            "unreadable": [],
            "missing_refs": ["templates/ directory missing"],
        }

    oversized: list[str] = []
    unreadable: list[str] = []
    pngs = sorted(f for f in os.listdir(tpl_dir) if f.lower().endswith(".png"))
    for fname in pngs:
        fpath = os.path.join(tpl_dir, fname)
        img = cv2.imread(fpath, cv2.IMREAD_COLOR)
        if img is None:
            unreadable.append(fname)
            continue
        h, w = img.shape[:2]
        if w > 1920 or h > 1080:
            oversized.append(f"{fname} ({w}x{h})")

    missing_refs: list[str] = []
    if os.path.exists(b_script):
        with open(b_script, "r", encoding="utf-8") as f:
            src = f.read()
        refs = sorted(set(re.findall(r"templates/[a-zA-Z0-9_]+\.png", src)))
        for ref in refs:
            if not os.path.exists(os.path.join(b_dir, ref)):
                missing_refs.append(ref)

    ok = not unreadable and not missing_refs and not oversized
    return {
        "ok": ok,
        "total": len(pngs),
        "oversized": oversized,
        "unreadable": unreadable,
        "missing_refs": missing_refs,
    }


def audit_brain_integrity() -> dict[str, Any]:
    """Loads agent_brain.json via brain_lock and validates whitelists + [-5.0, 10.0] bounds."""
    try:
        brain = load_brain()
    except Exception as exc:
        return {"ok": False, "error": str(exc), "issues": [f"load_brain failed: {exc}"]}

    issues: list[str] = []
    b_scores = brain.get("building_scores", {})
    t_scores = brain.get("task_scores", {})
    for k, v in b_scores.items():
        if k not in BUILDING_WHITELIST:
            issues.append(f"Invalid building key: {k}")
        if not (-5.0 <= float(v) <= 10.0):
            issues.append(f"Out-of-range building score {k}={v}")
    for k, v in t_scores.items():
        if k not in TASK_WHITELIST:
            issues.append(f"Invalid task key: {k}")
        if not (-5.0 <= float(v) <= 10.0):
            issues.append(f"Out-of-range task score {k}={v}")

    return {
        "ok": len(issues) == 0,
        "issues": issues,
        "buildings": len(b_scores),
        "tasks": len(t_scores),
        "active_timers": len(brain.get("active_timers", {})),
        "learned_events": len(brain.get("learned_events", [])),
        "vision_memory": len(brain.get("vision_memory", {})),
        "cycles": int((brain.get("stats") or {}).get("cycles", 0)),
    }


def run_live_screen_probe(
    adb_port: str = "5555",
    save_overlay: bool = True,
    vision_model: str = "moondream",
    test_vision: bool = False,
    device: Any = None,
    ocr: Any = None,
    out_dir: str | None = None,
) -> dict[str, Any]:
    """
    Read-only live BlueStacks probe (ZERO taps, ZERO brain writes).
    Scores all templates, runs RapidOCR, detects green-bar timers, and saves an annotated PNG.
    """
    import bot
    from brain_lock import normalize_building_name, normalize_task_name

    dev = device
    if dev is None:
        from ppadb.client import Client as AdbClient

        client = AdbClient(host="127.0.0.1", port=5037)
        devices = client.devices()
        if not devices:
            return {"ok": False, "connected": False, "error": f"No ADB device connected (port {adb_port})."}
        dev = devices[0]

    wm_out = dev.shell("wm size")
    m = re.search(r"(\d+)x(\d+)", wm_out or "")
    res_tuple = (int(m.group(1)), int(m.group(2))) if m else None
    focus_out = (dev.shell("dumpsys window | grep mCurrentFocus") or "").strip()
    in_foreground = bot.GAME_PACKAGE in focus_out

    raw_png = dev.screencap()
    img_array = np.frombuffer(raw_png, np.uint8)
    screen = cv2.imdecode(img_array, cv2.IMREAD_COLOR)
    if screen is None:
        return {"ok": False, "connected": True, "error": "Failed to decode screencap PNG."}

    sh, sw = screen.shape[:2]
    ocr_engine = ocr
    if ocr_engine is None:
        from rapidocr_onnxruntime import RapidOCR

        ocr_engine = RapidOCR()

    t0 = time.perf_counter()
    raw_ocr, _ = ocr_engine(screen)
    ocr_ms = round((time.perf_counter() - t0) * 1000.0, 1)

    ocr_items: list[tuple[str, str, int, int]] = []
    if raw_ocr:
        for box, text, conf in raw_ocr:
            raw = str(text).strip()
            is_timer = bool(re.search(r"\d{1,2}:\d{2}", raw))
            if float(conf) >= (0.42 if is_timer else 0.65):
                cx = int(sum(pt[0] for pt in box) / 4)
                cy = int(sum(pt[1] for pt in box) / 4)
                clean = re.sub(r"[\d:]+", "", raw).strip()
                ocr_items.append((clean, raw, cx, cy))

    agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
    agent.screen_w = sw
    agent.screen_h = sh
    agent.template_cache = {}
    agent.vision_model = vision_model
    agent.use_vision = bool(test_vision)

    top_templates = agent.get_top_template_matches(screen, top_n=8)
    matched_templates = [item for item in top_templates if item[1] >= 0.82]

    detected_buildings = sorted(
        {b for cl, _, _, _ in ocr_items if (b := normalize_building_name(cl))}
    )
    detected_tasks = sorted(
        {t for cl, _, _, _ in ocr_items if (t := normalize_task_name(cl))}
    )
    green_timers = agent.extract_active_screen_timers(screen, ocr_items)

    vision_probe = None
    if test_vision:
        vision_probe = agent.ask_ollama_vision(
            screen, "Identify the current Infinity Kingdom screen and any close or action button."
        )

    overlay_path = None
    if save_overlay:
        target_dir = out_dir or os.path.join(get_data_dir(), "debug_captures")
        os.makedirs(target_dir, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        overlay_path = os.path.join(target_dir, f"tester_{stamp}.png")
        json_path = os.path.join(target_dir, f"tester_{stamp}.json")

        annotated = screen.copy()
        for _, raw, cx, cy in ocr_items[:70]:
            cv2.circle(annotated, (cx, cy), 4, (0, 220, 90), -1)
            cv2.putText(
                annotated,
                raw[:26],
                (max(4, cx - 35), max(16, cy - 8)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.45,
                (0, 255, 120),
                1,
                cv2.LINE_AA,
            )
        for fname, conf, tx, ty in matched_templates:
            cv2.drawMarker(annotated, (tx, ty), (255, 180, 0), cv2.MARKER_DIAMOND, 24, 2)
            cv2.putText(
                annotated,
                f"{fname} {conf:.2f}",
                (max(4, tx - 45), min(sh - 8, ty + 24)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.5,
                (255, 200, 40),
                1,
                cv2.LINE_AA,
            )
        cv2.imwrite(overlay_path, annotated)
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "timestamp": stamp,
                    "resolution": [sw, sh],
                    "wm_size": list(res_tuple) if res_tuple else None,
                    "in_foreground": in_foreground,
                    "ocr_ms": ocr_ms,
                    "ocr_count": len(ocr_items),
                    "matched_templates": [
                        {"name": n, "conf": c, "x": x, "y": y} for n, c, x, y in matched_templates
                    ],
                    "top_templates": [
                        {"name": n, "conf": c, "x": x, "y": y} for n, c, x, y in top_templates
                    ],
                    "detected_buildings": detected_buildings,
                    "detected_tasks": detected_tasks,
                    "green_timers_sec": green_timers,
                    "vision_probe": vision_probe,
                },
                f,
                indent=2,
            )

    return {
        "ok": (res_tuple in (None, (1920, 1080))) and sw == 1920 and sh == 1080,
        "connected": True,
        "serial": getattr(dev, "serial", "unknown"),
        "resolution": (sw, sh),
        "wm_size": res_tuple,
        "in_foreground": in_foreground,
        "ocr_ms": ocr_ms,
        "ocr_count": len(ocr_items),
        "matched_templates": matched_templates,
        "top_templates": top_templates,
        "detected_buildings": detected_buildings,
        "detected_tasks": detected_tasks,
        "green_timers_sec": green_timers,
        "vision_probe": vision_probe,
        "overlay_path": overlay_path,
    }


def run_unit_suite() -> dict[str, Any]:
    """Runs test_app.py unittest suite programmatically."""
    b_dir = get_bundle_dir()
    if not os.path.exists(os.path.join(b_dir, "test_app.py")):
        return {"ok": True, "skipped": True, "run": 0, "failures": 0, "errors": 0}
    suite = unittest.defaultTestLoader.discover(b_dir, pattern="test_app.py")
    with open(os.devnull, "w", encoding="utf-8") as devnull:
        runner = unittest.TextTestRunner(stream=devnull, verbosity=0)
        t0 = time.perf_counter()
        result = runner.run(suite)
        elapsed = round(time.perf_counter() - t0, 2)
    return {
        "ok": result.wasSuccessful(),
        "skipped": False,
        "run": result.testsRun,
        "failures": len(result.failures),
        "errors": len(result.errors),
        "elapsed_s": elapsed,
    }


def run_test_agent(
    mode: str = "auto",
    adb_port: str = "5555",
    vision_model: str = "moondream",
    test_vision: bool = False,
    include_unit: bool = False,
) -> dict[str, Any]:
    """Executes IK-Agent Test Agent checks and returns structured PASS/WARN/FAIL lines."""
    lines: list[str] = []
    passed = True

    tpl = audit_templates()
    tpl_tag = "PASS" if tpl["ok"] else "WARN"
    lines.append(
        f"[TESTER] Templates ({tpl_tag}): {tpl['total']} PNGs"
        + (f" | Oversized: {', '.join(tpl['oversized'])}" if tpl["oversized"] else "")
        + (f" | Missing refs: {', '.join(tpl['missing_refs'])}" if tpl["missing_refs"] else "")
        + (f" | Unreadable: {', '.join(tpl['unreadable'])}" if tpl["unreadable"] else "")
    )
    if tpl["missing_refs"] or tpl["unreadable"]:
        passed = False

    brain_res = audit_brain_integrity()
    if brain_res["ok"]:
        lines.append(
            f"[TESTER] Brain (PASS): {brain_res['buildings']} buildings, {brain_res['tasks']} tasks, "
            f"{brain_res['active_timers']} timers, {brain_res['learned_events']} learned, cycles={brain_res['cycles']}"
        )
    else:
        passed = False
        lines.append(f"[TESTER] Brain (FAIL): {'; '.join(brain_res['issues'])}")

    try:
        from knowledge_capture import get_knowledge_stats

        k_stats = get_knowledge_stats()
        lines.append(
            f"[TESTER] Knowledge (PASS): {k_stats['total']} local crop(s) stored"
        )
    except Exception as exc:
        lines.append(f"[TESTER] Knowledge (WARN): {exc}")

    unit_res = None
    if include_unit:
        unit_res = run_unit_suite()
        if unit_res.get("skipped"):
            lines.append("[TESTER] Unit Suite (SKIP): test_app.py not present in bundle.")
        elif unit_res["ok"]:
            lines.append(
                f"[TESTER] Unit Suite (PASS): {unit_res['run']} tests in {unit_res['elapsed_s']}s"
            )
        else:
            passed = False
            lines.append(
                f"[TESTER] Unit Suite (FAIL): run={unit_res['run']}, "
                f"failures={unit_res['failures']}, errors={unit_res['errors']}"
            )

    live_res = None
    if mode in ("auto", "live"):
        live_res = run_live_screen_probe(
            adb_port=adb_port,
            save_overlay=True,
            vision_model=vision_model,
            test_vision=test_vision,
        )
        if not live_res.get("connected"):
            if mode == "live":
                passed = False
            lines.append(f"[TESTER] Live Probe (SKIP): {live_res.get('error')}")
        elif live_res.get("error"):
            passed = False
            lines.append(f"[TESTER] Live Probe (FAIL): {live_res['error']}")
        else:
            matched_str = ", ".join(f"{n}={c:.2f}" for n, c, _, _ in live_res["matched_templates"][:5]) or "none"
            top_str = ", ".join(f"{n}={c:.2f}" for n, c, _, _ in live_res["top_templates"][:3]) or "none"
            lines.append(
                f"[TESTER] Live Probe ({'PASS' if live_res['ok'] else 'WARN'}): "
                f"{live_res['serial']} {live_res['resolution'][0]}x{live_res['resolution'][1]} | "
                f"FG={live_res['in_foreground']} | OCR={live_res['ocr_count']} items ({live_res['ocr_ms']}ms)"
            )
            lines.append(
                f"[TESTER] Live Match: matched=[{matched_str}] | top=[{top_str}] | "
                f"buildings={live_res['detected_buildings']} | timers={live_res['green_timers_sec']}"
            )
            if live_res.get("overlay_path"):
                lines.append(f"[TESTER] Overlay saved: {os.path.basename(live_res['overlay_path'])}")
            if not live_res["ok"]:
                passed = False

    lines.append(f"[TESTER] Summary: {'ALL CHECKS PASSED' if passed else 'ISSUES DETECTED'}")
    return {
        "passed": passed,
        "lines": lines,
        "templates": tpl,
        "brain": brain_res,
        "unit": unit_res,
        "live": live_res,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="IK-Agent Non-Destructive Test Agent")
    parser.add_argument(
        "--mode",
        choices=("auto", "dry", "live"),
        default="auto",
        help="auto (dry + live if ADB connected), dry (offline checks only), live (require BlueStacks ADB).",
    )
    parser.add_argument("--port", default="5555", help="BlueStacks ADB port (default: 5555).")
    parser.add_argument("--vision-model", default="moondream", help="Ollama Vision model for optional probe.")
    parser.add_argument("--test-vision", action="store_true", help="Also send 1 read-only query to Ollama Vision.")
    parser.add_argument("--suite", action="store_true", help="Also run test_app.py unit tests.")
    args = parser.parse_args()

    report = run_test_agent(
        mode=args.mode,
        adb_port=args.port,
        vision_model=args.vision_model,
        test_vision=args.test_vision,
        include_unit=args.suite,
    )
    for ln in report["lines"]:
        print(ln)
    sys.exit(0 if report["passed"] else 1)
