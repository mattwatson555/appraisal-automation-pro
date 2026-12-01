@echo off
title AAP - DEBUG (console visible)
color 0E
cls
echo.
echo  ============================================================
echo    Appraisal Automation Professional - DEBUG LAUNCH
echo  ============================================================
echo.
echo  Running from Python so you can SEE errors and progress.
echo  (The normal Launch.bat hides this in a windowed .exe.)
echo.
echo  qPublic counties (Clay, Levy) write a debug log to:
echo     %TEMP%\aap_clay_debug.log
echo     %TEMP%\aap_levy_debug.log
echo.

python --version >nul 2>&1
if errorlevel 1 (
    echo  ERROR: Python not found. Install Python 3.11+ and re-run.
    pause
    exit /b 1
)

echo  Checking packages (quietly)...
python -m pip install customtkinter httpx beautifulsoup4 playwright certifi --quiet
echo  Ensuring Chromium is installed...
python -m playwright install chromium

echo.
echo  Launching app... (close the app window to return here)
echo  ------------------------------------------------------------
python app.py
echo  ------------------------------------------------------------
echo.
echo  App closed. If it crashed, the error is shown above.
pause
