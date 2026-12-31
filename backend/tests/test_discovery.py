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
import text_pivot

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
# The engine set: text only
# --------------------------------------------------------------------------- #
def test_the_page_engines_still_upload_nothing():
    """Page engines read public pages only; uploads live in reverse_image."""
    catalogue = discovery.catalogue()
    assert [engine["key"] for engine in catalogue] == ["expand"]
    assert all(engine["uploads_photo"] is False for engine in catalogue)
    assert all(engine["ready"] is True for engine in catalogue)


def test_the_only_upload_path_sends_a_stripped_copy(monkeypatch, gallery_site, face_a):
    """A scan uses the index's answer, and only a derivative ever leaves."""
    import time

    import reverse_image
    from main import _ingest_photo

    _ingest_photo(face_a, "child.jpg")
    database.update_settings(
        {
            "page_delay_min": 0,
            "page_delay_max": 0,
            "reverse_image_enabled": True,
            "reverse_image_engines": "lens",
        }
    )

    uploaded: list[bytes] = []
    original = Path(database.list_vault_photos()[0]["rel_path"])
    vault_file = paths.data_dir() / original
    original_bytes = vault_file.read_bytes()
    real_search = reverse_image.search

    def fake_search(context, photos, settings, *, limit=100, runner=None, log=None):
        # Stand in for the engine, but still build and delete the real copy.
        def engine(key, ctx, path, cap):
            uploaded.append(Path(path).read_bytes())
            assert max(Image.open(path).size) == 320
            return reverse_image.Result(
                key, "Google Lens", "ok", pages=[gallery_site + "/gallery/photo-album/"]
            )

        return real_search(
            context, photos, settings, limit=limit, runner=engine, log=log
        )

    monkeypatch.setattr(discovery.reverse_image, "search", fake_search)

    manager = discovery.DiscoveryManager()
    manager.start(
        discovery.DiscoveryRequest(engines=["expand"], seed_urls=[gallery_site + "/"])
    )
    deadline = time.time() + 120
    while manager.is_running() and time.time() < deadline:
        time.sleep(0.5)
    assert not manager.is_running(), "the discovery job did not finish in time"

    status = manager.snapshot()
    keys = [engine["key"] for engine in status["engines"]]
    assert "lens" in keys, "the image index was never asked"
    assert uploaded, "no copy was sent"
    assert all(payload != original_bytes for payload in uploaded), "the original left"
    assert vault_file.read_bytes() == original_bytes


def test_keyword_fan_out_is_one_query_per_platform(monkeypatch):
    queries = text_pivot.platform_queries("Riverdale Primary, soccer", limit=20)

    assert queries[0] == "Riverdale Primary"
    assert "Riverdale Primary site:facebook.com" in queries
    assert "soccer site:instagram.com" in queries
    assert all("http" not in query for query in queries), "no URL is ever sent"


def test_keyword_fan_out_respects_the_limit():
    queries = text_pivot.platform_queries("a, b, c", limit=4)
    assert len(queries) == 4


def test_the_name_track_reads_the_public_directories_not_a_search_engine():
    import scan_all

    addresses = scan_all.queries_preview("", name="Emma Rivera")

    assert addresses[0] == "www.facebook.com/public/Emma-Rivera"
    assert "www.instagram.com/emmarivera/embed/" in addresses
    assert all("http" not in address for address in addresses)


def test_a_name_alone_is_enough_to_run_the_search():
    """Typing a name must not be silently ignored when the keyword box is empty."""
    import scan_all

    request = scan_all.build_request(
        seeds=["https://example.com"], name="Emma Rivera", keywords=""
    )
    assert request.child_name == "Emma Rivera"
    assert request.fan_out is True, "the name track has to be switched on"
    preview = scan_all.queries_preview("", name="Emma Rivera")
    assert "www.facebook.com/public/Emma-Rivera" in preview


def test_no_name_means_no_name_track():
    import scan_all

    request = scan_all.build_request(
        seeds=["https://example.com"], name="", keywords="soccer"
    )
    assert request.child_name == ""
    assert "Emma Rivera" not in scan_all.queries_preview("soccer")


def test_discovery_needs_a_vault_photo():
    manager = discovery.DiscoveryManager()
    with pytest.raises(RuntimeError, match="reference photo"):
        manager.start(
            discovery.DiscoveryRequest(engines=["expand"], seed_urls=["http://x"])
        )


def test_discovery_without_a_seed_or_keywords_explains_what_to_do(face_a, monkeypatch):
    from main import _ingest_photo

    _ingest_photo(face_a, "child.jpg")
    monkeypatch.setattr(discovery.sources_module, "scan_seeds", lambda: [])
    manager = discovery.DiscoveryManager()
    with pytest.raises(RuntimeError, match="nothing to check"):
        manager.start(discovery.DiscoveryRequest(engines=["expand"], seed_urls=[]))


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


def test_one_site_cannot_fill_the_whole_scan():
    """Wikipedia link expansion once handed back fifty pages and ate the budget."""
    manager = discovery.DiscoveryManager()
    wiki = [f"https://en.wikipedia.org/wiki/Page_{i}" for i in range(50)]
    others = [
        f"https://site{i}.example/gallery/{n}" for i in range(10) for n in range(3)
    ]
    run = discovery.EngineRun("expand", "Site expansion", pages=[*wiki, *others])

    entries = manager._entries(
        [run], {"discovery_max_pages": 20, "max_pages_per_site": 4}
    )
    hosts = [discovery._host(entry["url"]) for entry in entries]

    assert len(entries) == 20
    # Pages are taken one per site in turn, so Wikipedia gets its turn and then
    # the scan moves on instead of reading the rest of the encyclopedia.
    assert hosts.count("en.wikipedia.org") == 2
    assert len(set(hosts)) == 11


def test_engine_errors_never_raise():
    run = discovery.run_engine("nope", object())
    assert run.status == "error"

    # No seed means nothing to expand; the job must record it, not crash.
    skipped = discovery.run_engine("expand", object())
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


def test_discover_endpoint_is_gone_so_nothing_can_upload(client):
    """The route that could send a photo to a provider no longer exists."""
    assert client.post("/api/discover", json={"engines": ["lens"]}).status_code in {
        404,
        405,
    }
    assert client.get("/api/discovery/engines").status_code in {404, 405}


def test_scan_all_endpoint_needs_a_photo_and_a_reason(client):
    response = client.post("/api/scan/all", json={})
    assert response.status_code == 409
    assert "photo" in response.json()["detail"].lower()


def test_scan_all_status_previews_the_queries_it_would_send(client):
    body = client.put(
        "/api/scan/all/keywords", json={"keywords": "Hilltop Primary"}
    ).json()
    assert body["keywords"] == "Hilltop Primary"
    assert "Hilltop Primary site:facebook.com" in body["queries"]
    status = client.get("/api/scan/all").json()
    assert status["keywords"] == "Hilltop Primary"
    assert status["state"] in {"idle", "finished"}
    assert status["queries"]


def test_the_name_run_is_recorded_as_its_own_track(monkeypatch):
    """The report must say which track found a page, not lump the two together."""
    sent: list[str] = []

    def fake_discover(queries, *, settings=None, limit=None):
        sent.extend(queries)
        return {
            "queries": list(queries),
            "results": [
                {"url": "https://www.facebook.com/emma.rivera", "title": "Emma"}
            ],
            "errors": [],
            "per_engine": [],
        }

    monkeypatch.setattr(text_pivot, "discover_queries", fake_discover)
    manager = discovery.DiscoveryManager()
    run = manager._keyword_fan_out(
        {},
        "Emma Rivera",
        key="keywords",
        title="Keyword search across public sites",
        query_builder=text_pivot.platform_queries,
        empty_note="No words were typed, so no word search was made.",
    )
    assert run.key == "keywords"
    assert "Emma Rivera site:facebook.com" in sent
    assert run.pages == ["https://www.facebook.com/emma.rivera"]


def test_the_name_track_scans_the_profiles_the_directory_lists(monkeypatch):
    """The name track hands the found profiles to the picture scan."""
    import name_seeds

    def fake_find(name, *, notes=None, settings=None):
        return [
            {
                "url": "https://www.instagram.com/emmarivera/embed/",
                "label": "Instagram: Emma Rivera (@emmarivera)",
                "platform": "instagram",
                "display_name": "Emma Rivera",
            }
        ]

    monkeypatch.setattr(name_seeds, "find", fake_find)
    manager = discovery.DiscoveryManager()
    run = manager._name_directory("Emma Rivera")

    assert run.key == "name"
    assert run.status == "ok"
    assert run.pages == ["https://www.instagram.com/emmarivera/embed/"]
    assert run.labels["https://www.instagram.com/emmarivera/embed/"].startswith(
        "Instagram: Emma Rivera"
    )


def test_the_named_profiles_are_scanned_before_engine_pages(monkeypatch):
    """A parent who typed a name expects those profiles first, not last."""
    import name_seeds

    def fake_find(name, *, notes=None, settings=None):
        return [
            {
                "url": f"https://www.instagram.com/emmarivera{i}/embed/",
                "label": f"Instagram: Emma Rivera {i}",
                "platform": "instagram",
                "display_name": f"Emma Rivera {i}",
            }
            for i in range(3)
        ]

    monkeypatch.setattr(name_seeds, "find", fake_find)
    manager = discovery.DiscoveryManager()
    name_run = manager._name_directory("Emma Rivera")
    engines = discovery.EngineRun(
        "yandex",
        "Yandex Images",
        pages=[f"https://example.com/page{i}" for i in range(20)],
    )
    entries = manager._entries([name_run, engines], {}, seeds=[], cap=10)
    assert [entry["discovered_via"] for entry in entries[:3]] == ["name"] * 3

    saved = manager._entries(
        [name_run, engines], {}, seeds=["https://www.facebook.com/barackobama"], cap=10
    )
    assert [entry["discovered_via"] for entry in saved[:3]] == ["name"] * 3
    assert any(entry["discovered_via"] == "saved" for entry in saved), (
        "a saved address still gets a slot"
    )


def test_the_name_track_admits_it_found_nobody(monkeypatch):
    import name_seeds

    def fake_find(name, *, notes=None, settings=None):
        if notes is not None:
            notes.append("Facebook listed nobody named 'Zzqxjwv'.")
        return []

    monkeypatch.setattr(name_seeds, "find", fake_find)
    run = discovery.DiscoveryManager()._name_directory("Zzqxjwv")

    assert run.status == "empty"
    assert run.pages == []
    assert "listed nobody" in run.note


def test_a_name_search_that_could_not_run_is_named_in_the_summary():
    """A blocked engine must never read as 'all clear for the name'."""
    runs = [
        discovery.EngineRun("name", "Name search: public profiles", status="error"),
        discovery.EngineRun("keywords", "Keyword search across public sites"),
    ]
    note = discovery._track_notes(runs)
    assert "The name search could not run" in note
    assert "public web search did not run" not in note

    quiet = discovery._track_notes([runs[1]])
    assert quiet == "", "a healthy run says nothing extra"


def test_the_name_is_saved_and_previewed_with_its_own_queries(client):
    """The name track must be visible before a scan: the parent sees what is sent."""
    body = client.put("/api/scan/all/name", json={"name": "Emma Rivera"}).json()
    assert body["name"] == "Emma Rivera"
    assert "www.facebook.com/public/Emma-Rivera" in body["queries"]
    assert "www.instagram.com/emmarivera/embed/" in body["queries"]
    status = client.get("/api/scan/all").json()
    assert status["name"] == "Emma Rivera"
    assert "www.facebook.com/public/Emma-Rivera" in status["queries"]

    client.put("/api/scan/all/name", json={"name": "   "})
    assert client.get("/api/scan/all").json()["name"] == ""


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


def test_stop_is_reported_as_stopped_not_an_error(monkeypatch, face_a):
    """Pressing Stop is the parent's decision; the report must not call it a failure."""
    import time

    from main import _ingest_photo

    _ingest_photo(face_a, "child.jpg")
    manager = discovery.DiscoveryManager()

    def stop_immediately(*_args, **_kwargs):
        manager._stop.set()
        raise scanner.ScanStopped

    monkeypatch.setattr(manager, "_discover", stop_immediately)
    scan_id = manager.start(
        discovery.DiscoveryRequest(
            engines=["expand"], seed_urls=["http://127.0.0.1:9/"]
        )
    )
    deadline = time.time() + 30
    while manager.is_running() and time.time() < deadline:
        time.sleep(0.2)
    assert not manager.is_running()

    status = manager.snapshot()
    assert status["state"] == "stopped"
    assert status["message"] == "Search stopped by you."
    row = database.get_scan(scan_id)
    assert row is not None and row["status"] == "stopped"


def test_status_reports_progress_in_percent():
    """The home screen draws one bar, so the snapshot must carry a percentage."""
    manager = discovery.DiscoveryManager()
    idle = manager.snapshot()
    assert idle["percent"] == 0
    assert "allow_photo_upload_for_search" not in idle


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


# --------------------------------------------------------------------------- #
# The one-button flow: photo in, findings out
# --------------------------------------------------------------------------- #
def _wait_for_scan_all(client, timeout: float = 120.0) -> dict:
    import time

    deadline = time.time() + timeout
    while time.time() < deadline:
        status = client.get("/api/scan/all").json()
        if status["state"] not in {"running", "discovering", "scanning"}:
            return status
        time.sleep(0.5)
    raise AssertionError("the one-button scan did not finish in time")


def test_scan_all_turns_one_photo_into_reviewable_findings(
    client, gallery_site, face_a, monkeypatch
):
    """Upload, press Scan, read the finding: the whole two-step promise."""
    import scan_all

    monkeypatch.setattr(scan_all.sources, "scan_seeds", lambda: [])
    database.update_settings({"page_delay_min": 0, "page_delay_max": 0})

    with face_a.open("rb") as handle:
        upload = client.post(
            "/api/vault/upload", files={"files": ("child.jpg", handle, "image/jpeg")}
        )
    assert upload.status_code == 200

    started = client.post("/api/scan/all", json={"url": gallery_site + "/"})
    assert started.status_code == 200, started.text

    status = _wait_for_scan_all(client)
    assert status["state"] == "finished", status
    assert status["pages_total"] >= 1
    assert status["percent"] == 100
    assert status["matches_found"] >= 1

    matches = client.get("/api/matches").json()["matches"]
    assert matches
    finding = matches[0]
    assert finding["status"] == "pending"
    assert finding["has_image"] and finding["has_screenshot"]
    assert finding["page_url"].startswith(gallery_site)


def test_scan_all_sends_words_and_never_the_photo(
    client, gallery_site, face_a, monkeypatch
):
    import scan_all
    import text_pivot

    monkeypatch.setattr(scan_all.sources, "scan_seeds", lambda: [])
    sent: list[str] = []

    def fake_search(queries, *, settings=None, limit=None):
        sent.extend(queries)
        return {"queries": queries, "results": [], "errors": []}

    monkeypatch.setattr(text_pivot, "discover_queries", fake_search)
    database.update_settings({"page_delay_min": 0, "page_delay_max": 0})

    with face_a.open("rb") as handle:
        client.post(
            "/api/vault/upload", files={"files": ("child.jpg", handle, "image/jpeg")}
        )
    started = client.post(
        "/api/scan/all", json={"url": gallery_site + "/", "keywords": "Hilltop Primary"}
    )
    assert started.status_code == 200, started.text
    _wait_for_scan_all(client)

    assert sent, "the keyword search never ran"
    assert all("http" not in query for query in sent), "a URL or a photo was sent"
    assert "Hilltop Primary site:facebook.com" in sent
