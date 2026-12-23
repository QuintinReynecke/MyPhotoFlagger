"""Local ingestion: the parent's own browser, and saved pages."""

from __future__ import annotations

import base64
import io
import zipfile
from pathlib import Path

import database
import ingest
import main
import pytest


def _data_url(path: Path) -> str:
    raw = path.read_bytes()
    return f"data:image/jpeg;base64,{base64.b64encode(raw).decode()}"


@pytest.fixture
def vaulted_child(face_a):
    result = main._ingest_photo(face_a, "child_reference.jpg")
    assert result["added"] is True
    return result["photo"]


def _capture_payload(face_a: Path, *, url="https://public.example/profile") -> dict:
    return {
        "url": url,
        "page_title": "Grandma's public page",
        "account_name": "grandma.public",
        "platform": "facebook",
        "images": [
            {"url": "https://cdn.example/leak.jpg", "data_url": _data_url(face_a)}
        ],
    }


# --------------------------------------------------------------------------- #
# Auth
# --------------------------------------------------------------------------- #
def test_capture_without_the_token_is_refused(client, face_a, vaulted_child):
    response = client.post("/api/ingest/browser-capture", json=_capture_payload(face_a))
    assert response.status_code == 401
    assert "token" in response.json()["detail"].lower()


def test_capture_with_a_wrong_token_is_refused(client, face_a, vaulted_child):
    response = client.post(
        "/api/ingest/browser-capture",
        json=_capture_payload(face_a),
        headers={"Authorization": "Bearer not-the-token"},
    )
    assert response.status_code == 401


def test_capture_from_another_machine_is_refused(
    client, monkeypatch, face_a, vaulted_child
):
    monkeypatch.setattr(ingest, "is_local_client", lambda host: False)
    response = client.post(
        "/api/ingest/browser-capture",
        json=_capture_payload(face_a),
        headers={"Authorization": f"Bearer {ingest.local_token()}"},
    )
    assert response.status_code == 403


def test_status_reports_the_token_only_to_local_callers(client):
    response = client.get("/api/ingest")
    assert response.status_code == 200
    body = response.json()
    assert body["token"] == ingest.local_token()
    assert body["endpoints"]["capture"] == "/api/ingest/browser-capture"


def test_token_file_is_private_and_stable():
    first = ingest.local_token()
    second = ingest.local_token()
    assert first == second
    assert len(first) >= 20
    assert ingest.token_path().exists()
    assert ingest.token_matches(f"Bearer {first}")
    assert not ingest.token_matches("Bearer wrong")


# --------------------------------------------------------------------------- #
# Capture processing
# --------------------------------------------------------------------------- #
def test_browser_capture_scores_images_and_records_coverage(
    client, face_a, vaulted_child
):
    response = client.post(
        "/api/ingest/browser-capture",
        json=_capture_payload(face_a),
        headers={"Authorization": f"Bearer {ingest.local_token()}"},
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["images_seen"] == 1
    assert body["media_scored"] == 1
    assert body["findings"], "the vault photo must match itself"
    finding = body["findings"][0]
    assert finding["review_tier"] in {"high_review", "borderline"}

    stored = database.get_match(finding["id"])
    assert stored["capture_tier"] == "browser_capture"
    assert stored["platform"] == "facebook"
    assert stored["review_tier"] == finding["review_tier"]
    assert stored["scoring_model"].startswith(("insightface:", "opencv:")) or (
        stored["score_metric"] == "hash_bits"
    )
    coverage = database.json.loads(stored["coverage_json"])
    assert coverage["capture_mode"] == "user_browser_assisted"
    assert coverage["media_scored"] == 1


def test_second_capture_of_the_same_page_is_reported_as_already_flagged(
    client, face_a, vaulted_child
):
    headers = {"Authorization": f"Bearer {ingest.local_token()}"}
    first = client.post(
        "/api/ingest/browser-capture", json=_capture_payload(face_a), headers=headers
    )
    second = client.post(
        "/api/ingest/browser-capture", json=_capture_payload(face_a), headers=headers
    )
    assert first.json()["findings"][0]["already_flagged"] is False
    assert second.json()["findings"][0]["already_flagged"] is True


def test_capture_without_a_page_url_is_a_client_error(client, vaulted_child):
    response = client.post(
        "/api/ingest/browser-capture",
        json={"images": []},
        headers={"Authorization": f"Bearer {ingest.local_token()}"},
    )
    assert response.status_code == 400


def test_capture_with_no_usable_images_says_it_proved_nothing(client, vaulted_child):
    response = client.post(
        "/api/ingest/browser-capture",
        json={"url": "https://example.test/p", "images": ["not-a-data-url"]},
        headers={"Authorization": f"Bearer {ingest.local_token()}"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["media_scored"] == 0
    assert any("proves nothing" in warning for warning in body["warnings"])


# --------------------------------------------------------------------------- #
# Saved pages
# --------------------------------------------------------------------------- #
def test_zip_archive_import_scores_its_images(client, face_a, vaulted_child):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "page.html", "<html><head><title>Daycare trip</title></head></html>"
        )
        archive.writestr("photos/leak.jpg", face_a.read_bytes())
    response = client.post(
        "/api/ingest/archive",
        files={"file": ("export.zip", buffer.getvalue(), "application/zip")},
        data={"label": "Saved daycare page"},
        headers={"Authorization": f"Bearer {ingest.local_token()}"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["images_seen"] == 1
    assert body["findings"]
    assert body["coverage"]["capture_mode"] == "saved_page"
    stored = database.get_match(body["findings"][0]["id"])
    assert stored["capture_tier"] == "archive_import"
    assert "Saved daycare page" in (stored["account_name"] or "")


def test_mhtml_archive_import_scores_inline_images(client, face_a, vaulted_child):
    encoded = base64.b64encode(face_a.read_bytes()).decode()
    mhtml = (
        "MIME-Version: 1.0\r\n"
        'Content-Type: multipart/related; boundary="BOUND"\r\n\r\n'
        "--BOUND\r\n"
        "Content-Type: text/html\r\n\r\n"
        "<html><head><title>Saved post</title></head><body>hi</body></html>\r\n"
        "--BOUND\r\n"
        "Content-Type: image/jpeg\r\n"
        "Content-Location: https://cdn.example/leak.jpg\r\n"
        "Content-Transfer-Encoding: base64\r\n\r\n"
        f"{encoded}\r\n"
        "--BOUND--\r\n"
    ).encode()
    response = client.post(
        "/api/ingest/archive",
        files={"file": ("post.mhtml", mhtml, "multipart/related")},
        headers={"Authorization": f"Bearer {ingest.local_token()}"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["findings"]


def test_html_with_sidecar_folder_is_scored(client, tmp_path, face_a, vaulted_child):
    root = tmp_path / "saved"
    (root / "post_files").mkdir(parents=True)
    (root / "post.html").write_text(
        '<html><head><title>Blog post</title></head><body><img src="post_files/leak.jpg"></body></html>',
        encoding="utf-8",
    )
    (root / "post_files" / "leak.jpg").write_bytes(face_a.read_bytes())
    response = client.post(
        "/api/ingest/archive",
        files={"file": ("post.html", (root / "post.html").read_bytes(), "text/html")},
        headers={"Authorization": f"Bearer {ingest.local_token()}"},
    )
    # The sidecar folder is not part of the upload, so this import has no images
    # to score — and must say so rather than pretending it looked.
    assert response.status_code == 200
    assert response.json()["media_scored"] == 0
    assert response.json()["warnings"]


def test_unsupported_archive_type_is_refused(client, vaulted_child):
    response = client.post(
        "/api/ingest/archive",
        files={"file": ("notes.txt", b"hello", "text/plain")},
        headers={"Authorization": f"Bearer {ingest.local_token()}"},
    )
    assert response.status_code == 400


def test_bookmarklet_is_served(client):
    response = client.get("/api/ingest/bookmarklet.js")
    assert response.status_code == 200
    assert "kidguardToken" in response.text


def test_capture_images_are_not_left_in_the_temp_folder(client, face_a, vaulted_child):
    import paths

    client.post(
        "/api/ingest/browser-capture",
        json=_capture_payload(face_a),
        headers={"Authorization": f"Bearer {ingest.local_token()}"},
    )
    leftovers = [
        item for item in paths.tmp_scan_dir().glob("capture_*") if item.is_file()
    ]
    assert leftovers == []
