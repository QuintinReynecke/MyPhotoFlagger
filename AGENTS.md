# AGENTS.md — KidGuard Local

Local-only child-photo monitoring MVP. FastAPI + SQLite + InsightFace (CPU) + pHash backend,
React/Vite/Tailwind dashboard. Nothing may leave the machine: no cloud APIs, no telemetry.

## Layout

- `backend/main.py` — FastAPI app, `ScanManager` (thread + in-memory progress), SPA static serving.
- `backend/database.py` — SQLite schema/CRUD (`data/kidguard.db`), settings, dedupe helpers.
- `backend/vision_engine.py` — pHash + InsightFace `buffalo_s` embeddings + match decision rules.
- `backend/scanner.py` — Playwright scan loop: scroll, collect `<img>`, download, match, evidence.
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

# tests (52 tests; ~40 s because scanner tests drive real Chromium)
.venv/bin/python -m pytest -q

# lint/format (config in pyproject.toml)
.venv/bin/ruff check backend && .venv/bin/ruff format backend
```

## Conventions and gotchas

- **Never add network calls beyond the scanned page.** Model download (`~/.insightface/models`) is
  the only non-scan outbound request and happens once.
- **Match dedupe** is keyed on `(vault_photo_id, image_url, page_url)` via
  `database.find_match_by_image`; dismissed findings are skipped by `database.is_dismissed`.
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
