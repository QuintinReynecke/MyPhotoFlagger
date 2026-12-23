"""Real-engine tests: no mocks, actual Pillow / InsightFace inference on CPU."""

import numpy as np
import pytest
import vision_engine
from PIL import Image, ImageEnhance


def _face_ready() -> bool:
    return bool(vision_engine.engine_status()["face"]["available"])


def _reference_index(path) -> list[dict]:
    analysis = vision_engine.analyze_image(path, max_faces=3)
    assert analysis.faces, "fixture photo must contain a detectable face"
    entry = {
        "id": 1,
        "phash": analysis.phash_hex,
        "filename": path.name,
        "face_count": len(analysis.faces),
        "embeddings": [
            {"vector": face.embedding, "det_score": face.det_score}
            for face in analysis.faces
        ],
    }
    return [entry]


def test_phash_hex_roundtrip():
    value = 0b1010101010101010_1111000011110000_0000111100001111_0101010101010101
    assert vision_engine.phash_from_hex(vision_engine.phash_to_hex(value)) == value
    assert len(vision_engine.phash_to_hex(value)) == 16


def test_hamming_distance_counts_differing_bits():
    assert vision_engine.hamming_distance(0b0, 0b0) == 0
    assert vision_engine.hamming_distance(0b1111, 0b0000) == 4
    assert vision_engine.hamming_distance(0xFFFF_FFFF_FFFF_FFFF, 0) == 64


def test_identical_image_has_zero_distance(tmp_path, face_a):
    first = vision_engine.analyze_image(face_a, detect_faces_enabled=False)
    second = vision_engine.analyze_image(face_a, detect_faces_enabled=False)
    assert first.phash == second.phash


def test_edited_copies_stay_within_hash_threshold(tmp_path, face_a):
    base = vision_engine.load_image(face_a)
    base_hash = vision_engine.compute_phash(base)

    resized = base.resize((base.width // 2, base.height // 2), Image.LANCZOS)
    jpeg = tmp_path / "recompressed.jpg"
    base.save(jpeg, format="JPEG", quality=45)
    bright = ImageEnhance.Brightness(base).enhance(1.12)

    for variant in (resized, Image.open(jpeg).convert("RGB"), bright):
        distance = vision_engine.hamming_distance(
            base_hash, vision_engine.compute_phash(variant)
        )
        assert distance <= 10, f"edited copy drifted too far: {distance}"


def test_unrelated_image_is_rejected_by_hash(face_a, face_b):
    first = vision_engine.analyze_image(face_a, detect_faces_enabled=False)
    second = vision_engine.analyze_image(face_b, detect_faces_enabled=False)
    assert vision_engine.hamming_distance(first.phash, second.phash) > 10


def test_normalize_image_strips_metadata_and_keeps_pixels(tmp_path, face_a):
    exif = Image.Exif()
    exif[0x0112] = 1
    source = tmp_path / "with_exif.jpg"
    vision_engine.load_image(face_a).save(source, format="JPEG", exif=exif.tobytes())
    assert Image.open(source).getexif()

    destination = tmp_path / "normalized.jpg"
    saved = vision_engine.normalize_image(source, destination)
    assert destination.exists()
    assert saved.size == Image.open(destination).size
    assert not Image.open(destination).getexif()


def test_normalize_image_caps_size(tmp_path):
    source = tmp_path / "big.jpg"
    Image.new("RGB", (3000, 1500), (120, 30, 200)).save(source, format="JPEG")
    destination = tmp_path / "small.jpg"
    image = vision_engine.normalize_image(source, destination, max_side=1200)
    assert max(image.size) == 1200


def test_cosine_similarity_math():
    a = np.array([1.0, 0.0, 0.0], dtype="float32")
    b = np.array([0.7, 0.7, 0.0], dtype="float32")
    assert vision_engine.cosine_similarity(a, a) == pytest.approx(1.0)
    assert vision_engine.cosine_similarity(a, b) == pytest.approx(0.7071, abs=1e-3)
    assert vision_engine.cosine_similarity(
        a, np.array([-1.0, 0.0, 0.0])
    ) == pytest.approx(-1.0)
    assert vision_engine.cosine_similarity(a, np.zeros(3, dtype="float32")) == 0.0
    assert vision_engine.cosine_similarity(a, np.zeros(4, dtype="float32")) == 0.0


def test_engine_status_reports_cpu_provider():
    status = vision_engine.engine_status()
    assert status["phash"] == {"available": True, "bits": 64}
    assert status["face"]["provider"] == "CPUExecutionProvider"
    assert status["face"]["embedding_size"] == 512


@pytest.mark.skipif(not _face_ready(), reason="InsightFace is not installed")
def test_face_embeddings_are_512d_and_normalised(face_a):
    faces = vision_engine.detect_faces(vision_engine.load_image(face_a), max_faces=3)
    assert faces, "expected a face in the fixture photo"
    vector = faces[0].embedding
    assert vector.shape == (512,)
    assert np.linalg.norm(vector) == pytest.approx(1.0, abs=1e-4)


@pytest.mark.skipif(not _face_ready(), reason="InsightFace is not installed")
def test_same_person_similarity_high_and_different_person_low(tmp_path, face_a, face_b):
    a = vision_engine.analyze_image(face_a, max_faces=1)
    b = vision_engine.analyze_image(face_b, max_faces=1)

    transformed_path = tmp_path / "a_small.jpg"
    image = vision_engine.load_image(face_a).resize(
        (320, int(320 * a.height / a.width)), Image.LANCZOS
    )
    ImageEnhance.Contrast(image).enhance(1.1).save(
        transformed_path, format="JPEG", quality=50
    )
    a_copy = vision_engine.detect_faces(
        vision_engine.load_image(transformed_path), max_faces=1
    )

    assert a_copy, "face should still be detected after resizing"
    same = vision_engine.cosine_similarity(a.faces[0].embedding, a_copy[0].embedding)
    different = vision_engine.cosine_similarity(
        a.faces[0].embedding, b.faces[0].embedding
    )

    assert same >= 0.55, f"same person scored too low: {same}"
    assert different < 0.25, f"different people scored too high: {different}"
    assert same > different


def test_match_analysis_flags_exact_copy(face_a):
    index = (
        _reference_index(face_a)
        if _face_ready()
        else [
            {
                "id": 1,
                "phash": vision_engine.phash_to_hex(
                    vision_engine.compute_phash(vision_engine.load_image(face_a))
                ),
                "face_count": 0,
                "embeddings": [],
            }
        ]
    )
    analysis = vision_engine.analyze_image(face_a, detect_faces_enabled=False)
    result = vision_engine.match_analysis(
        analysis,
        index,
        {"phash_hamming_threshold": 10, "face_similarity_threshold": 0.55},
    )
    assert result["match_type"] == "exact"
    assert result["confidence"] == 100.0
    assert result["phash_distance"] == 0
    assert result["vault_photo_id"] == 1


def test_match_analysis_flags_edited_copy(tmp_path, face_a):
    resized_path = tmp_path / "resized.jpg"
    image = vision_engine.load_image(face_a)
    cropped = image.crop(
        (int(image.width * 0.03), int(image.height * 0.03), image.width, image.height)
    )
    cropped.resize((image.width // 2, image.height // 2), Image.LANCZOS).save(
        resized_path, quality=70
    )
    index = [
        {
            "id": 1,
            "phash": vision_engine.phash_to_hex(vision_engine.compute_phash(image)),
            "face_count": 0,
            "embeddings": [],
        }
    ]
    analysis = vision_engine.analyze_image(resized_path, detect_faces_enabled=False)
    result = vision_engine.match_analysis(
        analysis,
        index,
        {"phash_hamming_threshold": 10, "face_similarity_threshold": 0.55},
    )
    assert result["match_type"] in {"edited", "exact"}
    assert 0 < result["phash_distance"] <= 10
    assert "64 bits" in result["reason"]


@pytest.mark.skipif(not _face_ready(), reason="InsightFace is not installed")
def test_match_analysis_falls_back_to_faces_for_unseen_photo(tmp_path, face_a):
    base = vision_engine.load_image(face_a)
    cropped = base.crop(
        (int(base.width * 0.12), int(base.height * 0.12), base.width, base.height)
    )
    cropped_path = tmp_path / "cropped.jpg"
    cropped.save(cropped_path, quality=85)

    index = _reference_index(face_a)
    analysis = vision_engine.analyze_image(cropped_path, max_faces=3)
    result = vision_engine.match_analysis(
        analysis,
        index,
        # Force the facial path: a crop like this exceeds the hash threshold.
        {"phash_hamming_threshold": 0, "face_similarity_threshold": 0.55},
    )
    assert result is not None
    assert result["match_type"] == "facial"
    assert result["face_similarity"] >= 0.55
    assert result["confidence"] == pytest.approx(
        result["face_similarity"] * 100, abs=0.2
    )
    assert "threshold" in result["reason"]


@pytest.mark.skipif(not _face_ready(), reason="InsightFace is not installed")
def test_match_analysis_rejects_other_child(face_a, face_b):
    index = _reference_index(face_a)
    analysis = vision_engine.analyze_image(face_b, max_faces=1)
    result = vision_engine.match_analysis(
        analysis,
        index,
        {"phash_hamming_threshold": 0, "face_similarity_threshold": 0.55},
    )
    assert result is None


def test_match_analysis_returns_none_for_unrelated_image(face_a, face_b):
    index = [
        {
            "id": 1,
            "phash": vision_engine.phash_to_hex(
                vision_engine.compute_phash(vision_engine.load_image(face_a))
            ),
            "face_count": 0,
            "embeddings": [],
        }
    ]
    analysis = vision_engine.analyze_image(face_b, detect_faces_enabled=False)
    assert (
        vision_engine.match_analysis(
            analysis,
            index,
            {"phash_hamming_threshold": 0, "face_similarity_threshold": 0.55},
        )
        is None
    )


@pytest.mark.skipif(not _face_ready(), reason="InsightFace is not installed")
def test_best_face_similarity_helpers(face_a, face_b):
    reference = _reference_index(face_a)[0]
    other_faces = vision_engine.detect_faces(
        vision_engine.load_image(face_b), max_faces=1
    )
    similarity = vision_engine.best_face_similarity(other_faces, reference)
    assert similarity is not None and similarity < vision_engine.FACE_CONFLICT_THRESHOLD
    assert vision_engine.best_face_similarity([], reference) is None
    assert vision_engine.best_face_similarity(other_faces, {"embeddings": []}) is None
    assert vision_engine.find_vault_entry([reference], 1) is reference
    assert vision_engine.find_vault_entry([reference], 99) is None


def test_phash_confidence_curve():
    assert vision_engine.phash_similarity(0) == 100.0
    assert vision_engine.phash_similarity(10) == 84.4
    assert vision_engine.phash_similarity(64) == 0.0
