@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Run run.bat or build_dev.bat first to create the project environment.
    pause
    exit /b 1
)
set "PYTHON=%CD%\.venv\Scripts\python.exe"
echo Compiling application and publisher modules...
"%PYTHON%" -m compileall -q main.py dev_launcher.py developer_tools.py release_manager.py core.py click_backend.py tests
if errorlevel 1 goto failed
echo Running automated test suite...
"%PYTHON%" -m pip install pytest
if errorlevel 1 goto failed
"%PYTHON%" -m pytest -q
if errorlevel 1 goto failed
echo.
echo All compilation and automated tests passed.
pause
exit /b 0
:failed
echo.
echo Verification failed. Review the error output above.
pause
exit /b 1
