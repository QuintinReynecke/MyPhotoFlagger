# AGENTS.md — KidGuard Local

Local-only child-photo monitoring MVP. FastAPI + SQLite + InsightFace (CPU) + pHash backend,
React/Vite/Tailwind dashboard. Nothing may leave the machine: no cloud APIs, no telemetry.

## Layout

- `backend/main.py` — FastAPI app, `ScanManager` (thread + in-memory progress), SPA static serving.
- `backend/database.py` — SQLite schema/CRUD (`data/kidguard.db`), settings, dedupe helpers.
- `backend/vision_engine.py` — pHash + InsightFace `buffalo_s` embeddings + match decision rules.
- `backend/scanner.py` — Playwright scan loop: scroll, collect `<img>`, download, match, evidence.
- `backend/platforms.py` — per-platform scan plans + HTML/JSON image extraction (Facebook,
  Instagram, TikTok, X, Reddit, Pinterest, YouTube, generic web), login-wall signals, account hints.
- `backend/browser.py` — Chromium launch/context, own-session profile + cookies, media/font routing.
- `backend/probe.py` — `POST /api/platforms/probe`: what an anonymous visitor can reach.
- `backend/evidence.py` — evidence folders, verification locking, reports, zip bundles.
- `backend/self_test.py` — in-app engine self-test (`POST /api/test-pipeline`).
- `backend/paths.py` — every filesystem path (honours `KIDGUARD_DATA_DIR`, `KIDGUARD_DB_PATH`).
- `frontend/src` — `App.jsx` shell + hash routing, `api.js` client, `components/*` per step.

## Commands

```bash
# backend deps + browser
.venv/bin/pip install -r backend/requirements-dev.txt
.venv/bin/playwright install chromium

# run (serves API + built dashboard on :8000)
.venv/bin/python -m uvicorn main:app --app-dir backend --port 8000

# frontend
cd frontend && npm install && npm run build   # npm run dev proxies /api -> :8000

# tests (~50 s because scanner tests drive real Chromium)
.venv/bin/python -m pytest -q

# lint/format (config in pyproject.toml)
.venv/bin/ruff check backend && .venv/bin/ruff format backend
```

## Conventions and gotchas

- **Never add network calls beyond the scanned page.** Model download (`~/.insightface/models`) is
  the only non-scan outbound request and happens once.
- **Match dedupe** is keyed on `(vault_photo_id, page_url)` plus a query-stripped image URL
  (`database.normalize_media_url`) because CDN tokens rotate — otherwise every re-scan of a TikTok
  or Facebook post duplicates the finding. Dismissed findings are skipped by `is_dismissed`.
- **Platform scan plans are tiered** (`platforms.plan`): plugin/embed/JSON views first, then the
  site's own page, then the lightweight mobile view. `Scanner._scan_entry` stops at the first tier
  that actually checked images; a login wall only makes a scan `partial`/`login_wall` when it hid
  the content and the tier was the site's own page (plugin/embed chrome always shows "log in").
- **Social adapters are pure functions** (`extract_html`/`extract_json`/`account_hint`/
  `account_from_url`) — keep them testable without a browser; `tests/test_platforms.py` covers them.
- **`entry["platform"]` overrides detection** for a watchlist row (used by tests to point an
  adapter at a local fixture server).
- **Evidence lifecycle:** `pending/` → `verified/match_<id>/` on verification; deleting a match
  removes its evidence folder. Bundle export (`?kind=bundle`) must stay gated on `status == "verified"` (409 otherwise).
- **Scan status is in memory.** After a restart `ScanManager.snapshot()` falls back to the last row
  in `scans` so the UI is not lying with "no scan has run yet".
- Matching rules live in `vision_engine.match_analysis` (pHash Hamming ≤ threshold, cosine ≥
  threshold, hash-coincidence guard, facial cross-check). Keep reasons human-readable — they are
  shown verbatim in the UI and in `report.txt`.
- Tests use per-test `KIDGUARD_DATA_DIR` (see `backend/tests/conftest.py`); the scanner tests start
  a real local HTTP server, so never stub Playwright.
- Frontend is plain JS + Tailwind v4 (`@tailwindcss/vite`); no component library, icons come from
  the local `Icon` map in `components/ui.jsx`.
