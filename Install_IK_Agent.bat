@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ============================================================
echo   IK-Agent 1-Click Installer (Windows — Smart App Control Safe)
echo ============================================================
echo.

set "PY_EXE="
set "PY_ARGS="
call :find_supported_python

if not defined PY_EXE (
    echo [INFO] Python 3.10 - 3.12 was not found on this PC.
    where winget >nul 2>nul
    if not errorlevel 1 (
        echo [INFO] Installing official signed Python 3.11 via Windows winget...
        winget install -e --id Python.Python.3.11 --scope user --accept-package-agreements --accept-source-agreements
        call :find_supported_python
    )
)

if not defined PY_EXE (
    echo.
    echo [ERROR] Python 3.10 - 3.12 is required ^(Python 3.13+ is not supported^).
    echo Please install Python 3.11 from:
    echo   https://www.python.org/downloads/release/python-3119/
    echo Make sure to check "Add python.exe to PATH", then double-click Install_IK_Agent.bat again.
    echo.
    pause
    exit /b 1
)

for /f "delims=" %%v in ('"%PY_EXE%" %PY_ARGS% -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}')"') do set "PY_VER=%%v"
echo [OK] Using Python %PY_VER% ^(%PY_EXE% %PY_ARGS%^)
echo.

if exist "venv\Scripts\python.exe" (
    "venv\Scripts\python.exe" -c "import sys; sys.exit(0 if (3, 10) <= sys.version_info[:2] <= (3, 12) else 1)" >nul 2>nul
    if errorlevel 1 (
        echo [INFO] Existing venv uses an unsupported Python version. Rebuilding venv with Python %PY_VER%...
        rmdir /s /q "venv"
    )
)

if not exist "venv\Scripts\python.exe" (
    echo [1/4] Creating isolated Python virtual environment...
    "%PY_EXE%" %PY_ARGS% -m venv venv
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
) else (
    echo [1/4] Virtual environment already ready.
)

echo [2/4] Installing required packages ^(this may take 1-2 minutes on first run^)...
"venv\Scripts\python.exe" -m pip install --upgrade pip >nul 2>nul
"venv\Scripts\python.exe" -m pip install -r "config\requirements.txt"
if errorlevel 1 (
    echo [ERROR] Failed to install dependencies from config\requirements.txt.
    pause
    exit /b 1
)

echo [3/4] Initializing self-learning brain ^(agent_brain.json^)...
"venv\Scripts\python.exe" -c "from brain_lock import load_brain; load_brain()" >nul 2>nul

echo [4/4] Creating Desktop Shortcut ^(IK-Agent.lnk^)...
set "APP_DIR=%~dp0"
if "%APP_DIR:~-1%"=="\" set "APP_DIR=%APP_DIR:~0,-1%"
set "ICON_FILE=%APP_DIR%\assets\ik_agent.ico"
set "TARGET_BAT=%APP_DIR%\Launch_IK_Agent.bat"

powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws = New-Object -ComObject WScript.Shell; $sc = $ws.CreateShortcut([Environment]::GetFolderPath('Desktop') + '\IK-Agent.lnk'); $sc.TargetPath = '%TARGET_BAT%'; $sc.WorkingDirectory = '%APP_DIR%'; if (Test-Path '%ICON_FILE%') { $sc.IconLocation = '%ICON_FILE%' }; $sc.Description = 'IK-Agent — Infinity Kingdom Control Panel'; $sc.Save()"

echo.
echo ============================================================
echo   Setup complete! Launching IK-Agent Control Panel...
echo ============================================================
start "" "venv\Scripts\pythonw.exe" app.py
exit /b 0

:find_supported_python
set "PY_EXE="
set "PY_ARGS="
call :try_py_launcher -3.11
if defined PY_EXE exit /b 0
call :try_py_launcher -3.12
if defined PY_EXE exit /b 0
call :try_py_launcher -3.10
if defined PY_EXE exit /b 0
call :try_py_exe "%LocalAppData%\Programs\Python\Python311\python.exe"
if defined PY_EXE exit /b 0
call :try_py_exe "%LocalAppData%\Programs\Python\Python312\python.exe"
if defined PY_EXE exit /b 0
call :try_py_exe "%LocalAppData%\Programs\Python\Python310\python.exe"
if defined PY_EXE exit /b 0
call :try_py_exe "%ProgramFiles%\Python311\python.exe"
if defined PY_EXE exit /b 0
call :try_py_exe "%ProgramFiles%\Python312\python.exe"
if defined PY_EXE exit /b 0
call :try_py_exe "%ProgramFiles%\Python310\python.exe"
if defined PY_EXE exit /b 0
where python >nul 2>nul
if not errorlevel 1 (
    python -c "import sys; sys.exit(0 if (3, 10) <= sys.version_info[:2] <= (3, 12) else 1)" >nul 2>nul
    if not errorlevel 1 (
        set "PY_EXE=python"
        set "PY_ARGS="
    )
)
exit /b 0

:try_py_launcher
where py >nul 2>nul
if errorlevel 1 exit /b 0
py %~1 -c "import sys; sys.exit(0 if (3, 10) <= sys.version_info[:2] <= (3, 12) else 1)" >nul 2>nul
if not errorlevel 1 (
    set "PY_EXE=py"
    set "PY_ARGS=%~1"
)
exit /b 0

:try_py_exe
if not exist "%~1" exit /b 0
"%~1" -c "import sys; sys.exit(0 if (3, 10) <= sys.version_info[:2] <= (3, 12) else 1)" >nul 2>nul
if not errorlevel 1 (
    set "PY_EXE=%~1"
    set "PY_ARGS="
)
exit /b 0
