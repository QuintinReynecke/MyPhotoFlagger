"""Real-engine tests: no mocks, actual Pillow / InsightFace inference on CPU."""

import pathlib

import database
import numpy as np
import pytest
import vision_engine
from PIL import Image, ImageEnhance

FIXTURES = pathlib.Path(__file__).parent / "fixtures"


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


def _index_from(path, *, crops: bool = False) -> list[dict]:
    image = vision_engine.load_image(path)
    hashes = (
        vision_engine.hashes_with_crops(image)
        if crops
        else {"original": vision_engine.compute_phash(image)}
    )
    return [
        {
            "id": 1,
            "phash": f"{hashes['original']:016x}",
            "filename": path.name,
            "face_count": 0,
            "embeddings": [],
            "phashes": list(hashes.values()),
        }
    ]


def test_rotated_and_flipped_reposts_are_still_matched(tmp_path):
    """A phone gallery rotation or a mirror flip defeats a plain pHash compare."""
    source = vision_engine.load_image(FIXTURES / "face_a.jpg")
    index = _index_from(FIXTURES / "face_a.jpg")
    transforms = {
        "rot90": lambda image: image.rotate(90, expand=True),
        "rot180": lambda image: image.rotate(180),
        "flip": lambda image: image.transpose(Image.FLIP_LEFT_RIGHT),
        "flip_rot90": lambda image: image.rotate(90, expand=True).transpose(
            Image.FLIP_LEFT_RIGHT
        ),
    }
    for name, transform in transforms.items():
        path = tmp_path / f"{name}.jpg"
        transform(source).save(path, format="JPEG", quality=90)
        analysis = vision_engine.analyze_image(path, detect_faces_enabled=False)
        decision = vision_engine.match_analysis(
            analysis, index, {"phash_hamming_threshold": 10}
        )
        assert decision is not None, f"{name} should still match"
        assert decision["match_type"] == "edited"
        assert "rotated" in decision["reason"] or "flipped" in decision["reason"]


def test_trimmed_copy_matches_a_vault_photo_that_has_crop_hashes(tmp_path):
    source = vision_engine.load_image(FIXTURES / "face_a.jpg")
    index = _index_from(FIXTURES / "face_a.jpg", crops=True)
    width, height = source.size
    inset_x, inset_y = int(width * 0.04), int(height * 0.04)
    cropped = source.crop((inset_x, inset_y, width - inset_x, height - inset_y))
    path = tmp_path / "trimmed.jpg"
    cropped.save(path, format="JPEG", quality=92)

    analysis = vision_engine.analyze_image(path, detect_faces_enabled=False)
    decision = vision_engine.match_analysis(
        analysis, index, {"phash_hamming_threshold": 10}
    )
    assert decision is not None
    assert decision["phash_distance"] <= 10


def test_visual_leads_need_the_pack_and_the_threshold():
    vector = np.random.default_rng(7).normal(size=384).astype(np.float32)
    vector /= np.linalg.norm(vector)
    other = np.random.default_rng(9).normal(size=384).astype(np.float32)
    other /= np.linalg.norm(other)
    entry = {
        "id": 1,
        "phash": "0000000000000000",
        "face_count": 0,
        "embeddings": [],
        "visual_vectors": [{"variant": "original", "vector": vector}],
    }
    analysis = vision_engine.ImageAnalysis(
        path=FIXTURES / "face_a.jpg",
        width=64,
        height=64,
        phash=0xFFFF_FFFF_FFFF_FFFF,
        visual_embedding=vector,
    )
    on = {"use_visual_leads": True, "visual_similarity_threshold": 0.8}
    decision = vision_engine.match_analysis(analysis, [entry], on)
    assert decision is not None
    assert decision["match_type"] == "visual"
    assert decision["visual_similarity"] == pytest.approx(1.0, abs=1e-3)

    off = {"use_visual_leads": False, "visual_similarity_threshold": 0.8}
    assert vision_engine.match_analysis(analysis, [entry], off) is None

    analysis.visual_embedding = other
    assert vision_engine.match_analysis(analysis, [entry], on) is None


def test_visual_lead_confidence_is_the_threshold_score_it_passed():
    """A lead's confidence must be in the same units as the slider that accepted it."""
    vector = np.random.default_rng(11).normal(size=384).astype(np.float32)
    vector /= np.linalg.norm(vector)
    similar = vector.copy()
    similar[0] += 0.30
    similar /= np.linalg.norm(similar)
    entry = {
        "id": 1,
        "phash": "0000000000000000",
        "face_count": 0,
        "embeddings": [],
        "visual_vectors": [{"variant": "original", "vector": vector}],
    }
    analysis = vision_engine.ImageAnalysis(
        path=FIXTURES / "face_a.jpg",
        width=64,
        height=64,
        phash=0xFFFF_FFFF_FFFF_FFFF,
        visual_embedding=similar,
    )
    settings = {"use_visual_leads": True, "visual_similarity_threshold": 0.8}
    decision = vision_engine.match_analysis(analysis, [entry], settings)
    assert decision is not None and decision["match_type"] == "visual"
    similarity = decision["visual_similarity"]
    assert similarity >= 0.8
    assert decision["confidence"] == pytest.approx(min(95.0, similarity * 100), abs=0.1)
    assert decision["confidence"] <= vision_engine.LEAD_CONFIDENCE_CAP


def _unit(vector):
    return vector / np.linalg.norm(vector)


def _face_like(vector, *, box_px=220):
    return vision_engine.Face(
        bbox=(0.0, 0.0, box_px, box_px),
        det_score=0.92,
        embedding=vector,
        model_id="test",
        dim=len(vector),
        quality={"passed": True, "box_px": box_px, "reasons": []},
    )


def _visual_entry(vector):
    return {
        "id": 1,
        "phash": "0000000000000000",
        "face_count": 1,
        "embeddings": [{"vector": vector, "model_id": "test", "dim": len(vector)}],
        "visual_vectors": [{"variant": "original", "vector": vector}],
    }


def test_a_similar_picture_of_a_different_face_is_not_a_lead():
    """Same composition, different child: the face already settled it."""
    rng = np.random.default_rng(21)
    same = _unit(rng.normal(size=64).astype(np.float32))
    stranger = _unit(rng.normal(size=64).astype(np.float32))
    entry = _visual_entry(same)
    analysis = vision_engine.ImageAnalysis(
        path=FIXTURES / "face_a.jpg",
        width=640,
        height=640,
        phash=0xFFFF_FFFF_FFFF_FFFF,
        faces=[_face_like(stranger)],
        visual_embedding=same,
    )
    settings = {"use_visual_leads": True, "visual_similarity_threshold": 0.8}
    assert vision_engine.match_analysis(analysis, [entry], settings) is None


def test_a_similar_picture_of_a_face_that_could_be_the_same_child_stays_a_lead():
    """Halfway to the face threshold is a turned head, not a different person."""
    rng = np.random.default_rng(23)
    same = _unit(rng.normal(size=64).astype(np.float32))
    orthogonal = _unit(rng.normal(size=64).astype(np.float32))
    orthogonal -= same * float(np.dot(orthogonal, same))
    orthogonal = _unit(orthogonal)
    maybe = _unit(0.35 * same + np.sqrt(1 - 0.35**2) * orthogonal)
    entry = _visual_entry(same)
    analysis = vision_engine.ImageAnalysis(
        path=FIXTURES / "face_a.jpg",
        width=640,
        height=640,
        phash=0xFFFF_FFFF_FFFF_FFFF,
        faces=[_face_like(maybe)],
        visual_embedding=same,
    )
    settings = {"use_visual_leads": True, "visual_similarity_threshold": 0.8}
    decision = vision_engine.match_analysis(analysis, [entry], settings)
    assert decision is not None and decision["match_type"] == "visual"


def test_a_similar_picture_with_no_readable_face_stays_a_lead():
    """The lead exists for crops and screenshots, where no face survives."""
    rng = np.random.default_rng(25)
    same = _unit(rng.normal(size=64).astype(np.float32))
    entry = _visual_entry(same)
    analysis = vision_engine.ImageAnalysis(
        path=FIXTURES / "face_a.jpg",
        width=640,
        height=640,
        phash=0xFFFF_FFFF_FFFF_FFFF,
        faces=[],
        visual_embedding=same,
    )
    settings = {"use_visual_leads": True, "visual_similarity_threshold": 0.8}
    decision = vision_engine.match_analysis(analysis, [entry], settings)
    assert decision is not None and decision["match_type"] == "visual"


SAMPLE_DATA = pathlib.Path(__file__).resolve().parents[1] / "sample_data"


def test_a_different_photograph_of_same_person_is_flagged_by_face():
    """The point of the vault photo: find that face in other pictures, not copies."""
    if not _face_ready():
        pytest.skip("InsightFace is not installed")

    reference = SAMPLE_DATA / "portrait_a.jpg"
    second = vision_engine.analyze_image(SAMPLE_DATA / "portrait_a2.jpg", max_faces=1)
    original = vision_engine.analyze_image(reference, max_faces=1)

    distance = vision_engine.hamming_distance(original.phash, second.phash)
    assert distance > 10, "fixture must be a different photograph, not a copy"

    settings = database.get_settings()
    result = vision_engine.match_analysis(second, _reference_index(reference), settings)

    assert result is not None, "a different photo of the same person must be found"
    assert result["match_type"] == "facial"
    assert result["face_similarity"] >= settings["face_similarity_threshold"]
    assert result["confidence"] == round(result["face_similarity"] * 100, 1)


def test_a_different_person_is_not_flagged_by_face(face_a, face_b):
    if not _face_ready():
        pytest.skip("InsightFace is not installed")

    analysis = vision_engine.analyze_image(face_b, max_faces=1)
    result = vision_engine.match_analysis(
        analysis, _reference_index(face_a), database.get_settings()
    )

    assert result is None


def test_self_test_proves_a_different_photograph_is_recognised():
    if not _face_ready():
        pytest.skip("InsightFace is not installed")

    import self_test

    report = self_test.run_self_test()
    step = next(item for item in report["steps"] if item["key"] == "face")
    photo = next(
        item for item in step["metrics"]["photos"] if item["photo"] == "portrait_a.jpg"
    )

    assert photo["different_photo"] == "portrait_a2.jpg"
    assert photo["different_photo_similarity"] is not None
    assert photo["different_photo_matched"] is True
    assert photo["different_photo_similarity"] >= step["metrics"]["threshold"]
    # The second photo of the same person must not be used as the "different
    # person" side of the cross check.
    assert step["metrics"]["cross_person_similarity"] < 0.25
    unseen = step["metrics"]["unseen_photo"]
    assert unseen["second_photo"] == "portrait_a2.jpg"
    assert unseen["similarity"] >= step["metrics"]["threshold"]
    assert step["status"] == "pass"


def test_self_test_proves_unseen_matching_even_with_a_vault(face_a):
    """A parent's own vault photo must not hide the "different photo" proof."""
    if not _face_ready():
        pytest.skip("InsightFace is not installed")

    import self_test
    from main import _ingest_photo

    assert _ingest_photo(face_a, "vault_photo.jpg")["added"] is True

    report = self_test.run_self_test()
    step = next(item for item in report["steps"] if item["key"] == "face")
    unseen = step["metrics"]["unseen_photo"]

    assert step["metrics"]["reference_source"] == "vault"
    assert unseen is not None
    assert unseen["similarity"] >= step["metrics"]["threshold"]
    assert (
        "different photograph" in step["detail"].lower()
        or ("separate public-domain photographs") in step["detail"]
    )
    assert step["status"] == "pass"


# --------------------------------------------------------------------------- #
# PDQ: the second hash, which reaches edits pHash misses
# --------------------------------------------------------------------------- #
def test_pdq_is_computed_and_identical_pictures_are_zero_apart():
    analysis = vision_engine.analyze_image(
        FIXTURES / "face_a.jpg", detect_faces_enabled=False
    )
    assert analysis.pdq and len(analysis.pdq) == 64
    assert analysis.pdq_quality is not None
    assert vision_engine.pdq_distance(analysis.pdq, analysis.pdq) == 0


def test_pdq_separates_different_photographs():
    a = vision_engine.analyze_image(FIXTURES / "face_a.jpg", detect_faces_enabled=False)
    b = vision_engine.analyze_image(FIXTURES / "face_b.jpg", detect_faces_enabled=False)
    distance = vision_engine.pdq_distance(a.pdq, b.pdq)
    assert distance is not None
    assert distance / vision_engine.PDQ_BITS > vision_engine.PDQ_MATCH_THRESHOLD


def test_pdq_rescues_a_match_when_phash_is_blind():
    """A cropped re-post can drift past pHash; PDQ still recognises it."""
    analysis = vision_engine.analyze_image(
        FIXTURES / "face_a.jpg", detect_faces_enabled=False
    )
    # A vault entry whose pHash is useless but whose PDQ is the same picture.
    entry = {
        "id": 42,
        "phashes": [0xFFFFFFFFFFFFFFFF],
        "pdq": analysis.pdq,
        "filename": "reference.jpg",
        "embeddings": [],
    }

    match = vision_engine.match_analysis(
        analysis, [entry], {"phash_hamming_threshold": 10}
    )

    assert match is not None
    assert match["vault_photo_id"] == 42
    assert match["pdq_distance"] == 0
    assert match["match_type"] in {"exact", "edited"}
    assert "PDQ" in match["reason"]


def test_a_different_picture_is_not_rescued_by_pdq():
    analysis = vision_engine.analyze_image(
        FIXTURES / "face_a.jpg", detect_faces_enabled=False
    )
    other = vision_engine.analyze_image(
        FIXTURES / "face_b.jpg", detect_faces_enabled=False
    )
    entry = {
        "id": 43,
        "phashes": [0xFFFFFFFFFFFFFFFF],
        "pdq": other.pdq,
        "filename": "other.jpg",
        "embeddings": [],
    }

    match = vision_engine.match_analysis(
        analysis, [entry], {"phash_hamming_threshold": 10}
    )

    assert match is None


# --- the second face engine (OpenCV Zoo: YuNet + SFace) ---------------------


def test_opencv_engine_is_available_and_makes_128_d_vectors(opencv_faces, monkeypatch):
    assert opencv_faces.available()
    settings = {**database.get_settings(), "face_engine": "opencv"}
    monkeypatch.setattr(database, "get_settings", lambda: dict(settings))
    faces = vision_engine.detect_faces(
        vision_engine.load_image(SAMPLE_DATA / "portrait_a.jpg")
    )
    assert faces, "YuNet found no face in the sample portrait"
    assert faces[0].embedding.shape == (128,)
    assert abs(float(np.linalg.norm(faces[0].embedding)) - 1.0) < 1e-4


def test_opencv_engine_matches_the_same_person_in_a_second_photo(
    monkeypatch, opencv_faces
):
    """The whole point: a different photo of the same child, found by SFace."""
    settings = database.get_settings()
    settings["face_engine"] = "opencv"
    monkeypatch.setattr(database, "get_settings", lambda: dict(settings))
    vision_engine.reset_face_session()

    photo = vision_engine.analyze_image(SAMPLE_DATA / "portrait_a.jpg")
    vault = [
        {
            "id": 1,
            "phash": vision_engine.phash_to_hex(photo.phash),
            "pdq": None,
            "filename": "child.jpg",
            "face_count": len(photo.faces),
            "rel_path": "",
            "ephemeral": False,
            "embeddings": [
                {
                    "vector": face.embedding,
                    "det_score": face.det_score,
                    "engine": "opencv",
                }
                for face in photo.faces
            ],
            "phashes": [],
            "visual_vectors": [],
        }
    ]
    other = vision_engine.analyze_image(SAMPLE_DATA / "portrait_a2.jpg")
    other.phash = 0
    other.pdq = None

    found = vision_engine.match_analysis(
        other, vault, {**settings, "face_similarity_threshold": 0.5}
    )

    assert found is not None
    assert found["match_type"] == "facial"
    assert found["confidence"] >= 0.5


def test_vectors_from_two_engines_are_never_compared(monkeypatch, opencv_faces):
    """A 512-d InsightFace vector must not be scored against a 128-d SFace one."""
    settings = database.get_settings()
    settings["face_engine"] = "opencv"
    monkeypatch.setattr(database, "get_settings", lambda: dict(settings))
    vision_engine.reset_face_session()

    photo = vision_engine.analyze_image(SAMPLE_DATA / "portrait_a.jpg")
    other = vision_engine.analyze_image(SAMPLE_DATA / "portrait_a2.jpg")
    other.phash = 0
    other.pdq = None
    foreign = np.zeros(512, dtype=np.float32)
    foreign[0] = 1.0
    vault = [
        {
            "id": 1,
            "phash": vision_engine.phash_to_hex(photo.phash),
            "pdq": None,
            "filename": "child.jpg",
            "face_count": 1,
            "rel_path": "",
            "ephemeral": False,
            "embeddings": [
                {"vector": foreign, "det_score": 0.9, "engine": "insightface"}
            ],
            "phashes": [],
            "visual_vectors": [],
        }
    ]

    assert vision_engine.match_analysis(other, vault, settings) is None


def test_scanner_analysis_includes_pdq(face_a):
    image = vision_engine.load_image(face_a)
    analysis = vision_engine.analyze_hashes(image, path=face_a)
    assert analysis.pdq
    assert analysis.pdq_quality is not None
    assert analysis.faces == []
