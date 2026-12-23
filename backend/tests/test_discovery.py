"""Discovery stage: engine parsing, orchestration and the bulk review actions."""

from __future__ import annotations

import functools
import http.server
import threading
from pathlib import Path

import browser as browser_module
import database
import discovery
import paths
import pytest
import scanner

pytest.importorskip("playwright.sync_api")

from PIL import Image
from playwright.sync_api import sync_playwright


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args, **kwargs):
        pass


def _serve(root: Path):
    handler = functools.partial(_QuietHandler, directory=str(root))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    return server, thread, base


@pytest.fixture
def gallery_site(tmp_path, face_a):
    """A small public site: sitemap -> album page -> re-compressed copy."""
    root = tmp_path / "site"
    album = root / "gallery" / "photo-album"
    album.mkdir(parents=True)

    image = Image.open(face_a)
    image.resize((image.width // 2, image.height // 2), Image.LANCZOS).save(
        album / "leak.jpg", quality=70
    )
    (album / "index.html").write_text(
        "<!doctype html><html><head><title>Sports day album</title></head>"
        '<body><h1>Sports day</h1><img src="/gallery/photo-album/leak.jpg" '
        'width="300" height="400"></body></html>',
        encoding="utf-8",
    )
    (root / "index.html").write_text(
        "<!doctype html><html><head><title>Club home</title></head><body>"
        '<a href="/gallery/photo-album/">Album</a></body></html>',
        encoding="utf-8",
    )
    server, thread, base = _serve(root)
    (root / "sitemap.xml").write_text(
        "<?xml version='1.0' encoding='UTF-8'?>"
        "<urlset><url><loc>" + base + "/gallery/photo-album/</loc></url>"
        "<url><loc>" + base + "/about-us.html</loc></url></urlset>",
        encoding="utf-8",
    )
    (root / "about-us.html").write_text("<html><body>nothing here</body></html>")
    try:
        yield base
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


# --------------------------------------------------------------------------- #
# Parsing (no network, no browser)
# --------------------------------------------------------------------------- #
RESULT_PAGE = """
<html><head><title>Find image source</title></head><body>
  <a href="https://www.google.com/url?q=https://blog.example.org/2024/sports-day&amp;sa=U">match</a>
  <a href="https://www.google.com/policies/privacy/">Privacy</a>
  <a href="https://www.google.com/preferences">Settings</a>
  <a href="https://cdn.example.org/cache/photo_a.jpg?w=640">thumb</a>
  <a href="https://school.example.org/kindergarten-gallery/">gallery</a>
  <div style="background:url('https://img.example.net/x/photo_b_n.jpg')"></div>
  <a href="/advanced_search">Advanced</a>
  <a href="javascript:void(0)">js</a>
</body></html>
"""


def test_harvest_unwraps_redirects_and_drops_provider_chrome():
    pages, images = discovery.harvest(RESULT_PAGE, "lens", limit=50)

    assert "https://blog.example.org/2024/sports-day" in pages
    assert "https://school.example.org/kindergarten-gallery/" in pages
    assert all("google." not in url for url in pages + images)
    assert all("/policies" not in url and "/preferences" not in url for url in pages)
    assert "https://cdn.example.org/cache/photo_a.jpg?w=640" in images


def test_harvest_respects_the_limit():
    html = "".join(
        f'<a href="https://site{i}.example.org/album">a</a>' for i in range(40)
    )
    pages, _ = discovery.harvest(html, "lens", limit=7)
    assert len(pages) == 7


def test_harvest_skips_asset_and_document_links():
    html = (
        '<a href="https://example.org/app.js">js</a>'
        '<a href="https://example.org/report.pdf">pdf</a>'
        '<a href="https://example.org/album">album</a>'
    )
    pages, _ = discovery.harvest(html, "yandex", limit=10)
    assert pages == ["https://example.org/album"]


# --------------------------------------------------------------------------- #
# Consent gate
# --------------------------------------------------------------------------- #
def test_upload_engines_are_disabled_until_the_parent_consents():
    off = {engine["key"]: engine["ready"] for engine in discovery.catalogue()}
    assert off == {"lens": False, "yandex": False, "expand": True}

    database.update_settings({"allow_photo_upload_for_search": True})
    on = {engine["key"]: engine["ready"] for engine in discovery.catalogue()}
    assert on == {"lens": True, "yandex": True, "expand": True}


def test_discovery_refuses_to_upload_without_consent(face_a):
    from main import _ingest_photo

    _ingest_photo(face_a, "child.jpg")
    manager = discovery.DiscoveryManager()
    with pytest.raises(RuntimeError, match="uploaded"):
        manager.start(discovery.DiscoveryRequest(engines=["lens"]))


def test_discovery_needs_a_vault_photo():
    manager = discovery.DiscoveryManager()
    with pytest.raises(RuntimeError, match="reference photo"):
        manager.start(
            discovery.DiscoveryRequest(engines=["expand"], seed_urls=["http://x"])
        )


def test_upload_engines_get_a_real_file(face_a):
    """`rel_path` is relative to the data folder; the engines must find the photo."""
    from main import _ingest_photo

    photo = _ingest_photo(face_a, "child.jpg")["photo"]
    resolved = discovery.photo_path(photo)
    assert resolved == paths.from_rel(photo["rel_path"])
    assert resolved.exists()
    assert resolved.parent == paths.vault_dir()


# --------------------------------------------------------------------------- #
# Engine + orchestration against a real local site
# --------------------------------------------------------------------------- #
def test_expand_engine_finds_gallery_pages_from_the_sitemap(gallery_site):
    settings = database.get_settings()
    with sync_playwright() as playwright:
        browser, context, _ = browser_module.build_context(playwright, settings)
        try:
            run = discovery.run_engine(
                "expand", context, seed_url=gallery_site + "/", limit=10
            )
        finally:
            context.close()
            browser.close()

    assert run.status == "ok"
    assert any("/gallery/photo-album/" in page for page in run.pages)
    assert not any("/about-us" in page for page in run.pages)


def test_discovery_scan_turns_engine_hits_into_verified_findings(gallery_site, face_a):
    from main import _ingest_photo

    photo = _ingest_photo(face_a, "child.jpg")["photo"]
    settings = database.get_settings()
    settings.update({"page_delay_min": 0, "page_delay_max": 0, "scroll_steps": 0})
    database.update_settings({"page_delay_min": 0, "page_delay_max": 0})

    manager = discovery.DiscoveryManager()
    run = discovery.EngineRun(
        "expand",
        "Site expansion · local",
        pages=[f"{gallery_site}/gallery/photo-album/"],
    )
    entries = manager._entries([run], settings)
    assert entries and entries[0]["discovered_via"] == "expand"

    scan_id = database.create_scan(len(entries))
    manager._scan(scan_id, settings, entries)

    matches = database.list_matches()
    assert len(matches) == 1
    match = matches[0]
    assert match["vault_photo_id"] == photo["id"]
    assert match["image_url"].endswith("/leak.jpg")
    assert match["discovered_via"] == "expand"
    assert match["page_url"].endswith("/gallery/photo-album/")
    assert paths.from_rel(match["screenshot_rel"]).exists()


def test_scan_checklist_lists_every_source_and_ticks_it(gallery_site, face_a):
    """The parent must be able to see which sites were actually checked."""
    from main import _ingest_photo

    _ingest_photo(face_a, "child.jpg")
    settings = database.get_settings()
    settings.update({"page_delay_min": 0, "page_delay_max": 0, "scroll_steps": 0})

    manager = discovery.DiscoveryManager()
    run = discovery.EngineRun(
        "expand",
        "Site expansion · local",
        pages=[f"{gallery_site}/gallery/photo-album/", f"{gallery_site}/about-us.html"],
    )
    entries = manager._entries([run], settings)
    scan_id = database.create_scan(len(entries))
    manager._scan(scan_id, settings, entries)

    sources = {source["url"]: source for source in manager.snapshot()["sources"]}
    assert set(sources) == {entry["url"] for entry in entries}

    album = sources[f"{gallery_site}/gallery/photo-album/"]
    assert album["status"] == "complete"
    assert album["images"] >= 1
    assert album["matches"] == 1
    assert album["label"]

    empty = sources[f"{gallery_site}/about-us.html"]
    assert empty["images"] == 0
    assert empty["matches"] == 0
    assert empty["status"] in {"ok", "empty"}


def test_platform_coverage_says_which_social_sites_were_looked_at():
    """A missing platform must be visible, not silently absent from the list."""
    sources = [
        {
            "url": "https://www.facebook.com/localclub/posts/1",
            "platform": "facebook",
            "status": "login_wall",
            "images": 0,
            "matches": 0,
        },
        {
            "url": "https://www.pinterest.com/pin/2",
            "platform": "pinterest",
            "status": "ok",
            "images": 4,
            "matches": 2,
        },
        {
            "url": "https://blog.example.org/a",
            "platform": "web",
            "status": "ok",
            "images": 3,
        },
    ]
    report = {
        row["key"]: row for row in discovery.platform_coverage(sources, {"facebook"})
    }

    assert set(report) == {
        "instagram",
        "tiktok",
        "facebook",
        "pinterest",
        "meta",
        "whatsapp",
        "reddit",
        "twitter",
        "youtube",
        "web",
    }
    assert report["pinterest"]["state"] == "checked"
    assert (report["pinterest"]["images"], report["pinterest"]["matches"]) == (4, 2)
    assert report["facebook"]["state"] == "checked", (
        "a login wall still counts as looked at"
    )
    assert report["facebook"]["matches"] == 0
    assert report["instagram"]["state"] == "missing"
    assert report["instagram"]["saved"] is False
    assert report["web"]["state"] == "checked"
    assert report["web"]["name"] == "Public website"


def test_a_saved_but_unscanned_profile_is_not_reported_as_missing():
    report = {
        row["key"]: row
        for row in discovery.platform_coverage([], {"tiktok", "instagram"})
    }
    assert report["tiktok"]["state"] == "saved"
    assert report["tiktok"]["saved"] is True
    assert report["youtube"]["state"] == "missing"


def test_entries_are_deduplicated_and_capped():
    manager = discovery.DiscoveryManager()
    run = discovery.EngineRun(
        "lens",
        "Google Lens",
        pages=["https://example.org/a", "https://example.org/a"],
        images=["https://cdn.example.org/p.jpg"],
    )
    entries = manager._entries([run], {"discovery_max_pages": 1})
    assert len(entries) == 1


def test_engine_errors_never_raise():
    run = discovery.run_engine("nope", object())
    assert run.status == "error"

    skipped = discovery.run_engine("lens", object(), image_path=None)
    assert skipped.status == "skipped"


# --------------------------------------------------------------------------- #
# Bulk review + bulk evidence export (API)
# --------------------------------------------------------------------------- #
def _scanned_match(gallery_site, face_a) -> dict:
    """Produce one real finding through the scanner, evidence files included."""
    from main import _ingest_photo

    photo = _ingest_photo(face_a, "child.jpg")["photo"]
    settings = database.get_settings()
    settings.update({"page_delay_min": 0, "page_delay_max": 0, "scroll_steps": 0})
    manager = discovery.DiscoveryManager()
    run = discovery.EngineRun(
        "expand",
        "Site expansion · local",
        pages=[f"{gallery_site}/gallery/photo-album/"],
    )
    entries = manager._entries([run], settings)
    scan_id = database.create_scan(len(entries))
    manager._scan(scan_id, settings, entries)
    match = database.list_matches()[0]
    assert match["vault_photo_id"] == photo["id"]
    return match


def test_bulk_review_applies_one_verdict_to_many(client, face_a):
    from main import _ingest_photo

    photo = _ingest_photo(face_a, "child.jpg")["photo"]
    ids = [
        database.add_match(
            vault_photo_id=photo["id"],
            image_url=f"https://example.org/{index}.jpg",
            page_url=f"https://example.org/post-{index}",
            match_type="exact",
            confidence=99.0,
            reason="test",
        )["id"]
        for index in range(3)
    ]

    body = client.post(
        "/api/matches/bulk", json={"ids": ids, "status": "false_positive"}
    ).json()
    assert body["updated"] == 3
    assert {match["status"] for match in body["matches"]} == {"false_positive"}
    assert database.list_matches() == []

    again = client.post(
        "/api/matches/bulk", json={"ids": ids, "status": "pending"}
    ).json()
    assert again["updated"] == 3
    assert len(database.list_matches()) == 3


def test_bulk_review_reports_unknown_ids(client):
    body = client.post(
        "/api/matches/bulk", json={"ids": [9999], "status": "verified"}
    ).json()
    assert body["updated"] == 0
    assert body["missing"] == [9999]


def test_bulk_export_needs_verified_findings(client, face_a):
    from main import _ingest_photo

    photo = _ingest_photo(face_a, "child.jpg")["photo"]
    match_id = database.add_match(
        vault_photo_id=photo["id"],
        image_url="https://example.org/a.jpg",
        page_url="https://example.org/a",
        match_type="exact",
        confidence=99.0,
        reason="test",
    )["id"]
    response = client.post("/api/matches/bulk/export", json={"ids": [match_id]})
    assert response.status_code == 409


def test_bulk_export_zips_one_folder_per_finding(client, gallery_site, face_a):
    import io
    import zipfile

    match = _scanned_match(gallery_site, face_a)
    reviewed = client.patch(f"/api/matches/{match['id']}", json={"status": "verified"})
    assert reviewed.json()["match"]["status"] == "verified"

    response = client.post("/api/matches/bulk/export", json={"ids": [match["id"]]})
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"

    archive = zipfile.ZipFile(io.BytesIO(response.content))
    names = archive.namelist()
    prefix = f"finding-{match['id']:04d}/"
    assert any(name == f"{prefix}bagit.txt" for name in names)
    assert any(name == f"{prefix}manifest-sha256.txt" for name in names)
    assert any(name == f"{prefix}data/report.txt" for name in names)
    assert any(name == f"{prefix}data/metadata.json" for name in names)
    assert any(name.startswith(f"{prefix}data/screenshot") for name in names)


def test_discover_endpoint_explains_the_consent_gate(client, face_a):
    from main import _ingest_photo

    _ingest_photo(face_a, "child.jpg")
    response = client.post("/api/discover", json={"engines": ["lens"]})
    assert response.status_code == 409
    assert "uploaded" in response.json()["detail"]


def test_discover_endpoint_requires_a_vault_photo(client):
    response = client.post("/api/discover", json={"engines": ["expand"]})
    assert response.status_code == 409
    assert "reference photo" in response.json()["detail"]


def test_engine_catalogue_endpoint(client):
    body = client.get("/api/discovery/engines").json()
    keys = [engine["key"] for engine in body["engines"]]
    assert keys == ["lens", "yandex", "expand"]
    assert body["allow_photo_upload_for_search"] is False


def test_full_job_reports_honest_counters(gallery_site, face_a):
    """Run the real background job end to end (expansion engine, no upload)."""
    import time

    from main import _ingest_photo

    _ingest_photo(face_a, "child.jpg")
    database.update_settings({"page_delay_min": 0, "page_delay_max": 0})

    manager = discovery.DiscoveryManager()
    manager.start(
        discovery.DiscoveryRequest(engines=["expand"], seed_urls=[gallery_site + "/"])
    )
    deadline = time.time() + 120
    while manager.is_running() and time.time() < deadline:
        time.sleep(0.5)
    assert not manager.is_running(), "the discovery job did not finish in time"

    status = manager.snapshot()
    assert status["state"] == "finished"
    assert status["sources_found"] >= 1
    assert status["pages_done"] == status["pages_total"]
    assert status["images_scanned"] >= 1
    assert status["matches_found"] == 1
    assert status["engines"][0]["status"] == "ok"

    matches = database.list_matches()
    assert len(matches) == 1
    assert matches[0]["discovered_via"] == "expand"
    assert matches[0]["scan_id"] == status["scan_id"]


def test_status_reports_live_consent():
    """The UI gates the upload engines on this flag, so it must not go stale."""
    manager = discovery.DiscoveryManager()
    assert manager.snapshot()["allow_photo_upload_for_search"] is False
    database.update_settings({"allow_photo_upload_for_search": True})
    try:
        assert manager.snapshot()["allow_photo_upload_for_search"] is True
    finally:
        database.update_settings({"allow_photo_upload_for_search": False})


def test_scan_record_counts_every_entry_opened(gallery_site, face_a):
    """A page that yields nothing was still opened; the record must say 2/2, not 1/2."""
    from main import _ingest_photo

    _ingest_photo(face_a, "child.jpg")
    settings = {
        **database.get_settings(),
        "page_delay_min": 0,
        "page_delay_max": 0,
        "scroll_steps": 1,
    }
    scan_id = database.create_scan(2)
    runner = scanner.Scanner(
        settings=settings,
        vault_index=database.vault_index(),
        scan_id=scan_id,
        log=lambda *_: None,
        stop_event=threading.Event(),
    )
    outcome = runner.run(
        [
            {"label": "index", "url": gallery_site + "/"},
            {"label": "album", "url": gallery_site + "/album/"},
        ]
    )
    assert outcome.pages_scanned == 2
    assert runner.pages_visited == 2
