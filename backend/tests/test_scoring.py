"""Calibrated scoring: quality gates, set scoring, margins and review tiers."""

from __future__ import annotations

import numpy as np
import pytest
import vision_engine
from PIL import Image

GATES = {
    "face_min_pixels": 64.0,
    "face_min_sharpness": 30.0,
    "face_max_yaw": 40.0,
    "face_max_pitch": 35.0,
    "face_min_det_score": 0.55,
    "max_faces_per_image": 15.0,
}


def _vector(seed: int, dim: int = 512) -> np.ndarray:
    rng = np.random.default_rng(seed)
    vector = rng.normal(size=dim).astype(np.float32)
    return vector / np.linalg.norm(vector)


def _face(vector, *, model_id="insightface:buffalo_s", passed=True, reasons=None):
    return vision_engine.Face(
        bbox=(10.0, 10.0, 110.0, 110.0),
        det_score=0.9,
        embedding=np.asarray(vector, dtype=np.float32),
        model_id=model_id,
        dim=int(np.asarray(vector).size),
        quality={"passed": passed, "reasons": reasons or []},
    )


def _entry(photo_id: int, vectors, *, model_id="insightface:buffalo_s"):
    return {
        "id": photo_id,
        "phash": None,
        "pdq": None,
        "filename": f"photo_{photo_id}.jpg",
        "face_count": len(vectors),
        "embeddings": [
            {
                "vector": np.asarray(vector, dtype=np.float32),
                "det_score": 0.9,
                "model_id": model_id,
                "dim": int(np.asarray(vector).size),
            }
            for vector in vectors
        ],
        "phashes": [],
        "visual_vectors": [],
    }


def _analysis(faces) -> vision_engine.ImageAnalysis:
    return vision_engine.ImageAnalysis(
        path="found.jpg",
        width=800,
        height=800,
        phash=0,
        faces=list(faces),
        phash_variants={"original": 0},
    )


SETTINGS = {
    "phash_hamming_threshold": 10,
    "face_similarity_threshold": 0.45,
    "high_review_threshold": 0.60,
    "margin_floor": 0.05,
    "use_visual_leads": False,
}


# --------------------------------------------------------------------------- #
# Quality gates
# --------------------------------------------------------------------------- #
def test_small_face_is_gated_out_and_never_scored():
    image = Image.new("RGB", (400, 400), (120, 120, 120))
    face = vision_engine.Face(
        bbox=(10.0, 10.0, 40.0, 40.0), det_score=0.9, embedding=_vector(1)
    )
    quality = vision_engine.face_quality(image, face, GATES)
    assert quality["passed"] is False
    assert "too_small" in quality["reasons"]


def test_blurred_face_is_gated_out():
    image = Image.new("RGB", (400, 400), (120, 120, 120))  # flat = no edges
    face = vision_engine.Face(
        bbox=(20.0, 20.0, 220.0, 220.0), det_score=0.9, embedding=_vector(1)
    )
    quality = vision_engine.face_quality(image, face, GATES)
    assert "blur" in quality["reasons"]
    assert quality["passed"] is False


def test_low_detection_score_and_pose_are_gated():
    image = Image.new("RGB", (400, 400), (90, 90, 90))
    face = vision_engine.Face(
        bbox=(20.0, 20.0, 220.0, 220.0),
        det_score=0.20,
        embedding=_vector(1),
        pose=(5.0, 70.0, 0.0),  # yaw far past the 40° gate
    )
    quality = vision_engine.face_quality(image, face, GATES)
    assert "low_det_score" in quality["reasons"]
    assert "pose" in quality["reasons"]


def test_gated_face_cannot_produce_a_facial_match():
    vector = _vector(7)
    vault = [_entry(1, [vector])]
    gated = _face(vector, passed=False, reasons=["too_small"])
    match = vision_engine.match_analysis(_analysis([gated]), vault, SETTINGS)
    assert match is None, "a face that failed the gates must not be compared"


def test_gated_face_does_not_block_a_hash_match():
    vector = _vector(7)
    vault = [_entry(1, [vector])]
    vault[0]["phash"] = "0000000000000000"
    vault[0]["phashes"] = [0]
    analysis = _analysis([_face(vector, passed=False, reasons=["blur"])])
    match = vision_engine.match_analysis(analysis, vault, SETTINGS)
    assert match is not None
    assert match["match_type"] in {"exact", "edited"}
    assert match["face_similarity"] is None


# --------------------------------------------------------------------------- #
# pHash collisions that PDQ contradicts
# --------------------------------------------------------------------------- #
def _hash_only_analysis(phash: int, pdq: str) -> vision_engine.ImageAnalysis:
    return vision_engine.ImageAnalysis(
        path="found.jpg",
        width=800,
        height=800,
        phash=phash,
        pdq=pdq,
        faces=[],
        phash_variants={"original": phash},
    )


def _portrait_entry() -> dict:
    entry = _entry(1, [])
    entry["phash"] = "0000000000000000"
    entry["phashes"] = [0]
    entry["pdq"] = "00" * 32
    return entry


def test_a_layout_collision_is_not_reported_as_a_leak():
    """A street map sat 16 bits from a portrait on pHash and 128 apart on PDQ."""
    analysis = _hash_only_analysis(0xFFFF, "ff" * 32)
    assert vision_engine.match_analysis(analysis, [_portrait_entry()], SETTINGS) is None


def test_a_confirming_face_keeps_a_hash_match_pdq_disagrees_with():
    vector = _vector(3)
    entry = _portrait_entry()
    entry["embeddings"] = [
        {"vector": vector, "det_score": 0.9, "model_id": "insightface:buffalo_s", "dim": 512}
    ]
    analysis = _hash_only_analysis(0xFFFF, "ff" * 32)
    analysis.faces = [_face(vector)]

    match = vision_engine.match_analysis(analysis, [entry], SETTINGS)

    assert match is not None
    assert match["face_similarity"] == pytest.approx(1.0, abs=1e-3)


def test_a_real_re_encode_still_matches_on_hash():
    """Genuine copies stayed under 96 PDQ bits in the field."""
    analysis = _hash_only_analysis(0x0003, "00" * 30 + "ff")
    match = vision_engine.match_analysis(analysis, [_portrait_entry()], SETTINGS)

    assert match is not None
    assert match["match_type"] in {"exact", "edited"}


# --------------------------------------------------------------------------- #
# Set scoring and runner-up margin
# --------------------------------------------------------------------------- #
def test_margin_is_best_minus_runner_up_across_vault_photos():
    child = _vector(11)
    other = _vector(12)
    vault = [_entry(1, [child]), _entry(2, [other])]
    match = vision_engine.match_analysis(_analysis([_face(child)]), vault, SETTINGS)

    assert match is not None
    scores = match["scores"]
    assert scores["best"] == pytest.approx(1.0, abs=1e-3)
    assert scores["second_best"] is not None
    assert scores["margin"] == pytest.approx(
        scores["best"] - scores["second_best"], abs=1e-4
    )
    assert scores["vault_size"] == 2
    assert scores["comparisons_count"] == 2


def test_single_vault_photo_uses_its_second_best_pair_as_runner_up():
    child = _vector(21)
    sibling = _vector(22)
    vault = [_entry(1, [child, sibling])]
    match = vision_engine.match_analysis(_analysis([_face(child)]), vault, SETTINGS)

    scores = match["scores"]
    assert scores["vault_size"] == 1
    assert scores["best"] == pytest.approx(1.0, abs=1e-3)
    assert scores["second_best"] is not None
    assert scores["second_best"] < scores["best"]
    assert scores["margin"] == pytest.approx(
        scores["best"] - scores["second_best"], abs=1e-4
    )


def test_centroid_and_top_k_are_computed_over_the_vault_set():
    child = _vector(31)
    vault = [_entry(1, [child, _vector(32), _vector(33)])]
    match = vision_engine.match_analysis(_analysis([_face(child)]), vault, SETTINGS)
    scores = match["scores"]
    assert 0.0 < scores["centroid"] <= 1.0
    assert scores["top_k_mean"] is not None


def test_group_photo_scores_every_face_not_only_the_five_largest():
    child = _vector(41)
    strangers = [_vector(100 + index) for index in range(9)]
    faces = [_face(vector) for vector in strangers] + [_face(child)]
    match = vision_engine.match_analysis(
        _analysis(faces), [_entry(1, [child])], SETTINGS
    )
    assert match is not None
    assert match["scores"]["comparisons_count"] == len(faces)


# --------------------------------------------------------------------------- #
# Cross-engine safety
# --------------------------------------------------------------------------- #
def test_insightface_face_is_never_compared_with_an_sface_vector():
    vector = _vector(51)
    # Same numbers, different engine provenance: a 512-d vector must not be
    # scored against a 128-d one, and vice versa.
    vault = [_entry(1, [vector[:128]], model_id="opencv:sface")]
    match = vision_engine.match_analysis(_analysis([_face(vector)]), vault, SETTINGS)
    assert match is None
    assert vision_engine.best_face_similarity([_face(vector)], vault[0]) is None


def test_same_engine_but_different_dim_is_refused():
    vector = _vector(52)
    vault = [_entry(1, [vector])]
    vault[0]["embeddings"][0]["dim"] = 256  # corrupt/foreign provenance
    match = vision_engine.match_analysis(_analysis([_face(vector)]), vault, SETTINGS)
    assert match is None


# --------------------------------------------------------------------------- #
# Review tiers
# --------------------------------------------------------------------------- #
def test_strong_score_with_clear_margin_is_high_review():
    assert (
        vision_engine.review_tier(
            match_type="facial", score=0.72, margin=0.20, confidence=72.0
        )
        == "high_review"
    )


def test_thin_margin_downgrades_to_borderline():
    assert (
        vision_engine.review_tier(
            match_type="facial", score=0.72, margin=0.01, confidence=72.0
        )
        == "borderline"
    )


def test_score_below_high_threshold_is_borderline():
    assert (
        vision_engine.review_tier(
            match_type="facial", score=0.52, margin=0.30, confidence=52.0
        )
        == "borderline"
    )


def test_visual_matches_are_always_leads():
    assert (
        vision_engine.review_tier(
            match_type="visual", score=0.95, margin=None, confidence=60.0
        )
        == "visual_lead"
    )


def test_exact_copy_is_high_review():
    assert (
        vision_engine.review_tier(
            match_type="exact", score=None, margin=None, confidence=100.0
        )
        == "high_review"
    )


def test_face_reason_mentions_the_runner_up_when_the_margin_is_thin():
    reason = vision_engine._face_reason(0.52, 0.45, margin=0.01)
    assert "runner-up" in reason
    reason = vision_engine._face_reason(0.72, 0.45, margin=0.20)
    assert "clear winner" in reason
