#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"

echo "============================================================"
echo "  IK-Agent Desktop Installer (macOS / Linux)"
echo "============================================================"

if ! command -v python3 >/dev/null 2>&1; then
  echo "[ERROR] python3 is required (Python 3.10 - 3.12 recommended)."
  exit 1
fi

if [ ! -x "$APP_DIR/venv/bin/python" ]; then
  echo "[1/3] Creating virtual environment..."
  python3 -m venv "$APP_DIR/venv"
else
  echo "[1/3] Virtual environment already exists."
fi

echo "[2/3] Installing dependencies from config/requirements.txt..."
"$APP_DIR/venv/bin/python" -m pip install --upgrade pip >/dev/null 2>&1 || true
"$APP_DIR/venv/bin/python" -m pip install -r "$APP_DIR/config/requirements.txt"

echo "[3/3] Creating Desktop launcher..."
"$APP_DIR/venv/bin/python" -c "import app; ok, msg = app.create_desktop_shortcut(); print(msg)" || true

echo "Launching IK-Agent Control Panel..."
exec "$APP_DIR/venv/bin/python" "$APP_DIR/app.py"
