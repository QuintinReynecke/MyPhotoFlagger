"""Optional accuracy packs — small local models, downloaded on request.

Nothing here runs unless the parent installs a pack, and every download goes to
``data/models/`` after a SHA-256 check against a pinned revision. The app stays
fully local: no pack talks to a network after it is on disk.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import threading
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import paths

VISUAL_PACK = "visual-leads"
FACE_PACK = "accurate-faces"
FACE_MODEL = "buffalo_l"

_REGISTRY: dict[str, Pack] = {}


@dataclass(frozen=True)
class Pack:
    key: str
    name: str
    summary: str
    why: str
    license: str
    download_bytes: int
    source: str
    kind: str
    filename: str = ""
    sha256: str = ""
    cpu_note: str = ""

    def path(self) -> Path:
        return paths.models_dir() / self.filename


def _register(pack: Pack) -> Pack:
    _REGISTRY[pack.key] = pack
    return pack


VISUAL = _register(
    Pack(
        key=VISUAL_PACK,
        name="Visual similarity pack (DINOv2-small, 24 MB)",
        summary=(
            "A tiny image-embedding model that recognises the same photo after heavy "
            "crops, rotations, flips, colour grading or a screenshot of a screen."
        ),
        why=(
            "Perceptual hashes break as soon as the framing or orientation changes, and "
            "face matching needs a visible face. This model compares overall composition, "
            "so a cropped or screenshotted copy still surfaces — as a lead you confirm."
        ),
        license="Apache-2.0 (DINOv2 by Meta, ONNX build by onnx-community)",
        download_bytes=24_446_700,
        source=(
            "https://huggingface.co/onnx-community/dinov2-small/resolve/"
            "8b1f705a3a7f6f062f6bdd21986c1583d3ef105d/onnx/model_quantized.onnx"
        ),
        kind="onnx-visual",
        filename="dinov2-small-quantized.onnx",
        sha256="c179f8f7f592449c4c1bca4cd124a7538021428c5ffb89afde9503935b197efb",
        cpu_note="~70 ms per image on a laptop CPU; embeddings are cached per vault photo.",
    )
)

FACE = _register(
    Pack(
        key=FACE_PACK,
        name="High-accuracy face pack (InsightFace buffalo_l, ~315 MB)",
        summary="The larger InsightFace bundle: better recognition on small or angled faces.",
        why=(
            "buffalo_s is the fast default. buffalo_l finds smaller faces and separates "
            "similar-looking children better, at roughly 3x the CPU cost per image."
        ),
        license=(
            "InsightFace code is MIT; the pretrained buffalo_s/buffalo_l models are "
            "licensed for non-commercial research use only"
        ),
        download_bytes=315_000_000,
        source="https://github.com/deepinsight/insightface/tree/master/model_zoo",
        kind="insightface-face",
        cpu_note="InsightFace downloads it itself into ~/.insightface/models on first use.",
    )
)


def packs() -> list[Pack]:
    return list(_REGISTRY.values())


def get(key: str) -> Pack | None:
    return _REGISTRY.get(key)


def models_dir() -> Path:
    return paths.models_dir()


def _visual_path() -> Path:
    return VISUAL.path()


def _face_dir() -> Path:
    root = os.environ.get("INSIGHTFACE_HOME")
    base = Path(root).expanduser() if root else Path.home() / ".insightface"
    return base / "models" / "buffalo_l"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _download(url: str, target: Path, expected_sha: str) -> None:
    if not url.startswith("https://"):
        raise ValueError("Model packs are only fetched over HTTPS.")
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(target.suffix + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": "KidGuardLocal/1.0"})  # noqa: S310
    with (
        urllib.request.urlopen(request, timeout=120) as response,  # noqa: S310
        partial.open("wb") as out,
    ):
        shutil.copyfileobj(response, out, length=1024 * 256)
    actual = _sha256(partial)
    if expected_sha and actual != expected_sha:
        partial.unlink(missing_ok=True)
        raise ValueError(
            "The downloaded model did not match its expected checksum; it was deleted. "
            "Check your connection and try again."
        )
    partial.replace(target)


_locks: dict[str, threading.Lock] = {key: threading.Lock() for key in _REGISTRY}


def install(key: str) -> dict[str, Any]:
    """Download (visual pack) or fetch (face pack) a pack. Blocking; call from a worker."""
    pack = get(key)
    if pack is None:
        raise KeyError(key)
    with _locks[key]:
        if pack.kind == "onnx-visual":
            if not (pack.path().exists() and _sha256(pack.path()) == pack.sha256):
                _download(pack.source, pack.path(), pack.sha256)
            _reset_visual_session()
        elif pack.kind == "insightface-face":
            import database
            import vision_engine

            if not _face_dir().exists():
                vision_engine.ensure_face_model(FACE_MODEL)
            database.update_settings({"face_model": FACE_MODEL})
            vision_engine.reset_face_session()
            threading.Thread(
                target=vision_engine.warm_up, name="kidguard-face-reload", daemon=True
            ).start()
    return status(key)


def remove(key: str) -> dict[str, Any]:
    pack = get(key)
    if pack is None:
        raise KeyError(key)
    if pack.kind == "onnx-visual":
        pack.path().unlink(missing_ok=True)
        _reset_visual_session()
    elif pack.kind == "insightface-face":
        # The files live in ~/.insightface and other tools may use them, so only
        # the app's choice is reverted here.
        import database
        import vision_engine

        database.update_settings({"face_model": ""})
        vision_engine.reset_face_session()
    return status(key)


def status(key: str) -> dict[str, Any]:
    pack = get(key)
    if pack is None:
        raise KeyError(key)
    installed = False
    size = 0
    if pack.kind == "onnx-visual":
        if pack.path().exists():
            size = pack.path().stat().st_size
            installed = pack.sha256 in ("", _sha256(pack.path()))
    elif pack.kind == "insightface-face":
        directory = _face_dir()
        installed = directory.exists() and any(directory.glob("*.onnx"))
        size = (
            sum(item.stat().st_size for item in directory.glob("*")) if installed else 0
        )
    return {
        "key": pack.key,
        "name": pack.name,
        "summary": pack.summary,
        "why": pack.why,
        "license": pack.license,
        "kind": pack.kind,
        "installed": installed,
        "active": _is_active(pack, installed),
        "size_bytes": size,
        "download_bytes": pack.download_bytes,
        "cpu_note": pack.cpu_note,
        "source": pack.source,
        "offline": installed,
    }


def _is_active(pack: Pack, installed: bool) -> bool:
    """Whether the app currently uses this pack (only the face pack is switchable)."""
    if pack.kind == "insightface-face":
        import database

        return str(database.get_settings().get("face_model") or "") == FACE_MODEL
    return installed


def all_statuses() -> list[dict[str, Any]]:
    return [status(pack.key) for pack in packs()]


# ------------------------------------------------------------------ the model


class VisualEmbedder:
    """DINOv2-small image encoder running on CPU through onnxruntime."""

    size = 224
    mean = (0.485, 0.456, 0.406)
    std = (0.229, 0.224, 0.225)

    def __init__(self, model_path: Path) -> None:
        import numpy as np
        import onnxruntime as ort

        self._np = np
        options = ort.SessionOptions()
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        options.intra_op_num_threads = max(1, min(4, (os.cpu_count() or 2)))
        self._session = ort.InferenceSession(
            str(model_path),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        self._input = self._session.get_inputs()[0].name
        self.dim = 384

    def embed(self, image: Any) -> Any:
        np = self._np
        from PIL import Image

        rgb = image.convert("RGB").resize((self.size, self.size), Image.BICUBIC)
        array = np.asarray(rgb, dtype=np.float32) / 255.0
        array = (array - np.array(self.mean, dtype=np.float32)) / np.array(
            self.std, dtype=np.float32
        )
        batch = array.transpose(2, 0, 1)[None]
        hidden = self._session.run(None, {self._input: batch})[0][0, 0]
        norm = float(np.linalg.norm(hidden)) or 1.0
        return hidden / norm


_visual_lock = threading.Lock()
_visual_embedder: VisualEmbedder | None = None
_visual_error: str | None = None


def _reset_visual_session() -> None:
    global _visual_embedder, _visual_error
    with _visual_lock:
        _visual_embedder = None
        _visual_error = None


def visual_embedder() -> VisualEmbedder | None:
    """Return the pack, or None when it is not installed (or fails to load)."""
    global _visual_embedder, _visual_error
    with _visual_lock:
        if _visual_embedder is not None:
            return _visual_embedder
        if _visual_error is not None:
            return None
        path = _visual_path()
        if not path.exists():
            return None
        try:
            _visual_embedder = VisualEmbedder(path)
        except Exception as error:  # corrupt file, missing onnxruntime, older CPU
            _visual_error = f"{type(error).__name__}: {error}"
            return None
        return _visual_embedder


def visual_error() -> str | None:
    return _visual_error


def visual_available() -> bool:
    return visual_embedder() is not None
