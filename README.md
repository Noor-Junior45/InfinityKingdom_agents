# Infinity Kingdom Agent (IK-Agent): Autonomous Self-Learning Bot

**Infinity Kingdom Agent** is a 1-click autonomous farming and self-learning automation agent for **Infinity Kingdom** (`com.gtarcade.ioe.global`) running on **BlueStacks**. Designed so anyone can download the desktop app directly from **GitHub Releases** and start farming immediately, it combines a **Desktop Control Panel (`IK-Agent.exe` / `app.py`)**, **OpenCV template matching**, **RapidOCR (ONNX)**, **clamped Q-score priority learning (`agent_brain.json`)**, **background Imitation Learning (`teach_agent.py`)**, and **local Ollama Vision ("Eyes")** for intelligent recovery.

---

## Download for Windows (1-Click Direct Download — No Python Needed)

[![Download IK-Agent for Windows](https://img.shields.io/badge/⬇%20Download%20IK--Agent%20Setup%20(.exe)-Windows%2010%20%2F%2011%20(64--bit)-16A34A?style=for-the-badge&logo=windows)](https://github.com/Noor-Junior45/InfinityKingdom_agents/releases/latest/download/IK-Agent-Setup.exe)

> Click the green button above to **start downloading `IK-Agent-Setup.exe` immediately** (no need to open Tags or Releases). Everything is bundled inside one installer — no Python, no coding, and no admin password required.

### 3-Step Gamer Setup
1. **Install**: Double-click the downloaded **`IK-Agent-Setup.exe`** and click **Next → Install → Finish**. *(If Windows shows "Windows protected your PC" because the app is open-source/unsigned, click **More info → Run anyway**.)*
2. **Turn on ADB in BlueStacks**: Follow the two screenshot steps in [BlueStacks Setup](#bluestacks-setup-required-before-running) below.
3. **Start Farming**: Open **Infinity Kingdom Agent** from your Desktop shortcut, open **Infinity Kingdom** in BlueStacks on your main City screen, and click **▶ Start Bot**.

*(Looking for older versions or SHA-256 verification hashes? See [All Releases](https://github.com/Noor-Junior45/InfinityKingdom_agents/releases).)*

---

## Key Features

* **1-Click Desktop Dashboard (`app.py`, `Install_IK_Agent.bat`, & `Launch_IK_Agent.bat`)**:
  * Automatically creates a virtual environment, installs dependencies on first run, locates BlueStacks `HD-Adb.exe`, connects ADB, and displays live stats, unified logs, and a sliding **Live Logs ⟷ Progress Log** panel.
* **Live Progress Log & Self-Learning Brain (`agent_brain.json`, see [`docs/PROGRESS_LOG_SPEC.md`](docs/PROGRESS_LOG_SPEC.md))**:
  * Displays all 15 buildings (`#1`–`#15`) and 7 tasks (`#16`–`#22`) in fixed numbered order with live OCR-captured **Timers**, **Progress** bars (`%`), finish ETAs, and cooldowns so you can check game status without opening BlueStacks.
  * Appends newly learned buildings and patterns (`#23+`) with a `NEW` badge and guaranteed unique names (keeping distinct names like `Gate Wall` or auto-marking `Wall-2`, `Wall-3` so no building is ever duplicated).
  * Ranks priorities internally with scores clamped to `[-5.0, 10.0]`, detects **Upgrade Condition** pop-ups to boost missing prerequisites (`+2.5`) with a 30-minute cooldown, and verifies every upgrade before awarding `+1.5`.
* **Silent Background Gameplay Learner (`teach_agent.py`)**:
  * Watches your manual taps over ADB (`getevent -l`) while you play and boosts priorities for buildings and tasks you choose, synced safely via cross-process file locking (`brain_lock.py`).
* **Local Ollama Vision Eyes (On-Demand Model Dropdown)**:
  * Uses a local Vision-Language Model as an intelligent fallback whenever the bot encounters unfamiliar pop-ups, event banners, or sub-menus—and includes `learn_from_video.py` to learn directly from gameplay recordings.
  * No models come pre-downloaded; pick a vision agent matching your PC's RAM right from the **Ollama Vision Eyes** dropdown (`Moondream - 4GB RAM`, `Qwen2.5-VL 7B - 16GB RAM`, `Llama 3.2 Vision - 16GB RAM`, `LLaVA 13B - 16GB RAM`, etc.) and click the download icon to pull it via `ollama pull`.
* **Full City & World Map Automation (`bot.py`)**:
  * Collects Alliance Help & free chests, manages up to 2 builder queues, trains and collects troops, heals wounded troops in the Hospital, starts Academy research, and gathers Wood, Stone, Iron, Food, or hunts Gnomes on the World Map.

---

## BlueStacks Setup (Required Before Running)

1. **Set Display Resolution & DPI**:
   * Open BlueStacks **Settings → Display**.
   * Set Orientation to **Landscape** and Resolution to **1920 × 1080**.
   * Keep Pixel Density at a fixed DPI (**240 DPI** or **320 DPI**).
2. **Open BlueStacks Settings**:
   * Click the **gear icon** on the bottom-right sidebar of BlueStacks:

   ![Open BlueStacks Settings](docs/Setting_menu.png)

3. **Enable Android Debug Bridge (ADB)**:
   * Go to the **Advanced** tab on the left menu.
   * Toggle **Android Debug Bridge (ADB)** **ON** (note the port shown, usually `127.0.0.1:5555`) and click **Save changes**:

   ![Enable ADB in BlueStacks Advanced Settings](docs/Adb_on.png)

---

## Quick Start (1-Click Launch)

### Prerequisites
* **Windows 10 / 11** with **Python 3.10 – 3.12** installed.
* *(Optional)* **[Ollama](https://ollama.com/)** installed locally for AI visual recovery (models can be downloaded directly inside the app's **Ollama Vision Eyes** dropdown).

### Option A: Zero-Terminal Launch (Recommended)
1. Download or clone this repository:
   ```powershell
   git clone https://github.com/Noor-Junior45/InfinityKingdom_agents.git
   cd InfinityKingdom_agents
   ```
2. Double-click **`Install_IK_Agent.bat`** (first-time setup + Desktop shortcut) or **`Launch_IK_Agent.bat`** (or open **`app.py`** in VS Code / IDE and click **Run ▶**).
3. On first launch, the dashboard will automatically create `venv`, install all required packages, and connect to BlueStacks ADB.
4. Open **Infinity Kingdom** in BlueStacks on your main City screen and click **▶ Start Bot**.

---

## Manual Terminal Commands (All Actions)

If you prefer running scripts directly from PowerShell inside the project folder:

### 1. First-Time Manual Setup

```powershell
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r config/requirements.txt
```

### 2. Pull a Local Vision Model (Optional)

```powershell
# Lightweight (4GB RAM)
ollama pull moondream

# Higher accuracy (16GB RAM)
ollama pull qwen2.5vl:7b
```

### 3. Run the Desktop Control Panel

```powershell
.\venv\Scripts\python.exe app.py
```

### 4. Run the Bot Directly in Terminal

```powershell
# Standard run (with Ollama Vision enabled)
.\venv\Scripts\python.exe bot.py

# Reset brain weights to defaults before starting
.\venv\Scripts\python.exe bot.py --reset-brain

# Run without Ollama Vision
.\venv\Scripts\python.exe bot.py --no-vision

# Use a different Ollama vision model
.\venv\Scripts\python.exe bot.py --vision-model qwen2.5vl:7b
```

### 5. Run Silent Background Gameplay Learner

```powershell
wscript.exe .\start_auto_learner.vbs
```

### 6. Teach Agent from a Gameplay Video Recording

```powershell
.\venv\Scripts\python.exe learn_from_video.py gameplay.mp4 --model moondream
```

### 7. Publish a New Downloadable App Release on GitHub (Automated)

This repository includes a **GitHub Actions** workflow (`.github/workflows/release-windows.yml`) that automatically runs tests, compiles **`IK-Agent-Setup.exe`**, and publishes it as your latest GitHub Release so the direct download button at the top of this README always delivers the newest version:

```powershell
# Tag a version and push — GitHub builds and publishes IK-Agent-Setup.exe automatically
git tag v1.0.1
git push origin v1.0.1
```

*(You can also trigger a build manually anytime from GitHub → **Actions → Build & Publish Windows Desktop Release → Run workflow**, or build locally on Windows with `.\build_desktop_exe.bat`.)*

### 8. Stop All Running Bot & Learner Processes

```powershell
taskkill /F /IM python.exe /IM pythonw.exe
```

---

## Project Structure

```text
InfinityKingdom_agents/
├── .github/workflows/
│   └── release-windows.yml       # Auto-builds Setup .exe + Portable .zip on GitHub Releases
├── assets/
│   ├── ik_agent.ico              # Windows desktop shortcut & app icon
│   └── ik_agent.png              # Cross-platform app icon
├── config/
│   └── requirements.txt          # Pinned Python dependencies
├── docs/
│   ├── Adb_on.png                # BlueStacks Advanced ADB toggle guide
│   └── Setting_menu.png          # BlueStacks Settings button guide
├── installer/
│   └── IK-Agent-Setup.iss        # Inno Setup Windows wizard installer script
├── templates/                    # Cropped 1920x1080 UI reference icons
│   ├── alliance_help.png
│   ├── attack_btn.png
│   ├── back_arrow.png
│   ├── builder_menu.png
│   ├── city_btn.png
│   ├── close_btn.png
│   ├── complete_btn.png
│   ├── free_claim_btn.png
│   ├── goto_arrow.png
│   ├── heal_tab.png
│   ├── military_menu.png
│   ├── research_btn.png
│   ├── research_menu.png
│   ├── search_btn.png
│   ├── train_btn.png
│   ├── train_tab.png
│   ├── upgrade_btn.png
│   └── world_btn.png
├── app.py                        # 1-click Tkinter desktop dashboard & frozen worker runner
├── IK-Agent.spec                 # PyInstaller standalone Windows bundle spec
├── Install_IK_Agent.bat          # Windows 1-click installer & Desktop shortcut creator
├── Install_IK_Agent.sh           # macOS / Linux installer & launcher
├── Launch_IK_Agent.bat           # Double-click console-less Windows launcher
├── build_desktop_exe.bat         # Local standalone Windows .exe & .zip builder
├── bot.py                        # Main autonomous RL + OCR + OpenCV + Vision loop
├── teach_agent.py                # Silent background ADB touch-stream learner
├── learn_from_video.py           # Offline gameplay video analyzer via Ollama Vision
├── brain_lock.py                 # Cross-process PID lock, delta merger & whitelist normalizer
├── agent_brain.default.json      # Default priority scores & schema
├── start_auto_learner.vbs        # Relative-path silent background launcher
└── README.md
```

---

## Disclaimer

This project is created for educational purposes in computer vision, OCR, and reinforcement learning automation. Use responsibly and in accordance with the game's Terms of Service.