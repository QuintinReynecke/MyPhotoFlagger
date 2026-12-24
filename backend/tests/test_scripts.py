"""The calibration harnesses must run locally and report honestly."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
from PIL import Image

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def copy_recall():
    return _load("eval_copy_recall")


@pytest.fixture(scope="module")
def face_calibration():
    return _load("eval_face_calibration")


def test_copy_recall_reports_a_curve_with_both_metrics(copy_recall, fixtures_dir):
    report = copy_recall.evaluate([fixtures_dir / "face_a.jpg"])
    assert report["positive_pairs"] == len(copy_recall.EDIT_NAMES)
    assert report["phash_curve"][0]["threshold_bits"] == 0
    assert any(row["recall"] > 0 for row in report["phash_curve"])
    assert any(row["recall"] > 0 for row in report["pdq_curve"])
    assert set(report["by_edit"]) == set(copy_recall.EDIT_NAMES)


def test_copy_recall_finds_a_reencoded_copy(copy_recall, fixtures_dir):
    report = copy_recall.evaluate([fixtures_dir / "face_a.jpg"])
    jpeg = report["by_edit"]["jpeg_q40"]
    assert jpeg["phash_median_distance"] <= 10
    assert jpeg["pdq_median_distance"] is not None


def test_copy_recall_writes_json(copy_recall, fixtures_dir, tmp_path):
    out = tmp_path / "recall.json"
    code = copy_recall.main(
        ["--fixtures", str(fixtures_dir), "--limit", "1", "--json", str(out)]
    )
    assert code == 0
    assert json.loads(out.read_text())["positive_pairs"] > 0


def test_copy_recall_counts_unrelated_photos_as_negatives(
    copy_recall, fixtures_dir, tmp_path, capsys
):
    """One negative pair is an anecdote, so the report must say so out loud."""
    lone = copy_recall.evaluate([fixtures_dir / "face_a.jpg"])
    assert lone["negative_pairs"] == 0
    copy_recall._print_table(lone)
    assert "anecdote" in capsys.readouterr().out

    negatives = tmp_path / "negatives"
    negatives.mkdir()
    Image.open(fixtures_dir / "face_b.jpg").save(negatives / "stranger.jpg")
    report = copy_recall.evaluate([fixtures_dir / "face_a.jpg"], [negatives / "stranger.jpg"])
    assert report["negative_pairs"] == 1
    assert report["unrelated_photos"] == ["stranger.jpg"]


def test_copy_recall_quotes_the_threshold_the_app_ships(copy_recall, fixtures_dir):
    report = copy_recall.evaluate([fixtures_dir / "face_a.jpg"])
    import database

    assert (
        report["shipped_thresholds"]["phash_hamming_threshold"]
        == database.DEFAULT_SETTINGS["phash_hamming_threshold"]
    )


def test_face_calibration_separates_a_copy_from_a_stranger(
    face_calibration, fixtures_dir, tmp_path
):
    copy_path = tmp_path / "same_child_copy.jpg"
    image = Image.open(fixtures_dir / "face_a.jpg")
    image.resize((image.width // 2, image.height // 2), Image.LANCZOS).save(copy_path)

    manifest = {
        "proxy_only": True,
        "note": "test fixtures",
        "pairs": [
            {
                "a": str(fixtures_dir / "face_a.jpg"),
                "b": str(copy_path),
                "same": True,
                "person": "a",
            },
            {
                "a": str(fixtures_dir / "face_a.jpg"),
                "b": str(fixtures_dir / "face_b.jpg"),
                "same": False,
                "person": "b",
            },
        ],
    }
    report = face_calibration.evaluate(manifest)

    assert report["proxy_only"] is True, "a proxy set must stay labelled as one"
    assert report["pairs_scored"] == 2
    assert report["same_person_scores"]["min"] > 0.9
    assert report["different_person_scores"]["max"] < 0.2
    assert report["auc"] == 1.0
    assert report["at_shipped_threshold"]["true_positive_rate"] == 1.0
    assert report["at_shipped_threshold"]["false_positive_rate"] == 0.0


def test_face_calibration_skips_pairs_without_a_usable_face(
    face_calibration, fixtures_dir, tmp_path
):
    blank = tmp_path / "blank.jpg"
    Image.new("RGB", (400, 400), (200, 200, 200)).save(blank)
    manifest = {
        "pairs": [
            {
                "a": str(fixtures_dir / "face_a.jpg"),
                "b": str(blank),
                "same": True,
                "person": "a",
            }
        ]
    }
    report = face_calibration.evaluate(manifest)
    assert report["pairs_scored"] == 0
    assert "quality gates" in report["pairs_skipped"][0]["reason"]
    assert report["proxy_only"] is False


def test_face_calibration_cli_writes_the_report(
    face_calibration, fixtures_dir, tmp_path
):
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "proxy_only": True,
                "pairs": [
                    {
                        "a": str(fixtures_dir / "face_a.jpg"),
                        "b": str(fixtures_dir / "face_b.jpg"),
                        "same": False,
                    }
                ],
            }
        )
    )
    out = tmp_path / "calibration.json"
    code = face_calibration.main(["--manifest", str(manifest_path), "--json", str(out)])
    assert code == 0
    payload = json.loads(out.read_text())
    assert payload["proxy_only"] is True
    assert payload["pairs_scored"] == 1
