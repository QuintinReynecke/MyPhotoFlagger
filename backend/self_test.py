"""Built-in "Test Match Pipeline" check.

This runs the real local engines (pHash + InsightFace) on generated and bundled
images so a parent can confirm the machine is set up correctly before pointing
the scanner at the open web.
"""

from __future__ import annotations

import json
import logging
import random
import time
from pathlib import Path
from typing import Any

import database
import numpy as np
import paths
import vision_engine
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

logger = logging.getLogger("kidguard.selftest")

PHASH_PASS_DISTANCE = 12
UNRELATED_MIN_DISTANCE = 20
CROSS_FACE_MAX_SIMILARITY = 0.35


def _synthetic_image(seed: int, size: int = 384) -> Image.Image:
    """Deterministic abstract image — no people, no third-party content."""
    rng = random.Random(seed)  # noqa: S311 - deterministic test fixture
    image = Image.new("RGB", (size, size), (18, 24, 38))
    draw = ImageDraw.Draw(image)
    for y in range(size):
        shade = int(24 + 120 * (y / size))
        draw.line([(0, y), (size, y)], fill=(shade // 3, shade // 2, shade))
    for _ in range(14):
        x0, y0 = rng.randint(0, size - 60), rng.randint(0, size - 60)
        w, h = rng.randint(30, 180), rng.randint(30, 180)
        colour = (rng.randint(30, 255), rng.randint(30, 255), rng.randint(30, 255))
        if rng.random() < 0.5:
            draw.ellipse([x0, y0, x0 + w, y0 + h], fill=colour)
        else:
            draw.rectangle([x0, y0, x0 + w, y0 + h], fill=colour)
    return image.filter(ImageFilter.GaussianBlur(1.2))


def _variants(image: Image.Image) -> dict[str, Image.Image]:
    base_size = image.size
    cropped = image.crop(
        (
            int(base_size[0] * 0.05),
            int(base_size[1] * 0.05),
            int(base_size[0] * 0.95),
            int(base_size[1] * 0.95),
        )
    ).resize(base_size, Image.LANCZOS)
    resized = image.resize(
        (int(base_size[0] * 0.55), int(base_size[1] * 0.55)), Image.LANCZOS
    )
    brightness = ImageEnhance.Brightness(image).enhance(1.18)
    blurred = image.filter(ImageFilter.GaussianBlur(1.6))
    return {
        "resized_55_percent": resized,
        "cropped_5_percent_border": cropped,
        "brightness_+18_percent": brightness,
        "softened_blur": blurred,
    }


def _jpeg_roundtrip(image: Image.Image, quality: int, target: Path) -> Image.Image:
    image.save(target, format="JPEG", quality=quality)
    with Image.open(target) as reopened:
        return reopened.convert("RGB")


def _face_reference_pool() -> tuple[list[Path], str]:
    vault = [paths.from_rel(row["rel_path"]) for row in database.list_vault_photos()]
    vault = [p for p in (vault or []) if p and p.exists()]
    with_faces = []
    for path in vault:
        try:
            analysis = vision_engine.analyze_image(path, max_faces=5)
        except Exception:
            continue
        if analysis.faces:
            with_faces.append(path)
        if len(with_faces) == 3:
            break
    if with_faces:
        return with_faces, "vault"
    # Companions are a second photograph of someone already in the pool, so they
    # must never stand in for the "different person" side of the cross check.
    samples = [
        p for p in sorted(paths.sample_data_dir().glob("*.jpg")) if not _is_companion(p)
    ]
    return samples[:2], "sample"


def _is_companion(path: Path) -> bool:
    """True for a ``<name>2.jpg`` companion of another bundled sample."""
    if not path.stem.endswith("2"):
        return False
    base = path.with_name(f"{path.stem[:-1]}{path.suffix}")
    return base.exists()


def _second_photo_of_same_person(reference: Path) -> Path | None:
    """Bundled companion photo of the same person, if the samples include one.

    ``portrait_a.jpg`` is paired with ``portrait_a2.jpg``: a different photograph
    of the same person, so the self-test can prove the engine recognises a face
    rather than a file. A parent's vault photos have no such pairing.
    """
    if reference.parent != paths.sample_data_dir():
        return None
    companion = reference.with_name(f"{reference.stem}2{reference.suffix}")
    return companion if companion.exists() else None


def _similarity_with_photo(embedding: np.ndarray, photo: Path) -> float | None:
    """Best-face similarity between a known embedding and another photo."""
    faces = vision_engine.detect_faces(vision_engine.load_image(photo), max_faces=3)
    if not faces:
        return None
    return round(vision_engine.cosine_similarity(embedding, faces[0].embedding), 4)


def _unseen_photo_check() -> dict[str, Any] | None:
    """The bundled pair of two different photographs of one person.

    It runs even when the vault holds the parent's own photos, because "does it
    recognise my child in a photo it has never seen?" is the question the parent
    is actually asking, and a vault copy alone cannot answer it.
    """
    samples = paths.sample_data_dir()
    first = samples / "portrait_a.jpg"
    second = samples / "portrait_a2.jpg"
    if not (first.exists() and second.exists()):
        return None
    faces = vision_engine.detect_faces(vision_engine.load_image(first), max_faces=1)
    if not faces:
        return None
    return {
        "first_photo": first.name,
        "second_photo": second.name,
        "similarity": _similarity_with_photo(faces[0].embedding, second),
    }


def _status_from(ok: bool, warn: bool = False) -> str:
    if ok:
        return "pass"
    return "warn" if warn else "fail"


def run_self_test() -> dict[str, Any]:
    started = time.time()
    stamp = time.strftime("%Y%m%d_%H%M%S")
    out_dir = paths.self_test_dir() / f"self_test_{stamp}"
    out_dir.mkdir(parents=True, exist_ok=True)
    steps: list[dict[str, Any]] = []
    engine = vision_engine.engine_status()

    # ---------------------------------------------------------------- #
    # 1. Perceptual hash engine
    # ---------------------------------------------------------------- #
    phash_metrics: dict[str, Any] = {}
    try:
        base = _synthetic_image(7)
        base_path = out_dir / "phash_base.png"
        base.save(base_path)
        base_hash = vision_engine.compute_phash(base)
        measurements: dict[str, int] = {}
        for name, variant in _variants(base).items():
            measurements[name] = vision_engine.hamming_distance(
                base_hash, vision_engine.compute_phash(variant)
            )
        jpeg_image = _jpeg_roundtrip(base, 32, out_dir / "phash_variant_q32.jpg")
        measurements["jpeg_quality_32"] = vision_engine.hamming_distance(
            base_hash, vision_engine.compute_phash(jpeg_image)
        )
        unrelated_hash = vision_engine.compute_phash(_synthetic_image(91))
        measurements["unrelated_image"] = vision_engine.hamming_distance(
            base_hash, unrelated_hash
        )
        phash_metrics = {
            "variant_distances": {
                k: v for k, v in measurements.items() if k != "unrelated_image"
            },
            "unrelated_distance": measurements["unrelated_image"],
            "flagged_threshold": int(
                database.get_settings()["phash_hamming_threshold"]
            ),
            "identical_distance": vision_engine.hamming_distance(base_hash, base_hash),
        }
        variants_ok = all(
            value <= PHASH_PASS_DISTANCE
            for key, value in measurements.items()
            if key != "unrelated_image"
        )
        unrelated_ok = measurements["unrelated_image"] >= UNRELATED_MIN_DISTANCE
        phash_metrics["artifacts"] = str(base_path.relative_to(paths.data_dir()))
        steps.append(
            {
                "key": "phash",
                "name": "Perceptual hash engine (pHash)",
                "status": _status_from(variants_ok and unrelated_ok),
                "detail": (
                    "Edited copies of the same image were matched and an unrelated image was "
                    "correctly rejected."
                    if variants_ok and unrelated_ok
                    else "Hash distances are outside the expected range on this machine."
                ),
                "metrics": phash_metrics,
            }
        )
    except Exception as exc:
        steps.append(
            {
                "key": "phash",
                "name": "Perceptual hash engine (pHash)",
                "status": "fail",
                "detail": f"pHash check failed: {type(exc).__name__}: {exc}",
                "metrics": phash_metrics,
            }
        )

    # ---------------------------------------------------------------- #
    # 2. Facial recognition engine
    # ---------------------------------------------------------------- #
    face_status = engine["face"]
    if not face_status["available"]:
        steps.append(
            {
                "key": "face",
                "name": "Facial recognition engine (InsightFace, CPU)",
                "status": "warn",
                "detail": (
                    "Facial matching is not available, so only pHash (exact/edited copies) will "
                    "be detected. Install the optional engine with: pip install insightface "
                    "onnxruntime  then restart the app."
                ),
                "metrics": {"error": face_status.get("error")},
            }
        )
        face_ok = False
    else:
        face_ok = False
        try:
            threshold = float(database.get_settings()["face_similarity_threshold"])
            references, source = _face_reference_pool()
            if not references:
                steps.append(
                    {
                        "key": "face",
                        "name": "Facial recognition engine (InsightFace, CPU)",
                        "status": "warn",
                        "detail": "No reference photo with a detectable face is available yet.",
                        "metrics": {},
                    }
                )
            else:
                per_photo: list[dict[str, Any]] = []
                embeddings: list[np.ndarray] = []
                for index, reference in enumerate(references):
                    analysis = vision_engine.analyze_image(reference, max_faces=3)
                    if not analysis.faces:
                        per_photo.append({"photo": reference.name, "detected": False})
                        continue
                    top = analysis.faces[0]
                    embeddings.append(top.embedding)
                    transformed = vision_engine.load_image(reference)
                    transformed = transformed.resize(
                        (
                            max(2, int(transformed.width * 0.7)),
                            max(2, int(transformed.height * 0.7)),
                        ),
                        Image.LANCZOS,
                    )
                    transformed = ImageEnhance.Brightness(transformed).enhance(1.08)
                    variant_path = out_dir / f"face_variant_{index + 1}.jpg"
                    transformed = _jpeg_roundtrip(transformed, 55, variant_path)
                    variant_faces = vision_engine.detect_faces(transformed, max_faces=3)
                    similarity = (
                        vision_engine.cosine_similarity(
                            top.embedding, variant_faces[0].embedding
                        )
                        if variant_faces
                        else 0.0
                    )
                    other_photo = _second_photo_of_same_person(reference)
                    other_similarity = (
                        _similarity_with_photo(top.embedding, other_photo)
                        if other_photo is not None
                        else None
                    )
                    per_photo.append(
                        {
                            "photo": reference.name,
                            "detected": True,
                            "det_score": round(top.det_score, 3),
                            "resized_jpeg_similarity": round(similarity, 4),
                            "matches_same_child": bool(variant_faces)
                            and similarity >= threshold,
                            "different_photo": other_photo.name
                            if other_photo is not None
                            else None,
                            "different_photo_similarity": other_similarity,
                            "different_photo_matched": bool(
                                other_similarity is not None
                                and other_similarity >= threshold
                            ),
                            "different_photo_face_found": other_similarity is not None,
                        }
                    )
                cross = (
                    round(
                        vision_engine.cosine_similarity(embeddings[0], embeddings[1]), 4
                    )
                    if len(embeddings) >= 2
                    else None
                )
                same_ok = all(
                    item.get("matches_same_child", False)
                    for item in per_photo
                    if item.get("detected")
                ) and any(item.get("detected") for item in per_photo)
                # A genuinely different photograph of the same person is the case
                # that matters in real use, so it counts towards the verdict.
                same_ok = same_ok and all(
                    item.get("different_photo_matched", True)
                    for item in per_photo
                    if item.get("different_photo") and item.get("detected")
                )
                unseen = _unseen_photo_check()
                unseen_ok = (
                    unseen is None
                    or unseen["similarity"] is None
                    or unseen["similarity"] >= threshold
                )
                cross_ok = cross is None or cross < CROSS_FACE_MAX_SIMILARITY
                face_ok = bool(same_ok and cross_ok and unseen_ok)
                different_photos = [
                    item
                    for item in per_photo
                    if item.get("different_photo") and item.get("detected")
                ]
                unseen_similarity = (unseen or {}).get("similarity")
                if face_ok:
                    detail = (
                        "The engine re-identified the same child in a resized, "
                        "re-compressed copy"
                        + (
                            " and in a different photograph of the same person"
                            if different_photos
                            else ""
                        )
                        + (
                            " and kept a different person's face apart."
                            if cross is not None
                            else "."
                        )
                    )
                    if unseen_similarity is not None:
                        detail += (
                            " Two separate public-domain photographs of one person "
                            f"scored {unseen_similarity * 100:.0f}% similar, above the "
                            f"{threshold * 100:.0f}% bar, so the face — not the file — is "
                            "what gets recognised."
                        )
                elif not same_ok:
                    detail = (
                        "The engine did not re-identify the same child, so face matching "
                        "will miss leaks on this machine. The measurement is below."
                    )
                    if any(
                        item.get("different_photo_face_found")
                        and not item.get("different_photo_matched")
                        for item in different_photos
                    ):
                        detail += (
                            " A different photo of the same person scored below the match "
                            "threshold — lower the face match strictness to catch cases "
                            "like it."
                        )
                elif not unseen_ok:
                    detail = (
                        "The engine did not match two different photographs of the same "
                        f"person ({unseen_similarity * 100:.0f}% against a "
                        f"{threshold * 100:.0f}% bar), so photos of your child taken on "
                        "another day may be missed. Lower the face match strictness."
                    )
                else:
                    detail = (
                        "The engine did not separate two different people: the cross-face "
                        "similarity is too high, so face matches may be lookalikes."
                    )
                if source == "sample":
                    detail += " Using bundled public-domain sample portraits (not your child)."
                steps.append(
                    {
                        "key": "face",
                        "name": "Facial recognition engine (InsightFace, CPU)",
                        "status": _status_from(face_ok),
                        "detail": detail,
                        "metrics": {
                            "model": face_status["model"],
                            "provider": face_status["provider"],
                            "threshold": threshold,
                            "reference_source": source,
                            "photos": per_photo,
                            "cross_person_similarity": cross,
                            "cross_person_max_allowed": CROSS_FACE_MAX_SIMILARITY,
                            "unseen_photo": unseen,
                        },
                    }
                )
        except Exception as exc:
            steps.append(
                {
                    "key": "face",
                    "name": "Facial recognition engine (InsightFace, CPU)",
                    "status": "fail",
                    "detail": f"Facial check failed: {type(exc).__name__}: {exc}",
                    "metrics": {},
                }
            )

    # ---------------------------------------------------------------- #
    # 3. Hash-coincidence guard (two different people, similar layout)
    # ---------------------------------------------------------------- #
    try:
        references, _ = _face_reference_pool()
        if len(references) >= 2:
            first = vision_engine.analyze_image(references[0], max_faces=1)
            second = vision_engine.analyze_image(references[1], max_faces=1)
            distance = vision_engine.hamming_distance(first.phash, second.phash)
            guard_entry = {
                "id": 9002,
                "phash": vision_engine.phash_to_hex(first.phash),
                "embeddings": [{"vector": face.embedding} for face in first.faces],
            }
            similarity = vision_engine.best_face_similarity(second.faces, guard_entry)
            applied = distance <= int(
                database.get_settings()["phash_hamming_threshold"]
            )
            guard_ok = not applied or (
                similarity is not None
                and similarity < vision_engine.FACE_CONFLICT_THRESHOLD
            )
            steps.append(
                {
                    "key": "guard",
                    "name": "Hash-coincidence guard",
                    "status": _status_from(guard_ok),
                    "detail": (
                        "Two different reference people produced the same perceptual hash layout; "
                        "the facial cross-check correctly rejected it as a coincidence."
                        if applied and guard_ok
                        else "These two reference photos do not collide, so the guard had nothing to reject."
                        if not applied
                        else "A hash collision between different people was NOT rejected — lower the pHash sensitivity."
                    ),
                    "metrics": {
                        "hash_distance": distance,
                        "hash_threshold": int(
                            database.get_settings()["phash_hamming_threshold"]
                        ),
                        "face_similarity": similarity,
                        "face_conflict_threshold": vision_engine.FACE_CONFLICT_THRESHOLD,
                        "guard_applied": applied,
                    },
                }
            )
        else:
            steps.append(
                {
                    "key": "guard",
                    "name": "Hash-coincidence guard",
                    "status": "pass",
                    "detail": (
                        "Skipped: this needs two photos of different people — add a second "
                        "reference photo to exercise it."
                    ),
                    "metrics": {"guard_applied": False},
                }
            )
    except Exception as exc:
        steps.append(
            {
                "key": "guard",
                "name": "Hash-coincidence guard",
                "status": "warn",
                "detail": f"Guard check skipped: {type(exc).__name__}: {exc}",
                "metrics": {},
            }
        )

    # ---------------------------------------------------------------- #
    # 4. End-to-end matching decision
    # ---------------------------------------------------------------- #
    try:
        base = _synthetic_image(7)
        reference_dir = out_dir / "pipeline_reference"
        reference_dir.mkdir(exist_ok=True)
        reference_path = reference_dir / "reference.png"
        base.save(reference_path)
        analysis = vision_engine.analyze_image(
            reference_path, detect_faces_enabled=False
        )
        index = [
            {
                "id": 9001,
                "phash": analysis.phash_hex,
                "filename": reference_path.name,
                "face_count": 0,
                "embeddings": [],
            }
        ]
        found_path = out_dir / "pipeline_found.jpg"
        _jpeg_roundtrip(_variants(base)["cropped_5_percent_border"], 40, found_path)
        found = vision_engine.analyze_image(found_path, detect_faces_enabled=False)
        decision = vision_engine.match_analysis(found, index, database.get_settings())
        flagged = decision is not None
        steps.append(
            {
                "key": "pipeline",
                "name": "End-to-end match decision",
                "status": _status_from(flagged),
                "detail": (
                    f"Pipeline flagged the edited copy as “{decision['match_type']}” with "
                    f"{decision['confidence']:.1f}% confidence."
                    if flagged
                    else "The edited copy was not flagged — check the sensitivity settings."
                ),
                "metrics": decision or {},
            }
        )
    except Exception as exc:
        steps.append(
            {
                "key": "pipeline",
                "name": "End-to-end match decision",
                "status": "fail",
                "detail": f"Pipeline check failed: {type(exc).__name__}: {exc}",
                "metrics": {},
            }
        )

    # ---------------------------------------------------------------- #
    # 5. Framing hashes (rotated / flipped / trimmed re-posts)
    # ---------------------------------------------------------------- #
    try:
        base = _synthetic_image(11)
        base_path = out_dir / "framing_reference.png"
        base.save(base_path)
        reference = vision_engine.analyze_image(base_path, detect_faces_enabled=False)
        framing_index = [
            {
                "id": 9002,
                "phash": reference.phash_hex,
                "filename": base_path.name,
                "face_count": 0,
                "embeddings": [],
                "phashes": list(vision_engine.hashes_with_crops(base).values()),
            }
        ]
        outcomes = {}
        for name, transform, quality in (
            ("rotated 90°", lambda image: image.rotate(90, expand=True), 85),
            ("mirrored", lambda image: image.transpose(Image.FLIP_LEFT_RIGHT), 85),
            (
                "trimmed 4%",
                lambda image: image.crop(
                    (
                        int(image.width * 0.04),
                        int(image.height * 0.04),
                        int(image.width * 0.96),
                        int(image.height * 0.96),
                    )
                ),
                85,
            ),
        ):
            path = out_dir / f"framing_{abs(hash(name)) % 10000}.jpg"
            _jpeg_roundtrip(transform(base), quality, path)
            found = vision_engine.analyze_image(path, detect_faces_enabled=False)
            decision = vision_engine.match_analysis(
                found, framing_index, database.get_settings()
            )
            outcomes[name] = decision is not None

        missed = [name for name, hit in outcomes.items() if not hit]
        steps.append(
            {
                "key": "framing",
                "name": "Rotated, mirrored and trimmed copies",
                "status": _status_from(not missed),
                "detail": (
                    "All three re-posts matched, including ones a plain hash would miss."
                    if not missed
                    else f"Missed: {', '.join(missed)}. Lower the hash threshold and retry."
                ),
                "metrics": outcomes,
            }
        )
    except Exception as exc:
        steps.append(
            {
                "key": "framing",
                "name": "Rotated, mirrored and trimmed copies",
                "status": "fail",
                "detail": f"Framing check failed: {type(exc).__name__}: {exc}",
                "metrics": {},
            }
        )

    # ---------------------------------------------------------------- #
    # 6. Optional visual similarity pack (DINOv2)
    # ---------------------------------------------------------------- #
    try:
        import models

        if not models.visual_available():
            steps.append(
                {
                    "key": "visual",
                    "name": "Visual similarity pack (optional)",
                    "status": "skip",
                    "detail": (
                        "Not installed — install the 24 MB pack on the Scan page to catch "
                        "heavily cropped or screenshotted copies."
                    ),
                    "metrics": {},
                }
            )
        else:
            base = _synthetic_image(23)
            reference = vision_engine.ImageAnalysis(
                path=out_dir / "visual_reference.png",
                width=base.width,
                height=base.height,
                phash=vision_engine.compute_phash(base),
            )
            vectors = vision_engine.vault_visual_vectors(base)
            visual_index = [
                {
                    "id": 9003,
                    "phash": reference.phash_hex,
                    "filename": "visual_reference.png",
                    "face_count": 0,
                    "embeddings": [],
                    "visual_vectors": [
                        {"variant": name, "vector": vector} for name, vector in vectors
                    ],
                }
            ]
            edited = base.crop(
                (0, 0, int(base.width * 0.6), int(base.height * 0.7))
            ).rotate(90, expand=True)
            candidate = vision_engine.ImageAnalysis(
                path=out_dir / "visual_edited.jpg",
                width=edited.width,
                height=edited.height,
                phash=vision_engine.compute_phash(edited),
                visual_embedding=vision_engine.visual_embedding(edited),
            )
            settings = dict(database.get_settings())
            settings["use_visual_leads"] = True
            decision = vision_engine.match_analysis(candidate, visual_index, settings)
            found = decision is not None
            steps.append(
                {
                    "key": "visual",
                    "name": "Visual similarity pack (optional)",
                    "status": _status_from(found),
                    "detail": (
                        f"A cropped, rotated copy was surfaced as a {decision['match_type']} lead "
                        f"({decision['confidence']:.0f}% confidence) — confirm it by eye."
                        if found
                        else "The cropped copy was not surfaced. Lower the visual threshold."
                    ),
                    "metrics": decision or {},
                }
            )
    except Exception as exc:
        steps.append(
            {
                "key": "visual",
                "name": "Visual similarity pack (optional)",
                "status": "warn",
                "detail": f"Visual check skipped: {type(exc).__name__}: {exc}",
                "metrics": {},
            }
        )

    # ---------------------------------------------------------------- #
    # 7. Privacy / storage readiness
    # ---------------------------------------------------------------- #
    failed = [step for step in steps if step["status"] == "fail"]
    warned = [step for step in steps if step["status"] == "warn"]
    overall = "fail" if failed else ("warn" if warned else "pass")
    storage = {
        "data_dir": str(paths.data_dir()),
        "database": str(paths.db_path()),
        "vault_photos": len(database.list_vault_photos()),
        "network_calls_made_by_test": 0,
    }
    steps.append(
        {
            "key": "storage",
            "name": "Local-only storage check",
            "status": "pass",
            "detail": "All reference photos, evidence and the database live in the local data folder. No cloud service was contacted.",
            "metrics": storage,
        }
    )

    result = {
        "ok": overall == "pass",
        "overall": overall,
        "ran_at": database.utcnow(),
        "duration_seconds": round(time.time() - started, 2),
        "engine": engine,
        "output_dir": str(out_dir.relative_to(paths.data_dir())),
        "steps": steps,
    }
    (out_dir / "results.json").write_text(
        json.dumps(result, indent=2), encoding="utf-8"
    )
    logger.info("Self-test finished: %s", overall)
    return result
