@echo off
title Appraisal Automation Professional — Installer
color 0B
cls

echo.
echo  ============================================================
echo    Appraisal Automation Professional  ^|  Setup ^& Build
echo  ============================================================
echo.
pause

:: ── Check Python ──────────────────────────────────────────────────────────
echo.
echo  [1/5] Checking Python...
python --version >nul 2>&1
if errorlevel 1 (
    echo  ERROR: Python not found.
    echo  Install Python 3.11+ from https://www.python.org/downloads/
    echo  Check "Add Python to PATH" during install.
    pause
    start https://www.python.org/downloads/
    exit /b 1
)
python --version && echo  OK.

:: ── Pip ───────────────────────────────────────────────────────────────────
echo.
echo  [2/5] Upgrading pip...
python -m pip install --upgrade pip --quiet

:: ── Packages ──────────────────────────────────────────────────────────────
echo.
echo  [3/5] Installing packages...
python -m pip install customtkinter httpx beautifulsoup4 playwright pyinstaller --quiet
if errorlevel 1 ( echo  ERROR: Install failed. && pause && exit /b 1 )
echo  OK.

:: ── Browser ───────────────────────────────────────────────────────────────
echo.
echo  [4/5] Installing browser engine (~150 MB)...
python -m playwright install chromium
echo  OK.

:: ── Build ─────────────────────────────────────────────────────────────────
echo.
echo  [5/5] Building AAP.exe...
echo  Takes 60-90 seconds...

python -m PyInstaller ^
  --onefile ^
  --windowed ^
  --name AAP ^
  --hidden-import customtkinter ^
  --hidden-import bs4 ^
  --hidden-import urllib ^
  --hidden-import ssl ^
  --hidden-import playwright ^
  --hidden-import playwright.sync_api ^
  --collect-data customtkinter ^
  --noconfirm ^
  app.py

if errorlevel 1 ( echo  ERROR: Build failed. && pause && exit /b 1 )

echo.
echo  ============================================================
echo    DONE!  dist\AAP.exe is ready.
echo  ============================================================
echo.
timeout /t 2 /nobreak >nul
start "" "dist\AAP.exe"
