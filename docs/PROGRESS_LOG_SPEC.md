# Progress Log Architecture & Specification (`IK-Agent`)

This document explains the **Progress Log** concept, data flow, and code invariants so both human developers and AI coding agents (such as Antigravity) understand how live game progress tracking and self-learning work end-to-end.

---

## 1. Core Idea

A player running `IK-Agent` in the background should be able to glance at the **Progress Log** tab—without opening BlueStacks—and immediately know:
1. **What is currently running** in their city (building upgrades, troop training, Academy research), with a live ticking countdown **Timer**, a visual **Progress** bar (`%`), and finish clock time (`Done HH:MM`).
2. **Which buildings are on cooldown or blocked by prerequisites** (`Cooldown 24m 40s`, `Needs Wall`).
3. **What new patterns or buildings the agent learned** from bot runs or manual gameplay (`teach_agent.py`), appended at the bottom with a `NEW` tag and **guaranteed unique names** so neither the player nor the agent ever gets confused by duplicates.

---

## 2. Active-First Default Sorting & Dynamic Top Numbering (`#1`, `#2`, `#3`... + `#23+`)

The **Progress Log** merges buildings, tasks, and learned events into **one unified table** with 5 columns:

| Column | Purpose |
| :--- | :--- |
| **`#`** | Dynamic sequential row number starting at `#1`, `#2`, `#3`... from the top based on current order (`#1`–`#22` buildings/tasks, `#23+` learned entries). Never put `NEW` in this column. |
| **`Building / Task`** | Canonical name for buildings and tasks. For `#23+`, displays the unique name followed immediately by the **`NEW`** badge (between the name and `Timer`). |
| **`Timer`** | Live ticking countdown (`01:01:25`, `13m 55s`, `1d 01:00`) for active items, `—` when idle, or `HH:MM` learned timestamp for `#23+`. |
| **`Progress`** | Live completion bar + `%` (`███████░░░ 77%` in Tkinter / sky-blue fill bar in web preview) for active timers, `—` when idle, or `Learned` pill for `#23+`. |
| **`Status / Cooldown`** | `Upgrading · Done HH:MM`, `Active · Done HH:MM`, `Cooldown MMm SSs`, `Needs <Prereq>`, `Ready`, or the learned note (`Needed by Castle (+2.5)`). |

### Default Sorting & Dynamic Numbering Rules
- **Active items always float to the top**: Any currently upgrading building (e.g., `Academy`, `Spearmen Barracks`) OR active task (e.g., `Train Troops`, `Academy Research`) automatically moves to the top, ordered by shortest remaining timer first (tie-broken by canonical order).
- **Dynamic `#1, #2, #3...` numbering**: Numbers are NOT fixed to specific building IDs—whatever is currently active at the top (even a task!) gets `#1`, `#2`, `#3`, etc., and idle buildings (`Castle` → `Iron Mine`) + idle tasks (`Alliance Help` → `Gnome Hunting`) follow immediately after in their clean canonical order.
- There are intentionally **no** Buildings/Tasks sub-tabs, **no** search bar, **no** manual sort button, and **no** `Recently Learned` divider heading row.

---

## 3. End-to-End Data Flow

```text
BlueStacks Screenshot + RapidOCR
  ├── bot.py
  │     ├── has_green_progress_bar(screen, tx, ty) ──► verifies vivid green progress line (rejects blue Upgrade/Research cost durations)
  │     ├── extract_row_timers(screen, ocr, btns)  ──► active green-bar timers + clears stale idle building timers ({idle: 0})
  │     ├── extract_active_screen_timers(...)      ──► active-only Train Troops / Heal Wounded / Academy Research timers
  │     ├── check_buildings() verified             ──► learned_events_append=[{"name": b, "kind": "building", "note": "Upgrade verified (+1.5)"}]
  │     └── check_buildings() prereq popup         ──► learned_events_append=[{"name": p, "kind": "building", "note": "Needed by Castle (+2.5)"}]
  │
  └── teach_agent.py (manual player taps)
        ├── Whitelisted building upgrade   ──► building_deltas + learned_events_append
        ├── Distinct extra building tap    ──► learned_events_append ONLY (e.g. "Gate Wall"; never added to building_scores)
        └── Task tap                       ──► task_deltas + learned_events_append
                │
                ▼
         brain_lock.save_brain(...)  [Atomic PID lock + strict sanitization]
                │
                ▼
         agent_brain.json
           ├── active_timers: { "<Name>": { "started_at": ts, "ends_at": ts, "duration": sec } }
           └── learned_events: [ { "name": "<UniqueName>", "kind": "building|task", "note": "...", "ts": ts } ]
                │
                ▼
         app.py (build_progress_rows + build_learned_rows)  &  preview.html (renderPriorities)
```

---

## 4. Key Implementation Rules

### A. Green Progress Line Only & Speedup Preservation (`bot.py`, `brain_lock.py`)
- **Only Green Progress Line = Active Upgrade**: In Infinity Kingdom, idle buildings (like Castle) display their static upgrade cost duration next to a sky-blue `Upgrade` button, while **currently upgrading** buildings display their live countdown over a **vivid green progress line/bar** (with `Speed Up`/`Free`/`Help`).
  - `bot.py` (`has_green_progress_bar`, `extract_row_timers`, `extract_active_screen_timers`) checks the pixels behind/around every OCR timer for a horizontal green progress bar (handling both full green bars split by white digits and newly started left-aligned fills, while rejecting blue buttons, parchment backgrounds, and small icons).
  - `run_ocr()` accepts `conf >= 0.42` specifically for timer strings (`\d{1,2}:\d{2}`) so white countdown text over bright green bars is never dropped, while keeping `0.65` for all other text.
  - Any whitelisted building observed idle without a green bar is explicitly cleared (`{building: 0}`) in `active_timers_update` so stale or false timers disappear immediately.
- **Speedup Preservation (`brain_lock.py`)**: When `active_timers_update` updates an already-running timer with a shorter remaining time (e.g. player used a speedup or Alliance Help reduced the timer):
  - `started_at` is preserved from the existing entry.
  - `duration` is kept as `max(orig_duration, remaining, new_ends - started_at)`.
  - `ends_at` moves earlier to `now + remaining`, causing the progress bar `%` to jump forward smoothly rather than resetting to `0%`.
- Passing `rem <= 0` removes the finished or idle timer.

### B. Zero-Duplicate Learned Naming (`brain_lock.py`, `app.py`, `preview.html`)
No two rows anywhere in `agent_brain.json` (`#1`–`#22` + `learned_events`) or the rendered Progress Log may ever share the same name:
1. **Strict Whitelist Protection**: `building_scores`, `task_scores`, `prerequisites`, and `cooldowns` ONLY accept `BUILDING_WHITELIST` (15) and `TASK_WHITELIST` (7). Random OCR junk (e.g., `"Bogus Label"`, `"Temporary Builders Left"`) is always rejected everywhere.
2. **Distinct Secondary Buildings**: Known secondary Infinity Kingdom structures in `EXTRA_LEARNED_BUILDINGS` (`Gate Wall`, `Hall of Immortals`, `Tower of Knowledge`, `Alchemy Lab`, `Alliance Hall`, `Watchtower`, `Wishing Fountain`, `Merlin's Tower`, `Harbor`, `Market`, `Forge`, `Tavern`, `Arena`, `Mint`) are checked **before** `BUILDING_WHITELIST` in `normalize_learned_name()` so `"Gate Wall"` keeps its real name instead of collapsing into `"Wall"`, while never leaking into `building_scores`.
3. **Automatic `-2`, `-3` Disambiguation**: `assign_unique_learned_name()` (in `brain_lock.py`), `assign_unique_display_name()` (in `app.py`), and `assignUniqueName()` (in `preview.html`) seed `used_names` with all 22 core items. If a learned entry collides with an existing name (e.g. `"Wall"` already exists at `#2`), it is automatically numbered `"Wall-2"`, then `"Wall-3"`, etc.
4. **Identical Event Deduplication**: Repeated identical `(base_name, note)` events refresh the existing entry's `ts` in place instead of spamming duplicate rows across bot cycles.

---

## 5. Verification Tests

Run the automated test suite after any change to Progress Log logic:

```bash
python3 -m unittest test_app.py -v
```

Key tests verifying these invariants in `test_app.py`:
- `test_bot_green_bar_timer_detection_rejects_idle_castle_and_clears_stale`: Verifies green progress bar detection, rejection of idle Castle/Farm/Research cost durations, newly started left-fill green bar detection, and clearing stale Castle timers.
- `test_progress_rows_default_active_first_sorting_and_dynamic_numbering`: Verifies active buildings and active tasks float to `#1`, `#2`, `#3`... (soonest first) and return to canonical `#1 Castle`..`#16 Alliance Help` order when idle.
- `test_timer_formatting_progress_bar_and_learned_rows`: Verifies timer formatting, progress bars, `Wall-2` / `Gate Wall` / `Wall-3` / `Academy-2` / `Train Troops-2` unique naming, and identical-event collapsing.
- `test_brain_lock_active_timers_and_learned_events_whitelist_and_speedup`: Verifies OCR junk rejection, speedup preservation, `Gate Wall` isolation from `building_scores`, and zero-duplicate `learned_events` storage.
- `test_full_dashboard_lifecycle_stats_priorities_logs_and_controls`: Verifies `Progress Log` toggle label, absence of removed tabs/search/sort/checkbox widgets, active-first dynamic `#1`–`#22` ordering, `#23+` unique names with `NEW`, and `OFFLINE` red status badge when stopped.
