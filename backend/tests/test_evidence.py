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
