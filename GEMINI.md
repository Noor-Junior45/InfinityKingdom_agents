# Project Context & Engineering Rules: IK-Agent

## System Architecture
- **Target**: Infinity Kingdom (`com.gtarcade.ioe.global`) on BlueStacks (`1920x1080` Landscape, fixed DPI, ADB `127.0.0.1:5555` via daemon port `5037`).
- **Core Files**:
  - `bot.py`: Main autonomous loop (OpenCV template matching + RapidOCR + RL priority scoring).
  - `teach_agent.py`: Silent background ADB `getevent -l` touch-stream learner (`pythonw.exe` via `start_auto_learner.vbs`, single-instance guarded via `psutil.pid_exists` + `teach_agent.pid`).
  - `brain_lock.py`: Cross-process atomic file lock (`PID:timestamp` in `agent_brain.json.lock`), delta-based read-modify-write merging, score clamping `[-5.0, 10.0]`, and `difflib` normalization (`0.85` cutoff for `< 6` chars, `0.75` otherwise).
  - `agent_brain.default.json`: Clean default schema & weights (tracked in Git).
  - `agent_brain.json`: Live runtime state (gitignored).

## Non-Negotiable Code Rules
1. **Whitelist & Clamping**: Never allow arbitrary OCR strings into `building_scores`, `prerequisites`, or `task_scores`. Only `BUILDING_WHITELIST` (15 buildings) and `TASK_WHITELIST` (7 tasks) are valid, and all scores must stay clamped in `[-5.0, 10.0]`.
2. **Blocked != Bad**: When `Upgrade Condition` popup appears, apply a 30-minute cooldown (`cooldowns[building]`) and boost missing prerequisites (`+2.5`, max once per cycle)—do NOT subtract points. Only penalize `-1.5` when a tap produces no popup and no verified upgrade.
3. **No Stale Coordinates**: Inside `check_buildings()`, always re-capture the screen, re-run OCR, and recompute button coordinates after every tap.
4. **One Capture Per State**: Capture screenshot + OCR once per UI state and pass them down to `find_and_tap` / `tap_text_ocr` / `find_all_matches`.
5. **Atomic Delta Saves**: Never overwrite `agent_brain.json` with a stale full dict; always merge deltas through `brain_lock.save_brain(...)`.
6. **Log Diagnostics**: When debugging runtime behavior, always inspect `ik_agent.log` and `teach_agent.log` alongside `agent_brain.json`.