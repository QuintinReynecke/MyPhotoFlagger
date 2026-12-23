"""A second face engine: OpenCV Zoo's YuNet detector + SFace recogniser.

InsightFace's `buffalo` weights are licensed for non-commercial use only, which
is awkward for a tool a parent might rely on commercially-adjacent ways. YuNet
is MIT and SFace is Apache-2.0, both run on CPU through OpenCV's own DNN, and
both are small enough to keep in the local model folder.

SFace produces 128-d embeddings, not 512-d, so vectors from the two engines are
never compared with each other — `vision_engine.match_analysis` refuses to mix
dimensions, and every stored embedding records which engine made it.
"""

from __future__ import annotations

import logging
import threading
from typing import Any

import httpx
import numpy as np
import paths
from PIL import Image

logger = logging.getLogger("kidguard.faces_opencv")

ENGINE = "opencv"
EMBEDDING_SIZE = 128
# Pinned to a commit, not a branch: a model that changes under a running app is
# not evidence anyone can reproduce.
MODEL_REVISION = "48b10fa505aeb51fbd127fc60a5c660040e823b7"
MODELS = {
    "yunet": (
        "face_detection_yunet_2023mar.onnx",
        "models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
        232_589,
    ),
    "sface": (
        "face_recognition_sface_2021dec.onnx",
        "models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
        38_696_353,
    ),
}
MIN_FACE_PIXELS = 48
DETECT_SCORE = 0.7

_lock = threading.Lock()
_detector: Any = None
_recogniser: Any = None
_error: str | None = None
_attempted = False


def model_path(kind: str) -> Any:
    return paths.models_dir() / MODELS[kind][0]


def models_present() -> bool:
    return all(
        model_path(kind).exists() and model_path(kind).stat().st_size == size
        for kind, (_, _, size) in MODELS.items()
    )


def ensure_models() -> str:
    """Download the two models once, into the local model folder."""
    paths.models_dir().mkdir(parents=True, exist_ok=True)
    for kind, (name, remote, size) in MODELS.items():
        target = model_path(kind)
        if target.exists() and target.stat().st_size == size:
            continue
        url = f"https://raw.githubusercontent.com/opencv/opencv_zoo/{MODEL_REVISION}/{remote}"
        logger.info("Downloading %s (%s bytes) from opencv_zoo", name, size)
        partial = target.with_suffix(target.suffix + ".part")
        try:
            with httpx.stream(
                "GET", url, timeout=120.0, follow_redirects=True
            ) as response:
                response.raise_for_status()
                with partial.open("wb") as handle:
                    for chunk in response.iter_bytes():
                        handle.write(chunk)
        except Exception as exc:
            partial.unlink(missing_ok=True)
            raise RuntimeError(
                f"Could not download {name} from opencv_zoo: {exc}. "
                f"Put the file in {target} yourself to work offline."
            ) from exc
        if partial.stat().st_size != size:
            got = partial.stat().st_size
            partial.unlink(missing_ok=True)
            raise RuntimeError(f"{name} downloaded {got} bytes, expected {size}")
        partial.replace(target)
    return "Models ready."


def _load() -> tuple[Any, Any]:
    global _detector, _recogniser, _error, _attempted
    if _detector is not None and _recogniser is not None:
        return _detector, _recogniser
    with _lock:
        if _detector is not None and _recogniser is not None:
            return _detector, _recogniser
        if _attempted:
            raise RuntimeError(_error or "OpenCV face engine is not available.")
        _attempted = True
        try:
            import cv2

            if not models_present():
                ensure_models()
            _detector = cv2.FaceDetectorYN.create(
                str(model_path("yunet")), "", (320, 320), DETECT_SCORE, 0.3, 5000
            )
            _recogniser = cv2.FaceRecognizerSF.create(str(model_path("sface")), "")
            _error = None
        except Exception as exc:
            _error = f"{type(exc).__name__}: {exc}"
            logger.warning("OpenCV face engine unavailable: %s", _error)
            raise RuntimeError(_error) from exc
    return _detector, _recogniser


def available() -> bool:
    try:
        _load()
        return True
    except Exception:
        return False


def status() -> dict[str, Any]:
    try:
        _load()
        ok, message = True, None
    except Exception as exc:
        ok, message = False, str(exc)
    return {
        "engine": ENGINE,
        "available": ok,
        "embedding_size": EMBEDDING_SIZE,
        "models": [MODELS[kind][0] for kind in MODELS],
        "error": message,
    }


def reset() -> None:
    global _detector, _recogniser, _error, _attempted
    with _lock:
        _detector = None
        _recogniser = None
        _error = None
        _attempted = False


def detect_and_embed(
    image: Image.Image, *, max_faces: int = 20
) -> list[tuple[tuple[float, float, float, float], float, np.ndarray]]:
    """[(bbox, detection score, 128-d unit vector)] for each usable face."""
    detector, recogniser = _load()
    frame = np.asarray(image.convert("RGB"))[:, :, ::-1].copy()  # RGB -> BGR
    height, width = frame.shape[:2]
    if min(height, width) < MIN_FACE_PIXELS:
        return []
    detector.setInputSize((width, height))
    _, faces = detector.detect(frame)
    if faces is None:
        return []
    results: list[tuple[tuple[float, float, float, float], float, np.ndarray]] = []
    ordered = sorted(faces, key=lambda face: -float(face[-1]))[:max_faces]
    for face in ordered:
        x, y, w, h = (float(value) for value in face[:4])
        if min(w, h) < MIN_FACE_PIXELS:
            continue
        try:
            aligned = recogniser.alignCrop(frame, face)
            vector = np.asarray(recogniser.feature(aligned), dtype=np.float32).reshape(
                -1
            )
        except Exception as exc:
            logger.debug("SFace could not embed a face: %s", exc)
            continue
        if vector.size != EMBEDDING_SIZE:
            continue
        norm = float(np.linalg.norm(vector)) or 1.0
        results.append(
            ((x, y, w, h), float(face[-1]), (vector / norm).astype(np.float32))
        )
    return results
