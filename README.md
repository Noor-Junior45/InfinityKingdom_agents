<div align="center">
  <img src="assets/ik_agent.png" alt="Infinity Kingdom Agent Logo" width="88" />
  <h1>Infinity Kingdom Agent (IK-Agent)</h1>
  <p><strong>v1.1.1 · 1-Click Autonomous Farming, Live Progress Tracker &amp; Self-Learning Bot for Infinity Kingdom on BlueStacks</strong></p>

  <p>
    <a href="https://github.com/Noor-Junior45/InfinityKingdom_agents/releases/latest/download/IK-Agent-Setup-x64.exe">
      <img src="https://img.shields.io/badge/⬇%20Download%20IK--Agent%20Setup%20(.exe)-Windows%2010%20%2F%2011%20(64--bit)-16A34A?style=for-the-badge&logo=windows" alt="Download IK-Agent for Windows" />
    </a>
    &nbsp;
    <a href="https://github.com/Noor-Junior45/InfinityKingdom_agents/archive/refs/heads/main.zip">
      <img src="https://img.shields.io/badge/⬇%20Download%20Option%20B%20(.zip)-Smart%20App%20Control%20Safe-2563EB?style=for-the-badge&logo=python&logoColor=white" alt="Download IK-Agent Option B ZIP" />
    </a>
  </p>
</div>

### What IK-Agent Does (In Plain English)

1. **`▶ Start Bot`** plays Infinity Kingdom on BlueStacks for you when you are away — upgrading buildings, training and healing troops, running Academy research, and farming on the World Map.
2. **Whenever you tap in the game**, the bot immediately steps aside so you have full control, watches what you tap to learn your priorities, and automatically starts playing again 60 seconds after you stop.
3. **`👁 Start Learner`** only watches your manual play and saves what it learns — without running the bot.
4. **`↺ Reset Brain`** automatically saves a full backup of your current brain first (`brain_versions/`), then resets your priorities to clean defaults.
5. **100% local and safe:** Everything stays on your PC. Nothing is ever uploaded anywhere, and nothing you teach the app is ever deleted automatically. *(Requires **Python 3.10–3.12** if running from source; the Windows `.exe` installer bundles Python automatically.)*

### Where Your Folders Live & How to Open Them

All saved files live in your IK-Agent data folder:
* **Installed Windows `.exe`:** `%APPDATA%\IK-Agent\` *(press `Win + R`, type `%APPDATA%\IK-Agent`, press Enter)*
* **Running from source code:** directly inside the `InfinityKingdom_agents` project folder

Inside that folder you will find:
* **`logs/`** — Plain-English daily diary (`YYYY-MM-DD.log`) and full technical log (`debug-YYYY-MM-DD.log`).
* **`photos/`** — Automatic local screenshots/crops saved on key learning and error events (`photos/YYYY-MM-DD/`).
* **`archive/`** — Automatic `.zip` bundles of logs and photos older than 7 days (`archive/YYYY-MM-DD.zip`).
* **`brain_versions/`** — Unlimited timestamped backups of `agent_brain.json` (including automatic `before-reset` backups).

**Open them anytime:**
* **In Notepad:** Right-click any `.log` or `.json` file inside `logs/` or `brain_versions/` → **Open with → Notepad** *(or press `Win + R` and run `notepad "%APPDATA%\IK-Agent\logs"`).*
* **In VS Code:** Open VS Code → **File → Open Folder…** → choose `%APPDATA%\IK-Agent` (or run `code "%APPDATA%\IK-Agent"` in a terminal) to browse `logs/`, `photos/`, `archive/`, and `brain_versions/` side by side.

---

## Table of Contents

1. [App UI Screenshots](#1-app-ui-screenshots)
2. [Every Button & Control Explained (With Photos)](#2-every-button--control-explained-with-photos)
3. [Easy Step-by-Step Setup Guide (Beginner Friendly)](#3-easy-step-by-step-setup-guide-beginner-friendly)
4. [How IK-Agent Works (Step-by-Step)](#4-how-ik-agent-works-step-by-step)
5. [Teaching the Bot Your Own Playstyle](#5-teaching-the-bot-your-own-playstyle)
6. [Ollama Setup & Hardware Table (8 GB / 16 GB / GPU)](#6-ollama-setup--hardware-table-8-gb--16-gb--gpu)
7. [Keyboard Shortcuts & Swipe Gestures](#7-keyboard-shortcuts--swipe-gestures)
8. [Manual Terminal Commands (Power Users & Developers)](#8-manual-terminal-commands-power-users--developers)
9. [Troubleshooting Common Issues](#9-troubleshooting-common-issues)
10. [Project Structure](#10-project-structure)
11. [Code Signing Policy, Local Data & License](#11-code-signing-policy-local-data--license)

---

## 1. App UI Screenshots

### Main Control Panel — Live Logs View
See real-time color-coded actions from the bot, ADB connection status, and background learner—all inside one compact dark-mode window.

![IK-Agent Control Panel — Live Logs View](docs/ui/dashboard_live_logs.png)

### Progress Log View — Live Timers, Progress Bars & Cooldowns
Swipe left or click **Progress Log** to see every active building upgrade, troop training queue, and Academy research timer floating right to the top (`#1`, `#2`, `#3`…) with live ticking countdowns, completion percentages, and finish clock times (`Done HH:MM`).

![IK-Agent Control Panel — Progress Log View](docs/ui/dashboard_progress_log.png)

### Progress Log — Newly Learned Items (`#23+`)
Scroll down past `#22` to see new buildings and patterns learned automatically by the bot or from your own taps—tagged with a green **`NEW`** badge and guaranteed unique names (such as `Gate Wall`, `Wall-2`, `Wall-3`) so nothing is ever duplicated.

![IK-Agent Control Panel — Learned Items in Progress Log](docs/ui/dashboard_progress_learned.png)

### On-Demand Ollama Vision Eyes Dropdown
Choose a local Vision-Language Model that fits your PC's RAM and pull it with a single click—no huge models are forced or pre-downloaded on install.

![IK-Agent Control Panel — Ollama Vision Eyes Dropdown](docs/ui/dashboard_vision_dropdown.png)

---

## 2. Every Button & Control Explained (With Photos)

### Top Header — Live Status Badges

The badge in the top-right corner always tells you what IK-Agent is doing right now:

| Badge Photo | Status | What It Means |
| :---: | :--- | :--- |
| ![READY status badge](docs/ui/badge_ready.png) | **READY** | Environment & dependencies are ready. You can click **Start Bot** or **Start Learner**. |
| ![FARMING ACTIVE status badge](docs/ui/badge_farming_active.png) | **FARMING ACTIVE** | The autonomous farming bot (`bot.py`) is actively running cycles on BlueStacks. |
| ![OFFLINE status badge](docs/ui/badge_offline.png) | **OFFLINE** | The farming bot has been stopped and is currently idle. |

---

### Settings Row — Vision AI & BlueStacks ADB

| Control Photo | Control Name | What It Does & When to Use It |
| :---: | :--- | :--- |
| ![Ollama Vision Eyes selector and download button](docs/ui/ctrl_vision_picker.png) | **Ollama Vision Eyes Picker & Download (`⬇`)** | Click the dropdown box to pick a local Vision AI model matching your PC's RAM (4GB to 32GB). Click the blue **Download (`⬇`)** icon on the right to pull that model via `ollama pull`. Once downloaded, the icon turns into a green checkmark (`✓`). Used only as an intelligent fallback if the bot gets stuck on an unfamiliar pop-up or event banner. |
| ![ADB Port input and Connect BlueStacks ADB button](docs/ui/ctrl_adb_connect.png) | **ADB Port & `Connect BlueStacks ADB`** | Enter the port shown in your BlueStacks **Settings → Advanced → Android Debug Bridge** (default is `5555`), then click **Connect BlueStacks ADB**. The app automatically locates `HD-Adb.exe` on Windows and connects to `127.0.0.1:<port>`. |

---

### Primary Action Row — Bot, Learner & Brain Controls

| Button Photo | Button Name | What It Does & When to Use It |
| :---: | :--- | :--- |
| ![Start Bot button](docs/ui/btn_start_bot.png) | **`▶ Start Bot`** | Starts the autonomous farming bot (`bot.py`) together with the Background Gameplay Learner (`teach_agent.py`). The bot plays automatically when you are idle, steps aside immediately whenever you tap in the game while learning from your taps, and resumes 60 seconds after you stop playing. |
| ![Stop Bot button](docs/ui/btn_stop_bot.png) | **`■ Stop Bot`** | Safely stops the running farming bot immediately (and stops the Learner if Start Bot started it) and switches the status badge to **`OFFLINE`**. |
| ![Start Learner button](docs/ui/btn_start_learner.png) | **`👁 Start Learner`** | Starts the silent Background Gameplay Learner (`teach_agent.py`) on its own without stopping the bot. While active, it listens to your manual taps in BlueStacks (`getevent -l`) and boosts the priority of whatever buildings (`+2.5`) and tasks (`+1.0`) you click—logging every learned item with `[LEARNED]`. |
| ![Stop Learner button](docs/ui/btn_stop_learner.png) | **`■ Stop Learner`** | Shown in red while the Background Gameplay Learner is running. Click it anytime to stop watching manual taps. |
| ![Reset Brain button](docs/ui/btn_reset_brain.png) | **`↺ Reset Brain`** | Automatically backs up your current brain into `brain_versions/` (`before-reset`) before resetting `agent_brain.json` back to factory defaults (`agent_brain.default.json`) and zeroing all lifetime counters. |

#### Reset Brain Confirmation Dialog
Clicking **`↺ Reset Brain`** always asks for confirmation first so you never lose learned priorities by accident:

![Reset Brain Confirmation Modal](docs/ui/modal_reset_brain.png)

---

### Live Stats Bar & Workspace Navigation Controls

| Control Photo | Control Name | What It Does & When to Use It |
| :---: | :--- | :--- |
| ![Live Stats Bar](docs/ui/ctrl_stats_refresh.png) | **Live Stats Strip** | Displays your lifetime counters (`Cycles`, `Upgrades`, `Troops`, `Research`, `Heals`, `Farmed`, `Gnomes`) alongside the last brain sync timestamp (`Synced HH:MM:SS`). |
| ![Refresh button](docs/ui/btn_refresh.png) | **`Refresh`** | Manually reloads the latest snapshot from `agent_brain.json` through the safe cross-process lock (`brain_lock.load_brain()`). Also triggered by **`Ctrl+R`** or **`F5`**. |
| ![Live Logs and Progress Log sliding toggle](docs/ui/ctrl_view_switcher.png) | **`Live Logs` ⟷ `Progress Log` Switcher** | Smoothly slides the main workspace between **Live Logs** (console output) and **Progress Log** (live timers, progress bars, cooldowns & learned rows). You can click either side, swipe horizontally across the panel, or press **`Alt+←`** / **`Alt+→`**. |
| ![Log level filter buttons and Auto-scroll checkbox](docs/ui/ctrl_log_filters.png) | **Log Filters (`All` / `Info` / `Warn` / `Err`) & `Auto-scroll`** | Visible on the **Live Logs** tab. Filter the console to show all lines, informational updates, warnings only, or errors only. Uncheck **Auto-scroll** whenever you want to scroll up and read older logs without jumping back to the bottom. |
| ![Clear Logs button](docs/ui/btn_clear_logs.png) | **`Clear Logs`** | Compact crimson button in the bottom-left footer of **Live Logs**. Clears the visible log console instantly without affecting saved brain data or stopping the bot. Also triggered by **`Ctrl+L`**. |

---

## 3. Easy Step-by-Step Setup Guide (Beginner Friendly)

Follow these 5 simple steps in order and you will be farming in under 3 minutes.

### Step 1: Configure BlueStacks (Required Once)

IK-Agent reads Infinity Kingdom at a fixed `1920 × 1080` layout so template matching and OCR stay fast and accurate.

1. **Set Resolution & DPI**:
   * Open BlueStacks **Settings → Display**.
   * Set Orientation to **Landscape** and Resolution to **1920 × 1080**.
   * Keep Pixel Density at a fixed DPI (**240 DPI** or **320 DPI**).
2. **Open BlueStacks Settings**:
   * Click the **gear icon** on the bottom-right sidebar of BlueStacks:

   ![Open BlueStacks Settings](docs/Setting_menu.png)

3. **Turn ON Android Debug Bridge (ADB)**:
   * Click the **Advanced** tab on the left menu.
   * Switch **Android Debug Bridge (ADB)** to **ON**.
   * Note the port number displayed underneath (usually `127.0.0.1:5555`) and click **Save changes**:

   ![Enable ADB in BlueStacks Advanced Settings](docs/Adb_on.png)

---

### Step 2: Install & Launch IK-Agent

Choose **Option A** (easiest — zero coding, no Python required) or **Option B** (running directly from source code).

#### Option A: 1-Click Windows Installer (Recommended for Everyone)
1. Click the green download button below to download **`IK-Agent-Setup-x64.exe`** directly:

   [![Download IK-Agent for Windows](https://img.shields.io/badge/⬇%20Download%20IK--Agent%20Setup%20(.exe)-Windows%2010%20%2F%2011%20(64--bit)-16A34A?style=for-the-badge&logo=windows)](https://github.com/Noor-Junior45/InfinityKingdom_agents/releases/latest/download/IK-Agent-Setup-x64.exe)

2. Double-click **`IK-Agent-Setup-x64.exe`** and click **Next → Install → Finish**.
   > **Note:** Because IK-Agent is open-source and unsigned, Windows SmartScreen may say *"Windows protected your PC"*. Click **More info → Run anyway** to proceed.
3. Open **Infinity Kingdom Agent** from your new Desktop shortcut.
   *(Need older versions or SHA-256 hashes? Visit [All Releases](https://github.com/Noor-Junior45/InfinityKingdom_agents/releases).)*

#### Option B: 1-Click Source Package (Windows 11 Smart App Control Safe · macOS · Linux)
> **Best if Windows 11 Smart App Control blocks the `.exe`:** Runs on official signed **Python 3.11**, so Windows Smart App Control allows it immediately with zero warnings.

1. Click the blue button below to download the project `.zip` directly (no Git required):

   [![Download IK-Agent Option B ZIP](https://img.shields.io/badge/⬇%20Download%20IK--Agent%20Option%20B%20(.zip)-Smart%20App%20Control%20Safe-2563EB?style=for-the-badge&logo=python&logoColor=white)](https://github.com/Noor-Junior45/InfinityKingdom_agents/archive/refs/heads/main.zip)

2. **Extract the ZIP** folder (right-click → **Extract All…**) and open the extracted folder.
3. **On Windows:** Double-click **`Install_IK_Agent.bat`** — it automatically finds (or installs via `winget`) official signed **Python 3.11**, sets up `venv`, installs all packages, creates your **IK-Agent** Desktop shortcut, and launches the Control Panel! *(After the first setup, use your Desktop shortcut or **`Launch_IK_Agent.bat`** anytime.)*
4. **On macOS / Linux:** Run `./Install_IK_Agent.sh`.
5. *(Developers who prefer Git)*:
   ```powershell
   git clone https://github.com/Noor-Junior45/InfinityKingdom_agents.git
   cd InfinityKingdom_agents
   .\Install_IK_Agent.bat
   ```

---

### Step 3: Connect BlueStacks ADB

1. Launch **BlueStacks** and open **Infinity Kingdom** to your main **City** screen.
2. Open **Infinity Kingdom Agent** and check the **ADB Port** field (default `5555`). If BlueStacks showed a different port in Step 1 (like `5565`), type that port number here.
3. Click **`Connect BlueStacks ADB`**.
4. Look at **Live Logs** — you should see a green `[ADB] Connected to 127.0.0.1:5555...` confirmation line.

---

### Step 4: (Optional) Enable Local Ollama Vision "Eyes"

IK-Agent works out of the box using OpenCV + RapidOCR even **without** Ollama. Adding Ollama gives the bot AI "eyes" to escape unknown event banners, pop-ups, or menus automatically:

1. Install **[Ollama](https://ollama.com/)** and make sure Ollama is running in the background.
2. In IK-Agent, open the **Ollama Vision Eyes** dropdown and pick a model that matches your PC's RAM (for most PCs, **`Moondream - 4GB RAM`** is fast and lightweight).
3. Click the **Download (`⬇`)** button right next to the dropdown. Watch progress in **Live Logs** until the icon turns into a green **`✓`**.

---

### Step 5: Start Farming & Track Live Progress

1. Make sure Infinity Kingdom is on the main City screen inside BlueStacks.
2. Click **`▶ Start Bot`** — the top-right status badge changes to **`FARMING ACTIVE`**.
3. Switch to the **`Progress Log`** tab (click the toggle, swipe left, or press **`Alt+→`**) to monitor all active upgrade, training, and research countdowns in real time.
4. Click any row in **Progress Log** to inspect its full priority score, finish ETA, cooldown, and prerequisites in the bottom status strip.

---

## 4. How IK-Agent Works (Step-by-Step)

### The 5-Stage Autonomous Farming Cycle (`bot.py`)

Every cycle, the bot runs these five stages cleanly in sequence:

| Stage | What the Bot Does |
| :---: | :--- |
| **1. City Claims & Pop-ups** | Dismisses stray pop-ups (`close_btn`, `Confirm`, `Reconnect`), taps **Alliance Help**, and claims free chests. |
| **2. Building Management (RL Agent)** | Opens the Builder menu, scans up to 4 scrolled pages, picks the highest-priority unlocked building, verifies the upgrade actually started (up to 2 builder queues), and captures live countdowns **only from Infinity Kingdom's green progress bar**. |
| **3. Troop Training & Hospital** | Opens the Military menu, collects finished troops, starts new troop training queues, switches to the **Heal** tab to heal/collect wounded troops, and asks for Alliance Help. |
| **4. Academy Research** | Opens the Research menu, claims completed tech, starts the next available technology, asks for Alliance Help, and captures the active research timer. |
| **5. World Map Farming & Gnomes** | Switches to the World Map, weights **Gnome Hunting** vs. **Resource Gathering** (`Wood`, `Stone`, `Iron`, `Food`) using learned `task_scores`, and dispatches a march before returning to your City. |
| **Smart Sleep & Vision Recovery** | Calculates the shortest active builder timer and sleeps smartly (`120s`–`480s`) so it wakes up right after a builder finishes. If a cycle matches zero templates, the bot first recalls learned popup fixes from `vision_memory` in `agent_brain.json` and falls back to **Ollama Vision Recovery**, saving any new fix back into the brain. |

> **Brain-Driven Stage Ordering:** Before each cycle, `bot.py` ranks all five stages dynamically using your learned `task_scores` and `building_scores`, and automatically skips heavily penalized tasks (`<= -3.0`, with 15% exploration).

---

### How the Self-Learning Brain Works (`agent_brain.json` + `brain_lock.py`)

All priorities, timers, cooldowns, prerequisites, Vision recovery shortcuts, and learned events are stored in `agent_brain.json` using cross-process atomic file locking (`agent_brain.json.lock`) so the GUI, Bot, Video Learner, and Background Learner never overwrite each other.

| Event Observed | Brain Update | Why |
| :--- | :--- | :--- |
| **Verified Building Upgrade** | `+1.5` to building score + recorded in `learned_events` | Rewards buildings that actually started upgrading (confirmed via green timer or disappeared Upgrade button). |
| **Completed Autonomous Task** | `+0.5` to task score (`Alliance Help`, `Collect Troops`, `Train Troops`, `Heal Wounded`, `Academy Research`, `Resource Gathering`, `Gnome Hunting`) | Reinforces productive tasks so the bot dynamically orders stages and balances World Map Gnome vs. Resource marches. |
| **`Upgrade Condition` Pop-up (Blocked)** | **No penalty (`0`)** · Sets **30-min cooldown** · Boosts missing prerequisite building by **`+2.5`** | Blocked ≠ bad! Instead of punishing Castle, the bot learns *"Castle needs Wall"* and prioritizes upgrading Wall first. |
| **Busy Builders / Low Resources Pop-up** | **No penalty (`0`)** · Closes modal gracefully | Stops checking builder queues for the current cycle without hurting priority scores. |
| **Tap Had No Effect** | `-1.5` to building score | Avoids repeatedly tapping unclickable or already-maxed entries. |
| **Your Manual Tap (Learner ON)** | `+2.5` for buildings · `+1.0` for tasks + `learned_events` | Rapidly adapts the bot's priorities to match what you upgrade and play manually. |
| **Gameplay Video (`learn_from_video.py`)** | `+1.5` for buildings · `+1.0` for tasks + `learned_events` | Teaches the brain from recorded gameplay and logs new entries into Progress Log (`#23+ NEW`). |
| **Ollama Vision Recovery** | Saved to `vision_memory` (button text / tap coordinates + hit count) | Remembers how to dismiss recurring event pop-ups instantly on future runs without calling Ollama again. |
| **Strict Safety Guardrails** | Scores clamped to **`[-5.0, 10.0]`** · Strict **15-building** & **7-task** whitelists | OCR noise or random screen text can never corrupt your brain weights. |

---

### Understanding the Progress Log (`#1`–`#22` + `#23+ NEW`)

See [`docs/PROGRESS_LOG_SPEC.md`](docs/PROGRESS_LOG_SPEC.md) for the full technical specification. Key highlights:

* **Active Items Float to the Top (`#1`, `#2`, `#3`…):** Any building currently upgrading or task currently running automatically moves to the top of the table (soonest finishing first), followed by all remaining idle, prerequisite-blocked (`Needs Wall, Academy`), or cooldown (`Cooldown 24m 41s`) buildings and tasks up to `#22`.
* **Green Progress Line Rule (Zero Fake Timers):** The bot checks pixel colors behind every OCR countdown and **only** records active countdowns sitting on Infinity Kingdom's vivid **green progress bar** (or active `Speed Up` / `Free` / `Help` rows)—never static cost durations next to blue `Upgrade` buttons. When you use a Speed Up or receive Alliance Help, the original start time and max duration are preserved so the progress `%` jumps forward smoothly instead of resetting.
* **Zero-Duplicate Learned Rows (`#23+`):** Distinct secondary buildings (such as `Gate Wall`, `Tower of Knowledge`, `Hall of Immortals`, `Alchemy Lab`, `Wishing Fountain`) keep their real names, while repeated core items automatically disambiguate (`Wall-2`, `Wall-3`, `Academy-2`) and identical events refresh their timestamp in place.

---

### Automatic Play & Step-Aside Guardrails (`v1.1.1`)

One simple rule: when you are **not** playing, the bot plays everything by itself; when you tap in the game, the bot immediately steps aside and the Learner learns from your taps.

* **Instant Takeover & 60s Resume:** Whenever you tap inside Infinity Kingdom, the bot aborts its current cycle (`[PAUSED] You are playing - bot stepped aside.`) and does not tap while you play. After **60 seconds** with no game tap, the bot logs `[RESUME] You stopped playing - bot is playing again.`, returns cleanly to the City view, and resumes farming.
* **Watchdogs:** Checks if BlueStacks (`HD-Player.exe` via Windows Registry/known folders) is running with retry limit & exponential backoff, auto-reconnects ADB (`HD-Adb.exe connect`), and relaunches Infinity Kingdom (`com.gtarcade.ioe.global`) if not in foreground.
* **Daily Reset Scheduler:** Configurable server timezone (e.g., `UTC`, `UTC+2`, `America/New_York`) and reset hour (`0–23`) so daily claims trigger cleanly after each server reset.
* **Safety Guardrails & Circuit Breaker:** Enforces an hourly action cap, randomized human-like delays, a **hard rule that blocks any gem/premium currency spend**, and a **`Stop on repeated failure`** circuit breaker that halts the loop after `N` failed recoveries.
* **Optional Alerts:** Sends deduplicated notifications via **Telegram Bot** or **Discord Webhook** (preferring `IK_TELEGRAM_BOT_TOKEN` / `IK_DISCORD_WEBHOOK_URL` env vars or masked fields) on: stuck `>30 min`, logged-out screen, low-confidence planner decision, `3` consecutive recoveries, or circuit breaker stop.
* **Unlimited Brain Backups & Restoring a Backup:** Every snapshot saved to `brain_versions\` (including the automatic `before-reset` backup made whenever you click **Reset Brain**) is kept without automatic deletion. **To restore a backup:** close IK-Agent completely, open your data folder (`%APPDATA%\IK-Agent\` for the installed `.exe` or the project root folder if running from source), and copy the chosen snapshot file from `brain_versions\` over `agent_brain.json`.
* **Local Data & Export Diagnostics:** Photos and logs stay on your PC in the app's data folder and are never uploaded. **`Export Diagnostics`** creates a clean `.zip` of scrubbed logs, 7-day metrics, and `agent_brain.json` with all tokens and screenshots excluded.

## 5. Teaching the Bot Your Own Playstyle

You have **two ways** to train `IK-Agent` to play the way you like:

### Method 1: Live Background Gameplay Learner (1 Click Inside the App)
1. Make sure **Stop Bot** is clicked so you are in control of BlueStacks.
2. Click **`👁 Start Learner`** in the IK-Agent Control Panel (it turns red as **`■ Stop Learner`**).
3. Play Infinity Kingdom normally in BlueStacks—upgrade the buildings you care about and run the tasks you prefer.
4. `teach_agent.py` silently monitors your ADB touch stream (`getevent -l`), reads what you tapped with RapidOCR, and boosts those priorities (`+2.5` buildings / `+1.0` tasks) in real time. You'll see new green **`NEW`** entries appear at the bottom of **Progress Log**.
5. Click **`■ Stop Learner`** when done, then click **`▶ Start Bot`**.

### Method 2: Teach From a Gameplay Video Recording (`learn_from_video.py`)
Record a short `.mp4` or `.mkv` video of yourself playing Infinity Kingdom and let local Ollama Vision analyze it offline:

```powershell
.\venv\Scripts\python.exe learn_from_video.py gameplay.mp4 --model moondream --interval 3.0
```

It automatically skips unchanged frames to save CPU/GPU time and writes valid learned priorities safely into `agent_brain.json`.

---

## 6. Ollama Setup & Hardware Table (8 GB / 16 GB / GPU)

1. Install **[Ollama](https://ollama.com/)** on Windows/macOS/Linux (runs strictly locally on `http://127.0.0.1:11434`).
2. Pull a Vision model from **Ollama Vision Eyes** inside the app (click **`⬇`**), or run from a terminal:
   ```powershell
   ollama pull moondream
   ```
3. Local Ollama runs strictly offline with automatic deterministic fallback if Ollama is not running.

### Hardware Recommendations (`8 GB` / `16 GB` / `GPU`)

| PC Tier | Typical Specs | Recommended Vision / Planner Model | Notes |
| :--- | :--- | :--- | :--- |
| **8 GB RAM (CPU / Integrated Graphics)** | 8 GB System RAM + BlueStacks | `moondream` (1.7 GB) or `qwen2.5vl:3b` (3.2 GB) | Lightweight and fast alongside BlueStacks; keep heavy Chrome tabs closed |
| **16 GB RAM (CPU / Mid-Range Laptop)** | 16 GB System RAM | `qwen2.5vl:3b` (3.2 GB), `llava:7b` (4.7 GB), or `minicpm-v` (5.5 GB) | Smooth multitasking with OpenCV + RapidOCR + Ollama + Background Learner |
| **Dedicated GPU (6–12+ GB VRAM)** | 16–32 GB System RAM + NVIDIA/AMD GPU (6–12+ GB VRAM) | `qwen2.5vl:7b` (6.0 GB), `llama3.2-vision:11b` (7.9 GB), or `qwen2.5vl:32b` (24+ GB VRAM) | Sub-second local VLM inference & rapid structured planning |

All 9 vision models below are built directly into the **Ollama Vision Eyes** dropdown inside the app (none come pre-downloaded):

| Model Display Name | Ollama Model ID | Recommended RAM | Download Size | Best For |
| :--- | :--- | :---: | :---: | :--- |
| **Moondream** | `moondream` | 4GB RAM | 1.7 GB | Fastest & lightest; works on almost any laptop/PC |
| **Qwen2.5-VL 3B** | `qwen2.5vl:3b` | 8GB RAM | 3.2 GB | Great balance of speed and UI text reading |
| **LLaVA 7B** | `llava:7b` | 8GB RAM | 4.7 GB | Solid general visual understanding |
| **MiniCPM-V** | `minicpm-v` | 8GB RAM | 5.5 GB | Strong OCR & UI button detection |
| **Qwen2.5-VL 7B** | `qwen2.5vl:7b` | 16GB RAM | 6.0 GB | High-accuracy UI navigation & recovery |
| **Llama 3.2 Vision** | `llama3.2-vision:11b` | 16GB RAM | 7.9 GB | Rich visual reasoning on mid/high-end PCs |
| **Gemma 3 Vision** | `gemma3:12b` | 16GB RAM | 8.1 GB | Strong multi-step popup understanding |
| **LLaVA 13B** | `llava:13b` | 16GB RAM | 8.0 GB | High-capacity visual recognition |
| **Qwen2.5-VL 32B** | `qwen2.5vl:32b` | 32GB RAM | 21.0 GB | Maximum accuracy for workstation / high-RAM rigs |

---

## 7. Keyboard Shortcuts & Swipe Gestures

| Shortcut / Gesture | Action |
| :--- | :--- |
| **`Alt + ←`** | Slide to **Live Logs** |
| **`Alt + →`** | Slide to **Progress Log** |
| **Right-drag / Swipe Left** (across panel) | Slide from **Live Logs** → **Progress Log** |
| **Right-drag / Swipe Right** (across panel) | Slide from **Progress Log** → **Live Logs** |
| **`Ctrl + R`** or **`F5`** | Refresh stats & Progress Log from `agent_brain.json` |
| **`Ctrl + L`** | Clear visible Live Logs console |
| **`Esc`** | Close the Ollama Vision Eyes dropdown menu |

---

## 8. Manual Terminal Commands (Power Users & Developers)

If you prefer running scripts directly from PowerShell or Terminal inside the project folder:

### 1. First-Time Manual Python Environment Setup
```powershell
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r config/requirements.txt
```

### 2. Run the Desktop Control Panel
```powershell
.\venv\Scripts\python.exe app.py
```

### 3. Run the Autonomous Bot Directly (CLI Flags)
```powershell
# Standard run (with Ollama Vision enabled, default model: moondream)
.\venv\Scripts\python.exe bot.py

# Reset brain weights to defaults before starting
.\venv\Scripts\python.exe bot.py --reset-brain

# Run OCR + OpenCV only (disable Ollama Vision fallback)
.\venv\Scripts\python.exe bot.py --no-vision

# Use a specific local Ollama vision model
.\venv\Scripts\python.exe bot.py --vision-model qwen2.5vl:7b
```

### 4. Run the Silent Background Learner (No Console Window)
```powershell
wscript.exe .\start_auto_learner.vbs
```

### 5. Run the Interactive Browser Preview Server (Port `3000`)
```bash
npm start
# Opens 1:1 web preview at http://localhost:3000
```

### 6. Run the Automated Unit Test Suite
```bash
python3 -m unittest discover -p "test_*.py" -v
```

### 7. Build & Publish a New Windows Desktop Installer Release
Push a version tag and GitHub Actions (`.github/workflows/release-windows.yml`) automatically runs tests, compiles **`IK-Agent-Setup-x64.exe`**, and updates the direct download link at the top of this README:
```powershell
git tag v1.1.1
git push origin v1.1.1
```
*(You can also build locally on Windows using `.\build_desktop_exe.bat`, or trigger manually from GitHub → **Actions → Build & Publish Windows Desktop Release → Run workflow**.)*

### 8. Emergency Stop All Python Bot & Learner Processes (Windows)
```powershell
taskkill /F /IM python.exe /IM pythonw.exe
```

---

## 9. Troubleshooting Common Issues

| Problem | Cause | Easy Fix |
| :--- | :--- | :--- |
| **`No BlueStacks ADB device found!`** | BlueStacks isn't running, ADB is turned off, or the port doesn't match. | Open BlueStacks → **Settings → Advanced**, turn **ADB ON**, check the port (e.g. `5555`), enter it in **ADB Port**, and click **`Connect BlueStacks ADB`**. |
| **`Unsupported resolution WxH`** | BlueStacks display isn't set to `1920 × 1080` Landscape. | Open BlueStacks → **Settings → Display** → set **Landscape** and **1920 × 1080**, restart BlueStacks, and click **`▶ Start Bot`** again. |
| **Windows SmartScreen warning on `.exe`** | The desktop installer is open-source and may show a warning until signed/trusted. | Click **More info → Run anyway** on the Windows prompt. |
| **Windows 11 Smart App Control blocks `.exe`** | Smart App Control blocks unsigned installers with no "Run anyway" button. | Either install from source using **Option B** (Python 3.11 + `Install_IK_Agent.bat`, which Smart App Control trusts), or wait for a signed release via SignPath Foundation. |
| **`Unsupported Python 3.13+`** | Pinned `numpy` / `onnxruntime` wheels require Python `3.10`–`3.12`. | Either use the standalone **`IK-Agent-Setup-x64.exe`** (needs no Python at all) or install **Python 3.11 / 3.12** when running from source. |
| **Ollama Vision says unavailable / not found** | Ollama isn't installed or the selected model isn't downloaded yet. | Install Ollama from [ollama.com](https://ollama.com/) and click the **`⬇`** button next to your chosen model in **Ollama Vision Eyes**—or simply run without Ollama (OpenCV + RapidOCR still work automatically). |
| **Bot stopped with `[CIRCUIT BREAKER]`** | `N` consecutive recovery attempts failed on an unfamiliar modal. | Check BlueStacks screen / **`Live Logs`**, dismiss any blocking dialog manually, or export a sanitized bundle via **`Export Diagnostics`** before clicking **`▶ Start Bot`**. |
| **Game closed or BlueStacks disconnected overnight** | BlueStacks crashed or ADB dropped. | Watchdogs automatically start `HD-Player.exe` (with retry limit + backoff), run `HD-Adb.exe connect`, and relaunch Infinity Kingdom. Ensure your ADB port matches BlueStacks Advanced settings. |
| **Bot stays paused while I am not playing** | A tap happened in Infinity Kingdom within the last 60 seconds (or PC input occurred while Learner is stopped). | Wait 60 seconds after your last game tap — the bot automatically logs `[RESUME]` and starts playing again. |
| **How do I restore a brain backup?** | Every snapshot (including `before-reset`) is kept in `brain_versions\`. | Close IK-Agent completely, then copy any snapshot file from `brain_versions\` over `agent_brain.json` and reopen the app. |
| **Where are my logs and brain saved?** | Installed `.exe` stores writable files outside Program Files. | **Installed `.exe`:** `%APPDATA%\IK-Agent\` (`agent_brain.json`, `brain_versions/`, `logs/`, `photos/`, `archive/`, `teach_agent.log`, `launcher_config.json`). **Source checkout:** directly in the project root folder. |

### Daily Logs, Event Photos & 7-Day Archives

IK-Agent stores all daily records inside its writable data folder (`%APPDATA%\IK-Agent\` when using the installed Windows `.exe`, `~/.ik-agent/` for frozen macOS/Linux builds, or the project folder when running from source):

* **`logs/YYYY-MM-DD.log`** — Plain-English daily diary (e.g. `21:26 Upgrade started: Castle (verified)`) plus end-of-day and stop summary blocks.
* **`logs/debug-YYYY-MM-DD.log`** — Full technical log that rolls over automatically at midnight and feeds the **Live Logs** panel. (Any older `ik_agent.log` from previous versions is left untouched.)
* **`photos/YYYY-MM-DD/`** — Automatic local screenshots and crops saved only on key events (learned taps, unknown screens, upgrade failures, prerequisite popups, and new screens).
* **`archive/YYYY-MM-DD.zip`** — Automatic verified zip archives of `logs/` and `photos/` strictly older than **7 days**. Today and the last 7 days are never zipped, and existing `.zip` files are never overwritten.

**How to open your logs & archives:**
* **Notepad (Windows):** Press `Win + R`, paste `%APPDATA%\IK-Agent\logs` (or open your project's `logs` folder if running from source), then double-click or right-click any `YYYY-MM-DD.log` or `debug-YYYY-MM-DD.log` → **Open with → Notepad**. From Command Prompt you can also run `notepad "%APPDATA%\IK-Agent\logs\2026-04-15.log"`.
* **VS Code:** Open VS Code → **File → Open Folder...** → select `%APPDATA%\IK-Agent` (or run `code "%APPDATA%\IK-Agent"` in a terminal) to browse `logs/`, `photos/`, and `archive/` together with live file reload and search.
* **Zip Archives:** Open the `archive/` folder in Windows File Explorer and double-click any `YYYY-MM-DD.zip` to view or extract that day's logs and photos.

---

## 10. Project Structure

```text
InfinityKingdom_agents/
├── .github/workflows/
│   └── release-windows.yml         # Auto-builds & SignPath-signs Setup .exe on GitHub Releases
├── assets/
│   ├── ik_agent.ico                # Windows desktop shortcut & app icon
│   ├── ik_agent.png                # High-resolution app logo
│   └── ik_agent_sm.png             # Header bar icon for Tkinter UI
├── config/
│   └── requirements.txt            # Pinned Python dependencies
├── docs/
│   ├── ui/                         # Control Panel UI & individual button screenshots
│   ├── Adb_on.png                  # BlueStacks Advanced ADB toggle guide
│   ├── Setting_menu.png            # BlueStacks Settings button guide
│   └── PROGRESS_LOG_SPEC.md        # Progress Log architecture, green-bar timer & naming spec
├── installer/
│   └── IK-Agent-Setup.iss          # Inno Setup Windows wizard installer script
├── templates/                      # Cropped 1920x1080 OpenCV UI reference icons (18 templates)
├── app.py                          # 1-click Tkinter desktop Control Panel & frozen worker runner
├── bot.py                          # Main autonomous RL + OCR + OpenCV + Ollama Vision bot loop
├── brain_lock.py                   # Atomic PID lock, delta merger, timers & whitelist normalizer
├── data_store.py                   # Daily debug logs, plain-English diary, summaries & 7-day zip archiver
├── game_state.py                   # SQLite telemetry, learned patterns & 7-day daily metrics
├── planner.py                      # Legal action enumerator, Ollama /api/chat planner & rule guardrails
├── memory.py                       # Local strategy memory, embeddings & skills helpers
├── reliability.py                  # Watchdogs, daily scheduler, safety guardrails & Telegram/Discord alerts
├── knowledge_capture.py            # Automatic local event photo & crop capture (photos/YYYY-MM-DD/)
├── test_agent.py                   # Non-destructive dry & live diagnostic probe
├── tool_screen_check.py            # Manual BlueStacks ADB screenshot capture helper
├── teach_agent.py                  # Silent background ADB touch-stream imitation learner
├── learn_from_video.py             # Offline gameplay video learner via Ollama Vision
├── preview.html                    # 1:1 interactive web preview of the Control Panel UI
├── preview_server.mjs              # Local Node.js server serving preview.html on port 3000
├── agent_brain.default.json        # Clean default RL priority weights & schema
├── test_app.py                     # Automated unit & integration tests (Progress Log, green bar, lock)
├── IK-Agent.spec                   # PyInstaller standalone Windows bundle spec
├── Install_IK_Agent.bat            # Windows 1-click source installer & Desktop shortcut creator
├── Install_IK_Agent.sh             # macOS / Linux source installer & launcher
├── Launch_IK_Agent.bat             # Double-click console-less Windows launcher
├── build_desktop_exe.bat           # Local standalone Windows .exe builder
├── start_auto_learner.vbs          # Silent background launcher for teach_agent.py
├── LICENSE                         # MIT Open Source License
└── README.md
```

---

## 11. Code Signing Policy, Local Data & License

* **Code Signing:** Free code signing for official Windows release installers is provided by [SignPath.io](https://signpath.io/), with certificates by [SignPath Foundation](https://signpath.org/). Release binaries are built exclusively from this public GitHub repository via GitHub Actions (`.github/workflows/release-windows.yml`) and approved by repository maintainers (`@Noor-Junior45`).
* **Local Data:** IK-Agent runs 100% locally on your machine (`OpenCV`, `RapidOCR`, SQLite telemetry, and optional Ollama on `127.0.0.1:11434`). Photos and logs stay on your PC in the app's data folder and are never uploaded, and **`Export Diagnostics`** automatically strips all API tokens, webhooks, and screenshots.
* **License:** Released under the [MIT License](LICENSE).
* **Disclaimer:** This project is created for educational purposes in computer vision, OCR, and reinforcement learning automation. Use responsibly and in accordance with the game's Terms of Service.