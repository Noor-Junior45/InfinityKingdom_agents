@echo off
setlocal
cd /d "%~dp0"

echo ============================================================
echo   Building Standalone Windows Desktop App (IK-Agent.exe)
echo ============================================================
echo.

if not exist "venv\Scripts\python.exe" (
    echo Creating virtual environment first...
    python -m venv venv
    "venv\Scripts\python.exe" -m pip install -r "config\requirements.txt"
)

echo Installing PyInstaller into venv...
"venv\Scripts\python.exe" -m pip install pyinstaller

echo Packaging IK-Agent desktop launcher...
"venv\Scripts\python.exe" -m PyInstaller ^
    --noconfirm ^
    --clean ^
    --windowed ^
    --onedir ^
    --name "IK-Agent" ^
    --icon "assets\ik_agent.ico" ^
    app.py

if errorlevel 1 (
    echo [ERROR] PyInstaller build failed.
    pause
    exit /b 1
)

echo Copying runtime scripts, templates, and assets into dist\IK-Agent\...
copy /Y bot.py "dist\IK-Agent\" >nul
copy /Y brain_lock.py "dist\IK-Agent\" >nul
copy /Y teach_agent.py "dist\IK-Agent\" >nul
copy /Y agent_brain.default.json "dist\IK-Agent\" >nul
copy /Y Launch_IK_Agent.bat "dist\IK-Agent\" >nul
xcopy /E /I /Y config "dist\IK-Agent\config" >nul
xcopy /E /I /Y templates "dist\IK-Agent\templates" >nul
xcopy /E /I /Y assets "dist\IK-Agent\assets" >nul

echo.
echo Build complete!
echo Zip the folder "dist\IK-Agent" and upload it to GitHub Releases.
echo Users can extract and double-click "IK-Agent.exe" directly.
pause
