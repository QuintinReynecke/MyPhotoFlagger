"""Evidence bundles: a bag that validates, and proves when it stops doing so."""

from __future__ import annotations

import bagit
import evidence


def _evidence_dir(tmp_path):
    work = tmp_path / "match_1"
    work.mkdir()
    (work / "screenshot.png").write_bytes(b"\x89PNG\r\n\x1a\nscreenshot")
    (work / "matched_image.jpg").write_bytes(b"\xff\xd8\xff\xe0matched")
    (work / "reference_photo.jpg").write_bytes(b"\xff\xd8\xff\xe0reference")
    (work / "metadata.json").write_text('{"case_id": "KIDGUARD-MATCH-000001"}')
    (work / "report.txt").write_text("WHY IT MATCHED\n")
    return work


def test_bag_is_valid_and_carries_a_manifest(tmp_path):
    work = _evidence_dir(tmp_path)
    bag_root = evidence._write_bag(work, {"id": 1})

    assert (bag_root / "bagit.txt").exists()
    manifest = (bag_root / "manifest-sha256.txt").read_text()
    for name in ("screenshot.png", "matched_image.jpg", "metadata.json", "report.txt"):
        assert f"data/{name}" in manifest
    assert bagit.Bag(str(bag_root)).is_valid()


def test_a_changed_file_breaks_the_manifest(tmp_path):
    work = _evidence_dir(tmp_path)
    bag_root = evidence._write_bag(work, {"id": 1})
    (bag_root / "data" / "report.txt").write_text("edited after the fact\n")

    try:
        bagit.Bag(str(bag_root)).validate()
    except bagit.BagValidationError:
        return
    raise AssertionError("a tampered bundle must not validate")


def test_notarize_is_skipped_without_the_client(tmp_path, monkeypatch):
    monkeypatch.setattr(evidence, "_ots_binary", lambda: None)
    target = tmp_path / "bundle.zip"
    target.write_bytes(b"zip")
    assert evidence.notarize(target) is None


def _scored_match(**overrides):
    match = {
        "id": 65,
        "vault_photo_id": 1,
        "match_type": "facial",
        "confidence": 53.1,
        "phash_distance": 22,
        "face_similarity": 0.531,
        "visual_similarity": None,
        "reason": "Face similarity 53.1% meets the 45% threshold.",
        "status": "pending",
        "review_tier": "borderline",
        "best_score": 0.531,
        "second_best_score": 0.502,
        "margin": 0.029,
        "vault_size": 2,
        "comparisons_count": 4,
        "score_metric": "face_cosine",
        "scoring_model": "insightface:buffalo_s",
        "faces_detected": 3,
        "faces_scored": 2,
        "gated_faces": '[{"bbox": [1, 2, 30, 31], "reasons": ["too_small"], "box_px": 29}]',
        "coverage_json": (
            '{"capture_mode": "user_browser_assisted", "candidates_found": 12,'
            ' "media_scored": 9, "expired_urls": 1, "warnings": ["one link expired"]}'
        ),
        "capture_tier": "browser_capture",
        "page_url": "https://public.example/profile",
        "account_name": "grandma.public",
        "domain": "public.example",
        "image_url": "https://cdn.example/leak.jpg",
        "page_title": "Grandma",
        "discovered_at": "2026-12-23T10:00:00Z",
        "platform": "facebook",
        "capture_policy": "user's own browser session",
        "pdq_distance": 40,
        "pdq_quality": 100.0,
        "pdq_hash": "ab" * 32,
        "screenshot_rel": None,
        "snapshot_rel": None,
        "image_rel": None,
        "reference_rel": None,
        "watchlist_label": "",
        "scan_url": "https://public.example/profile",
        "discovered_via": "browser capture",
        "reviewed_at": None,
    }
    match.update(overrides)
    return match


def test_scoring_metadata_records_thresholds_gates_and_margin():
    payload = evidence.build_scoring_metadata(_scored_match())
    assert payload["review_tier"] == "borderline"
    assert payload["scores"]["margin"] == 0.029
    assert payload["scores"]["comparisons_count"] == 4
    assert payload["faces"]["gated_out"] == 1
    assert payload["faces"]["gated"][0]["reasons"] == ["too_small"]
    assert "face_similarity_threshold" in payload["thresholds_in_force"]
    assert "face_min_pixels" in payload["quality_gates_in_force"]
    assert "not probabilities" in payload["interpretation"]


def test_coverage_report_names_the_capture_mode_and_counters():
    payload = evidence.build_coverage_report(_scored_match())
    assert payload["capture_mode"] == "user_browser_assisted"
    assert payload["counters"]["media_scored"] == 9
    assert payload["counters"]["expired_urls"] == 1
    assert payload["warnings"] == ["one link expired"]
    assert "does not prove the rest of the page was read" in payload["honesty"]


def test_automated_scans_are_reported_as_automated():
    payload = evidence.build_coverage_report(
        _scored_match(capture_tier="public", coverage_json="")
    )
    assert payload["capture_mode"] == "automated"


def test_report_leads_with_the_tier_and_the_runner_up():
    report = evidence.build_report(_scored_match())
    assert "Review tier ....... borderline" in report
    assert "Runner-up" in report
    assert "scoring_metadata.json" in report
    assert "coverage_report.json" in report


def test_bundle_contains_scoring_and_coverage_files_and_still_validates(tmp_path):
    work = _evidence_dir(tmp_path)
    match = _scored_match(id=1)
    evidence.write_scoring_files(work, match)

    bag_root = evidence._write_bag(work, match)
    manifest = (bag_root / "manifest-sha256.txt").read_text()
    assert "data/scoring_metadata.json" in manifest
    assert "data/coverage_report.json" in manifest
    assert bagit.Bag(str(bag_root)).is_valid()
