# IK-Agent: Autonomous Self-Learning Bot for Infinity Kingdom

**IK-Agent** is an autonomous computer-vision and reinforcement-learning automation agent built in Python for **Infinity Kingdom** (running on BlueStacks via ADB). Instead of relying on hardcoded screen coordinates, the agent combines **OpenCV template matching**, **RapidOCR (ONNX)** screen parsing, **Q-table priority scoring (`agent_brain.json`)**, and **Imitation Learning (`teach_agent.py`)** to play, learn prerequisites, and farm resources continuously.

---

## Key Features

* **Reinforcement Learning & Prerequisite Graph (`agent_brain.json`)**:
  * Dynamically ranks buildings using learned priority scores (`Q-values`).
  * Detects **Upgrade Condition** pop-ups when a building is blocked, reads the required prerequisite buildings via OCR, logs the dependency graph, and automatically boosts the priority score of missing prerequisites (e.g., boosting `Wall`, `Quarry`, or `Barracks` when `Castle` is blocked).
  * Penalizes and skips repeatedly blocked buildings using an epsilon-greedy exploration strategy.
* **Imitation Learning / Behavioral Cloning (`teach_agent.py`)**:
  * Streams live Android touch events (`getevent -l`) over ADB while you play manually in BlueStacks.
  * Maps touch coordinates to on-screen UI elements and building names via OCR, boosting priority scores for actions you demonstrate.
* **Full-Loop City & World Map Automation (`bot.py`)**:
  * **Building Management**: Supports up to 2 builder queues per cycle, scrolling down the building list automatically.
  * **Military & Hospital**: Collects trained troops, starts new training queues, and heals wounded troops.
  * **Academy Research**: Claims completed technologies and initiates new research.
  * **Alliance Help & Free Claims**: Automatically requests Alliance Help and collects daily free chests and rewards.
  * **World Map Farming & Gnome Hunting**: Switches to the World Map to gather Wood, Stone, Iron, and Food nodes or hunt Gnome camps using OCR-based targeting.
* **Timer-Agnostic Visual & OCR Detection**:
  * Strips dynamic countdown numbers (`HH:MM:SS`) from OCR strings so buttons with live timers (such as `Train 00:15:30`) match cleanly.
* **Smart Sleep & Anti-Ban Humanization**:
  * Parses active `HH:MM:SS` countdown timers on screen to schedule wake-up cycles right when builders finish.
  * Applies randomized `±5px` tap offsets and randomized intervals between actions.

---

## Project Structure

```text
ik-agent/
├── templates/              # Cropped UI reference icons for OpenCV matching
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
├── agent_brain.json        # Persistent RL scores, prerequisite map, and runtime stats
├── bot.py                  # Main autonomous RL + OCR + OpenCV execution loop
├── teach_agent.py          # Imitation learning script that watches & learns from manual play
├── test_screen.py          # ADB screenshot utility for capturing and cropping UI templates
├── .gitignore              # Excludes venv, cache, and temporary debug images
└── README.md