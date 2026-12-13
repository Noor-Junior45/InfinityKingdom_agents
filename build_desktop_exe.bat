@echo off
setlocal
cd /d "%~dp0"

echo ============================================================
echo   Building Standalone Windows Release (IK-Agent.exe)
echo ============================================================
echo.

if not exist "venv\Scripts\python.exe" (
    echo Creating virtual environment first...
    python -m venv venv
    if errorlevel 1 (
        echo [ERROR] Python 3.10-3.12 is required to build the release.
        pause
        exit /b 1
    )
)

echo Installing dependencies and PyInstaller into venv...
"venv\Scripts\python.exe" -m pip install --upgrade pip
"venv\Scripts\python.exe" -m pip install -r "config\requirements.txt" pyinstaller
if errorlevel 1 (
    echo [ERROR] Dependency installation failed.
    pause
    exit /b 1
)

echo.
echo Packaging standalone IK-Agent.exe via IK-Agent.spec...
"venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean IK-Agent.spec
if errorlevel 1 (
    echo [ERROR] PyInstaller build failed.
    pause
    exit /b 1
)

echo.
echo Copying runtime scripts, templates, and assets into dist\IK-Agent\...
copy /Y bot.py "dist\IK-Agent\" >nul
copy /Y brain_lock.py "dist\IK-Agent\" >nul
copy /Y teach_agent.py "dist\IK-Agent\" >nul
copy /Y agent_brain.default.json "dist\IK-Agent\" >nul
copy /Y README.md "dist\IK-Agent\" >nul
xcopy /E /I /Y templates "dist\IK-Agent\templates" >nul
xcopy /E /I /Y assets "dist\IK-Agent\assets" >nul

echo.
echo Creating portable ZIP archive (dist\IK-Agent-Windows-x64.zip)...
if exist "dist\IK-Agent-Windows-x64.zip" del /F /Q "dist\IK-Agent-Windows-x64.zip"
powershell -NoProfile -Command "Compress-Archive -Path 'dist\IK-Agent\*' -DestinationPath 'dist\IK-Agent-Windows-x64.zip' -Force"

where iscc >nul 2>nul
if not errorlevel 1 (
    echo Building Windows Setup Installer (dist\IK-Agent-Setup-x64.exe)...
    iscc installer\IK-Agent-Setup.iss
) else (
    echo [INFO] Inno Setup (iscc) not found locally — skipped Setup.exe.
    echo        GitHub Actions builds BOTH the portable ZIP and Setup.exe automatically!
)

echo.
echo ============================================================
echo   Build complete!
echo   - Portable ZIP : dist\IK-Agent-Windows-x64.zip
echo   - App folder   : dist\IK-Agent\IK-Agent.exe
echo ============================================================
echo.
echo To publish automatically on GitHub Releases:
echo   git tag v1.0.0
echo   git push origin v1.0.0
echo.
pause
