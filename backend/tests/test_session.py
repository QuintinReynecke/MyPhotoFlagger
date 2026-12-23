"""The one-button promise: upload, search, compare, and the upload goes when
the parent finishes the session."""

from __future__ import annotations

import time
from pathlib import Path

import database
import paths
import pytest
import session


def _serve_album(tmp_path: Path, face: Path) -> tuple[object, str]:
    import test_discovery
    from PIL import Image

    root = tmp_path / "album"
    album = root / "gallery" / "sports-day"
    album.mkdir(parents=True)
    image = Image.open(face)
    image.resize((image.width // 2, image.height // 2), Image.LANCZOS).save(
        album / "leak.jpg", quality=72
    )
    (album / "index.html").write_text(
        "<!doctype html><html><head><title>Sports day</title></head><body>"
        '<img src="/gallery/sports-day/leak.jpg" width="300" height="400"></body></html>',
        encoding="utf-8",
    )
    server, thread, base = test_discovery._serve(root)
    (root / "sitemap.xml").write_text(
        "<?xml version='1.0' encoding='UTF-8'?>"
        "<urlset><url><loc>" + base + "/gallery/sports-day/</loc></url></urlset>",
        encoding="utf-8",
    )
    return (server, thread), base


def _wait(manager, timeout: float = 120) -> None:
    deadline = time.time() + timeout
    while manager.is_running() and time.time() < deadline:
        time.sleep(0.5)
    assert not manager.is_running(), "the search did not finish in time"


def test_upload_is_used_then_deleted_when_the_session_ends(client, face_a, tmp_path):
    """The upload outlives the search so it can be compared, then it goes."""
    import discovery

    photos = session.uploads()
    assert photos == []

    with face_a.open("rb") as handle:
        response = client.post(
            "/api/quick/photos", files={"files": ("child.jpg", handle, "image/jpeg")}
        )
    assert response.status_code == 200, response.text
    state = response.json()
    assert len(state["photos"]) == 1
    photo = state["photos"][0]
    assert paths.from_rel(photo["rel_path"]).exists()
    assert photo["ephemeral"] == 1

    sites, base = _serve_album(tmp_path, face_a)
    database.add_watchlist_entry("Sports club", base + "/")
    try:
        database.update_settings({"page_delay_min": 0, "page_delay_max": 0})
        session.start_quick_scan(["expand"])
        _wait(discovery.discovery_manager)
    finally:
        server, thread = sites
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    snapshot = discovery.discovery_manager.snapshot()
    assert snapshot["matches_found"] == 1, snapshot.get("log")
    assert find_in_log(snapshot["log"], "Kept the 1 photo you uploaded")

    # Still on disk after the search: the parent needs it for the side-by-side look.
    assert [item["id"] for item in session.uploads()] == [photo["id"]]
    assert paths.from_rel(photo["rel_path"]).exists()

    finding = database.list_matches()[0]
    assert finding["vault_photo_id"] == photo["id"]

    finished = client.post("/api/quick/finish")
    assert finished.status_code == 200, finished.text
    assert finished.json()["deleted_uploads"] == 1
    assert finished.json()["photos"] == []
    assert finished.json()["scan"]["state"] == "idle"

    assert session.uploads() == []
    assert not paths.from_rel(photo["rel_path"]).exists()
    assert database.get_match(finding["id"])["vault_photo_id"] is None
    assert paths.from_rel(finding["reference_rel"]).exists(), "proof must survive"


def find_in_log(log: list[dict], needle: str) -> bool:
    return any(needle in entry.get("message", "") for entry in log)


def test_deleted_upload_leaves_readable_evidence(client, face_a, tmp_path):
    """After finishing the session the parent can still open the side-by-side proof."""
    import discovery

    with face_a.open("rb") as handle:
        client.post(
            "/api/quick/photos", files={"files": ("child.jpg", handle, "image/jpeg")}
        )
    sites, base = _serve_album(tmp_path, face_a)
    database.add_watchlist_entry("Sports club", base + "/")
    try:
        database.update_settings({"page_delay_min": 0, "page_delay_max": 0})
        session.start_quick_scan(["expand"])
        _wait(discovery.discovery_manager)
    finally:
        server, thread = sites
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert client.post("/api/quick/finish").status_code == 200
    finding = database.list_matches()[0]
    reference = client.get(f"/api/matches/{finding['id']}/evidence?kind=reference")
    assert reference.status_code == 200
    assert reference.headers["content-type"].startswith("image/")

    listed = client.get("/api/matches").json()["matches"][0]
    assert listed["reference"]["filename"] == "the photo you uploaded"

    reviewed = client.patch(
        f"/api/matches/{finding['id']}", json={"status": "verified"}
    )
    assert reviewed.status_code == 200
    import io
    import zipfile

    bundle = client.get(f"/api/matches/{finding['id']}/evidence?kind=bundle")
    assert bundle.status_code == 200
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
        names = set(archive.namelist())
    bag = f"KIDGUARD-MATCH-{finding['id']:06d}"
    assert {
        f"{bag}/data/reference_photo.jpg",
        f"{bag}/data/matched_image.jpg",
        f"{bag}/data/metadata.json",
        f"{bag}/manifest-sha256.txt",
    } <= names


def _record_finding(status: str = "pending", image: str = "a.jpg") -> dict:
    return database.add_match(
        vault_photo_id=None,
        page_url="https://blog.example.org/post",
        image_url=f"https://blog.example.org/{image}",
        match_type="exact",
        confidence=99.0,
        discovered_at=database.utcnow(),
        status=status,
    )


def test_a_new_search_clears_the_previous_pending_findings():
    """Yesterday's unreviewed rows must not clutter today's list."""
    pending = [_record_finding(image=f"p{index}.jpg") for index in range(3)]
    verified = _record_finding(status="verified")
    dismissed = _record_finding(status="false_positive")

    removed = session.clear_earlier_findings()

    assert removed == 3
    left = {match["id"] for match in database.list_matches(status="all")}
    assert left == {verified["id"], dismissed["id"]}
    assert not left & {match["id"] for match in pending}


def test_clearing_leaves_no_orphan_evidence_files():
    match = _record_finding()
    copied = paths.pending_evidence_dir() / "match_copy.jpg"
    copied.write_bytes(b"proof")
    database.update_match(match["id"], image_rel=paths.to_rel(copied))

    session.clear_earlier_findings()

    assert database.get_match(match["id"]) is None
    assert not copied.exists()


def test_a_second_search_reports_what_it_cleared(client, face_a, tmp_path):
    """The parent is told the old list went, not left guessing where it went."""
    import discovery

    with face_a.open("rb") as handle:
        client.post(
            "/api/quick/photos", files={"files": ("child.jpg", handle, "image/jpeg")}
        )
    sites, base = _serve_album(tmp_path, face_a)
    database.add_watchlist_entry("Sports club", base + "/")
    try:
        database.update_settings({"page_delay_min": 0, "page_delay_max": 0})
        session.start_quick_scan(["expand"])
        _wait(discovery.discovery_manager)
        first = database.list_matches(status="pending")
        assert first, "the first search should have found something"

        session.start_quick_scan(["expand"])
        _wait(discovery.discovery_manager)
    finally:
        server, thread = sites
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert discovery.discovery_manager.snapshot()["cleared"] == len(first)
    remaining = database.list_matches(status="all")
    assert not {match["id"] for match in remaining} & {match["id"] for match in first}


def test_quick_scan_needs_a_photo(client):
    response = client.post("/api/quick/scan", json={"engines": ["expand"]})
    assert response.status_code == 409
    assert "Add a photo" in response.json()["detail"]


def test_quick_scan_explains_the_consent_gate(client, face_a):
    """With no consent and no saved site there is nowhere to look yet."""
    with face_a.open("rb") as handle:
        client.post(
            "/api/quick/photos", files={"files": ("child.jpg", handle, "image/jpeg")}
        )
    response = client.post("/api/quick/scan", json={})
    assert response.status_code == 409
    assert "internet search" in response.json()["detail"]
    session.purge_uploads()


def test_clearing_uploads_frees_the_disk(client, face_a):
    with face_a.open("rb") as handle:
        state = client.post(
            "/api/quick/photos", files={"files": ("child.jpg", handle, "image/jpeg")}
        ).json()
    stored = paths.from_rel(state["photos"][0]["rel_path"])
    assert stored.exists()

    cleared = client.delete("/api/quick/photos").json()
    assert cleared["photos"] == []
    assert not stored.exists()


@pytest.mark.parametrize("status", ["pending", "verified"])
def test_matches_list_survives_a_missing_vault_photo(client, status):
    """Old findings keep rendering after their reference photo is gone."""
    photo = database.add_vault_photo(
        filename="gone.jpg",
        rel_path="vault/gone.jpg",
        phash="0" * 16,
        width=100,
        height=100,
        byte_size=10,
        faces=[],
        ephemeral=True,
    )
    match = database.add_match(
        vault_photo_id=photo["id"],
        page_url="https://blog.example.org/post",
        image_url="https://blog.example.org/photo.jpg",
        match_type="exact",
        confidence=99.0,
        discovered_at=database.utcnow(),
        status=status,
    )
    database.purge_ephemeral_photos()

    listing = client.get("/api/matches", params={"status": "all"}).json()["matches"]
    assert [item["id"] for item in listing] == [match["id"]]
    assert listing[0]["vault_photo_id"] is None
    assert listing[0]["reference"]["filename"] == "the photo you uploaded"


def test_upload_matching_a_saved_photo_is_still_accepted(client, face_a):
    """The same picture may already be in the vault; the upload works anyway."""
    with face_a.open("rb") as handle:
        first = client.post(
            "/api/vault/upload", files={"files": ("saved.jpg", handle, "image/jpeg")}
        ).json()
    assert first["results"][0]["added"] is True

    with face_a.open("rb") as handle:
        second = client.post(
            "/api/quick/photos", files={"files": ("child.jpg", handle, "image/jpeg")}
        ).json()
    assert second["results"][0]["added"] is True
    assert len(second["photos"]) == 1
    session.purge_uploads()
    assert len(database.list_vault_photos()) == 1, "the saved photo must survive"


def test_second_upload_of_the_same_file_is_reported(client, face_a):
    with face_a.open("rb") as handle:
        client.post(
            "/api/quick/photos", files={"files": ("child.jpg", handle, "image/jpeg")}
        )
    with face_a.open("rb") as handle:
        again = client.post(
            "/api/quick/photos", files={"files": ("child.jpg", handle, "image/jpeg")}
        ).json()
    assert again["results"][0]["added"] is False
    assert again["results"][0]["reason"] == "duplicate"
    assert len(again["photos"]) == 1


def test_deleting_a_finding_removes_its_reference_copy(client, face_a, tmp_path):
    """Nothing of a deleted finding may linger in the evidence folder."""
    import discovery

    with face_a.open("rb") as handle:
        client.post(
            "/api/quick/photos", files={"files": ("child.jpg", handle, "image/jpeg")}
        )
    sites, base = _serve_album(tmp_path, face_a)
    database.add_watchlist_entry("Sports club", base + "/")
    try:
        database.update_settings({"page_delay_min": 0, "page_delay_max": 0})
        session.start_quick_scan(["expand"])
        _wait(discovery.discovery_manager)
    finally:
        server, thread = sites
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    finding = database.list_matches()[0]
    copied = paths.from_rel(finding["reference_rel"])
    assert copied.exists()

    assert client.delete(f"/api/matches/{finding['id']}").status_code == 200
    assert not copied.exists()


def test_session_cookies_can_be_written_for_the_feed_walkers(tmp_path):
    import browser

    path = tmp_path / "cookies.txt"
    browser.write_netscape_cookies(
        [
            {
                "name": "sessionid",
                "value": "abc123",
                "domain": ".instagram.com",
                "path": "/",
                "secure": True,
                "httpOnly": True,
                "expires": 1900000000,
            }
        ],
        path,
    )

    written = path.read_text()
    assert written.startswith("# Netscape HTTP Cookie File")
    assert "#HttpOnly_.instagram.com" in written
    parsed = browser.parse_netscape_cookies(written)
    assert parsed[0]["name"] == "sessionid"
    assert parsed[0]["value"] == "abc123"
    assert parsed[0]["httpOnly"] is True
    assert parsed[0]["expires"] == 1900000000


class _FakeContext:
    def __init__(self, cookies):
        self._cookies = cookies

    def cookies(self):
        return self._cookies


def test_exporting_the_live_session_writes_a_local_cookie_file():
    import browser

    exported = browser.export_context_cookies(
        _FakeContext(
            [
                {
                    "name": "sessionid",
                    "value": "xyz",
                    "domain": ".instagram.com",
                    "path": "/",
                    "secure": True,
                    "httpOnly": True,
                }
            ]
        )
    )
    assert exported is not None and exported.exists()
    assert exported.name == "cookies.txt"
    assert "sessionid" in exported.read_text()


def test_exporting_an_empty_session_writes_nothing():
    import browser

    assert browser.export_context_cookies(_FakeContext([])) is None


def test_missing_chromium_is_reported_without_launching(monkeypatch):
    """A wiped browser cache must surface as a fixable state, not a crash."""
    import browser

    browser._CHROMIUM_CACHE.update(checked_at=0.0, status=None)
    monkeypatch.setattr(
        browser,
        "_probe_chromium",
        lambda: {"installed": False, "path": None, "reason": "missing"},
    )

    assert browser.chromium_status(force=True)["installed"] is False
    # Cached: a second look must not pay for the probe again.
    calls = []
    monkeypatch.setattr(
        browser,
        "_probe_chromium",
        lambda: calls.append(1) or {"installed": True, "path": "/x", "reason": None},
    )
    assert browser.chromium_status()["installed"] is False
    assert calls == []


def test_install_chromium_reports_success_and_refreshes_status(monkeypatch):
    import subprocess

    import browser

    browser._CHROMIUM_CACHE.update(checked_at=0.0, status=None)
    monkeypatch.setattr(
        browser,
        "_probe_chromium",
        lambda: {"installed": True, "path": "/x/chrome", "reason": None},
    )
    seen = {}

    def fake_run(command, **kwargs):
        seen["command"] = command
        return subprocess.CompletedProcess(command, 0, "done", "")

    monkeypatch.setattr(browser.subprocess, "run", fake_run)

    result = browser.install_chromium()

    assert result["ok"] is True
    assert result["chromium"]["installed"] is True
    assert seen["command"][1:] == ["-m", "playwright", "install", "chromium"]


def test_install_chromium_will_not_run_twice_at_once(monkeypatch):
    import browser

    assert browser._INSTALL_LOCK.acquire(blocking=False)
    try:
        result = browser.install_chromium()
    finally:
        browser._INSTALL_LOCK.release()

    assert result["ok"] is False
    assert "already running" in result["message"]


def test_health_reports_the_browser_build(monkeypatch):
    import browser
    import main
    from fastapi.testclient import TestClient

    browser._CHROMIUM_CACHE.update(checked_at=0.0, status=None)
    monkeypatch.setattr(
        browser,
        "_probe_chromium",
        lambda: {"installed": True, "path": "/x/chrome", "reason": None},
    )

    with TestClient(main.app) as client:
        body = client.get("/api/health").json()

    assert body["chromium"]["installed"] is True
