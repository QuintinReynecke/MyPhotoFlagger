# AGENTS.md — KidGuard Local

Local-only child-photo monitoring MVP. FastAPI + SQLite + InsightFace (CPU) + pHash backend,
React/Vite/Tailwind dashboard. Nothing may leave the machine: no cloud APIs, no telemetry.

## Working rules

- **Push after every change.** The moment a change is verified (lint, tests, build green — or the
  failure is understood and written down), commit it and `git push origin HEAD:main`. Work that only
  exists on disk is not backed up, so do not batch several stages into one late push; several small
  commits are better. Say in the reply what was pushed.
- Run `.venv/bin/ruff check backend`, `.venv/bin/python -m pytest -q` and `cd frontend && npm run
  build` before pushing anything that touches the backend or the UI.

## Layout

- `backend/main.py` — FastAPI app, `ScanManager` (thread + in-memory progress), SPA static serving.
- `backend/database.py` — SQLite schema/CRUD (`data/kidguard.db`), settings, dedupe helpers.
- `backend/vision_engine.py` — pHash (+ orientation/crop variants), InsightFace embeddings,
  optional DINOv2 visual vectors, and the match decision rules.
- `backend/models.py` — optional accuracy packs (registry, HTTPS + SHA-256 download, install/remove,
  runtime face-model switch, lazy DINOv2 session).
- `backend/discovery.py` — **Find online**: engine registry (`lens`, `yandex`, `expand`), consent
  gate, sitemap/link expansion, and `DiscoveryManager` (one background job: discover → scan).
- `backend/scanner.py` — Playwright scan loop: scroll, collect `<img>`, download, match, evidence.
- `backend/sources.py` — the site roster: default sites, add/clear/restore, per-row status.
- `backend/scanner.py` — `STUB_PLATFORMS`/`STUB_IMAGE_LIMIT` flag a logged-out Facebook/Instagram
  stub (fewer than 25 images) as "not a real look", counted in `login_walls` and carried into the
  scan summary, so a clamped IP never reads as a clean profile.
- `backend/platforms.py` — per-platform scan plans + HTML/JSON image extraction (Facebook,
  Instagram, TikTok, X, Reddit, Pinterest, YouTube, generic web), login-wall signals, account hints.
- `backend/browser.py` — Chromium launch/context, own-session profile + cookies, media/font routing.
- `backend/probe.py` — `POST /api/platforms/probe`: what an anonymous visitor can reach.
- `backend/evidence.py` — evidence folders, verification locking, reports, **BagIt** bundles
  (`bagit.make_bag`: payload under `data/`, `manifest-sha256.txt`), optional OpenTimestamps
  notarization of the finished zip (`notarize_bundles`), which sends only a digest.
- `backend/robots.py` — robots.txt via `protego`, cached 6 h per origin. Setting `robots_policy`:
  `user_initiated` (default) fetches the page once and records the objection in
  `matches.capture_policy`; `respect` skips the entry (`last_scan_status = "blocked_robots"`; older rows say
  `blocked_by_robots` and `scanner.STATUS_ALIASES` maps them);
  `ignore` skips the check. Facebook/Instagram disallow every profile path, so `respect` means no
  social scanning — that is why the default is not `respect`.
- `backend/extract.py` — "who posted it" from the page's own metadata (`trafilatura`), with junk
  author fields ("Authority control databases") filtered out; used as the last fallback for
  `account_name`.
- PDQ (`pdqhash`, 256-bit) is stored on `vault_photos.pdq_hash` and `matches.pdq_hash` and compared
  in `vision_engine.match_analysis` at ≤ `PDQ_MATCH_THRESHOLD` (0.10). It catches re-encoded and
  resized re-posts that pHash drifts away from; `pdq_distance`/`pdq_quality` travel into the
  evidence metadata.
- `backend/snapshot.py` — one-file page copy kept with each finding: `page.content()` with every
  `<img>` fetched through the browser context, shrunk to 900 px and inlined as a JPEG data URI.
  Tags are rewritten whole: `srcset` and `data-src`/`data-original` are dropped, a lazy URL is
  promoted to `src` first, and CSS `background-image: url(...)` is inlined too — a live scan showed
  that matching `\bsrc` in isolation read `data-src` as `src` and left a relative URL behind, which
  made the "self-contained" file depend on a page that may already be gone. Saved as `snapshot_*.html`, copied into the evidence
  bag as `page_snapshot.html`, and served as an attachment via `?kind=snapshot` so saved HTML never
  executes in the dashboard's origin.
- `backend/faces_opencv.py` — second face engine: YuNet detector + SFace 128-d recogniser from
  opencv_zoo (MIT + Apache-2.0 weights, pinned to commit `48b10fa`), models downloaded once into
  `data/models/`. Setting `face_engine` picks it; `face_embeddings.engine` records which engine made
  each vector and `match_analysis` refuses to compare vectors of different lengths.
  `POST /api/vault/faces/rebuild` re-reads the vault after a switch. `KIDGUARD_MODELS_DIR` lets
  tests share one download.
- `backend/self_test.py` — in-app engine self-test (`POST /api/test-pipeline`).
- `backend/session.py` — **the front page**: session uploads, `state()`, `start_quick_scan()`.
  Uploads are ephemeral vault rows (`vault_photos.ephemeral = 1`) in `data/session/`.
- `backend/paths.py` — every filesystem path (honours `KIDGUARD_DATA_DIR`, `KIDGUARD_DB_PATH`).
- `frontend/src` — `App.jsx` shell + hash routing, `api.js` client, `components/*` per step.
  `components/LocalCapture.jsx` is the browser-capture / saved-page / text-pivot / scheduler tab.
- `backend/ingest.py` — captures from the parent's own browser (`POST /api/ingest/browser-capture`,
  bearer token from `data/ingest_token`, localhost only) and saved pages (`.html`, `.mhtml`, `.zip`,
  no network). Records `capture_tier` (`browser_capture`, `archive_import`, `public`) and a
  `coverage_json` blob so a finding never overstates how it was obtained.
- `backend/text_pivot.py` — keyword discovery (DuckDuckGo HTML endpoint or a local SearXNG). Only
  words leave the machine; it never uploads a photo. Results are queued as watchlist rows with
  `discovered_via = "text pivot: <query>"`.
- `backend/scheduler.py` — daemon thread + `run_once()` over two SQLite-tracked jobs
  (`watchlist`, `text_pivot`); skips while a scan is running, records last status/message per job.
- `extension/` — MV3 capture extension (`content.js` reads, `background.js` fetches + posts,
  `popup.*` for token/results) plus `bookmarklet.js` for no-install capture.
- `scripts/eval_copy_recall.py`, `scripts/eval_face_calibration.py` — offline measurement of the
  copy pipeline and the face threshold. Never ship thresholds changed without running them.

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
.venv/bin/python -m pytest -q          # live network probes are deselected
.venv/bin/python -m pytest -m live     # opt-in: probes one real public page per platform

# lint/format (config in pyproject.toml)
.venv/bin/ruff check backend && .venv/bin/ruff format backend
```

## Find online (automatic discovery)

Flow: `POST /api/discover` → `DiscoveryManager` (thread) → engines propose pages →
`Scanner.run(entries)` verifies with the local matcher → findings carry `discovered_via`.

- **Engines are a registry, not code paths.** `ENGINES` in `discovery.py` holds `key`, `label`,
  `uploads_photo`, `harvest(page, image)` and `ready(settings)`. Adding an engine means adding one
  entry plus a `harvest` function; `DiscoveryEngine` is what the UI enumerates.
- **Consent is the product decision.** Reverse image search cannot work without handing the photo
  to the provider, so `lens`/`yandex` are unusable while
  `settings["allow_photo_upload_for_search"]` is false (default). The UI *locks* those engines and
  prunes them from the selection when the switch goes off — keep that behaviour; do not silently
  fall back to uploading anyway. `expand` never uploads and must stay consent-free.
- **Provider output is hostile.** `_route_filter` aborts media/font/document requests while
  harvesting result pages (results are in the HTML); redirect wrappers are unwrapped
  (`_unwrap`), chrome and asset URLs are dropped, everything is normalised through
  `database.normalize_media_url`, then capped by `discovery_max_candidates`.
- **Caps:** `discovery_max_pages` (default 40, max 200) bounds the scan; site expansion also caps
  sitemap children and same-host links. Rate limiting and the Playwright launch are still owned by
  `browser.py`/`Scanner` — never add a second browser.
- **Honest status.** `snapshot()` exposes `stage`, per-engine `status`
  (`ok`/`empty`/`blocked`/`skipped`/`error`), `pages_done/pages_total` (from `Scanner.pages_visited`,
  set in `_worker` after the scanner releases it), `matches_found` (new only) and `duplicates`
  ("already in your list"). Keep the numbers derived from the scanner outcome so they add up.
- Tests (`tests/test_discovery.py`) cover sitemap expansion, the consent gate, bulk review/export
  and one full job through the real manager + Chromium against a local fixture site.

## The one-button flow (front page)

`QuickScan.jsx` → `POST /api/quick/photos` → `POST /api/quick/scan` → `session.start_quick_scan`
→ `DiscoveryManager` → `POST /api/quick/finish` → `session.finish`.

- **Uploads survive the search, not the session.** The photo is a real `vault_photos` row flagged
  `ephemeral` so the matcher can use it unchanged. It is kept after the scan on purpose: the parent
  needs their own picture next to the suspect one. `session.finish()` (`POST /api/quick/finish`)
  deletes the row, its hashes, faces and file and resets the report; startup purges leftovers and
  `DELETE /api/quick/photos` deletes on demand. Never re-add a purge at the end of the scan.
- **A finding outlives its photo.** `matches.vault_photo_id` is nullable (`ON DELETE SET NULL`) and
  `matches.reference_rel` points at a copy of the reference photo the scanner writes into
  `evidence/pending/`. `evidence.reference_path()` prefers that copy, so the side-by-side proof,
  the report and the export bundle keep working after the upload is gone. Never read the reference
  through `vault_photos` alone.
- **Deleting a vault photo still deletes its findings** (`database.delete_vault_photo`) — that is
  the explicit "remove this photo and what came from it" action. Ephemeral purging goes through
  `purge_ephemeral_photos()` instead, which detaches instead of deleting.
- **A finding is identified by link + author, never by photo hash.** Two different links to the
  same picture are two findings (each is separately reportable); the same link on the same page from
  the same account is stored once, however many times the page repeats it or however often the page
  is re-scanned. `Scanner` asks `database.find_match_by_image()` first and
  `database.find_match_by_site()` for ephemeral entries (the photo id changes every session); both
  compare `normalize_media_url(image_url)` and `account_name`. Do not collapse distinct URLs by
  pHash — Pinterest-style size variants are different pages and the parent can act on each.
- **Every scanned site is reported.** `Scanner.on_source` fires once per entry with
  `{url,label,platform,status,images,matches,note}`; `DiscoveryManager._scan` pre-seeds
  `status["sources"]` with every entry as `queued` and `_source_done` fills them in. The front page
  renders it as a collapsible checklist (`SourceChecklist.jsx`) so nobody has to trust a count.
- **Consent still gates the engines.** `session.engines_available()` returns `expand` only without
  consent; with consent it returns `lens`, `yandex`, `expand`. The front page asks the consent
  question once and can run a saved-sites-only search in the meantime — keep that escape hatch,
  and keep telling the parent which of the two they got.

## Conventions and gotchas

- **Never add network calls beyond the scanned page.** Captures from the parent's own browser are
  inbound (`127.0.0.1` only, bearer token); text pivot sends keywords to a search engine only after
  the parent presses the button; the scheduler reuses those same two paths. The only other outbound requests are the
  opt-in accuracy packs (`models.install`: one HTTPS GET with a pinned SHA-256, stored in
  `data/models/`), InsightFace fetching `~/.insightface/models` on first use, and the reverse-image
  engines behind `allow_photo_upload_for_search` (off by default). All three need an explicit
  action by the parent; none may run on their own. Matching itself stays local, always.
- **The vault photo teaches a face, not a file.** Facial embedding similarity (512-d InsightFace,
  cosine) is what answers "is this my child in a photo I have never seen?"; pHash only catches
  copies of the uploaded file. Never describe the tool as "finding similar images" in UI copy or
  docs — the honest sentence is "it looks for that face in other pictures".
  Measured on `buffalo_s` with the bundled public-domain pair (`sample_data/portrait_a.jpg` 1863 vs
  `portrait_a2.jpg` 1860, two genuinely different photographs, pHash distance 32): **same person
  0.52**, different people **0.08** and **0.02**. Re-measure with
  `vision_engine.analyze_image(...).faces[0].embedding` + `cosine_similarity` before touching the
  threshold.
- **`face_similarity_threshold` default is 0.45, not 0.55.** At 0.55 the measured same-person pair
  (0.52) was *missed* — the exact case the product exists for. Raise it only when lookalikes flood
  the list; every finding shows its confidence % for that reason.
- **Shipped defaults are corrected once, not silently frozen.** `database.SETTINGS_VERSION` +
  `SETTING_CORRECTIONS` rewrite a stored value only while it still equals the superseded default,
  then bump the version. `init_db` must **not** seed `settings_version`: seeding it on an old
  database makes the stored version look current and hides the upgrade. Any new default correction
  needs an entry plus a test in `tests/test_database.py`.
- **`_process_image` returns `ImageOutcome`, never a bare tuple.** It grew a page-copy field, and
  both hand-unpacked call sites broke silently: the feed walk stopped after its first finding and
  the paste-a-link scan raised `TypeError` behind a 502. Named fields make the next field free.
- **Score, margin and tier are three different things.** `match_analysis` compares every scored
  face against the vault vectors of the *same* model, keeps best/second-best, and computes the
  runner-up margin. `review_tier` is `high_review` (clears `face_similarity_threshold` *and*
  `high_review_threshold` with `margin_floor`), `borderline`, or `visual_lead` (composition only).
  Never present a raw percentage as a probability: cosine similarity is not one.
- **A face that fails a gate is counted, not dropped.** `face_min_pixels`, `face_min_sharpness`,
  `face_max_yaw`, `face_max_pitch` and the model's detection score gate every face before scoring;
  failures land in `gated_faces` (JSON, with reason codes) and in the coverage counters. Silent
  dropping is how a "no match" starts lying.
- **Never compare vectors across engines.** `Face.model_id` + `Face.dim` gate comparisons; a mixed
  vault must produce no facial match rather than a confident wrong one.
- **The copy pipeline is measured, not assumed.** `scripts/eval_copy_recall.py` on the two fixtures
  gives pHash@10 recall 0.67 and PDQ@10% recall 0.33 over twelve synthetic edits — which is why
  orientation variants, PDQ and face matching all run together. Re-run before changing a threshold
  and quote the number in the commit.
- **A stub page must not record `ok`.** `STUB_PLATFORMS` + `STUB_IMAGE_LIMIT` catch a platform that
  serves a handful of pictures to logged-out visitors; that path now writes `partial` (and a note),
  because a green tick on a profile nobody read is the one thing a monitoring tool must not show.
- **The face-check cap is per page, not per scan** (`max_faces_per_page`, default 400, counts
  *images* that get a face pass, up to 5 faces each). Photos past the cap are still hash-checked,
  and `Scanner._note_face_budget` logs that once per page — a narrowing must never be silent.
- **`/api/test-pipeline` proves unseen-photo matching on every install.** `self_test.run_self_test`
  reports `metrics.unseen_photo` (the bundled 1863/1860 pair) even when the vault is full, because a
  vault copy alone cannot answer "will it find my child in a new photo?". Keep that metric when
  editing the face step.
- **Scan state vocabulary is `complete` / `partial` / `blocked_auth` / `blocked_robots` /
  `browser_assisted` / `empty` / `error`.** The scan *job* still finishes (`state: "finished"`);
  per-source status is what carries the nuance. `coverage_json` holds the counters, and a page that
  offered pictures but scored none must never be `complete`.
- **The Chromium build is pinned to `.playwright-browsers/` in the project root** (`paths.py`
  sets `PLAYWRIGHT_BROWSERS_PATH` at import, `start.sh`/`start.bat` export it). It used to live in
  `~/.cache/ms-playwright`, where any cache cleanup silently deleted it and every scan died. Keep
  that path when installing by hand: `PLAYWRIGHT_BROWSERS_PATH="$PWD/.playwright-browsers" python
  -m playwright install chromium`.
- **The Chromium build can vanish without the code changing.** `/api/health` carries
  `chromium.installed` (probed via `browser.chromium_status`, cached 60 s, refreshed after a
  download), and `POST /api/browser/install` runs `sys.executable -m playwright install chromium`
  single-flight under `browser._INSTALL_LOCK`. `BrowserBanner` shows on every tab while it is
  missing, because without it every scan dies with `SessionError` before touching a page. When
  testing that state, move `~/.cache/ms-playwright` aside and restart — do not uninstall.
- **Never run a verification scan against the live `data/` directory.** Every scan starts clean
  (`session.clear_earlier_findings`), so a test scan deletes the parent's pending findings. Point
  `KIDGUARD_DATA_DIR` at a temp dir and start a second server on another port instead.
- **One picture at several widths is one finding.** `database.normalize_media_url` strips size
  tokens (`250px-`, `236x`, `280x280_RS`, `w_500`) before comparing, because pages serve the same
  photo at several widths and a live Wikipedia scan otherwise reported the same picture three
  times. Genuinely different paths still differ.
- **Statues and masks match faces.** A live scan of a Wikipedia article flagged a photograph of a
  statue of the reference person at 48.5%. No cheap signal separates a sculpted face from a real
  one, so this stays a documented limit: confidence is shown and **False positive** hides it.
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
- **Every new search starts clean.** `session.clear_earlier_findings()` runs at the start of both
  scan entry points (`session.start_quick_scan`, `POST /api/scans/run`) and deletes `pending`
  matches plus their `evidence/pending` copies; `verified` (locked evidence) and `false_positive`
  (the ignore list) survive because the parent decided on them. `DiscoveryManager.mark_cleared()`
  carries the count into the scan snapshot as `cleared`, and both scan UIs say it out loud.
- **The site roster decides what a scan touches** (`backend/sources.py`, `sites` table,
  `database.DEFAULT_SITES`). Every row is a target: `kind='platform'` rows open their public front
  page, `kind='site'` rows are whatever the parent added, and the single `kind='internet'` row is
  the gate for the reverse-image engines (`sources.engines_for`). A scan's entry list is
  `sources.roster_entries()` plus `sources.scan_seeds()` (which puts a saved profile ahead of its
  platform's front page). Seeding happens once, guarded by the `sites_seeded` setting, so
  *Clear all* stays cleared across restarts; `clear_all()` also drops saved watchlist links.
- **Clearing findings is not clearing memory.** `POST /api/matches/clear` deletes match rows and
  their evidence copies (through `evidence.remove_evidence`) but leaves the `dismissed` table
  alone: a false positive the parent already ruled on stays ignored. `keep_verified` protects the
  locked `verified` evidence.
- **Roster health is written by the scanner, not by the UI** — `sources.record_outcome(source)` runs
  for every page the scanner finishes (matched by `site_id`, then by URL, then by platform key) and
  `sources.record_engines(runs)` fills the Internet row. Statuses are derived in
  `sources.list_sites()`, so a row never claims more than the last page it actually opened.
- **Tests never open the roster.** The `isolated_data` fixture calls
  `database.set_all_sites_enabled(False)`; a test that needs the defaults asks for the `roster`
  fixture. Without that, every scan in the suite would hit Instagram and Facebook for real.
- **Platform coverage is reported, not implied** (`discovery.platform_coverage`): one row per
  social platform (`facebook`, `instagram`, `tiktok`, `twitter`, `reddit`, `pinterest`, `youtube`)
  plus `web`, with `checked`/`waiting`/`failed`/`saved`/`missing` derived from the source records.
  Nothing is saved for a platform → the state is `missing`, and the checklist nudges the parent to
  add the profile link instead of quietly omitting the platform.
- **Evidence lifecycle:** `pending/` → `verified/match_<id>/` on verification; deleting a match
  removes its evidence folder. Bundle export (`?kind=bundle`) must stay gated on `status == "verified"` (409 otherwise). Bulk review reuses `_review_match` (main.py) so single and bulk paths
  cannot drift; bulk export (`POST /api/matches/bulk/export`) zips one `finding-<id>/` folder per
  verified id and 409s when none are verified.
- **Scan status is in memory.** After a restart `ScanManager.snapshot()` falls back to the last row
  in `scans` so the UI is not lying with "no scan has run yet".
- Matching rules live in `vision_engine.match_analysis` (pHash Hamming ≤ threshold, cosine ≥
  threshold, hash-coincidence guard, facial cross-check, visual-lead fallback). Keep reasons
  human-readable — they are shown verbatim in the UI and in `report.txt`. A `visual` match is a lead
  only: it must never gain the same wording as a confirmed hash/face hit.
- **Framing hashes.** `hashes_with_crops()` (vault side: original, rot90/180, mirror, mirror+rot90,
  4%/8% trims) and `hashes_with_orientations()` (candidate side) are stored in `vault_hashes`; the
  index carries them as `entry["phashes"]`. A distance of `0` on a non-original orientation is
  reported as `edited`, not `exact`. Backfill for older vaults runs at startup
  (`main.backfill_vault_index`).
- **Visual vectors** live in `visual_embeddings` (variant + float32 blob) and reach the matcher as
  `entry["visual_vectors"]` / `analysis.visual_embedding`. The scanner only computes a candidate
  embedding as a last resort (`Scanner.visual_ready` + no hash/face hit), and `match_analysis`
  consults it only when `settings["use_visual_leads"]` is on, so the ~70 ms/image cost is not paid
  on images that already matched.
- **Coverage must survive redesigns.** `platforms.extract_html` = platform extractor + an adaptive
  net (`srcset`, `<picture>`, CSS `url()`, JSON-LD, any image-looking URL in HTML/JSON, escaped
  `\/` links). Do not "fix" a broken adapter by adding another brittle class name: add a case to the
  adaptive net instead.
- **Scan order learns.** `database.record_source_outcome()` (per platform and per tier) feeds
  `database.tier_ranking()` into `platforms.plan(url, ranking=...)`; `database.source_health()`
  surfaces drift (`consecutive_empty >= 2`) and walls in the Scan tab. New adapters must keep
  recording through `_scan_entry` so this stays honest.
- Tests use per-test `KIDGUARD_DATA_DIR` (see `backend/tests/conftest.py`); the scanner tests start
  a real local HTTP server, so never stub Playwright.
- Frontend is plain JS + Tailwind v4 (`@tailwindcss/vite`); no component library, icons come from
  the local `Icon` map in `components/ui.jsx`.

## Feed walking (coverage beyond page one)

- **A page is not a profile.** Headless Chromium sees the first screen; a scan therefore walks the
  public feed first via `backend/deepwalk.py` (`deep_walk` setting, default on). Engine per platform:
  `yt-dlp` for TikTok and Pinterest, `gallery-dl` for Instagram/Facebook (needs the parent's own
  session, exported to `data/session/cookies.txt` by `browser.export_context_cookies`), public
  `.json` for Reddit. Measured: a 364-pin Pinterest board walked 300 pins per scan vs a 120-image
  page cap; TikTok covers all come back with their post URLs.
- **Cursors, not re-reads.** `database.save_cursor/get_cursor` (`source_cursors` table) remembers the
  position; `_walk_feed` continues there and resets to 0 when a feed is exhausted so the newest posts
  are always re-read. Do not "improve" this by always restarting at 1 — that is what the cursor is for.
- **Screenshots are lazy.** Walked images are checked without a browser page; `_PostScreenshotPage`
  opens the post only when evidence is actually captured. Keep it that way: 300 page loads per scan
  is not acceptable politeness.
- **Never report an empty feed for a refused one.** `WalkResult.needs_session` + `note` carry the
  reason (no session, expired session, blocked). UI/API must show the reason (`sites.last_walked`,
  `last_walk_total`, `last_message`), because "scanned 22 images" without context was the exact
  complaint that started this work.
- Live tests are marked `live` (deselected by default): `pytest -m live backend/tests/test_deepwalk.py`
  reaches the real Pinterest/TikTok/gallery-dl endpoints.
