#!/usr/bin/env bash
# KidGuard Local — one-command launcher (macOS / Linux)
set -u

cd "$(dirname "$0")" || exit 1

PORT="${PORT:-8000}"
# Keep the Chromium download beside the app so a cache cleanup cannot delete it.
export PLAYWRIGHT_BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH:-$PWD/.playwright-browsers}"
PYTHON_BIN="${PYTHON:-python3}"
SKIP_BROWSER="${SKIP_BROWSER:-0}"

say() { printf '\n\033[1;36m%s\033[0m\n' "$*"; }
fail() { printf '\n\033[1;31m%s\033[0m\n' "$*"; exit 1; }

command -v "$PYTHON_BIN" >/dev/null 2>&1 || fail "Python 3.10+ is required. Install it from https://www.python.org/downloads/ and run this script again."
"$PYTHON_BIN" - <<'PY' || fail "Python 3.10 or newer is required."
import sys
sys.exit(0 if sys.version_info >= (3, 10) else 1)
PY

if ! command -v node >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1; then
  fail "Node.js 20+ is required to build the dashboard. Install it from https://nodejs.org/ and run this script again."
fi

say "1/5 Preparing the local Python environment"
if [ ! -d .venv ]; then
  "$PYTHON_BIN" -m venv .venv || fail "Could not create the Python environment."
fi
# shellcheck disable=SC1091
. .venv/bin/activate

DEPS_STAMP=".venv/.kidguard-deps"
if [ ! -f "$DEPS_STAMP" ] || [ backend/requirements.txt -nt "$DEPS_STAMP" ]; then
  say "2/5 Installing backend dependencies (first run takes a few minutes)"
  python -m pip install --upgrade pip >/dev/null
  python -m pip install -r backend/requirements.txt || fail "Dependency installation failed. See the messages above."
  touch "$DEPS_STAMP"
else
  say "2/5 Backend dependencies already installed"
fi

say "3/5 Preparing the dashboard"
if [ ! -d frontend/node_modules ]; then
  (cd frontend && npm install) || fail "npm install failed. See the messages above."
fi
if [ ! -f frontend/dist/index.html ] || [ -n "$(find frontend/src frontend/index.html -newer frontend/dist/index.html -print -quit 2>/dev/null)" ]; then
  (cd frontend && npm run build) || fail "The dashboard build failed. See the messages above."
else
  echo "Dashboard build is up to date."
fi

say "4/5 Checking the local Chromium browser"
if ! python - <<'PY' >/dev/null 2>&1
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    browser.close()
PY
then
  playwright install chromium || fail "Could not download Chromium. Run 'playwright install chromium' manually."
fi

say "5/5 Starting KidGuard Local on http://127.0.0.1:${PORT}"
echo "Press Ctrl+C to stop."
if [ "$SKIP_BROWSER" != "1" ]; then
  ( sleep 2
    if command -v open >/dev/null 2>&1; then open "http://127.0.0.1:${PORT}" >/dev/null 2>&1
    elif command -v xdg-open >/dev/null 2>&1; then xdg-open "http://127.0.0.1:${PORT}" >/dev/null 2>&1
    fi ) &
fi

exec python -m uvicorn main:app --app-dir backend --host 127.0.0.1 --port "$PORT"
