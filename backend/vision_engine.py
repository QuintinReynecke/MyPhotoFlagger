"""Local computer-vision engine: perceptual hashing + facial embeddings.

Nothing here touches the network. InsightFace runs its ONNX models on the CPU
(``CPUExecutionProvider``) and the model files are downloaded once by the
InsightFace library itself, then reused forever from the local model cache.
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import imagehash
import numpy as np
from PIL import Image, ImageOps

logger = logging.getLogger("kidguard.vision")

PHASH_BITS = 64
FACE_ENGINE_DISABLED = os.environ.get("KIDGUARD_DISABLE_FACE", "").lower() in {
    "1",
    "true",
    "yes",
}
FACE_MODEL_NAME = os.environ.get("KIDGUARD_FACE_MODEL", "buffalo_s")


def face_model_name() -> str:
    """The face bundle to load: the parent's choice, else the fast default."""
    try:
        import database

        chosen = str(database.get_settings().get("face_model") or "").strip()
    except Exception:
        chosen = ""
    return chosen or FACE_MODEL_NAME


FACE_ENGINES = ("insightface", "opencv")


def face_engine_name() -> str:
    """Which local face engine to use: InsightFace (512-d) or OpenCV (128-d)."""
    try:
        import database

        chosen = str(database.get_settings().get("face_engine") or "").strip()
    except Exception:
        chosen = ""
    return chosen if chosen in FACE_ENGINES else "insightface"


def active_engine() -> str:
    """The engine that will actually produce embeddings right now."""
    return face_engine_name()


EMBEDDING_SIZE = 512
# pHash is coarse: two different people can share a layout-heavy hash. When both
# images contain a face, a hash match below this similarity is treated as a
# coincidence instead of a leak.
FACE_CONFLICT_THRESHOLD = 0.25
# pHash collides on busy, high-contrast layouts: a street map, a wall of
# thumbnails and a logo all sat within 16 bits of a portrait in the field. PDQ
# does not, so a pHash hit that PDQ contradicts by more than this many bits — and
# that no face confirms — is treated as a collision rather than a leak. Genuine
# re-encodes and crops seen in the field stayed at or below 96 bits.
PDQ_VETO_BITS = 100
# Smallest face crop (pixels) we bother embedding; below this accuracy collapses.
MIN_FACE_PIXELS = 48

_face_lock = threading.Lock()
_face_app: Any = None
_face_error: str | None = None
_face_attempted = False
_face_ready = threading.Event()


@dataclass
class Face:
    bbox: tuple[float, float, float, float]
    det_score: float
    embedding: np.ndarray = field(repr=False)
    pose: tuple[float, float, float] | None = None
    model_id: str = ""
    dim: int = 0
    # Filled by the quality gates: box_px, sharpness, yaw, pitch, passed, reasons.
    quality: dict[str, Any] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return bool(self.quality.get("passed", True))

    def as_dict(self) -> dict[str, Any]:
        return {
            "bbox": [round(float(v), 1) for v in self.bbox],
            "det_score": round(float(self.det_score), 3),
            "model_id": self.model_id,
            "dim": self.dim,
            "quality": self.quality,
        }


@dataclass
class ImageAnalysis:
    path: Path
    width: int
    height: int
    phash: int
    faces: list[Face] = field(default_factory=list)
    # Orientation variants catch re-posts that were flipped or rotated by a phone
    # gallery; a centre-cropped variant catches leaks that were trimmed a little.
    phash_variants: dict[str, int] = field(default_factory=dict)
    pdq: str | None = None
    pdq_quality: float | None = None
    visual_embedding: np.ndarray | None = field(default=None, repr=False)

    @property
    def phash_hex(self) -> str:
        return phash_to_hex(self.phash)

    def summary(self) -> dict[str, Any]:
        return {
            "width": self.width,
            "height": self.height,
            "phash": self.phash_hex,
            "pdq": self.pdq,
            "pdq_quality": self.pdq_quality,
            "faces": [face.as_dict() for face in self.faces],
        }


# --------------------------------------------------------------------------- #
# Perceptual hashing
# --------------------------------------------------------------------------- #
def phash_to_hex(value: int) -> str:
    return f"{value:016x}"


def phash_from_hex(value: str) -> int:
    return int(str(value), 16)


def hamming_distance(a: int, b: int) -> int:
    return (a ^ b).bit_count()


# PDQ is Meta's 256-bit hash (BSD, via ThreatExchange). It survives re-encoding,
# resizing and mild colour shifts better than pHash, and it reports how much
# texture it had to work with, so a flat logo cannot masquerade as a photo.
PDQ_BITS = 256
# Measured on the sample photos: same picture after a 50% resize scored 6/256,
# re-encoding 2/256, a different photo 124/256. 0.10 (26 bits) sits in the gap.
PDQ_MATCH_THRESHOLD = 0.10
PDQ_MIN_PIXELS = 64


def _pdq_available() -> bool:
    try:
        import pdqhash  # noqa: F401
    except Exception:
        return False
    return True


def compute_pdq(image: Image.Image) -> tuple[str | None, float | None]:
    """(256-bit hash as 64 hex chars, quality 0-100) or (None, None) if unavailable."""
    try:
        import pdqhash
    except Exception:
        return None, None
    if min(image.width, image.height) < PDQ_MIN_PIXELS:
        return None, None
    try:
        rgb = np.asarray(image.convert("RGB"), dtype=np.uint8)
        vector, quality = pdqhash.compute(rgb)
    except Exception:
        return None, None
    bits = "".join(str(int(bit)) for bit in np.asarray(vector).reshape(-1))
    value = int(bits, 2) if bits else 0
    return f"{value:064x}", round(float(quality), 1)


def pdq_distance(a: str | None, b: str | None) -> int | None:
    if not a or not b:
        return None
    try:
        return hamming_distance(int(a, 16), int(b, 16))
    except ValueError:
        return None


def pdq_similarity(distance: int | None) -> float | None:
    if distance is None:
        return None
    return round(max(0.0, 1.0 - distance / PDQ_BITS) * 100, 1)


def compute_phash(image: Image.Image) -> int:
    hashed = imagehash.phash(image.convert("RGB"), hash_size=8)
    bits = hashed.hash.flatten()
    value = 0
    for bit in bits:
        value = (value << 1) | int(bool(bit))
    return value


def orientation_variants(image: Image.Image) -> list[tuple[str, Image.Image]]:
    """Six framings that phone galleries and reposts produce for one picture."""
    upright = image.convert("RGB")
    return [
        ("original", upright),
        ("rot90", upright.rotate(90, expand=True)),
        ("rot180", upright.rotate(180)),
        ("rot270", upright.rotate(270, expand=True)),
        ("flip", upright.transpose(Image.FLIP_LEFT_RIGHT)),
        (
            "flip_rot90",
            upright.rotate(90, expand=True).transpose(Image.FLIP_LEFT_RIGHT),
        ),
    ]


def hashes_with_orientations(image: Image.Image) -> dict[str, int]:
    return {
        name: compute_phash(variant) for name, variant in orientation_variants(image)
    }


def hashes_with_crops(image: Image.Image) -> dict[str, int]:
    """Vault-side variants: the same photo, trimmed by 8% and 16% per side."""
    variants = {"original": compute_phash(image)}
    width, height = image.size
    for name, inset in (("crop92", 0.04), ("crop84", 0.08)):
        box = (
            int(width * inset),
            int(height * inset),
            int(width * (1 - inset)),
            int(height * (1 - inset)),
        )
        if box[2] - box[0] >= 32 and box[3] - box[1] >= 32:
            variants[name] = compute_phash(image.crop(box))
    return variants


def phash_similarity(distance: int) -> float:
    """Map a 64-bit Hamming distance onto a 0-100 confidence percentage."""
    return round(max(0.0, 1.0 - (distance / PHASH_BITS)) * 100, 1)


def load_image(path: str | Path) -> Image.Image:
    """Open an image, apply EXIF orientation, and drop any embedded metadata."""
    with Image.open(path) as raw:
        image = ImageOps.exif_transpose(raw)
        image.load()
        return image.convert("RGB")


def normalize_image(
    source: str | Path, destination: str | Path, *, max_side: int = 2000
) -> Image.Image:
    """Save a privacy-safe copy (no EXIF GPS) for the vault."""
    image = load_image(source)
    image.thumbnail((max_side, max_side), Image.LANCZOS)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    image.save(destination, format="JPEG", quality=92, optimize=True)
    return image


# --------------------------------------------------------------------------- #
# Facial embeddings (InsightFace, CPU only)
# --------------------------------------------------------------------------- #
def _get_face_app() -> Any:
    """Lazily load the ONNX model once; other threads wait for that load."""
    global _face_app, _face_error, _face_attempted
    if FACE_ENGINE_DISABLED:
        _face_error = "Facial recognition disabled by KIDGUARD_DISABLE_FACE."
        return None
    if _face_app is not None:
        return _face_app
    if _face_attempted and _face_ready.is_set():
        return None
    with _face_lock:
        if _face_app is not None:
            return _face_app
        if _face_attempted:
            return None
        _face_attempted = True
        try:
            import onnxruntime  # noqa: F401  (imported for a clearer error message)
            from insightface.app import FaceAnalysis

            model_name = face_model_name()
            app = FaceAnalysis(
                name=model_name,
                providers=["CPUExecutionProvider"],
                allowed_modules=["detection", "recognition"],
            )
            app.prepare(ctx_id=-1, det_size=(640, 640))
            _face_app = app
            _face_error = None
            logger.info("InsightFace model '%s' ready on CPU", model_name)
        except Exception as exc:  # pragma: no cover - depends on host install
            _face_error = f"{type(exc).__name__}: {exc}"
            logger.warning("Facial recognition unavailable: %s", _face_error)
        finally:
            _face_ready.set()
    return _face_app


def warm_up() -> None:
    _get_face_app()


def reset_face_session() -> None:
    """Drop the loaded model so the next call picks up a changed face pack."""
    global _face_app, _face_error, _face_attempted
    with _face_lock:
        _face_app = None
        _face_error = None
        _face_attempted = False
        _face_ready.clear()


def engine_status() -> dict[str, Any]:
    engine = face_engine_name()
    if engine == "opencv":
        try:
            import faces_opencv

            opencv_status = faces_opencv.status()
        except Exception as exc:  # pragma: no cover - import depends on host
            opencv_status = {"available": False, "error": str(exc)}
        return {
            "phash": {"available": True, "bits": PHASH_BITS},
            "pdq": {"available": _pdq_available(), "bits": PDQ_BITS},
            "face": {
                "available": bool(opencv_status.get("available")),
                "engine": engine,
                "model": "YuNet + SFace (opencv_zoo)",
                "provider": "CPUExecutionProvider",
                "embedding_size": 128,
                "error": None
                if opencv_status.get("available")
                else (opencv_status.get("error") or "Model not loaded yet."),
            },
        }
    app = _get_face_app()
    return {
        "phash": {"available": True, "bits": PHASH_BITS},
        "face": {
            "available": app is not None,
            "engine": engine,
            "model": face_model_name(),
            "provider": "CPUExecutionProvider",
            "embedding_size": EMBEDDING_SIZE,
            "error": None
            if app is not None
            else (_face_error or "Model not loaded yet."),
        },
    }


# --------------------------------------------------------------------------- #
# Face quality gates
# --------------------------------------------------------------------------- #
# A face too small, too soft or too far turned cannot be compared honestly: the
# embedding still looks like a vector, and the score it produces looks like a
# decision. These gates refuse to score such a face and say why.
QUALITY_GATE_DEFAULTS: dict[str, float] = {
    "face_min_pixels": 64.0,
    "face_min_sharpness": 30.0,
    "face_max_yaw": 40.0,
    "face_max_pitch": 35.0,
    "face_min_det_score": 0.55,
    "max_faces_per_image": 15.0,
}


def quality_gates(settings: dict[str, Any] | None = None) -> dict[str, float]:
    if settings is None:
        try:
            import database

            settings = database.get_settings()
        except Exception:
            settings = {}
    gates = dict(QUALITY_GATE_DEFAULTS)
    for key, default in QUALITY_GATE_DEFAULTS.items():
        try:
            gates[key] = float((settings or {}).get(key, default))
        except (TypeError, ValueError):
            gates[key] = default
    return gates


def _sharpness(gray: np.ndarray) -> float:
    """Variance of the 4-neighbour Laplacian: high for crisp, low for blurred."""
    if gray.shape[0] < 3 or gray.shape[1] < 3:
        return 0.0
    data = gray.astype(np.float32)
    laplacian = (
        4.0 * data[1:-1, 1:-1]
        - data[:-2, 1:-1]
        - data[2:, 1:-1]
        - data[1:-1, :-2]
        - data[1:-1, 2:]
    )
    return float(laplacian.var())


def face_quality(
    image: Image.Image, face: Face, gates: dict[str, float] | None = None
) -> dict[str, Any]:
    gates = gates or quality_gates()
    x1, y1, x2, y2 = face.bbox
    box_px = int(min(max(x2 - x1, 0), max(y2 - y1, 0)))
    crop = image.crop(
        (
            max(int(x1), 0),
            max(int(y1), 0),
            min(int(x2), image.width),
            min(int(y2), image.height),
        )
    ).convert("L")
    sharpness = _sharpness(np.asarray(crop, dtype=np.uint8))
    yaw = face.pose[1] if face.pose else None
    pitch = face.pose[0] if face.pose else None

    reasons: list[str] = []
    if box_px < gates["face_min_pixels"]:
        reasons.append("too_small")
    if sharpness < gates["face_min_sharpness"]:
        reasons.append("blur")
    if yaw is not None and abs(yaw) > gates["face_max_yaw"]:
        reasons.append("pose")
    if pitch is not None and abs(pitch) > gates["face_max_pitch"]:
        reasons.append("pose")
    if float(face.det_score) < gates["face_min_det_score"]:
        reasons.append("low_det_score")
    return {
        "box_px": box_px,
        "sharpness": round(sharpness, 1),
        "yaw": round(float(yaw), 1) if yaw is not None else None,
        "pitch": round(float(pitch), 1) if pitch is not None else None,
        "det_score": round(float(face.det_score), 3),
        "passed": not reasons,
        "reasons": reasons,
    }


def scored_faces(faces: Iterable[Face]) -> list[Face]:
    """Only faces that passed the gates may produce a similarity score."""
    return [face for face in faces if face.passed]


def gated_faces(faces: Iterable[Face]) -> list[Face]:
    return [face for face in faces if not face.passed]


def active_model_id() -> str:
    """Which engine+model produced the vectors, so mismatches can be refused."""
    engine = active_engine()
    if engine == "opencv":
        return "opencv:sface"
    return f"insightface:{face_model_name()}"


def _embedding_from_face(face: Any) -> np.ndarray:
    vector = np.asarray(getattr(face, "normed_embedding", None), dtype=np.float32)
    if vector.size == 0:
        vector = np.asarray(face.embedding, dtype=np.float32)
        norm = float(np.linalg.norm(vector)) or 1.0
        vector = vector / norm
    return vector.reshape(-1).astype(np.float32)


def detect_faces(
    image: Image.Image,
    *,
    max_faces: int | None = None,
    gates: dict[str, float] | None = None,
) -> list[Face]:
    """Detect faces, score their quality, and keep the best candidates.

    Every returned face carries ``quality`` (including the reason codes that
    gated it out), so the caller can record what was seen but not judged.
    """
    gates = gates or quality_gates()
    cap = int(max_faces or gates["max_faces_per_image"])
    if face_engine_name() == "opencv":
        faces = _detect_faces_opencv(image, max_faces=cap)
    else:
        faces = _detect_faces_insightface(image, max_faces=cap)
    for face in faces:
        face.quality = face_quality(image, face, gates)
    # Deterministic candidate selection: biggest, most confident faces first.
    faces.sort(key=lambda f: _face_rank(f), reverse=True)
    return faces[:cap]


def _face_rank(face: Face) -> float:
    x1, y1, x2, y2 = face.bbox
    area = max(x2 - x1, 0.0) * max(y2 - y1, 0.0)
    return area * max(float(face.det_score), 0.0)


def _detect_faces_insightface(image: Image.Image, *, max_faces: int) -> list[Face]:
    app = _get_face_app()
    if app is None:
        return []
    rgb = np.asarray(image, dtype=np.uint8)
    bgr = rgb[:, :, ::-1].copy()
    with _face_lock:
        detected = app.get(bgr, max_num=max(1, max_faces))
    model_id = active_model_id()
    faces: list[Face] = []
    for face in detected:
        x1, y1, x2, y2 = (float(v) for v in face.bbox[:4])
        if (x2 - x1) < MIN_FACE_PIXELS or (y2 - y1) < MIN_FACE_PIXELS:
            continue
        pose = getattr(face, "pose", None)
        embedding = _embedding_from_face(face)
        faces.append(
            Face(
                bbox=(x1, y1, x2, y2),
                det_score=float(getattr(face, "det_score", 0.0)),
                embedding=embedding,
                pose=tuple(float(v) for v in pose[:3]) if pose is not None else None,
                model_id=model_id,
                dim=int(embedding.size),
            )
        )
    return faces


def _detect_faces_opencv(image: Image.Image, *, max_faces: int) -> list[Face]:
    try:
        import faces_opencv
    except Exception as exc:  # pragma: no cover - import depends on host
        logger.warning("OpenCV face engine could not be imported: %s", exc)
        return []
    try:
        found = faces_opencv.detect_and_embed(image, max_faces=max_faces)
    except Exception as exc:
        logger.warning("OpenCV face engine failed: %s", exc)
        return []
    faces = [
        Face(
            bbox=(x, y, x + w, y + h),
            det_score=score,
            embedding=np.asarray(vector, dtype=np.float32).reshape(-1),
            model_id="opencv:sface",
            dim=int(np.asarray(vector).size),
        )
        for (x, y, w, h), score, vector in found
    ]
    faces.sort(key=lambda f: f.det_score, reverse=True)
    return faces


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    a = np.asarray(a, dtype=np.float32).reshape(-1)
    b = np.asarray(b, dtype=np.float32).reshape(-1)
    if a.size == 0 or b.size != a.size:
        return 0.0
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom == 0.0:
        return 0.0
    return float(np.clip(np.dot(a, b) / denom, -1.0, 1.0))


def analyze_hashes(image: Image.Image, *, path: str | Path) -> ImageAnalysis:
    """Hashes only, for the scanner, which decides later whether to spend faces."""
    pdq, pdq_quality = compute_pdq(image)
    return ImageAnalysis(
        path=Path(path),
        width=image.width,
        height=image.height,
        phash=compute_phash(image),
        faces=[],
        phash_variants=hashes_with_orientations(image),
        pdq=pdq,
        pdq_quality=pdq_quality,
    )


def analyze_image(
    path: str | Path,
    *,
    detect_faces_enabled: bool = True,
    max_faces: int = 20,
    visual_enabled: bool = False,
) -> ImageAnalysis:
    image = load_image(path)
    variants = hashes_with_orientations(image)
    faces = detect_faces(image, max_faces=max_faces) if detect_faces_enabled else []
    embedding = None
    if visual_enabled:
        embedding = visual_embedding(image)
    pdq, pdq_quality = compute_pdq(image)
    return ImageAnalysis(
        path=Path(path),
        width=image.width,
        height=image.height,
        phash=variants.get("original", compute_phash(image)),
        faces=faces,
        phash_variants=variants,
        pdq=pdq,
        pdq_quality=pdq_quality,
        visual_embedding=embedding,
    )


def visual_embedding(image: Image.Image) -> np.ndarray | None:
    """DINOv2 embedding when the optional pack is installed, else ``None``."""
    import models

    embedder = models.visual_embedder()
    if embedder is None:
        return None
    try:
        return embedder.embed(image)
    except Exception:  # pragma: no cover - corrupt model / odd image
        return None


def vault_visual_vectors(image: Image.Image) -> list[tuple[str, np.ndarray]]:
    """Cache one embedding per orientation so a rotated re-post still scores high."""
    import models

    embedder = models.visual_embedder()
    if embedder is None:
        return []
    vectors: list[tuple[str, np.ndarray]] = []
    for name, variant in orientation_variants(image):
        try:
            vectors.append((name, embedder.embed(variant)))
        except Exception:  # pragma: no cover
            continue
    return vectors


def best_visual_similarity(
    embedding: np.ndarray | None, vectors: Iterable[dict[str, Any]]
) -> float | None:
    if embedding is None:
        return None
    best = None
    for item in vectors:
        similarity = cosine_similarity(embedding, item["vector"])
        if best is None or similarity > best:
            best = similarity
    return round(float(best), 4) if best is not None else None


# --------------------------------------------------------------------------- #
# Matching
# --------------------------------------------------------------------------- #
def _face_reason(
    similarity: float, threshold: float, *, margin: float | None = None
) -> str:
    reason = (
        f"Face similarity {similarity * 100:.1f}% meets the {threshold * 100:.0f}% "
        "threshold — a different photo showing the same child's face."
    )
    if margin is not None:
        if margin < 0.05:
            reason += (
                f" The runner-up vault photo is only {margin * 100:.1f} points behind, "
                "so compare the two pictures before deciding."
            )
        else:
            reason += (
                f" The next-best vault photo trails by {margin * 100:.1f} points, "
                "which makes this a clear winner."
            )
    return reason


def _phash_reason(distance: int, pdq_delta: int | None = None) -> str:
    if distance == 0:
        if pdq_delta:
            return (
                "Perceptual hash is identical (0/64 bits differ) — the same picture, "
                f"though PDQ sees {pdq_delta} of {PDQ_BITS} bits changed, so the copy was "
                "re-encoded or re-saved rather than published byte for byte."
            )
        return "Perceptual hash is identical (0/64 bits differ) — the same image, untouched."
    return (
        f"Perceptual hash differs by {distance}/64 bits — a resized, cropped, re-compressed "
        "or filtered copy of this vault photo."
    )


def _vault_hashes(entry: dict[str, Any]) -> list[int]:
    stored = entry.get("phashes")
    if stored:
        return [int(value) for value in stored]
    try:
        return [phash_from_hex(entry["phash"])]
    except (KeyError, ValueError, TypeError):
        return []


def _face_confirms(
    per_entry: Iterable[dict[str, Any]], photo_id: int, threshold: float
) -> bool:
    """Did a scored face confirm this particular vault photo?"""
    return any(
        stat["vault_photo_id"] == photo_id and stat["max_sim"] >= threshold
        for stat in per_entry
    )


def _hash_match(
    analysis: ImageAnalysis, entry: dict[str, Any]
) -> tuple[int, str] | None:
    """Closest Hamming distance between any framing of both photos."""
    candidate_variants = analysis.phash_variants or {"original": analysis.phash}
    best: tuple[int, str] | None = None
    for reference in _vault_hashes(entry):
        for name, value in candidate_variants.items():
            distance = hamming_distance(value, reference)
            if best is None or distance < best[0]:
                best = (distance, name)
    return best


LEAD_CONFIDENCE_CAP = 95.0


def _visual_reason(similarity: float, threshold: float) -> str:
    return (
        f"Visual similarity {similarity * 100:.1f}% is above the {threshold * 100:.0f}% lead "
        "threshold — the composition matches an approved photo, but a hash or face match did "
        "not confirm it. Compare the two pictures before deciding."
    )


def _entry_face_scores(
    faces: Iterable[Face], entry: dict[str, Any], *, top_k: int = 3
) -> dict[str, Any] | None:
    """Compare every scored face with every vault vector of the same model.

    Returns ``None`` when the comparison is not possible: no face, no reference,
    or a vector from a different engine/model (a 512-d InsightFace vector must
    never be compared with a 128-d SFace one — the numbers would be meaningless).
    """
    faces = list(faces)
    if not faces:
        return None
    model_id = faces[0].model_id
    dim = faces[0].dim
    references = [
        ref
        for ref in entry.get("embeddings", [])
        if ref.get("model_id", model_id) == model_id
        and (ref.get("dim") or len(ref["vector"])) == dim
    ]
    if not references:
        return None

    similarities: list[float] = []
    for face in faces:
        for reference in references:
            similarities.append(cosine_similarity(face.embedding, reference["vector"]))
    if not similarities:
        return None

    stacked = np.stack(
        [
            np.asarray(ref["vector"], dtype=np.float32).reshape(-1)
            / (float(np.linalg.norm(ref["vector"])) or 1.0)
            for ref in references
        ]
    )
    centroid = stacked.mean(axis=0)
    norm = float(np.linalg.norm(centroid)) or 1.0
    centroid = centroid / norm
    centroid_sim = max(cosine_similarity(face.embedding, centroid) for face in faces)

    ordered = sorted(similarities, reverse=True)
    top = ordered[: max(1, min(top_k, len(ordered)))]
    return {
        "vault_photo_id": entry["id"],
        "max_sim": round(float(ordered[0]), 4),
        "second_max_sim": round(float(ordered[1]), 4) if len(ordered) > 1 else None,
        "centroid_sim": round(float(centroid_sim), 4),
        "top_k_mean": round(float(sum(top) / len(top)), 4),
        "comparisons": len(similarities),
        "model_id": model_id,
        "dim": dim,
    }


def review_tier(
    *,
    match_type: str,
    score: float | None,
    margin: float | None,
    confidence: float,
    high_threshold: float = 0.60,
    margin_floor: float = 0.05,
) -> str:
    """A calibrated label for the parent, instead of a bare percentage."""
    if match_type == "visual":
        return "visual_lead"
    if match_type == "exact":
        return "high_review"
    if match_type == "edited":
        return "high_review" if confidence >= 85.0 else "borderline"
    if score is None:
        return "borderline"
    strong = score >= high_threshold and (margin is None or margin >= margin_floor)
    return "high_review" if strong else "borderline"


def _score_block(
    *,
    per_entry: list[dict[str, Any]],
    vault_size: int,
    metric: str,
    fallback_comparisons: int = 0,
) -> dict[str, Any]:
    """Best score, runner-up and margin, with the units named explicitly."""
    if not per_entry:
        return {
            "best": None,
            "second_best": None,
            "margin": None,
            "vault_size": vault_size,
            "comparisons_count": fallback_comparisons,
            "metric": metric,
            "centroid": None,
            "top_k_mean": None,
        }
    best = per_entry[0]
    if len(per_entry) > 1:
        second = per_entry[1]["max_sim"]
    else:
        second = best.get("second_max_sim")
    margin = (
        round(float(best["max_sim"]) - float(second), 4) if second is not None else None
    )
    return {
        "best": best["max_sim"],
        "second_best": second,
        "margin": margin,
        "vault_size": vault_size,
        "comparisons_count": sum(entry["comparisons"] for entry in per_entry)
        or fallback_comparisons,
        "metric": metric,
        "centroid": best.get("centroid_sim"),
        "top_k_mean": best.get("top_k_mean"),
    }


def _face_contradicts(
    per_entry: list[dict[str, Any]], entry_id: int, face_threshold: float
) -> bool:
    """True when both sides show a face and it is clearly somebody else.

    A visual lead says "this looks like the same picture". That is useful for a
    crop or a screenshot, where no face survives to be compared. It is noise when
    the picture shows a perfectly readable face that scores nowhere near the face
    threshold: a similar composition, a different person. Half the face threshold
    is the line — anything above it stays a lead, because a turned or shaded face
    of the right child can land there.
    """
    floor = face_threshold * 0.5
    for row in per_entry:
        if row.get("vault_photo_id") != entry_id:
            continue
        best = row.get("max_sim")
        return best is not None and float(best) < floor
    return False


def match_analysis(
    analysis: ImageAnalysis,
    vault_index: Iterable[dict[str, Any]],
    settings: dict[str, Any],
) -> dict[str, Any] | None:
    """Return the single strongest vault match for a scanned image, if any."""
    hash_threshold = int(settings.get("phash_hamming_threshold", 10))
    face_threshold = float(settings.get("face_similarity_threshold", 0.45))
    visual_threshold = float(settings.get("visual_similarity_threshold", 0.8))
    visual_enabled = bool(settings.get("use_visual_leads", False))
    high_threshold = float(settings.get("high_review_threshold", 0.60))
    margin_floor = float(settings.get("margin_floor", 0.05))

    best_hash: tuple[int, str, dict[str, Any]] | None = None
    best_pdq: tuple[int, dict[str, Any]] | None = None
    best_visual: tuple[float, dict[str, Any]] | None = None
    hash_comparisons = 0

    candidates = list(vault_index)
    faces = scored_faces(analysis.faces)
    per_entry: list[dict[str, Any]] = []
    for entry in candidates:
        found = _hash_match(analysis, entry)
        hash_comparisons += max(1, len(entry.get("phashes") or [entry.get("phash")]))
        if found is not None and (best_hash is None or found[0] < best_hash[0]):
            best_hash = (found[0], found[1], entry)

        distance = pdq_distance(analysis.pdq, entry.get("pdq"))
        if distance is not None and (best_pdq is None or distance < best_pdq[0]):
            best_pdq = (distance, entry)

        stats = _entry_face_scores(faces, entry)
        if stats is not None:
            per_entry.append(stats)

        if visual_enabled and analysis.visual_embedding is not None:
            similarity = best_visual_similarity(
                analysis.visual_embedding, entry.get("visual_vectors", [])
            )
            if similarity is not None and (
                best_visual is None or similarity > best_visual[0]
            ):
                best_visual = (similarity, entry)

    per_entry.sort(key=lambda entry: entry["max_sim"], reverse=True)
    face_scores = _score_block(
        per_entry=per_entry, vault_size=len(candidates), metric="face_cosine"
    )

    phash_hit = best_hash is not None and best_hash[0] <= hash_threshold
    pdq_hit = best_pdq is not None and best_pdq[0] / PDQ_BITS <= PDQ_MATCH_THRESHOLD

    if phash_hit and best_hash is not None:
        # A close pHash means "same layout", not "same picture". When PDQ — which
        # survives re-encoding and cropping — says the images differ by more than
        # PDQ_VETO_BITS and no face ties them together, the pair is a coincidence.
        chosen_pdq = pdq_distance(analysis.pdq, best_hash[2].get("pdq"))
        if (
            chosen_pdq is not None
            and chosen_pdq > PDQ_VETO_BITS
            and not _face_confirms(per_entry, best_hash[2]["id"], face_threshold)
        ):
            phash_hit = False

    if phash_hit or pdq_hit:
        # pHash says "same file" most precisely; PDQ reaches edits pHash misses.
        if phash_hit and best_hash is not None:
            phash_delta: int | None = best_hash[0]
            orientation = best_hash[1]
            entry = best_hash[2]
        else:
            phash_delta = best_hash[0] if best_hash else None
            orientation = "original"
            entry = best_pdq[1]
        pdq_delta = pdq_distance(analysis.pdq, entry.get("pdq"))
        face_sim = None
        if per_entry and per_entry[0]["vault_photo_id"] == entry["id"]:
            face_sim = per_entry[0]["max_sim"]

        if phash_hit and phash_delta is not None:
            reason = _phash_reason(phash_delta, pdq_delta)
            if orientation != "original":
                reason += (
                    f" It was also "
                    f"{'rotated' if orientation.startswith('rot') else 'flipped'} "
                    f"({orientation}), which is why the raw hash alone looked different."
                )
            # The PDQ sentence above already explains a re-encoded copy.
            if pdq_delta and phash_delta != 0:
                reason += (
                    f" PDQ, which survives re-encoding better, differed by only "
                    f"{pdq_delta} of {PDQ_BITS} bits."
                )
        else:
            reason = (
                f"PDQ matched with {pdq_delta} of {PDQ_BITS} bits differing — the same "
                "picture, re-encoded, resized or lightly altered. pHash alone would "
                "have missed it."
            )
        if face_sim is not None and (pdq_delta or (phash_delta or 0) > 0):
            reason += f" Facial similarity also {face_sim * 100:.1f}%."

        exact = (
            phash_hit
            and phash_delta == 0
            and orientation == "original"
            and pdq_delta in (0, None)
        )
        confidence = (
            phash_similarity(phash_delta)
            if phash_hit and phash_delta is not None
            else (pdq_similarity(pdq_delta) or 0.0)
        )
        match_type = "exact" if exact else "edited"
        metric = "face_cosine" if face_scores["best"] is not None else "hash_bits"
        return {
            "vault_photo_id": entry["id"],
            "match_type": match_type,
            "confidence": confidence,
            "phash_distance": phash_delta if phash_delta is not None else PHASH_BITS,
            "pdq_distance": pdq_delta,
            "face_similarity": face_sim,
            "visual_similarity": None,
            "reason": reason,
            "scores": {
                **face_scores,
                "comparisons_count": face_scores["comparisons_count"]
                or hash_comparisons,
                "metric": metric,
            },
            "review_tier": review_tier(
                match_type=match_type,
                score=face_sim,
                margin=face_scores["margin"],
                confidence=confidence,
                high_threshold=high_threshold,
                margin_floor=margin_floor,
            ),
            "model_id": None,
        }

    if per_entry and per_entry[0]["max_sim"] >= face_threshold:
        best = per_entry[0]
        similarity = float(best["max_sim"])
        return {
            "vault_photo_id": best["vault_photo_id"],
            "match_type": "facial",
            "confidence": round(similarity * 100, 1),
            "phash_distance": best_hash[0] if best_hash else PHASH_BITS,
            "pdq_distance": best_pdq[0] if best_pdq else None,
            "face_similarity": round(similarity, 4),
            "visual_similarity": None,
            "reason": _face_reason(
                similarity, face_threshold, margin=face_scores["margin"]
            ),
            "scores": face_scores,
            "review_tier": review_tier(
                match_type="facial",
                score=similarity,
                margin=face_scores["margin"],
                confidence=round(similarity * 100, 1),
                high_threshold=high_threshold,
                margin_floor=margin_floor,
            ),
            "model_id": best["model_id"],
        }

    if (
        visual_enabled
        and best_visual
        and best_visual[0] >= visual_threshold
        and analysis.visual_embedding is not None
        and not _face_contradicts(per_entry, int(best_visual[1]["id"]), face_threshold)
    ):
        similarity, entry = best_visual
        # Leads report the score the threshold is compared against, capped below a
        # confirmed match so a lead never looks as strong as a hash or face hit.
        confidence = round(min(LEAD_CONFIDENCE_CAP, similarity * 100), 1)
        return {
            "vault_photo_id": entry["id"],
            "match_type": "visual",
            "confidence": confidence,
            "phash_distance": best_hash[0] if best_hash else PHASH_BITS,
            "pdq_distance": best_pdq[0] if best_pdq else None,
            "face_similarity": None,
            "visual_similarity": round(float(similarity), 4),
            "reason": _visual_reason(float(similarity), visual_threshold),
            "scores": {**face_scores, "metric": "dinov2_visual"},
            "review_tier": "visual_lead",
            "model_id": "dinov2:experimental_visual_lead",
        }

    return None


def compare_embeddings(a: np.ndarray, b: np.ndarray) -> float:
    """Public helper used by the self-test screen."""
    return cosine_similarity(a, b)


def best_face_similarity(
    faces: Iterable[Face], vault_entry: dict[str, Any]
) -> float | None:
    """Highest similarity between detected faces and a vault photo's faces.

    ``None`` means the comparison is not possible (no face on either side), in
    which case a pHash match cannot be cross-checked and stands on its own.
    """
    detections = scored_faces(faces)
    if not detections:
        return None
    stats = _entry_face_scores(detections, vault_entry)
    return None if stats is None else stats["max_sim"]


def find_vault_entry(
    vault_index: Iterable[dict[str, Any]], photo_id: int
) -> dict[str, Any] | None:
    for entry in vault_index:
        if entry.get("id") == photo_id:
            return entry
    return None
