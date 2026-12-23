"""Coverage honesty: counters, expired links, and the "complete" promise."""

from __future__ import annotations

import functools
import http.server
import threading
from pathlib import Path

import database
import pytest
import scanner

pytest.importorskip("playwright.sync_api")


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args, **kwargs):
        pass


def _serve(root: Path):
    handler = functools.partial(_QuietHandler, directory=str(root))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, f"http://127.0.0.1:{server.server_address[1]}"


def _run(entry: dict) -> scanner.Scanner:
    settings = database.get_settings()
    settings.update({"page_delay_min": 0, "page_delay_max": 0, "scroll_steps": 0})
    runner = scanner.Scanner(
        settings=settings,
        vault_index=database.vault_index(),
        scan_id=database.create_scan(1),
        log=lambda level, message: None,
        stop_event=threading.Event(),
    )
    runner.run([entry])
    return runner


# --------------------------------------------------------------------------- #
# Prefetch: immediate download and expired URLs
# --------------------------------------------------------------------------- #
class _Response:
    def __init__(self, status: int, body: bytes = b"", headers=None):
        self.status = status
        self.ok = status < 400
        self.headers = headers or {"content-type": "image/jpeg"}
        self._body = body

    def body(self) -> bytes:
        return self._body


class _RequestContext:
    def __init__(self, responses: dict[str, _Response]):
        self.responses = responses

    def get(self, url: str, **_kwargs) -> _Response:
        return self.responses[url]


class _Context:
    def __init__(self, responses):
        self.request = _RequestContext(responses)


def test_prefetch_downloads_immediately_and_counts_expired_links():
    runner = scanner.Scanner(settings=database.get_settings(), vault_index=[])
    context = _Context(
        {
            "https://cdn.example/fresh.jpg": _Response(200, b"x" * 4096),
            "https://cdn.example/expired.jpg": _Response(410),
            "https://cdn.example/forbidden.jpg": _Response(403),
        }
    )
    candidates = [
        {"url": "https://cdn.example/fresh.jpg"},
        {"url": "https://cdn.example/expired.jpg"},
        {"url": "https://cdn.example/forbidden.jpg"},
    ]

    fetched = runner._prefetch_media(context, candidates, "https://example/page")

    assert list(fetched) == ["https://cdn.example/fresh.jpg"]
    assert fetched["https://cdn.example/fresh.jpg"].exists()
    assert runner.outcome.media_fetched == 1
    assert runner.outcome.expired_urls == 2
    assert any("expired" in warning for warning in runner.outcome.warnings)
    fetched["https://cdn.example/fresh.jpg"].unlink(missing_ok=True)


# --------------------------------------------------------------------------- #
# A page that offers pictures but yields no judgement is not "complete"
# --------------------------------------------------------------------------- #
def test_page_with_only_dead_images_is_partial_not_complete(tmp_path):
    root = tmp_path / "dead"
    root.mkdir()
    (root / "index.html").write_text(
        """<!doctype html><html><head><title>Daycare gallery</title></head>
        <body>
          <h1>Autumn trip</h1>
          <img src="missing-one.jpg" width="400" height="500">
          <img src="missing-two.jpg" width="400" height="500">
        </body></html>""",
        encoding="utf-8",
    )
    server, thread, base = _serve(root)
    try:
        entry = database.add_watchlist_entry("Dead gallery", f"{base}/index.html")
        runner = _run(entry)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    stored = database.get_watchlist_entry(entry["id"])
    assert stored["last_scan_status"] == "partial"
    assert runner.outcome.candidates_found >= 2
    assert runner.outcome.media_scored == 0
    assert any("not a real look" in warning for warning in runner.outcome.warnings)
    assert any("not a real look" in note for note in runner.outcome.notes)


def test_coverage_block_reports_capture_mode_and_counters():
    outcome = scanner.ScanOutcome(pages_scanned=1, candidates_found=4, media_scored=2)
    coverage = outcome.coverage()
    assert coverage["capture_mode"] == "automated"
    assert coverage["candidates_found"] == 4
    assert coverage["media_scored"] == 2
    assert set(outcome.counters()) == {
        "candidates_found",
        "media_fetched",
        "media_decoded",
        "media_gated_out",
        "media_scored",
        "faces_detected",
        "faces_scored",
        "faces_gated_out",
        "expired_urls",
    }


def test_status_aliases_keep_old_rows_readable():
    assert scanner.normalize_status("ok") == "complete"
    assert scanner.normalize_status("login_wall") == "login_wall"
    assert scanner.normalize_status("blocked_auth") == "login_wall"
    assert scanner.normalize_status("blocked_by_robots") == "blocked_robots"
    assert scanner.normalize_status("partial") == "partial"
