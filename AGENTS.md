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
- `backend/discovery.py` — **text-only page discovery**: keyword fan-out (DuckDuckGo HTML endpoint or
  a local SearXNG) plus sitemap/link expansion, and `DiscoveryManager` (one background job:
  discover → scan). No engine here accepts a photo.
- `backend/scan_all.py` — the front page's one-button search: saved sites + keyword fan-out + saved
  pages through `DiscoveryManager`.
- `backend/scanner.py` — Playwright scan loop: scroll, collect `<img>`, download, match, evidence.
- `backend/sources.py` — the site roster: default sites, add/clear/restore, per-row status.
- `backend/scanner.py` — `STUB_PLATFORMS`/`STUB_IMAGE_LIMIT` flag a logged-out Facebook/Instagram
  stub (fewer than 25 images) as "not a real look", counted in `login_walls` and carried into the
  scan summary, so a clamped IP never reads as a clean profile.
- **Two discovery tracks, never one.** `child_name` drives `name_seeds.find()` and
  `text_pivot_keywords` drives the word fan-out; `discovery.DiscoveryRequest.child_name` and
  `scan_all.build_request()` keep them apart, and each lands in the report as its own `EngineRun`
  (`key="name"` vs `key="keywords"`). A name must never be inferred from a face: no local identity
  database exists and guessing one for a child is out of scope by design.
- **The name track reads the platforms, not a search engine.** No keyless engine answers a
  datacenter address (DuckDuckGo serves a bot check, Bing unrelated pages), so `name_seeds.py`
  reads `facebook.com/public/<Name>` and `instagram.com/<handle>/embed/` directly. One name is
  enough; handles are guessed (`barackobama`, `barack.obama`, `barack_`, `barack`) and accepted
  only when the embed's display name carries every typed word. A display name equal to its handle
  (`@oprah` → "Oprah") is a match, so strip the handle prefix only when words remain. Named
  profiles take the first queue slots, before the saved list. `/people/<Name>/<id>/` addresses go
  to the photo grid first — the page plugin answers them with a one-image stub.
- **Thumbnail pages get a second look.** `_should_try_archive(...)` fires on `checked <
  STUB_IMAGE_LIMIT` *or* `thumbnails_only`, where the page loop measures that flag as "faces were
  gated out and not one was scored" (206 px Facebook thumbnails cannot pass `face_min_pixels=64`).
  A page that ends that way is marked `partial` with `_thumbnail_page_note(...)` instead of a
  silent zero: ninety thumbnails must never read as a clean scan.
- `backend/archive.py` — the archive.org fallback for walled pages: `snapshot_for()` finds the
  closest capture, `media_url()` rewrites live CDN images to `/web/<stamp>im_/<orig>` (signed CDN
  links expire in minutes; the archived copy does not), `repair_media()` re-resolves an image to its
  own capture timestamp when the page's stamp 404s. Only `platforms.ARCHIVE_FALLBACK` platforms
  (Facebook, Instagram, X) qualify, and the `archive_fallback` setting turns the whole route off.
- `backend/platforms.py` — per-platform scan plans + HTML/JSON image extraction (Facebook,
  Instagram, TikTok, X, Reddit, Pinterest, YouTube, generic web), login-wall signals, account hints.
- `backend/browser.py` — Chromium (or Camoufox) launch/context, anonymous by design: no profile
  directory, no cookie jar, no session import. Media/font routing for speed.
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
- `backend/paths.py` — every filesystem path (honours `KIDGUARD_DATA_DIR`, `KIDGUARD_DB_PATH`).
- `frontend/src` — `App.jsx` shell + hash routing, `api.js` client, `components/*` per step.
  `components/HomeScan.jsx` is the two-step front page (add a photo → scan the public web).
- `backend/text_pivot.py` — keyword discovery (DuckDuckGo HTML endpoint or a local SearXNG). Only
  words leave the machine; it never uploads a photo. Results are queued as watchlist rows with
  `discovered_via = "text pivot: <query>"`.
- `backend/scheduler.py` — daemon thread + `run_once()` over two SQLite-tracked jobs
  (`watchlist`, `text_pivot`); skips while a scan is running, records last status/message per job.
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

## Page discovery (words, never photos)

Flow: `POST /api/scan/all` → `DiscoveryManager` (thread) → discovery proposes pages →
`Scanner.run(entries)` verifies with the local matcher → findings carry `discovered_via`.

- **Nothing about the child leaves the machine.** Discovery is text-only: keywords go to a search
  engine, links come back, and the local matcher decides what actually matches. There is no
  reverse-image engine, no consent switch, and no code path that accepts a photo. Do not add one:
  the whole privacy promise rests on this.
- **Provider output is hostile.** `_route_filter` aborts media/font/document requests while
  harvesting result pages (results are in the HTML); redirect wrappers are unwrapped
  (`_unwrap`), chrome and asset URLs are dropped, everything is normalised through
  `database.normalize_media_url`, then capped by `discovery_max_candidates`.
- **Caps:** `discovery_max_pages` (default 40, max 200) bounds the scan; site expansion also caps
  sitemap children and same-host links. Rate limiting and the Playwright launch are owned by
  `browser.py`/`Scanner` — never add a second browser.
- **Honest status.** `snapshot()` exposes `stage`, per-engine `status`
  (`ok`/`empty`/`blocked`/`skipped`/`error`), `pages_done/pages_total`, `matches_found` (new only)
  and `duplicates` ("already in your list"). Keep the numbers derived from the scanner outcome so
  they add up.
- Tests (`tests/test_discovery.py`) cover sitemap expansion, the one-button flow, bulk review/export
  and one full job through the real manager + Chromium against a local fixture site.

## The one-button flow (front page)

`HomeScan.jsx` → `POST /api/vault/upload` → `POST /api/scan/all` (`scan_all.start`) →
`DiscoveryManager` → `GET /api/scan/all` (status) → findings.

- **The photo is a vault row, not a session upload.** There is no ephemeral-photo lifecycle: the
  photo the parent adds is the reference for this scan and every later one, which is what makes the
  side-by-side proof and re-scans work. Do not reintroduce temporary uploads.
- **A finding outlives its photo.** `matches.vault_photo_id` is nullable (`ON DELETE SET NULL`) and
  `matches.reference_rel` points at a copy of the reference photo the scanner writes into
  `evidence/pending/`. `evidence.reference_path()` prefers that copy, so the side-by-side proof,
  the report and the export bundle keep working after the photo is removed. Never read the reference
  through `vault_photos` alone.
- **A finding is identified by link + author, never by photo hash.** Two different links to the
  same picture are two findings (each is separately reportable); the same link on the same page from
  the same account is stored once, however many times the page repeats it or however often the page
  is re-scanned. `Scanner` asks `database.find_match_by_image()` first; it compares
  `normalize_media_url(image_url)` and `account_name`. Do not collapse distinct URLs by
  pHash — Pinterest-style size variants are different pages and the parent can act on each.
- **Every scanned site is reported.** `Scanner.on_source` fires once per entry with
  `{url,label,platform,status,images,matches,note}`; `DiscoveryManager._scan` pre-seeds
  `status["sources"]` with every entry as `queued` and `_source_done` fills them in. The front page
  renders it as a collapsible checklist (`SourceChecklist.jsx`) so nobody has to trust a count.

## Conventions and gotchas

- **Never add network calls beyond the scanned page.** Keyword fan-out sends *words* to a search
  engine only after the parent presses the button; the scheduler reuses that same path. The only
  other outbound requests are the opt-in accuracy packs (`models.install`: one HTTPS GET with a
  pinned SHA-256, stored in `data/models/`) and InsightFace fetching `~/.insightface/models` on
  first use. Both need an explicit action by the parent. No code may upload a photo, and matching
  stays local, always.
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
- **Scan state vocabulary is `complete` / `partial` / `login_wall` / `blocked_robots` / `empty` /
  `error` / `stopped`.** Older rows may say `blocked_auth`; `scanner.STATUS_ALIASES` maps it. The
  scan *job* still finishes (`state: "finished"`);
  per-source status is what carries the nuance. `coverage_json` holds the counters, and a page that
  offered pictures but scored none must never be `complete`.
- **Stop is a decision, not a failure.** A stopped job ends as `stopped` with "Search stopped by
  you." — never `error` / `Search failed: ScanStopped`. `DiscoveryManager._worker` and
  `ScanManager._worker` both check `_stop` before blaming the run; `test_discovery.py` pins it.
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
  (`evidence.clear_pending_findings`), so a test scan deletes the parent's pending findings. Point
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
- **Every new search starts clean.** `evidence.clear_pending_findings()` runs at the start of both
  scan entry points (`POST /api/scan/all`, `POST /api/scans/run`) and deletes `pending`
  matches plus their `evidence/pending` copies; `verified` (locked evidence) and `false_positive`
  (the ignore list) survive because the parent decided on them. `DiscoveryManager.mark_cleared()`
  carries the count into the scan snapshot as `cleared`, and both scan UIs say it out loud.
- **The site roster decides what a scan touches** (`backend/sources.py`, `sites` table,
  `database.DEFAULT_SITES`). Every row is a target: `kind='platform'` rows open their public front
  page, `kind='site'` rows are whatever the parent added, and the single `kind='internet'` row is
  the open-web row (keywords and saved links; it needs no permission because nothing is uploaded).
  A scan's entry list is
  `sources.roster_entries()` plus `sources.scan_seeds()` (which puts a saved profile ahead of its
  platform's front page). Seeding happens once, guarded by the `sites_seeded` setting, so
  *Clear all* stays cleared across restarts; `clear_all()` also drops saved watchlist links.
- **Clearing findings is not clearing memory.** `POST /api/matches/clear` deletes match rows and
  their evidence copies (through `evidence.remove_evidence`) but leaves the `dismissed` table
  alone: a false positive the parent already ruled on stays ignored. The dashboard always sends
  `keep_verified: false` — a clear is all-or-nothing, so no half-list is left behind.
- **`POST /api/search/reset` is the full broom** behind the scan page's *Clear everything*: findings
  (verified included), `evidence.remove_evidence` for each, every vault photo via
  `_delete_every_vault_photo`, `database.clear_dismissals()`, `discovery_manager.reset()` and
  `evidence.clear_scratch_files()`. It refuses with 409 mid-scan, and deliberately keeps the roster
  and settings: those are how to search, not what a search produced.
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
  `yt-dlp` for TikTok and Pinterest, `gallery-dl` for Instagram/Facebook (anonymous only — no
  cookie file exists), public `.json` for Reddit. Measured: a 364-pin Pinterest board walked 300 pins per scan vs a 120-image
  page cap; TikTok covers all come back with their post URLs.
- **Cursors, not re-reads.** `database.save_cursor/get_cursor` (`source_cursors` table) remembers the
  position; `_walk_feed` continues there and resets to 0 when a feed is exhausted so the newest posts
  are always re-read. Do not "improve" this by always restarting at 1 — that is what the cursor is for.
- **Screenshots are lazy.** Walked images are checked without a browser page; `_PostScreenshotPage`
  opens the post only when evidence is actually captured. Keep it that way: 300 page loads per scan
  is not acceptable politeness.
- **Never report an empty feed for a refused one.** `WalkResult.login_wall` + `note` carry the
  reason (login stub, refused, blocked). UI/API must show the reason (`sites.last_walked`,
  `last_walk_total`, `last_message`), because "scanned 22 images" without context was the exact
  complaint that started this work.
- Live tests are marked `live` (deselected by default): `pytest -m live backend/tests/test_deepwalk.py`
  reaches the real Pinterest/TikTok/gallery-dl endpoints.

## Public web search (text pivot)

- **A refused search is not an empty search.** DuckDuckGo's HTML endpoint answers this datacenter
  address with HTTP 202 plus an `anomaly` challenge page, which parses to zero result links. That
  used to look exactly like "no pages found"; `search_duckduckgo` now raises `SearchRefused` so the
  scan reports that the search never happened.
- **An engine that answers the wrong question is refused too.** `results_are_relevant()` requires
  most of the typed words to appear in the returned titles/URLs. From this network Bing served pages
  about "Abraham" for "Abraham Lincoln 1860 photograph" and about the car brand for
  "Lincoln daguerreotype 1860"; trusting those would spend the whole scan budget on the wrong pages.
- **Engines are a chain, not a choice.** `text_pivot_engines` is an ordered list (shipped default
  `duckduckgo,bing`); `discover_queries` moves to the next engine when one refuses or is ignored and
  reports the reason in `errors`. Never fall back to "0 results" when an engine was blocked.
- **One site cannot eat the scan.** `max_pages_per_site` (default 8) plus `_spread_by_site()` take
  pages one per host in turn. Wikipedia link expansion returned 50 of 60 pages in scan 38, which is
  why a Lincoln scan looked like a Wikipedia-only scan and found nothing anywhere else.
- **A page that holds the photo is the only proof of recall.** Network search cannot be validated
  from a blocked address: check the matcher against a page known to contain the photos (the
  `Abraham_Lincoln` article: 34 images compared, 7 distinct findings — 2 at 100 % pHash, 4 facial
  53–74 %, 1 visual lead).
- `plural()` in `discovery.py` handles "query"→"queries" and "match"→"matches"; use it for any
  user-facing count instead of `f"{n} {noun}s"`.

## Where to look (per-scan planning)

- **The target list is not a constant.** `backend/planner.py` asks an optional model (Ollama, or any
  OpenAI-compatible `/v1` endpoint) for public places and search words, then `_advisor_run()` in
  `discovery.py` turns that into an `EngineRun("advisor", ...)`. Its pages are ordinary scan
  candidates: the local matcher still decides every finding.
- **Only words are sent.** The prompt carries the parent's words, never a photo or a filename. Say so
  in any copy that touches this, because it is the promise the whole product rests on.
- **Refuse private hosts.** `planner._is_public_url()` drops `localhost`, `127.x`, `10.x`, `192.168.x`,
  `172.16-31.x`, `169.254.x` and `file://`, so a confused model cannot aim a scan at the user's own
  network. Keep that check on any new source that names URLs.
- **On out of the box, never required.** `advisor_enabled` defaults to true against
  `http://127.0.0.1:11434`, and `advisor_model` empty means "use whichever model is installed"
  (`planner.discover_model()` reads `/api/tags`, or `/models` for a `/v1` endpoint). A missing model
  is `status="off"` with a plain note — no warning, no engine row, no setup demanded of the parent —
  and the deterministic targets (saved sites, roster, keyword search) always remain in the plan.
- **Repository settings are not ours to change.** The token used in this
  environment can push code but gets 403 on rulesets, branch protection and
  topics. Anything in that space belongs in `scripts/protect-main.sh` for the
  owner to run, never in an agent's optimistic `gh api` call. `main` is
  owner-reviewed: pull request, code-owner approval, green `backend` and
  `frontend` jobs, no force push.
- **CI installs `requirements-dev.txt`, not just `requirements.txt`** (pytest and
  ruff live there), and installs Chromium with
  `PLAYWRIGHT_BROWSERS_PATH=$GITHUB_WORKSPACE/.playwright-browsers`, because
  `paths.py` pins browsers inside the project. Miss either and every browser
  test fails with "Executable doesn't exist".
- **Reverse image search is the only upload, and it sends a derivative.**
  `backend/reverse_image.py` builds a 320 px, EXIF-free copy in a temp folder,
  uploads it once per engine, and deletes it in a `finally`. The vault file is
  only ever read; `tests/test_reverse_image.py` and
  `test_the_only_upload_path_sends_a_stripped_copy` pin that down. Never send the
  original, never send it twice for the same photo, and never claim a provider
  can be made to delete an upload — none offers an endpoint for it.
- **Tests must never upload.** `conftest.py` sets `reverse_image_enabled: False`
  for every test; the engines are stubbed where the path is exercised.
- **Nothing that is local should need switching on.** `use_visual_leads` and `notarize_bundles`
  default to true and `ensure_accuracy_pack()` fetches the visual pack in the background on first
  start. The one thing that stays opt-in is anything that would send a photo off the machine.
- **Labels come from the source.** `EngineRun.labels` lets a source name its own pages
  ("Hilltop Primary gallery"); `entry_label()` prefers it over "Engine · host".
