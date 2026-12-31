"""End-to-end scanner tests against a real local website (headless Chromium)."""

from __future__ import annotations

import functools
import http.server
import threading
from pathlib import Path

import database
import paths
import pytest
import scanner
import vision_engine
from PIL import Image, ImageEnhance

pytest.importorskip("playwright.sync_api")


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args, **kwargs):
        pass


@pytest.fixture(scope="module")
def site_images(tmp_path_factory, request):
    """Build the images once per module, then serve them from a local server."""
    fixtures = (
        Path(request.fspath).parent / "fixtures" if hasattr(request, "fspath") else None
    )
    return fixtures


def _build_site(root: Path, face_a: Path, face_b: Path) -> None:
    (root / "photos").mkdir(parents=True)
    (root / "icons").mkdir(parents=True)
    base = vision_engine.load_image(face_a)
    other = vision_engine.load_image(face_b)

    # 1. A resized / re-compressed copy -> pHash match
    base.resize((base.width // 2, base.height // 2), Image.LANCZOS).save(
        root / "photos" / "leak_edited.jpg", quality=72
    )
    # 2. A cropped copy that also loads lazily -> pHash match
    base.crop(
        (int(base.width * 0.03), int(base.height * 0.03), base.width, base.height)
    ).save(root / "photos" / "lazy.jpg", quality=80)
    # 3. A strongly cropped copy -> pHash too far, face match expected
    base.crop(
        (int(base.width * 0.15), int(base.height * 0.15), base.width, base.height)
    ).save(root / "photos" / "face_only.jpg", quality=88)
    # 4. A different child -> must not match
    other.resize((other.width // 2, other.height // 2), Image.LANCZOS).save(
        root / "photos" / "other_child.jpg", quality=80
    )
    # 5. A CSS background image that is a brightness-shifted copy -> pHash match
    ImageEnhance.Brightness(base).enhance(1.05).save(
        root / "photos" / "background.jpg", quality=80
    )
    # 6. A tiny logo that must be skipped
    Image.new("RGB", (60, 60), (10, 200, 120)).save(root / "icons" / "logo.png")


def _index_html() -> str:
    return """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Daycare Photo Gallery</title>
  <meta property="og:site_name" content="Little Sprouts Daycare">
</head>
<body>
  <div role="dialog" aria-label="Cookie dialog" style="position:fixed;inset:0;background:rgba(0,0,0,.65);z-index:99999;padding:40px">
    <button aria-label="Close">x</button>
    <p>We value your privacy. Accept all cookies.</p>
  </div>
  <h1>Little Sprouts Daycare</h1>
  <a href="/about">About us</a>
  <img src="photos/leak_edited.jpg" width="400" height="500" alt="sports day">
  <img src="photos/lazy.jpg" data-src="photos/lazy.jpg" width="300" height="380" alt="lazy loaded">
  <img src="photos/face_only.jpg" width="420" height="520" alt="group photo">
  <img src="photos/other_child.jpg" width="360" height="460" alt="another child">
  <img src="icons/logo.png" width="60" height="60" alt="logo">
  <div style="width:600px;height:700px;background-image:url('photos/background.jpg');background-size:cover"></div>
  <a href="photos/leak_edited.jpg">open full size</a>
</body>
</html>
"""


def _duplicates_html() -> str:
    return """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Sports day album</title>
  <meta property="og:site_name" content="Little Sprouts Daycare">
</head>
<body>
  <h1>Little Sprouts Daycare</h1>
  <img src="photos/leak_edited.jpg" width="400" height="500" alt="sports day">
  <div style="width:500px;height:600px;background-image:url('photos/leak_edited.jpg');background-size:cover"></div>
  <img src="photos/lazy.jpg" width="300" height="380" alt="same photo, second link">
</body>
</html>
"""


def _login_wall_html() -> str:
    return """<!doctype html>
<html><head><title>Profile - Example Social</title></head>
<body>
  <h1>Example Social</h1>
  <p>Log in to continue. Please log in to see more photos from this profile.</p>
  <img src="photos/leak_edited.jpg" width="400" height="500" alt="photo">
</body></html>
"""


@pytest.fixture
def site(tmp_path, face_a, face_b):
    root = tmp_path / "site"
    root.mkdir()
    _build_site(root, face_a, face_b)
    (root / "index.html").write_text(_index_html(), encoding="utf-8")
    (root / "duplicates.html").write_text(_duplicates_html(), encoding="utf-8")
    (root / "login_wall.html").write_text(_login_wall_html(), encoding="utf-8")

    handler = functools.partial(_QuietHandler, directory=str(root))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def vaulted_child(face_a):
    from main import _ingest_photo

    result = _ingest_photo(face_a, "child_reference.jpg")
    assert result["added"] is True
    return result["photo"]


def _scan(entry: dict, *, settings_override: dict | None = None) -> scanner.Scanner:
    settings = database.get_settings()
    settings.update({"page_delay_min": 0, "page_delay_max": 0, "scroll_steps": 0})
    settings.update(settings_override or {})
    scan_id = database.create_scan(1)
    runner = scanner.Scanner(
        settings=settings,
        vault_index=database.vault_index(),
        scan_id=scan_id,
        log=lambda level, message: None,
        stop_event=threading.Event(),
    )
    runner.run([entry])
    return runner


def test_scan_finds_matches_and_saves_evidence(site, vaulted_child):
    entry = database.add_watchlist_entry("Local Daycare Blog", f"{site}/index.html")
    settings = database.get_settings()

    scan_id = database.create_scan(1)
    logs: list[tuple[str, str]] = []
    runner = scanner.Scanner(
        settings={
            **settings,
            "page_delay_min": 0,
            "page_delay_max": 0,
            "scroll_steps": 1,
        },
        vault_index=database.vault_index(),
        scan_id=scan_id,
        log=lambda level, message: logs.append((level, message)),
        stop_event=threading.Event(),
    )
    outcome = runner.run([entry])

    assert outcome.status == "complete"
    assert outcome.pages_scanned == 1
    assert outcome.images_scanned >= 4
    assert outcome.matches_found >= 3

    matches = database.list_matches(status="all")
    assert len(matches) == outcome.matches_found
    types = {match["match_type"] for match in matches}
    assert "edited" in types or "exact" in types
    assert "facial" in types, types

    urls = " ".join(match["image_url"] for match in matches)
    assert "logo.png" not in urls
    assert "other_child.jpg" not in urls

    for match in matches:
        assert match["page_url"].startswith("http://127.0.0.1")
        assert match["account_name"] == "Little Sprouts Daycare"
        assert match["page_title"] == "Daycare Photo Gallery"
        assert match["domain"] == "127.0.0.1"
        assert match["vault_photo_id"] == vaulted_child["id"]
        assert match["status"] == "pending"
        screenshot = paths.from_rel(match["screenshot_rel"])
        found = paths.from_rel(match["image_rel"])
        assert screenshot and screenshot.exists() and screenshot.stat().st_size > 5000
        assert found and found.exists() and found.stat().st_size > 1000
        assert "%" not in match["reason"] or "similarity" in match["reason"]

    assert any(level == "match" for level, _ in logs)
    assert any("dismissed a popup" in message for _, message in logs)
    # Temp download cache must be empty again.
    assert list(paths.tmp_scan_dir().glob("candidate_*")) == []

    stored = database.get_watchlist_entry(entry["id"])
    assert stored["last_scan_status"] == "complete"
    assert stored["last_scanned_at"] is not None


def test_login_wall_is_reported_as_partial_scan(site, vaulted_child):
    entry = database.add_watchlist_entry(
        "Login wall profile", f"{site}/login_wall.html"
    )
    _scan(entry)

    stored = database.get_watchlist_entry(entry["id"])
    # The fixture shows a login-ish notice *and* public images, so the scan is
    # reported as partial: evidence was captured, but the page was limited.
    assert stored["last_scan_status"] == "partial"
    assert "Login wall encountered - partial scan" in stored["last_scan_message"]


def test_unreachable_url_is_recorded_as_error(tmp_path, vaulted_child):
    entry = database.add_watchlist_entry("Dead link", "http://127.0.0.1:9/nowhere")
    runner = _scan(entry, settings_override={"page_delay_min": 0, "page_delay_max": 0})
    stored = database.get_watchlist_entry(entry["id"])
    assert stored["last_scan_status"] == "error"
    assert stored["last_scan_message"]
    assert runner.outcome.matches_found == 0


def test_http_error_is_recorded_as_error(site, vaulted_child):
    """A page answering 404 is a failed scan, not a crash in the scan loop."""
    entry = database.add_watchlist_entry("Gone page", f"{site}/gone.html")
    runner = _scan(entry)

    stored = database.get_watchlist_entry(entry["id"])
    assert stored["last_scan_status"] == "error"
    assert "404" in stored["last_scan_message"]
    assert runner.outcome.matches_found == 0


def test_repeated_scan_does_not_duplicate_findings(site, vaulted_child):
    entry = database.add_watchlist_entry("Repeatable blog", f"{site}/index.html")
    first = _scan(entry)
    assert first.outcome.matches_found >= 3
    rows_after_first = len(database.list_matches(status="all"))

    second = _scan(entry)
    assert second.outcome.matches_found == 0
    assert len(database.list_matches(status="all")) == rows_after_first
    # The same image on a *different* page is still a separate, relevant finding.
    other_entry = database.add_watchlist_entry("Second blog", f"{site}/login_wall.html")
    third = _scan(other_entry)
    assert third.outcome.matches_found >= 1
    assert len(database.list_matches(status="all")) > rows_after_first


def test_one_finding_per_link_even_when_the_page_repeats_the_image(site, vaulted_child):
    """Same link twice is a duplicate; the same photo behind another link is not."""
    entry = database.add_watchlist_entry("Album page", f"{site}/duplicates.html")
    runner = _scan(entry)

    found = database.list_matches(status="all")
    links = [match["image_url"] for match in found]
    assert len(links) == len(set(links)) == 2, links
    assert any(link.endswith("/photos/leak_edited.jpg") for link in links)
    assert any(link.endswith("/photos/lazy.jpg") for link in links)
    assert runner.outcome.matches_found == 2


def test_scan_reports_each_site_as_it_finishes(site, vaulted_child):
    """The UI shows a checklist, so every source reports what it yielded."""
    entry = database.add_watchlist_entry("Local Daycare Blog", f"{site}/index.html")
    seen: list[dict] = []
    settings = database.get_settings()
    settings.update({"page_delay_min": 0, "page_delay_max": 0, "scroll_steps": 0})
    runner = scanner.Scanner(
        settings=settings,
        vault_index=database.vault_index(),
        scan_id=database.create_scan(1),
        log=lambda level, message: None,
        on_source=seen.append,
        stop_event=threading.Event(),
    )
    runner.run([entry])

    assert len(seen) == 1
    source = seen[0]
    assert source["url"] == f"{site}/index.html"
    assert source["label"] == "Local Daycare Blog"
    assert source["status"] == "complete"
    assert source["images"] >= 4
    assert source["matches"] >= 3


def test_false_positive_is_ignored_on_the_next_scan(site, vaulted_child):
    entry = database.add_watchlist_entry("Repeat scan blog", f"{site}/index.html")
    first = _scan(entry)
    assert first.outcome.matches_found >= 3

    for match in database.list_matches(status="all"):
        from main import _found_phash

        database.add_dismissal(
            match_id=match["id"],
            vault_photo_id=int(match["vault_photo_id"]),
            found_phash=_found_phash(match),
            image_url=match["image_url"],
            page_url=match["page_url"],
        )
        database.update_match(
            match["id"], status="false_positive", reviewed_at=database.utcnow()
        )

    second = _scan(entry)
    assert second.outcome.matches_found == 0
    assert len(database.list_matches(status="all")) == first.outcome.matches_found


def test_image_cap_and_min_dimension_settings(site, vaulted_child):
    entry = database.add_watchlist_entry("Capped scan", f"{site}/index.html")
    runner = _scan(
        entry, settings_override={"max_images_per_page": 1, "min_image_dimension": 300}
    )
    assert runner.outcome.images_scanned <= 1


def test_every_picture_picked_up_is_counted_even_when_it_is_refused(
    site, vaulted_child
):
    """A page of thumbnails must still show movement, not a frozen counter."""
    entry = database.add_watchlist_entry("Thumbnails", f"{site}/index.html")
    runner = _scan(entry, settings_override={"min_image_dimension": 4000})
    assert runner.outcome.images_tried > 0, "candidates were picked up"
    assert runner.outcome.images_scanned == 0, "all were too small to score"


def test_the_page_time_budget_is_clamped():
    settings = database.update_settings({"max_seconds_per_page": 5})
    assert settings["max_seconds_per_page"] == 30
    settings = database.update_settings({"max_seconds_per_page": 99999})
    assert settings["max_seconds_per_page"] == 900


# --------------------------------------------------------------------------- #
# Feed walking. The discovery call is the one stub (it would hit the real
# platform); downloading, hashing, face checks, evidence and cursors are real.
# --------------------------------------------------------------------------- #
def _walk_result(items, *, posts, total, exhausted, login_wall=False, note=""):
    import deepwalk

    result = deepwalk.WalkResult(
        platform="pinterest",
        engine="stub",
        url="https://www.pinterest.com/someone/board/",
        posts_walked=posts,
        posts_total=total,
        exhausted=exhausted,
        login_wall=login_wall,
        note=note,
    )
    result.items = list(items)
    return result


def _walking_scan(entry, monkeypatch, walk, *, limit=50):
    import deepwalk

    monkeypatch.setattr(deepwalk, "can_walk", lambda *a, **k: True)
    monkeypatch.setattr(deepwalk, "walk", lambda *a, **k: walk)
    logs: list[tuple[str, str]] = []
    settings = {
        **database.get_settings(),
        "page_delay_min": 0,
        "page_delay_max": 0,
        "scroll_steps": 0,
        "deep_walk": True,
        "deep_walk_limit": limit,
    }
    runner = scanner.Scanner(
        settings=settings,
        vault_index=database.vault_index(),
        scan_id=database.create_scan(1),
        log=lambda level, message: logs.append((level, message)),
        stop_event=threading.Event(),
    )
    return runner, logs, runner.run([entry])


def test_feed_walk_checks_enumerated_images_and_records_how_far_it_went(
    site, vaulted_child, monkeypatch
):
    import deepwalk

    items = [
        deepwalk.WalkItem(
            image_url=f"{site}/photos/{'leak_edited.jpg' if index == 0 else 'other_child.jpg'}",
            post_url=f"{site}/pin/{index}",
            account="Board Owner",
            title=f"Pin {index}",
        )
        for index in range(25)
    ]
    entry = database.add_watchlist_entry("Somebody's board", f"{site}/board")
    _runner, logs, outcome = _walking_scan(
        entry,
        monkeypatch,
        _walk_result(items, posts=25, total=40, exhausted=False),
    )

    assert outcome.images_scanned == 25
    assert outcome.matches_found == 1
    found = database.list_matches(status="all")[0]
    assert found["image_url"].endswith("leak_edited.jpg")
    assert found["page_url"].endswith("/pin/0")
    assert found["account_name"] == "Board Owner"
    assert found["capture_tier"] == "feed"
    assert found["discovered_via"] == "feed walk"
    assert paths.from_rel(found["screenshot_rel"]).exists()
    assert database.get_cursor(entry["url"])["position"] == 25
    stored = database.get_watchlist_entry(entry["id"])
    assert "walked 25 of ~40 posts" in stored["last_scan_message"]
    assert any("skipping the single-page view" in message for _, message in logs)


def test_feed_walk_that_reaches_the_end_restarts_from_the_newest_post(
    site, vaulted_child, monkeypatch
):
    import deepwalk

    items = [
        deepwalk.WalkItem(
            image_url=f"{site}/photos/other_child.jpg",
            post_url=f"{site}/pin/{index}",
            account="Board Owner",
        )
        for index in range(25)
    ]
    entry = database.add_watchlist_entry("Big board", f"{site}/big-board")
    _, logs, _ = _walking_scan(
        entry,
        monkeypatch,
        _walk_result(items, posts=25, total=25, exhausted=True),
    )

    cursor = database.get_cursor(entry["url"])
    assert cursor["position"] == 0, "an exhausted feed restarts from the newest post"
    assert cursor["exhausted"] == 1
    assert any("end of feed reached" in message for _, message in logs)


def test_feed_walk_without_a_reachable_feed_still_scans_the_page(
    site, vaulted_child, monkeypatch
):
    entry = database.add_watchlist_entry("Public profile", f"{site}/index.html")
    _, logs, outcome = _walking_scan(
        entry,
        monkeypatch,
        _walk_result(
            [],
            posts=0,
            total=None,
            exhausted=False,
            login_wall=True,
            note="This site only shows a login stub to visitors.",
        ),
    )

    assert outcome.matches_found >= 3, "the page view must still run"
    assert any("login stub" in message for _, message in logs)


def test_face_check_allowance_running_out_is_reported(site, vaulted_child):
    """Photos past the cap must still be hash-checked, and the gap must be logged."""
    entry = database.add_watchlist_entry(
        "Daycare with many photos", f"{site}/index.html"
    )
    settings = database.get_settings()
    logs: list[tuple[str, str]] = []
    runner = scanner.Scanner(
        settings={
            **settings,
            "page_delay_min": 0,
            "page_delay_max": 0,
            "scroll_steps": 0,
            "max_faces_per_page": 1,
        },
        vault_index=database.vault_index(),
        scan_id=database.create_scan(1),
        log=lambda level, message: logs.append((level, message)),
        stop_event=threading.Event(),
    )
    outcome = runner.run([entry])

    assert outcome.status == "complete"
    notices = [message for level, message in logs if "compared by hash only" in message]
    assert len(notices) == 1, notices
    assert "1" in notices[0]
    # The hash-only photos still produced findings, so the cap narrows the
    # identity check without dropping the page.
    assert outcome.matches_found >= 1
    matches = database.list_matches(status="all")
    assert all(match["match_type"] != "facial" for match in matches)


def test_summary_says_a_stub_is_not_the_profile():
    """Three pictures from Facebook must not read as "we checked the profile"."""
    runner = scanner.Scanner(settings={}, vault_index=[])
    runner.outcome.images_scanned = 3
    runner.outcome.pages_scanned = 1
    runner.outcome.login_walls = 1
    runner.outcome.notes.append(
        "Facebook showed only 3 picture(s), so this was not a real look at the profile."
    )

    message = runner._summary_message()

    assert "0 match(es) found" in message
    assert "only 3 picture(s)" in message
    assert "not a real look" in message


def test_summary_is_honest_about_a_login_wall_without_offering_a_login():
    runner = scanner.Scanner(settings={}, vault_index=[])
    runner.outcome.images_scanned = 84
    runner.outcome.pages_scanned = 1
    runner.outcome.login_walls = 1

    message = runner._summary_message()

    assert "public preview" in message
    assert "never signs in" in message
    assert "own browser session" not in message


def test_robots_respect_policy_skips_the_page(site, vaulted_child, monkeypatch):
    """Under "respect", a disallowed page is never opened, and the entry says so."""
    import robots as robots_module

    monkeypatch.setattr(
        robots_module,
        "check",
        lambda url, policy="user_initiated": (
            False,
            "robots.txt asks crawlers not to fetch this page. KidGuard stopped.",
        ),
    )
    entry = database.add_watchlist_entry("Blocked Blog", f"{site}/index.html")

    runner = _scan(entry, settings_override={"robots_policy": "respect"})

    assert runner.outcome.matches_found == 0
    assert runner.outcome.pages_scanned == 1
    stored = database.get_watchlist_entry(int(entry["id"]))
    assert stored["last_scan_status"] == "blocked_robots"
    assert "robots.txt" in stored["last_scan_message"]


def test_robots_note_travels_with_the_finding(site, vaulted_child, monkeypatch):
    """Under the default policy the page is read, and the objection is recorded."""
    import robots as robots_module

    monkeypatch.setattr(
        robots_module,
        "check",
        lambda url, policy="user_initiated": (
            True,
            "robots.txt asks crawlers not to fetch this page; it was fetched once.",
        ),
    )
    entry = database.add_watchlist_entry("Daycare Blog", f"{site}/index.html")

    runner = _scan(entry)

    assert runner.outcome.matches_found >= 1
    match = database.list_matches()[0]
    assert "fetched once" in match["capture_policy"]
