@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ============================================================
echo   IK-Agent Desktop Installer (Infinity Kingdom)
echo ============================================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python 3.10 - 3.12 was not found in PATH.
    echo Please install Python 3.10, 3.11, or 3.12 from https://www.python.org/downloads/
    echo Make sure to check "Add Python to PATH" during installation.
    pause
    exit /b 1
)

for /f "delims=" %%v in ('python -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}')"') do set "PY_VER=%%v"
python -c "import sys; sys.exit(0 if (3, 10) <= sys.version_info[:2] <= (3, 12) else 1)"
if errorlevel 1 (
    echo [ERROR] Unsupported Python %PY_VER% detected.
    echo IK-Agent supports Python 3.10 - 3.12 only ^(Python 3.13+ is rejected^).
    echo Please install Python 3.11 or 3.12 from https://www.python.org/downloads/
    pause
    exit /b 1
)

if not exist "venv\Scripts\python.exe" (
    echo [1/3] Creating isolated Python virtual environment...
    python -m venv venv
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
) else (
    echo [1/3] Virtual environment already exists.
)

"venv\Scripts\python.exe" -c "import sys; sys.exit(0 if (3, 10) <= sys.version_info[:2] <= (3, 12) else 1)"
if errorlevel 1 (
    echo [ERROR] Existing venv uses an unsupported Python version ^(must be 3.10 - 3.12, not 3.13+^).
    echo Delete the 'venv' folder and re-run this installer with Python 3.11 or 3.12.
    pause
    exit /b 1
)

echo [2/3] Installing required packages (this may take 1-2 minutes)...
"venv\Scripts\python.exe" -m pip install --upgrade pip >nul 2>nul
"venv\Scripts\python.exe" -m pip install -r "config\requirements.txt"
if errorlevel 1 (
    echo [ERROR] Failed to install dependencies from config\requirements.txt.
    pause
    exit /b 1
)

echo [3/3] Creating Desktop Shortcut (IK-Agent.lnk)...
set "APP_DIR=%~dp0"
if "%APP_DIR:~-1%"=="\" set "APP_DIR=%APP_DIR:~0,-1%"
set "ICON_FILE=%APP_DIR%\assets\ik_agent.ico"
set "TARGET_BAT=%APP_DIR%\Launch_IK_Agent.bat"

powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws = New-Object -ComObject WScript.Shell; $sc = $ws.CreateShortcut([Environment]::GetFolderPath('Desktop') + '\IK-Agent.lnk'); $sc.TargetPath = '%TARGET_BAT%'; $sc.WorkingDirectory = '%APP_DIR%'; if (Test-Path '%ICON_FILE%') { $sc.IconLocation = '%ICON_FILE%' }; $sc.Description = 'IK-Agent — Infinity Kingdom Control Panel'; $sc.Save()"

echo.
echo Setup complete! Launching IK-Agent Control Panel...
start "" "venv\Scripts\pythonw.exe" app.py
exit /b 0
