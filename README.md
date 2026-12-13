# IK-Agent: Autonomous Self-Learning Bot for Infinity Kingdom

**IK-Agent** is a Python automation agent for **Infinity Kingdom** (`com.gtarcade.ioe.global`) running on BlueStacks via ADB. It combines **OpenCV template matching**, **RapidOCR (ONNX)** screen parsing, **clamped Q-score priority learning (`agent_brain.json`)**, and **Imitation Learning (`teach_agent.py`)** to automate city upgrades, troop training, hospital healing, research, and world-map farming.

---

## Features

* **Clean Whitelist Reinforcement Learning (`agent_brain.json`)**:
  * Fuzzy-matches OCR building names (`difflib`, cutoff `0.75`) against a strict 15-building whitelist (`Castle`, `Wall`, `Academy`, `Spearmen Barracks`, `Cavalry Barracks`, `Bowmen Barracks`, `Shieldmen Barracks`, `Hospital`, `Training Ground`, `Dragon Cave`, `Warehouse`, `Farm`, `Sawmill`, `Quarry`, `Iron Mine`) and clamps all scores to `[-5.0, 10.0]`.
  * Verifies upgrades via post-tap screenshot confirmation (checking for a new `HH:MM:SS` builder timer or disappeared `Upgrade` button) before awarding `+1.5` points.
  * Parses **Upgrade Condition** pop-ups to map prerequisites and boosts each missing prerequisite at most once (`+2.5`) per cycle.
* **Imitation Learning (`teach_agent.py`)**:
  * Streams live ADB touch events (`getevent -l`) while you play manually and updates `agent_brain.json` safely using an exclusive cross-process file lock (`brain_lock.py`).
* **Full Automation Loop & Safety Guards (`bot.py`)**:
  * Verifies foreground focus (`com.gtarcade.ioe.global`) before every cycle and auto-launches the game if closed or backgrounded.
  * Enforces `1920x1080` resolution at startup and scales all OCR regions proportionally.
  * Automatically recovers back to the City screen if no known UI template is matched for 3 consecutive cycles.
  * Logs all actions and errors to both console and `ik_agent.log`.

---

## BlueStacks Setup

1. Open **BlueStacks Settings → Display**:
   * Set orientation to **Landscape**.
   * Set Display Resolution to **1920 × 1080**.
   * Set Pixel Density to a fixed DPI (**240 DPI** or **320 DPI**) and keep it unchanged after capturing templates.
2. Open **BlueStacks Settings → Advanced**:
   * Enable **Android Debug Bridge (ADB)**.
   * Note the ADB address (default: `127.0.0.1:5555`).
3. Connect ADB from your terminal:
   ```powershell
   adb connect 127.0.0.1:5555