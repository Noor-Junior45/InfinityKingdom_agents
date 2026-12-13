@echo off
cd /d "%~dp0"
if exist "venv\Scripts\pythonw.exe" (
    start "" "venv\Scripts\pythonw.exe" app.py
    exit /b 0
)
if exist "Install_IK_Agent.bat" (
    call "Install_IK_Agent.bat"
    exit /b %errorlevel%
)
where pythonw >nul 2>nul
if not errorlevel 1 (
    start "" pythonw app.py
    exit /b 0
)
start "" python app.py