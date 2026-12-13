# IK-Agent: Autonomous Self-Learning Bot for Infinity Kingdom

**IK-Agent** is a Python automation agent for **Infinity Kingdom** (`com.gtarcade.ioe.global`) running on BlueStacks via ADB. It combines **OpenCV template matching**, **RapidOCR (ONNX)** screen parsing, **clamped Q-score priority learning (`agent_brain.json`)**, and **background Imitation Learning (`teach_agent.py`)** to automate city upgrades, troop training, hospital healing, research, and world-map farming.

---

## Requirements & BlueStacks Setup

* **Python**: **Python 3.10 – 3.12** (recommended for `onnxruntime` and `opencv-python` wheel compatibility)
* **BlueStacks Display Settings**:
  1. Open **BlueStacks Settings → Display**.
  2. Set Orientation to **Landscape**.
  3. Set Display Resolution to **1920 × 1080**.
  4. Set Pixel Density to a fixed DPI (**240 DPI** or **320 DPI**) and do not change it after capturing templates.
* **BlueStacks ADB Settings**:
  1. Open **BlueStacks Settings → Advanced**.
  2. Enable **Android Debug Bridge (ADB)** (default: `127.0.0.1:5555`).
  3. Connect ADB from your terminal:
     ```powershell
     adb connect 127.0.0.1:5555
     ```

---

## Installation

```powershell
git clone [https://github.com/Noor-Junior45/InfinityKingdom_agents.git](https://github.com/Noor-Junior45/InfinityKingdom_agents.git)
cd InfinityKingdom_agents

python -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt