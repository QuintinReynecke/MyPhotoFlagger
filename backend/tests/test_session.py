"""The one-button promise: upload, search, and the upload is gone afterwards."""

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


def test_upload_is_used_then_deleted(client, face_a, tmp_path):
    """Uploaded photo is matched, then both the row and the file disappear."""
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
    assert snapshot.get("uploads_deleted") is True

    matches = database.list_matches()
    assert len(matches) == 1
    finding = matches[0]
    assert finding["vault_photo_id"] is None, "the upload should be forgotten"
    assert session.uploads() == []
    assert not paths.from_rel(photo["rel_path"]).exists()
    assert paths.from_rel(finding["reference_rel"]).exists(), "proof must survive"
    assert find_in_log(snapshot["log"], "Deleted the 1 photo you uploaded")


def find_in_log(log: list[dict], needle: str) -> bool:
    return any(needle in entry.get("message", "") for entry in log)


def test_deleted_upload_leaves_readable_evidence(client, face_a, tmp_path):
    """After the purge the parent can still open the side-by-side proof."""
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
    assert {"reference_photo.jpg", "matched_image.jpg", "metadata.json"} <= names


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
