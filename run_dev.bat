@echo off
setlocal
cd /d "%~dp0"
title Souls Clicker Shenanigans - DEV Source Run
if not exist ".venv\Scripts\python.exe" (
    echo Setting up the project environment...
    where py >nul 2>nul
    if not errorlevel 1 (py -3 -m venv .venv) else (python -m venv .venv)
    if errorlevel 1 goto failed
)
set "PYTHON=%CD%\.venv\Scripts\python.exe"
"%PYTHON%" -m pip install -r requirements.txt pytest pyinstaller
if errorlevel 1 goto failed
echo Launching Souls Clicker Shenanigans DEV...
"%PYTHON%" dev_launcher.py
if errorlevel 1 goto failed
endlocal
exit /b 0
:failed
echo Dev launch setup failed. Review the messages above.
pause
exit /b 1
