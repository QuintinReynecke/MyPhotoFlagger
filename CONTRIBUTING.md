# Contributing to KidGuard Local

Thanks for helping. KidGuard exists so a parent can find out where their child's
photos have been posted without handing those photos to a company. That purpose
sets the rules below.

## The rules that cannot be broken

A pull request that breaks one of these will be closed, however good the rest of
it is.

1. **The vault original never leaves the machine.** No upload, no sync, no
   backup, no telemetry that carries pixels. The one upload path is
   `backend/reverse_image.py`, and it sends a 320 px re-encoded copy with EXIF
   stripped, built in a temp folder and deleted in a `finally`.
2. **No cloud, no paid API, no account.** Everything runs from the local SQLite
   database and the local models in `data/models/`.
3. **No logins and no captcha solving.** Public pages only. A wall is reported
   as a partial scan, never worked around.
4. **Detection and evidence only.** Phase 1 does not file reports or send
   takedowns. If you want that, open an issue first so it can be designed
   properly.

## Getting set up

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements.txt
playwright install chromium
cd frontend && npm install && npm run build && cd ..
./start.sh
```

The app is at <http://127.0.0.1:12000>. On first start it downloads the visual
accuracy pack (~24 MB) into `data/models/` in the background.

## Before you open a pull request

```bash
.venv/bin/ruff check backend
.venv/bin/python -m pytest backend/tests
cd frontend && npm run build
```

All three must pass. The suite is ~290 tests and takes about three minutes; it
runs the real Playwright browser against local fixture sites, so it needs
`playwright install chromium` first.

Tests never upload anything: `backend/tests/conftest.py` switches reverse image
search off for the whole run, and the upload path is tested with stubbed engines
in `backend/tests/test_reverse_image.py`.

## How changes reach `main`

`main` is protected. **Only the repository owners review and merge.**

- Work on a branch in your fork, then open a pull request against `main`.
- Direct pushes, force pushes and branch deletion are rejected by the ruleset in
  `scripts/protect-main.sh`.
- One approving review from a code owner (`.github/CODEOWNERS`) is required, and
  a new push dismisses the old approval, so an approval always refers to the code
  that is actually being merged.
- The `backend` and `frontend` jobs from `.github/workflows/ci.yml` must pass.
  They run the same three checks listed above, so a green pull request is one an
  owner can read quickly.
- Merging is done with squash or a merge commit by an owner. Do not merge your
  own pull request.

If a pull request goes quiet, it is usually waiting for an owner rather than
being ignored. A comment is fine.

## Writing a good pull request

- Say what a parent will notice, not just what changed.
- One concern per pull request. A privacy fix and a UI refresh are two pull
  requests.
- Commit subjects are imperative and specific: `Report a login wall instead of
  an empty scan`, not `fixes`.
- If you change behaviour a parent can see, update `README.md` in the same pull
  request. The README is the manual.
- Add a test that fails without your change. For a bug, that test is the proof
  the bug was real.

## Where to ask

Open an issue. Questions about the privacy design are welcome in issues too —
they are the most useful kind of feedback this project can get.
