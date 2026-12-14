@echo off
setlocal
cd /d "%~dp0"
if not exist "burst" mkdir "burst"

if not exist ".venv\Scripts\python.exe" (
  set "PY_CMD="
  python -c "import sys, venv" >nul 2>&1 && set "PY_CMD=python"
  if not defined PY_CMD (
    py -3 -c "import sys, venv" >nul 2>&1 && set "PY_CMD=py -3"
  )
  if not defined PY_CMD (
    echo Error: Python 3 with venv not found. Install Python 3 from https://www.python.org/downloads/
    pause
    exit /b 1
  )
  echo [1/2] Creating .venv and installing numpy, tifffile, pillow...
  %PY_CMD% -m venv .venv || (pause & exit /b 1)
  ".venv\Scripts\python.exe" -m pip install --quiet --upgrade pip
  ".venv\Scripts\python.exe" -m pip install --quiet numpy tifffile pillow || (pause & exit /b 1)
)

echo [2/2] Starting PhotonCamera Replay Studio...
".venv\Scripts\python.exe" replay_gui.py
if errorlevel 1 pause