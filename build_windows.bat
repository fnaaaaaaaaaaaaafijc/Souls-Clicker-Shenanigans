@echo off
setlocal
cd /d "%~dp0"
title Souls Clicker Shenanigans - Build EXE

if not exist ".venv\Scripts\python.exe" (
    echo Creating the project Python environment...
    where py >nul 2>nul
    if not errorlevel 1 (
        py -3 -m venv .venv
    ) else (
        python -m venv .venv
    )
    if errorlevel 1 goto failed
)
set "PYTHON=%CD%\.venv\Scripts\python.exe"

echo Installing build and runtime dependencies...
"%PYTHON%" -m pip install -r requirements.txt pyinstaller pytest
if errorlevel 1 goto failed

echo Compiling application and tests...
"%PYTHON%" -m compileall -q main.py dev_launcher.py developer_tools.py release_manager.py core.py click_backend.py tests
if errorlevel 1 goto failed

echo Running automated tests...
"%PYTHON%" -m pytest -q
if errorlevel 1 goto failed

echo Building the Windows application...
"%PYTHON%" -m PyInstaller --noconfirm --clean --windowed --name "Souls Clicker Shenanigans" --collect-all pynput --collect-all PySide6 main.py
if errorlevel 1 goto failed

echo.
echo Build successful. Output: dist\Souls Clicker Shenanigans\
pause
exit /b 0

:failed
echo.
echo Build or verification failed. Review the error output above.
pause
exit /b 1
