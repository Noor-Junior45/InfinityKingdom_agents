# Project Context & Engineering Rules: IK-Agent

## System Architecture
- **Target**: Infinity Kingdom (`com.gtarcade.ioe.global`) on BlueStacks (`1920x1080` Landscape, fixed DPI, ADB `127.0.0.1:5555` via daemon port `5037`).
- **Core Files**:
  - `app.py`: 1-click Tkinter desktop Control Panel (`IK-Agent.exe` entry point when frozen via `IK-Agent.spec`) hosting Live Logs, Progress Log, ADB controls, and on-demand Ollama Vision model downloader.
  - `preview.html` + `preview_server.mjs`: Interactive web preview mirroring `app.py` 1:1 on port `3000`. Keep all UI changes synchronized between `app.py` and `preview.html`.
  - `bot.py`: Main autonomous loop (OpenCV template matching + RapidOCR + RL priority scoring + live game timer capture).
  - `teach_agent.py`: Silent background ADB `getevent -l` touch-stream learner (`pythonw.exe` via `start_auto_learner.vbs`, single-instance guarded via `psutil.pid_exists` + `teach_agent.pid`).
  - `brain_lock.py`: Cross-process atomic file lock (`PID:timestamp` in `agent_brain.json.lock`), delta-based read-modify-write merging, score clamping `[-5.0, 10.0]`, live timer tracking (`active_timers`), zero-duplicate learned event merging (`learned_events`), and `difflib` normalization (`0.85` cutoff for `< 6` chars, `0.75` otherwise).
  - `agent_brain.default.json`: Clean default schema & weights (tracked in Git).
  - `agent_brain.json`: Live runtime state (gitignored).
  - `docs/PROGRESS_LOG_SPEC.md`: Detailed architectural specification for the Progress Log data flow, fixed row numbering, live timers, and anti-duplicate naming rules.

## Non-Negotiable Code Rules
1. **Whitelist & Clamping**: Never allow arbitrary OCR strings into `building_scores`, `prerequisites`, or `task_scores`. Only `BUILDING_WHITELIST` (15 buildings) and `TASK_WHITELIST` (7 tasks) are valid, and all scores must stay clamped in `[-5.0, 10.0]`.
2. **Blocked != Bad**: When `Upgrade Condition` popup appears, apply a 30-minute cooldown (`cooldowns[building]`) and boost missing prerequisites (`+2.5`, max once per cycle)—do NOT subtract points. Only penalize `-1.5` when a tap produces no popup and no verified upgrade.
3. **No Stale Coordinates**: Inside `check_buildings()`, always re-capture the screen, re-run OCR, and recompute button coordinates after every tap.
4. **One Capture Per State**: Capture screenshot + OCR once per UI state and pass them down to `find_and_tap` / `tap_text_ocr` / `find_all_matches`.
5. **Atomic Delta Saves**: Never overwrite `agent_brain.json` with a stale full dict; always merge deltas through `brain_lock.save_brain(...)`. Never directly `open()` or `json.dump()` `agent_brain.json` inside `app.py`—always read/write via `brain_lock`.
6. **Log Diagnostics**: When debugging runtime behavior, always inspect `ik_agent.log` and `teach_agent.log` alongside `agent_brain.json`.

## Progress Log Architecture & UI Rules (Do Not Regress)
See `docs/PROGRESS_LOG_SPEC.md` for full schema & examples. Every agent modifying this codebase MUST preserve these invariants:
1. **Tab Name & Single Merged Table**: The second sliding view is named **`Progress Log`** (never "Priority Viewer"). Buildings and tasks are merged into ONE table under columns `#`, `Building / Task`, `Timer`, `Progress`, `Status / Cooldown`. Do NOT re-add `Buildings`/`Tasks` sub-tabs, a search bar, or a sort button.
2. **Default Active-First Sorting & Dynamic Top Numbering (`#1`, `#2`, `#3`...)**: Currently active/upgrading buildings AND active tasks float to the top of the merged table (soonest remaining time first, tie-broken by canonical order), followed by remaining idle/cooldown/blocked buildings (`BUILDING_FIXED_ORDER`: Castle → Iron Mine) and tasks (`TASK_FIXED_ORDER`: Alliance Help → Gnome Hunting). Row numbers ALWAYS re-number sequentially from the top (`#1`, `#2`, `#3`... up to `#22`, then `#23+` for learned items), so even an active task (like `Train Troops`) is assigned `#1` when it is at the top.
3. **Live OCR Timer & Green Progress Line Rule**: `bot.py` MUST ONLY capture active upgrading/training/researching countdowns displayed over Infinity Kingdom's **green progress bar ("green line")** (or a `Speed Up`/`Free`/`Help` row with no `Upgrade`/`Train`/`Research` button) via `has_green_progress_bar`, `extract_row_timers`, and `extract_active_screen_timers`. NEVER record static upgrade/research duration costs next to blue `Upgrade`/`Train`/`Research` buttons (e.g., idle Castle cost duration). When a building is observed idle without a green bar, explicitly clear any stale timer (`{building: 0}`) via `brain_lock.save_brain(active_timers_update=...)`. `brain_lock.py` preserves original `started_at` and max `duration` so speedups advance the progress bar (`%`) accurately and show finish time (`Upgrading · Done HH:MM` / `Active · Done HH:MM`) even when the game window is closed.
4. **Zero-Duplicate Learned Rows (`#23+`)**:
   - Newly learned items (`learned_events`) append seamlessly right after `#22` with sequential numbering (`#23`, `#24`, `#25`...). Do NOT add a `Recently Learned` divider row and do NOT put `NEW` in the `#` column.
   - Display the `NEW` badge immediately after the item name (between the name and the `Timer` column).
   - **Never duplicate any building or task name**:
     - Distinct secondary Infinity Kingdom buildings in `EXTRA_LEARNED_BUILDINGS` (e.g., `Gate Wall`, `Tower of Knowledge`, `Hall of Immortals`) keep their real name in `learned_events` without ever leaking into `building_scores`.
     - If a learned entry shares a name with an existing row (`#1`–`#22` or an earlier learned row), automatically disambiguate with `-2`, `-3`, ... (`Wall-2`, `Wall-3`, `Academy-2`, `Cavalry Barracks-2`) via `brain_lock.assign_unique_learned_name` and `app.assign_unique_display_name` (and `assignUniqueName` in `preview.html`).
     - Identical repeated `(base_name, note)` events update their timestamp in place instead of creating duplicate entries.
5. **Control Panel Layout Contract**:
   - **Header**: Custom IK logo + `Infinity Kingdom Agent` + status badge (`READY` green, `FARMING ACTIVE` green, `OFFLINE` in red text when stopped—never `STOPPED`).
   - **Settings Row**: Left side `Ollama Vision Eyes:` label (no checkbox) + on-demand model selector & download button; right side `ADB Port:` input directly beside `Connect BlueStacks ADB`.
   - **Action Row**: `Start Bot`, `Stop Bot`, `Start Learner` (left); `Reset Brain` (right).
   - **Live Logs Panel**: Compact crimson ghost `Clear Logs` button on the left side of the Live Logs footer (without increasing footer height), swipe tip on the right, and no `Watching ik_agent.log` status text.