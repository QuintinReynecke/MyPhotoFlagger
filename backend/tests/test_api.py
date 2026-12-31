"""HTTP API tests, including a full scan → review → evidence-bundle flow."""

from __future__ import annotations

import functools
import http.server
import io
import json
import threading
import time
import zipfile
from pathlib import Path

import database
import paths
import pytest
import vision_engine
from PIL import Image


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args, **kwargs):
        pass


def _upload(client, path: Path, filename: str | None = None):
    payload = path.read_bytes()
    return client.post(
        "/api/vault/upload",
        files=[("files", (filename or path.name, payload, "image/jpeg"))],
    )


@pytest.fixture
def matching_site(tmp_path, face_a, face_b):
    root = tmp_path / "api_site"
    root.mkdir()
    base = vision_engine.load_image(face_a)
    base.resize((base.width // 2, base.height // 2), Image.LANCZOS).save(
        root / "leak.jpg", quality=75
    )
    vision_engine.load_image(face_b).save(root / "someone_else.jpg", quality=80)
    (root / "index.html").write_text(
        """<!doctype html><html><head><title>Class Trip Photos</title>
        <meta property="og:site_name" content="Riverdale Primary"></head><body>
        <h1>Riverdale Primary</h1>
        <img src="leak.jpg" width="400" height="500" alt="trip">
        <img src="someone_else.jpg" width="360" height="460" alt="other">
        </body></html>""",
        encoding="utf-8",
    )
    handler = functools.partial(_QuietHandler, directory=str(root))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/index.html"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_health_reports_local_engine(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["engine"]["phash"]["available"] is True
    assert body["engine"]["face"]["provider"] == "CPUExecutionProvider"
    assert Path(body["data_dir"]).exists()


def test_settings_roundtrip_and_validation(client):
    assert client.get("/api/settings").json()["phash_hamming_threshold"] == 10
    updated = client.put(
        "/api/settings", json={"face_similarity_threshold": 0.7}
    ).json()
    assert updated["face_similarity_threshold"] == 0.7
    assert client.get("/api/settings").json()["face_similarity_threshold"] == 0.7
    assert client.put("/api/settings", json={"nonsense": 1}).status_code in (400, 422)


def test_stats_starts_empty(client):
    body = client.get("/api/stats").json()
    assert body["vault_photos"] == 0
    assert body["pending_matches"] == 0


def test_vault_upload_detects_faces_and_rejects_duplicates(client, face_a):
    response = _upload(client, face_a, "child.jpg")
    body = response.json()
    assert response.status_code == 200
    result = body["results"][0]
    assert result["added"] is True
    assert result["faces"] >= 1
    assert len(body["vault"]) == 1

    photo = body["vault"][0]
    assert photo["face_count"] >= 1
    assert photo["width"] > 0
    stored = paths.from_rel(photo["rel_path"])
    assert stored.exists() and stored.suffix == ".jpg"

    duplicate = _upload(client, face_a, "child_again.jpg").json()["results"][0]
    assert duplicate["added"] is False
    assert duplicate["reason"] == "duplicate"

    unsupported = io.BytesIO(b"not an image")
    bad = client.post(
        "/api/vault/upload", files=[("files", ("notes.txt", b"hello", "text/plain"))]
    ).json()["results"][0]
    assert bad["added"] is False
    assert "Unsupported" in bad["reason"]

    broken = client.post(
        "/api/vault/upload",
        files=[("files", ("broken.jpg", b"not really a jpeg", "image/jpeg"))],
    ).json()["results"][0]
    assert broken["added"] is False

    listing = client.get("/api/vault").json()
    assert listing["privacy"] == "100% Local Storage: Photos never leave your device."
    assert len(listing["photos"]) == 1
    assert unsupported is not None


def test_vault_images_are_served_locally(client, face_a):
    photo = _upload(client, face_a).json()["vault"][0]
    thumb = client.get(f"/api/vault/{photo['id']}/image?variant=thumb")
    assert thumb.status_code == 200 and thumb.headers["content-type"] == "image/jpeg"
    assert len(thumb.content) > 1000
    full = client.get(f"/api/vault/{photo['id']}/image?variant=full")
    assert full.status_code == 200 and len(full.content) > len(thumb.content)
    assert client.get("/api/vault/9999/image").status_code == 404

    # There is no reverse-image-search route: it would mean sending the child's
    # photo to Google or Yandex, which this app never does.
    assert client.get(f"/api/vault/{photo['id']}/reverse-search").status_code == 404


def test_vault_folder_import(client, tmp_path, face_a, face_b):
    folder = tmp_path / "photos"
    (folder / "nested").mkdir(parents=True)
    (folder / "one.jpg").write_bytes(face_a.read_bytes())
    (folder / "nested" / "two.jpg").write_bytes(face_b.read_bytes())
    (folder / "notes.txt").write_text("ignore me", encoding="utf-8")

    body = client.post("/api/vault/import-folder", json={"path": str(folder)}).json()
    assert len(body["results"]) == 2
    assert all(item["added"] for item in body["results"])
    assert len(client.get("/api/vault").json()["photos"]) == 2

    only_top = client.post(
        "/api/vault/import-folder", json={"path": str(folder), "recursive": False}
    ).json()
    assert all(item["reason"] == "duplicate" for item in only_top["results"])

    missing = client.post(
        "/api/vault/import-folder", json={"path": str(tmp_path / "nope")}
    )
    assert missing.status_code == 400


def test_watchlist_crud(client):
    created = client.post(
        "/api/watchlist", json={"label": "Grandma FB", "url": "facebook.com/grandma"}
    ).json()
    entry = created["entry"]
    assert entry["url"] == "https://facebook.com/grandma"
    assert entry["active"] == 1

    assert (
        client.post(
            "/api/watchlist",
            json={"label": "Dup", "url": "https://facebook.com/grandma"},
        ).status_code
        == 409
    )
    assert (
        client.post(
            "/api/watchlist", json={"label": "Bad", "url": "not a url"}
        ).status_code
        == 400
    )

    patched = client.patch(
        f"/api/watchlist/{entry['id']}", json={"active": False, "label": "Renamed"}
    ).json()
    assert patched["entry"]["active"] == 0
    assert patched["entry"]["label"] == "Renamed"

    assert len(client.get("/api/watchlist").json()["entries"]) == 1
    assert client.delete(f"/api/watchlist/{entry['id']}").json()["deleted"] is True
    assert client.delete(f"/api/watchlist/{entry['id']}").status_code == 404
    assert (
        client.patch("/api/watchlist/12345", json={"active": True}).status_code == 404
    )


def test_scan_requires_urls_and_vault(client):
    assert client.post("/api/scans/run", json={}).status_code == 400
    client.post("/api/watchlist", json={"label": "Blog", "url": "https://example.com"})
    response = client.post("/api/scans/run", json={})
    assert response.status_code == 409
    assert "reference photo" in response.json()["detail"].lower()
    assert client.post("/api/scans/stop").json()["stopped"] is False


def test_scan_input_validation(client, face_a):
    _upload(client, face_a)
    assert (
        client.post(
            "/api/scans/run", json={"urls": [{"label": "x", "url": "ht!tp:bad"}]}
        ).status_code
        == 400
    )


def test_full_scan_review_and_evidence_bundle(client, matching_site, face_a):
    _upload(client, face_a)
    entry = client.post(
        "/api/watchlist", json={"label": "School page", "url": matching_site}
    ).json()["entry"]

    started = client.post("/api/scans/run", json={"watchlist_ids": [entry["id"]]})
    assert started.status_code == 200
    assert started.json()["scan_id"] > 0

    deadline = time.time() + 90
    status = {}
    while time.time() < deadline:
        status = client.get("/api/scans/status").json()
        if status["state"] != "running":
            break
        time.sleep(0.5)
    assert status["state"] == "finished", status
    assert status["images_scanned"] >= 2
    assert status["matches_found"] >= 1

    matches = client.get("/api/matches").json()["matches"]
    assert len(matches) == status["matches_found"]
    match = matches[0]
    assert match["status"] == "pending"
    assert match["account_name"] == "Riverdale Primary"
    assert match["page_title"] == "Class Trip Photos"
    assert match["match_type"] in {"exact", "edited"}
    assert match["has_image"] is True
    assert match["has_screenshot"] is True
    assert match["has_snapshot"] is True
    assert "%" not in match["reason"] or "similarity" in match["reason"]
    # PDQ has to be recorded for scanned images too, or the second hash
    # silently stops contributing to any decision.
    assert match["pdq_hash"]
    assert match["pdq_distance"] is not None

    # Evidence endpoints
    assert (
        client.get(f"/api/matches/{match['id']}/evidence?kind=matched").status_code
        == 200
    )
    assert (
        client.get(f"/api/matches/{match['id']}/evidence?kind=screenshot").status_code
        == 200
    )
    assert (
        client.get(f"/api/matches/{match['id']}/evidence?kind=reference").status_code
        == 200
    )

    # The offline page copy still shows the page after it is taken down.
    page_copy = client.get(f"/api/matches/{match['id']}/evidence?kind=snapshot")
    assert page_copy.status_code == 200
    assert page_copy.headers["content-type"].startswith("text/html")
    assert "attachment" in page_copy.headers["content-disposition"]
    saved_page = page_copy.text
    assert "Class Trip Photos" in saved_page
    assert "data:image/jpeg;base64," in saved_page
    assert 'src="leak.jpg"' not in saved_page

    # A proof pack can be downloaded before the parent decides anything, and
    # downloading it must not silently change the review status.
    pending_bundle = client.get(f"/api/matches/{match['id']}/evidence?kind=bundle")
    assert pending_bundle.status_code == 200
    bag = f"KIDGUARD-MATCH-{match['id']:06d}"
    with zipfile.ZipFile(io.BytesIO(pending_bundle.content)) as archive:
        assert f"{bag}/data/SUMMARY.txt" in archive.namelist()
        summary = archive.read(f"{bag}/data/SUMMARY.txt").decode()
    assert "WHO" in summary and "WHERE" in summary and "WHY IT MATCHED" in summary
    assert (
        client.get(f"/api/matches/{match['id']}").json()["match"]["status"] == "pending"
    )
    assert not (paths.verified_evidence_dir() / f"match_{match['id']}").exists()

    report = client.get(f"/api/matches/{match['id']}/report").json()
    assert report["metadata"]["case_id"] == f"KIDGUARD-MATCH-{match['id']:06d}"
    assert report["metadata"]["found_at"]["page_url"] == matching_site
    assert "Riverdale Primary" in report["report"]
    assert "WHY IT MATCHED" in report["report"]

    # Confirm the finding -> evidence gets locked and a bundle becomes available
    verified = client.patch(
        f"/api/matches/{match['id']}", json={"status": "verified"}
    ).json()["match"]
    assert verified["status"] == "verified"
    assert verified["reviewed_at"] is not None
    verified_dir = paths.verified_evidence_dir() / f"match_{match['id']}"
    assert (verified_dir / "metadata.json").exists()
    assert (verified_dir / "report.txt").exists()
    assert (verified_dir / "screenshot.png").exists()
    assert (verified_dir / "matched_image.jpg").exists()
    assert (verified_dir / "reference_photo.jpg").exists()

    bundle = client.get(f"/api/matches/{match['id']}/evidence?kind=bundle")
    assert bundle.status_code == 200
    assert bundle.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
        names = set(archive.namelist())
        bag = f"KIDGUARD-MATCH-{match['id']:06d}"
        # BagIt layout: a payload plus a checksum manifest the receiver can verify.
        assert {
            f"{bag}/bagit.txt",
            f"{bag}/bag-info.txt",
            f"{bag}/manifest-sha256.txt",
            f"{bag}/data/screenshot.png",
            f"{bag}/data/matched_image.jpg",
            f"{bag}/data/reference_photo.jpg",
            f"{bag}/data/page_snapshot.html",
            f"{bag}/data/metadata.json",
            f"{bag}/data/report.txt",
        } <= names
        manifest = archive.read(f"{bag}/manifest-sha256.txt").decode()
        assert "data/metadata.json" in manifest
        metadata = json.loads(archive.read(f"{bag}/data/metadata.json"))
        assert metadata["review"]["status"] == "verified"
        assert metadata["match_analysis"]["confidence_percent"] > 0
        assert metadata["found_at"]["image_url"].endswith("leak.jpg")
        assert metadata["files"]["page_snapshot"] == "page_snapshot.html"
        assert len(metadata["files"]["page_snapshot_sha256"]) == 64
        assert "page_snapshot.html" in manifest
        assert "Class Trip Photos" in archive.read(
            f"{bag}/data/page_snapshot.html"
        ).decode("utf-8")

    # Re-locking is idempotent
    again = client.patch(
        f"/api/matches/{match['id']}", json={"status": "verified"}
    ).json()["match"]
    assert again["evidence_dir"] == verified["evidence_dir"]

    # Mark as false positive: hidden from the default list, still retrievable
    false_positive = client.patch(
        f"/api/matches/{match['id']}", json={"status": "false_positive"}
    ).json()["match"]
    assert false_positive["status"] == "false_positive"
    assert client.get("/api/matches").json()["matches"] == []
    assert len(client.get("/api/matches?status=false_positive").json()["matches"]) == 1
    assert (
        client.get("/api/matches?status=all").json()["matches"][0]["id"] == match["id"]
    )
    assert database.is_dismissed(
        vault_photo_id=int(match["vault_photo_id"]),
        found_phash="0000000000000000",
        image_url=match["image_url"],
        page_url=match["page_url"],
    )

    # Back to pending
    pending = client.patch(
        f"/api/matches/{match['id']}", json={"status": "pending"}
    ).json()["match"]
    assert pending["status"] == "pending"
    assert pending["reviewed_at"] is None

    # Deleting the match cleans up the evidence folder
    assert client.delete(f"/api/matches/{match['id']}").json()["deleted"] is True
    assert not verified_dir.exists()
    assert client.get(f"/api/matches/{match['id']}").status_code == 404


def test_match_endpoints_validate_ids(client):
    assert client.get("/api/matches/424242").status_code == 404
    assert (
        client.patch("/api/matches/424242", json={"status": "verified"}).status_code
        == 404
    )
    assert client.delete("/api/matches/424242").status_code == 404
    assert client.get("/api/matches/424242/evidence?kind=matched").status_code == 404
    assert client.get("/api/matches/424242/report").status_code == 404
    assert (
        client.patch("/api/matches/424242", json={"status": "nonsense"}).status_code
        == 422
    )


def test_scan_history_and_stats_after_scan(client, matching_site, face_a):
    _upload(client, face_a)
    client.post(
        "/api/scans/run", json={"urls": [{"label": "Quick", "url": matching_site}]}
    )
    deadline = time.time() + 90
    while time.time() < deadline:
        if client.get("/api/scans/status").json()["state"] != "running":
            break
        time.sleep(0.5)
    history = client.get("/api/scans").json()["scans"]
    assert history and history[0]["status"] == "complete"
    assert history[0]["images_scanned"] >= 1
    stats = client.get("/api/stats").json()
    assert stats["vault_photos"] == 1
    assert stats["last_scan"]["status"] == "complete"


def test_test_pipeline_endpoint(client):
    response = client.post("/api/test-pipeline")
    assert response.status_code == 200
    body = response.json()
    assert body["overall"] in {"pass", "warn"}
    assert body["steps"]
    keys = {step["key"] for step in body["steps"]}
    assert {"phash", "face", "pipeline", "storage"} <= keys
    assert (paths.data_dir() / body["output_dir"]).exists()


def test_spa_fallback_explains_missing_build(client):
    response = client.get("/")
    if response.status_code == 503:
        assert "npm run build" in response.json()["detail"]
    else:
        assert response.status_code == 200
        assert "text/html" in response.headers["content-type"]


def test_model_packs_endpoint_reports_install_state(client):
    response = client.get("/api/models")
    assert response.status_code == 200
    body = response.json()
    keys = {pack["key"] for pack in body["packs"]}
    assert {"visual-leads", "accurate-faces"} <= keys
    for pack in body["packs"]:
        assert pack["license"]
        assert pack["download_bytes"] > 0
        assert isinstance(pack["installed"], bool)
    assert isinstance(body["visual_available"], bool)
    assert body["visual_similarity_threshold"] == pytest.approx(0.8, abs=1e-6)


def test_unknown_model_pack_is_rejected(client):
    assert client.post("/api/models/not-a-pack/install").status_code == 404
    assert client.delete("/api/models/not-a-pack").status_code == 404


def test_sources_endpoint_reports_coverage(client):
    database.record_source_outcome("instagram", images=0, walls=False, tiers={})
    database.record_source_outcome("instagram", images=0, walls=False, tiers={})
    body = client.get("/api/sources").json()
    by_platform = {row["platform"]: row for row in body["sources"]}
    assert by_platform["instagram"]["status"] == "warning"
    assert client.get("/api/health").json()["sources"]


def _stored_match(status: str, image_url: str) -> dict:
    photo = database.add_vault_photo(
        filename="child.jpg",
        rel_path=f"vault/{image_url.rsplit('/', 1)[-1]}",
        phash="0000000000000001",
        width=640,
        height=480,
        byte_size=1024,
        faces=[],
    )
    return database.add_match(
        vault_photo_id=photo["id"],
        watchlist_label="Daycare blog",
        page_url="https://example.com/gallery",
        domain="example.com",
        image_url=image_url,
        match_type="edited",
        confidence=91.0,
        reason="resized copy",
        status=status,
    )


def test_clearing_findings_removes_them_and_their_proof(client):
    match = _stored_match("pending", "https://example.com/a.jpg")
    proof = paths.pending_evidence_dir() / f"match_{match['id']}.jpg"
    proof.parent.mkdir(parents=True, exist_ok=True)
    proof.write_bytes(b"proof")
    database.update_match(match["id"], image_rel=paths.to_rel(proof))
    _stored_match("pending", "https://example.com/b.jpg")

    body = client.post("/api/matches/clear", json={"keep_verified": False}).json()

    assert body == {"cleared": 2, "remaining": 0}
    assert client.get("/api/matches?status=all").json()["matches"] == []
    assert not proof.exists(), "the saved proof must not outlive the finding"


def test_clearing_can_keep_the_verified_leaks(client):
    _stored_match("verified", "https://example.com/kept.jpg")
    _stored_match("pending", "https://example.com/gone.jpg")

    body = client.post("/api/matches/clear", json={"keep_verified": True}).json()

    assert body == {"cleared": 1, "remaining": 1}
    statuses = [
        m["status"] for m in client.get("/api/matches?status=all").json()["matches"]
    ]
    assert statuses == ["verified"]


def test_resetting_a_search_clears_everything_it_produced(client):
    match = _stored_match("pending", "https://example.com/a.jpg")
    verified = _stored_match("verified", "https://example.com/b.jpg")
    proof = paths.pending_evidence_dir() / f"match_{match['id']}.jpg"
    proof.parent.mkdir(parents=True, exist_ok=True)
    proof.write_bytes(b"proof")
    database.update_match(match["id"], image_rel=paths.to_rel(proof))
    locked = paths.verified_evidence_dir() / f"match_{verified['id']}"
    locked.mkdir(parents=True, exist_ok=True)
    (locked / "report.txt").write_text("locked proof")
    photo = database.get_vault_photo(int(match["vault_photo_id"]))
    photo_file = paths.from_rel(photo["rel_path"])
    photo_file.parent.mkdir(parents=True, exist_ok=True)
    photo_file.write_bytes(b"child")
    database.add_dismissal(
        match_id=int(verified["id"]),
        vault_photo_id=int(verified["vault_photo_id"]),
        found_phash="0000000000000001",
        image_url="https://example.com/b.jpg",
        page_url="https://example.com/gallery",
    )
    scratch = paths.tmp_scan_dir() / "candidate_9.jpg"
    scratch.parent.mkdir(parents=True, exist_ok=True)
    scratch.write_bytes(b"candidate")

    body = client.post("/api/search/reset").json()

    assert body["cleared"] == 2, "verified findings go too — this is not selective"
    assert body["remaining"] == 0
    assert body["photos_cleared"] == 2
    assert database.ignored_hash_count() == 0, "dismissals are forgotten too"
    assert body["status"]["state"] == "idle", "the old report must not survive"
    assert client.get("/api/matches?status=all").json()["matches"] == []
    assert client.get("/api/vault").json()["photos"] == []
    assert not proof.exists()
    assert not locked.exists(), "locked verified evidence goes with the finding"
    assert not photo_file.exists()
    assert not scratch.exists(), "downloaded candidates are scratch, not evidence"


def test_a_reset_keeps_the_sites_and_settings(client):
    before = client.get("/api/sources").json()["sources"]
    client.put("/api/settings", json={"face_similarity_threshold": 0.62})
    client.post("/api/search/reset")

    after = client.get("/api/settings").json()
    assert after["face_similarity_threshold"] == 0.62
    assert client.get("/api/sources").json()["sources"] == before, (
        "a search is not a reason to lose the site list"
    )


def test_a_reset_is_refused_while_a_scan_is_running(client, monkeypatch):
    import discovery

    monkeypatch.setattr(
        discovery.discovery_manager, "is_running", lambda: True, raising=False
    )
    response = client.post("/api/search/reset")
    assert response.status_code == 409
    assert "Stop" in response.json()["detail"]


def test_deep_walk_settings_round_trip_and_have_sane_limits(client):
    response = client.put(
        "/api/settings", json={"deep_walk": False, "deep_walk_limit": 5000}
    )
    assert response.status_code == 200
    settings = response.json()
    assert settings["deep_walk"] is False
    assert settings["deep_walk_limit"] == 2000, "the limit is clamped to something sane"

    settings = client.put("/api/settings", json={"deep_walk": True}).json()
    assert settings["deep_walk"] is True


def test_sites_payload_carries_how_far_each_walk_reached(client):
    client.post("/api/sites/restore-defaults")
    import database
    import sources

    pinterest = next(row for row in database.list_sites() if row["key"] == "pinterest")
    sources.record_outcome(
        {
            "site_id": pinterest["id"],
            "url": pinterest["url"],
            "platform": "pinterest",
            "status": "ok",
            "images": 120,
            "walked": 300,
            "walk_total": 364,
            "matches": 0,
        }
    )

    row = next(
        item
        for item in client.get("/api/sites").json()["sites"]
        if item["key"] == "pinterest"
    )
    assert row["last_walked"] == 300
    assert row["last_walk_total"] == 364
    assert "300 posts of ~364" in row["status_detail"]


def test_there_is_no_login_surface_at_all(client):
    """The zero-login promise, asserted: every login/session route is gone."""
    for method, path in (
        ("get", "/api/session"),
        ("delete", "/api/session"),
        ("put", "/api/session/cookies"),
        ("post", "/api/session/login"),
        ("get", "/api/bookmarklet"),
        ("post", "/api/ingest"),
        ("post", "/api/ingest/upload"),
        ("post", "/api/ingest/archive"),
        ("post", "/api/discover"),
    ):
        response = getattr(client, method)(path)
        assert response.status_code in {404, 405}, (
            f"{method.upper()} {path} still answers"
        )

    settings = client.get("/api/settings").json()
    for key in ("use_own_session", "session_headful", "session_cookies_file"):
        assert key not in settings


def test_switching_face_engine_rebuilds_the_vault(client, face_a, opencv_faces):
    """Vectors from one engine are replaced by the other, never mixed."""
    assert _upload(client, face_a, "child.jpg").status_code == 200
    before = database.vault_index()
    assert before[0]["embeddings"], "no InsightFace embedding was stored"
    assert before[0]["embeddings"][0]["engine"] == "insightface"

    patched = client.put("/api/settings", json={"face_engine": "opencv"})
    assert patched.status_code == 200
    assert patched.json()["face_engine"] == "opencv"

    rebuilt = client.post("/api/vault/faces/rebuild")
    assert rebuilt.status_code == 200
    body = rebuilt.json()
    assert body["engine"] == "opencv"
    assert body["faces"] >= 1
    assert body["failed"] == []

    after = database.vault_index()
    engines = {embedding["engine"] for embedding in after[0]["embeddings"]}
    assert engines == {"opencv"}
    assert all(len(embedding["vector"]) == 128 for embedding in after[0]["embeddings"])
    assert database.face_engines_in_use() == {"opencv": body["faces"]}
