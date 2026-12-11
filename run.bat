@echo off
setlocal
cd /d "%~dp0"
title Souls Clicker Shenanigans - Run from source

REM Create an isolated Python environment on the first run.
if not exist ".venv\Scripts\python.exe" (
    echo Setting up the local Python environment...
    where py >nul 2>nul
    if not errorlevel 1 (
        py -3 -m venv .venv
    ) else (
        where python >nul 2>nul
        if errorlevel 1 (
            echo Python 3 was not found. Install Python 3.10 or newer, then run this file again.
            echo https://www.python.org/downloads/windows/
            pause
            exit /b 1
        )
        python -m venv .venv
    )
    if errorlevel 1 (
        echo Could not create the virtual environment.
        pause
        exit /b 1
    )
)

set "PYTHON=%CD%\.venv\Scripts\python.exe"
echo Checking required packages...
"%PYTHON%" -m pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo Dependency installation failed. Check your internet connection and Python installation.
    pause
    exit /b 1
)

echo.
echo Launching Souls Clicker Shenanigans...
"%PYTHON%" main.py
if errorlevel 1 (
    echo.
    echo Souls Clicker Shenanigans exited with an error. The details are shown above.
    pause
)
endlocal
