@echo off
setlocal
cd /d "%~dp0"

echo ============================================================
echo   Building Single Windows Installer (IK-Agent-Setup-x64.exe)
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
copy /Y learn_from_video.py "dist\IK-Agent\" >nul
copy /Y knowledge_capture.py "dist\IK-Agent\" >nul
copy /Y game_state.py "dist\IK-Agent\" >nul
copy /Y data_store.py "dist\IK-Agent\" >nul
copy /Y planner.py "dist\IK-Agent\" >nul
copy /Y memory.py "dist\IK-Agent\" >nul
copy /Y reliability.py "dist\IK-Agent\" >nul
copy /Y agent_brain.default.json "dist\IK-Agent\" >nul
copy /Y README.md "dist\IK-Agent\" >nul
xcopy /E /I /Y templates "dist\IK-Agent\templates" >nul
xcopy /E /I /Y assets "dist\IK-Agent\assets" >nul

set "ISCC_EXE="
where iscc >nul 2>nul && set "ISCC_EXE=iscc"
if "%ISCC_EXE%"=="" if exist "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" set "ISCC_EXE=C:\Program Files (x86)\Inno Setup 6\ISCC.exe"

if not "%ISCC_EXE%"=="" (
    echo.
    echo Building single Windows installer (dist\IK-Agent-Setup-x64.exe)...
    "%ISCC_EXE%" installer\IK-Agent-Setup.iss
    if errorlevel 1 (
        echo [ERROR] Inno Setup build failed.
        pause
        exit /b 1
    )
    echo.
    echo ============================================================
    echo   Build complete!
    echo   Single Installer : dist\IK-Agent-Setup-x64.exe
    echo ============================================================
) else (
    echo.
    echo [INFO] Inno Setup 6 was not found locally.
    echo        Built standalone folder at: dist\IK-Agent\IK-Agent.exe
    echo        Push a git tag to let GitHub Actions build dist\IK-Agent-Setup-x64.exe automatically!
)

echo.
echo To publish automatically on GitHub Releases:
echo   git tag v1.1.1
echo   git push origin v1.1.1
echo.
pause
