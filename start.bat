@echo off
REM KidGuard Local - one-click launcher for Windows
setlocal enabledelayedexpansion
cd /d "%~dp0"

if "%PORT%"=="" set PORT=8000

echo.
echo [1/5] Checking Python
where python >nul 2>nul
if errorlevel 1 (
  echo Python 3.10+ is required. Install it from https://www.python.org/downloads/ and tick "Add Python to PATH".
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  python -m venv .venv
  if errorlevel 1 (
    echo Could not create the Python environment.
    pause
    exit /b 1
  )
)
set PY=.venv\Scripts\python.exe
rem Keep the Chromium download beside the app so a cache cleanup cannot delete it.
if "%PLAYWRIGHT_BROWSERS_PATH%"=="" set PLAYWRIGHT_BROWSERS_PATH=%CD%\.playwright-browsers

echo.
echo [2/5] Installing backend dependencies ^(first run takes a few minutes^)
if not exist ".venv\.kidguard-deps" (
  "%PY%" -m pip install --upgrade pip
  "%PY%" -m pip install -r backend\requirements.txt
  if errorlevel 1 (
    echo Dependency installation failed. See the messages above.
    pause
    exit /b 1
  )
  type nul > ".venv\.kidguard-deps"
)

echo.
echo [3/5] Preparing the dashboard
where npm >nul 2>nul
if errorlevel 1 (
  echo Node.js 20+ is required to build the dashboard. Install it from https://nodejs.org/.
  pause
  exit /b 1
)
if not exist "frontend\node_modules" (
  pushd frontend
  call npm install
  if errorlevel 1 (
    popd
    echo npm install failed.
    pause
    exit /b 1
  )
  popd
)
if not exist "frontend\dist\index.html" (
  pushd frontend
  call npm run build
  if errorlevel 1 (
    popd
    echo The dashboard build failed.
    pause
    exit /b 1
  )
  popd
)

echo.
echo [4/5] Checking the local Chromium browser
"%PY%" -c "from playwright.sync_api import sync_playwright; p=sync_playwright().start(); b=p.chromium.launch(headless=True); b.close(); p.stop()" >nul 2>nul
if errorlevel 1 (
  "%PY%" -m playwright install chromium
)

echo.
echo [5/5] Starting KidGuard Local on http://127.0.0.1:%PORT%
echo Press Ctrl+C to stop.
start "" "http://127.0.0.1:%PORT%"
"%PY%" -m uvicorn main:app --app-dir backend --host 127.0.0.1 --port %PORT%
pause
