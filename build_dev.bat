@echo off
setlocal
cd /d "%~dp0"
title Souls Clicker Shenanigans - Build DEV Version
if not exist ".venv\Scripts\python.exe" (
    echo Creating project Python environment...
    where py >nul 2>nul
    if not errorlevel 1 (py -3 -m venv .venv) else (python -m venv .venv)
    if errorlevel 1 goto failed
)
set "PYTHON=%CD%\.venv\Scripts\python.exe"
echo Installing app, test, and build dependencies...
"%PYTHON%" -m pip install --upgrade pip
if errorlevel 1 goto failed
"%PYTHON%" -m pip install -r requirements.txt pytest pyinstaller
if errorlevel 1 goto failed
echo Running source compilation...
"%PYTHON%" -m compileall -q main.py dev_launcher.py developer_tools.py release_manager.py core.py click_backend.py tests
if errorlevel 1 goto failed
echo Running automated tests...
"%PYTHON%" -m pytest -q
if errorlevel 1 goto failed
echo Building separate Developer Edition...
"%PYTHON%" -m PyInstaller --noconfirm --clean --windowed --name "Souls Clicker Shenanigans Dev" --distpath "dist\dev" --workpath "build\dev\pyinstaller-work" --specpath "build\dev\spec" --collect-all pynput --collect-all PySide6 dev_launcher.py
if errorlevel 1 goto failed
echo.
echo DEV build complete: dist\dev\Souls Clicker Shenanigans Dev\
echo Keep the Dev folder inside this extracted project so it can locate source files and .venv to build stable releases.
pause
exit /b 0
:failed
echo.
echo Dev build or verification failed. Review the error output above.
pause
exit /b 1
