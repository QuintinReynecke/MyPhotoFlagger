"""The archive.org fallback: only a good public capture is worth opening."""

from __future__ import annotations

import archive
import platforms
import pytest

SNAPSHOT = "http://web.archive.org/web/20261205103121/https://www.instagram.com/nasa/"


@pytest.fixture(autouse=True)
def _fresh_cache():
    archive.reset_cache()
    yield
    archive.reset_cache()


def _payload(**closest):
    return {"url": "instagram.com/nasa/", "archived_snapshots": {"closest": closest}}


def test_a_captured_page_becomes_the_snapshot_url():
    payload = _payload(available=True, status="200", url=SNAPSHOT)
    assert archive._snapshot_from_payload(payload) == SNAPSHOT


def test_a_page_that_was_never_captured_is_skipped():
    assert archive._snapshot_from_payload({"archived_snapshots": {}}) is None


def test_an_archived_error_page_is_skipped():
    """A captured 404 would be an empty page pretending to be evidence."""
    payload = _payload(available=True, status="404", url=SNAPSHOT)
    assert archive._snapshot_from_payload(payload) is None


def test_junk_responses_do_not_raise():
    for payload in (None, [], "nope", {"archived_snapshots": []}, {"a": 1}):
        assert archive._snapshot_from_payload(payload) is None


def test_a_snapshot_that_is_not_a_url_is_skipped():
    payload = _payload(available=True, status="200", url="javascript:alert(1)")
    assert archive._snapshot_from_payload(payload) is None


def test_an_archive_url_is_never_looked_up_again():
    """The archived page itself must not send the scanner into a loop."""
    assert archive.snapshot_for(SNAPSHOT) is None


def test_lookups_are_cached(monkeypatch):
    calls: list[str] = []

    def fake_lookup(url: str, *, timeout: float) -> str | None:
        calls.append(url)
        return SNAPSHOT

    monkeypatch.setattr(archive, "_lookup", fake_lookup)
    assert archive.snapshot_for("https://www.instagram.com/nasa/") == SNAPSHOT
    assert archive.snapshot_for("https://www.instagram.com/nasa/") == SNAPSHOT
    assert calls == ["https://www.instagram.com/nasa/"]


def test_a_missing_snapshot_is_cached_too(monkeypatch):
    calls: list[str] = []

    def fake_lookup(url: str, *, timeout: float) -> str | None:
        calls.append(url)
        return None

    monkeypatch.setattr(archive, "_lookup", fake_lookup)
    archive.snapshot_for("https://www.facebook.com/nobody")
    archive.snapshot_for("https://www.facebook.com/nobody")
    assert len(calls) == 1


def test_images_on_an_archived_page_use_the_archived_copy():
    """Instagram CDN links expire; archive.org's copy of the picture does not."""
    original = "https://scontent-iad3-1.cdninstagram.com/v/t51/photo.jpg"
    assert archive.media_url(SNAPSHOT, original) == (
        "https://web.archive.org/web/20261205103121im_/"
        "https://scontent-iad3-1.cdninstagram.com/v/t51/photo.jpg"
    )


def test_a_live_page_leaves_image_urls_alone():
    original = "https://scontent-iad3-1.cdninstagram.com/v/t51/photo.jpg"
    live = "https://www.instagram.com/nasa/"
    assert archive.media_url(live, original) == original


def test_an_image_already_on_the_archive_is_not_rewritten_twice():
    already = (
        "http://web.archive.org/web/20261205103121im_/"
        "https://scontent-iad3-1.cdninstagram.com/v/t51/photo.jpg"
    )
    assert archive.media_url(SNAPSHOT, already) == already


def test_data_urls_and_relative_paths_survive():
    assert archive.media_url(SNAPSHOT, "data:image/png;base64,AAA") == (
        "data:image/png;base64,AAA"
    )
    assert archive.media_url(SNAPSHOT, "photo.jpg") == "photo.jpg"


def test_only_walled_platforms_get_the_fallback():
    assert "instagram" in platforms.ARCHIVE_FALLBACK
    assert "facebook" in platforms.ARCHIVE_FALLBACK
    assert "web" not in platforms.ARCHIVE_FALLBACK


def test_the_archive_attempt_uses_the_snapshot_url(monkeypatch):
    monkeypatch.setattr(archive, "_lookup", lambda url, *, timeout: SNAPSHOT)
    attempt = archive.snapshot_for("https://www.instagram.com/nasa/")
    assert attempt == SNAPSHOT


def test_the_fallback_can_be_switched_off(monkeypatch):
    """A parent who wants no third-party requests gets exactly that."""
    import scanner

    calls: list[str] = []
    monkeypatch.setattr(archive, "_lookup", lambda url, *, timeout: calls.append(url))
    scan = scanner.Scanner.__new__(scanner.Scanner)
    scan.settings = {"archive_fallback": False}
    scan.log = lambda *a, **k: None

    attempt = scan._archive_attempt(
        "https://www.instagram.com/nasa/", platforms.PLATFORMS["instagram"]
    )
    assert attempt is None
    assert calls == []


def test_an_archive_attempt_is_offered_when_the_switch_is_on(monkeypatch):
    import scanner

    monkeypatch.setattr(archive, "_lookup", lambda url, *, timeout: SNAPSHOT)
    scan = scanner.Scanner.__new__(scanner.Scanner)
    scan.settings = {"archive_fallback": True}
    scan.log = lambda *a, **k: None

    attempt = scan._archive_attempt(
        "https://www.instagram.com/nasa/", platforms.PLATFORMS["instagram"]
    )
    assert attempt is not None
    assert attempt.url == SNAPSHOT
    assert attempt.tier == "archive"


def test_a_plain_website_never_gets_the_fallback(monkeypatch):
    import scanner

    calls: list[str] = []
    monkeypatch.setattr(archive, "_lookup", lambda url, *, timeout: calls.append(url))
    scan = scanner.Scanner.__new__(scanner.Scanner)
    scan.settings = {"archive_fallback": True}
    scan.log = lambda *a, **k: None

    attempt = scan._archive_attempt(
        "https://example.com/blog", platforms.PLATFORMS["web"]
    )
    assert attempt is None
    assert calls == []


def test_a_page_of_thumbnails_also_gets_the_archived_copy():
    """Ninety 206px thumbnails is not a look at the profile: no face survives it."""
    import scanner

    facebook = platforms.PLATFORMS["facebook"]
    live = platforms.Attempt(url="https://www.facebook.com/NASA/photos", tier="photos")
    assert (
        scanner.Scanner._should_try_archive(facebook, live, 92, thumbnails_only=True)
        is True
    )
    assert (
        scanner.Scanner._should_try_archive(facebook, live, 92, thumbnails_only=False)
        is False
    ), "a page with usable pictures is not worth a second fetch"

    archived = platforms.Attempt(url=SNAPSHOT, tier="archive")
    assert (
        scanner.Scanner._should_try_archive(facebook, archived, 92, thumbnails_only=True)
        is False
    ), "the archive is the second opinion, never a loop"

    blog = platforms.PLATFORMS["web"]
    web_attempt = platforms.Attempt(url="https://example.com/blog", tier="public")
    assert (
        scanner.Scanner._should_try_archive(blog, web_attempt, 0, thumbnails_only=True)
        is False
    ), "archive.org is only consulted for the platforms it actually mirrors"


def test_a_thumbnail_page_says_why_no_face_was_judged():
    import scanner

    note = scanner.Scanner._thumbnail_page_note("Facebook", 12)
    assert "12 face(s)" in note
    assert "64 pixels" in note
    assert "thumbnail-sized" in note


def test_an_image_is_repaired_to_its_own_capture_timestamp(monkeypatch):
    """The page's crawl stamp often has no capture of the image itself."""
    original = "https://scontent-iad3-2.cdninstagram.com/v/t51/919504392_n.jpg?stp=dst-jpg"
    monkeypatch.setattr(
        archive,
        "_lookup",
        lambda url, *, timeout: (
            f"http://web.archive.org/web/20261101090000/{original}" if url == original else None
        ),
    )
    archive.reset_cache()
    repaired = archive.repair_media(
        f"https://web.archive.org/web/20261205103121im_/{original}"
    )
    assert repaired == f"https://web.archive.org/web/20261101090000im_/{original}"


def test_a_repair_that_finds_the_same_timestamp_is_no_repair(monkeypatch):
    original = "https://scontent-iad3-2.cdninstagram.com/v/t51/1_n.jpg"
    monkeypatch.setattr(
        archive,
        "_lookup",
        lambda url, *, timeout: f"http://web.archive.org/web/20261205103121/{original}",
    )
    archive.reset_cache()
    assert (
        archive.repair_media(
            f"https://web.archive.org/web/20261205103121im_/{original}"
        )
        is None
    )


def test_a_live_image_address_is_not_repaired(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(archive, "_lookup", lambda url, *, timeout: calls.append(url))
    assert archive.repair_media("https://example.com/photo.jpg") is None
    assert calls == []
