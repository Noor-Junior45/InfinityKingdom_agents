#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"

echo "============================================================"
echo "  IK-Agent Desktop Installer (macOS / Linux)"
echo "============================================================"

PY_BIN=""
for cand in python3.11 python3.12 python3.10 python3; do
  if command -v "$cand" >/dev/null 2>&1; then
    if "$cand" -c 'import sys; sys.exit(0 if (3, 10) <= sys.version_info[:2] <= (3, 12) else 1)' >/dev/null 2>&1; then
      PY_BIN="$cand"
      break
    fi
  fi
done

if [ -z "$PY_BIN" ]; then
  echo "[ERROR] Python 3.10 - 3.12 is required (Python 3.13+ is rejected)."
  echo "Install Python 3.11 (e.g. 'brew install python@3.11' or 'sudo apt install python3.11 python3.11-venv') and re-run."
  exit 1
fi

PY_VER="$("$PY_BIN" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}")')"
echo "[OK] Using $PY_BIN ($PY_VER)"

if [ -x "$APP_DIR/venv/bin/python" ]; then
  if ! "$APP_DIR/venv/bin/python" -c 'import sys; sys.exit(0 if (3, 10) <= sys.version_info[:2] <= (3, 12) else 1)' >/dev/null 2>&1; then
    echo "[INFO] Existing venv uses an unsupported Python version. Rebuilding with $PY_BIN..."
    rm -rf "$APP_DIR/venv"
  fi
fi

if [ ! -x "$APP_DIR/venv/bin/python" ]; then
  echo "[1/4] Creating virtual environment..."
  "$PY_BIN" -m venv "$APP_DIR/venv"
else
  echo "[1/4] Virtual environment already exists."
fi

echo "[2/4] Installing dependencies from config/requirements.txt..."
"$APP_DIR/venv/bin/python" -m pip install --upgrade pip >/dev/null 2>&1 || true
"$APP_DIR/venv/bin/python" -m pip install -r "$APP_DIR/config/requirements.txt"

echo "[3/4] Initializing self-learning brain (agent_brain.json)..."
"$APP_DIR/venv/bin/python" -c "from brain_lock import load_brain; load_brain()" >/dev/null 2>&1 || true

echo "[4/4] Creating Desktop launcher..."
"$APP_DIR/venv/bin/python" -c "import app; ok, msg = app.create_desktop_shortcut(); print(msg)" || true

echo "Launching IK-Agent Control Panel..."
exec "$APP_DIR/venv/bin/python" "$APP_DIR/app.py"
