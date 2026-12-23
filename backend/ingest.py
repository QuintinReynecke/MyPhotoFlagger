"""Local ingestion: the parent's own browser session, and saved pages.

Social platforms serve a stub to anyone who is not signed in, and signing the
scanner in for them would risk the parent's account. So the wall is crossed the
other way round: the parent browses normally, a local browser extension reads
the page they are already looking at, and the pictures are posted to this
machine's own API. Nothing goes to the network; the token never leaves disk.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import io
import json
import logging
import re
import secrets
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from email import policy
from email.parser import BytesParser
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import database
import paths
import platforms
import scanner as scanner_module
import vision_engine
from PIL import Image

logger = logging.getLogger("kidguard.ingest")

MAX_CAPTURE_IMAGES = 40
MAX_ARCHIVE_IMAGES = 200
MAX_IMAGE_BYTES = 25 * 1024 * 1024
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


# --------------------------------------------------------------------------- #
# Per-install token
# --------------------------------------------------------------------------- #
def token_path() -> Path:
    return paths.data_dir() / "ingest_token"


def local_token() -> str:
    """The bearer token the extension must present. Created once, kept local."""
    path = token_path()
    if path.exists():
        existing = path.read_text(encoding="utf-8").strip()
        if existing:
            return existing
    token = secrets.token_urlsafe(32)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(token, encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return token


def token_matches(supplied: str | None) -> bool:
    if not supplied:
        return False
    candidate = supplied.strip()
    if candidate.lower().startswith("bearer "):
        candidate = candidate[7:].strip()
    return hmac.compare_digest(candidate, local_token())


def is_local_client(host: str | None) -> bool:
    """Only the machine itself may post captures."""
    return (host or "").strip().lower() in LOCAL_HOSTS


# --------------------------------------------------------------------------- #
# Decoding helpers
# --------------------------------------------------------------------------- #
_DATA_URL = re.compile(r"^data:(image/[a-zA-Z0-9.+-]+);base64,(.*)$", re.DOTALL)


def decode_data_url(value: str) -> tuple[bytes, str]:
    match = _DATA_URL.match((value or "").strip())
    if not match:
        raise ValueError("not a base64 image data URL")
    mime, payload = match.groups()
    try:
        raw = base64.b64decode(payload, validate=False)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f"undecodable base64 payload: {exc}") from exc
    if not raw:
        raise ValueError("empty image payload")
    if len(raw) > MAX_IMAGE_BYTES:
        raise ValueError("image payload is larger than the 25 MB limit")
    return raw, mime


def _suffix_for(mime: str) -> str:
    return {
        "image/jpeg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
        "image/gif": ".gif",
        "image/bmp": ".bmp",
        "image/avif": ".avif",
    }.get(mime.split(";")[0].strip().lower(), ".img")


def _temp_image(raw: bytes, suffix: str) -> Path:
    paths.tmp_scan_dir().mkdir(parents=True, exist_ok=True)
    target = paths.tmp_scan_dir() / f"capture_{uuid.uuid4().hex}{suffix}"
    target.write_bytes(raw)
    return target


@dataclass
class IngestResult:
    capture_mode: str = "user_browser_assisted"
    images_seen: int = 0
    media_scored: int = 0
    media_gated_out: int = 0
    faces_detected: int = 0
    faces_scored: int = 0
    faces_gated_out: int = 0
    findings: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "images_seen": self.images_seen,
            "media_scored": self.media_scored,
            "media_gated_out": self.media_gated_out,
            "faces_detected": self.faces_detected,
            "faces_scored": self.faces_scored,
            "faces_gated_out": self.faces_gated_out,
            "findings": self.findings,
            "errors": self.errors,
            "warnings": self.warnings,
            "coverage": {
                "capture_mode": self.capture_mode,
                "candidates_found": self.images_seen,
                "media_decoded": self.media_scored,
                "media_gated_out": self.media_gated_out,
                "media_scored": self.media_scored,
                "faces_detected": self.faces_detected,
                "faces_scored": self.faces_scored,
                "faces_gated_out": self.faces_gated_out,
                "warnings": list(self.warnings),
            },
        }


# --------------------------------------------------------------------------- #
# Scoring one captured image
# --------------------------------------------------------------------------- #
def _record(
    image: Image.Image,
    *,
    page_url: str,
    page_title: str,
    account: str,
    platform: str,
    image_url: str,
    settings: dict[str, Any],
    vault_index: list[dict[str, Any]],
    screenshot_rel: str | None,
    snapshot_rel: str | None,
    result: IngestResult,
    capture_tier: str = "browser_capture",
) -> dict[str, Any] | None:
    analysis = vision_engine.analyze_hashes(image, path="capture")
    match = vision_engine.match_analysis(analysis, vault_index, settings)
    face_ready = vision_engine.engine_status()["face"]["available"]

    entry_for_match = (
        vision_engine.find_vault_entry(vault_index, int(match["vault_photo_id"]))
        if match
        else None
    )
    if face_ready:
        analysis.faces = vision_engine.detect_faces(image)
        result.faces_detected += len(analysis.faces)
        result.faces_scored += len(vision_engine.scored_faces(analysis.faces))
        result.faces_gated_out += len(vision_engine.gated_faces(analysis.faces))
        if match is not None and match["match_type"] in {"exact", "edited"}:
            if entry_for_match and entry_for_match.get("face_count", 0) > 0:
                similarity = vision_engine.best_face_similarity(
                    analysis.faces, entry_for_match
                )
                if (
                    similarity is not None
                    and similarity < vision_engine.FACE_CONFLICT_THRESHOLD
                ):
                    return None
                if similarity is not None:
                    match["face_similarity"] = similarity
        elif match is None and analysis.faces:
            match = vision_engine.match_analysis(analysis, vault_index, settings)

    result.media_scored += 1
    if match is None:
        return None

    photo_id = int(match["vault_photo_id"])
    if database.is_dismissed(
        vault_photo_id=photo_id,
        found_phash=analysis.phash_hex,
        image_url=image_url,
        page_url=page_url,
    ):
        return None
    existing = database.find_match_by_image(photo_id, image_url, page_url, account)
    if existing:
        result.findings.append(
            {
                "id": existing["id"],
                "already_flagged": True,
                "review_tier": existing.get("review_tier"),
                "confidence": existing.get("confidence"),
            }
        )
        return existing

    scores = match.get("scores") or {}
    gated = [
        {
            "bbox": [round(float(v), 1) for v in face.bbox],
            "reasons": face.quality.get("reasons", []),
        }
        for face in vision_engine.gated_faces(analysis.faces)
    ]
    record = database.add_match(
        vault_photo_id=photo_id,
        account_name=account,
        page_title=page_title,
        page_url=page_url,
        domain=urlparse(page_url).netloc,
        image_url=image_url,
        match_type=match["match_type"],
        confidence=match["confidence"],
        phash_distance=match["phash_distance"],
        face_similarity=match["face_similarity"],
        visual_similarity=match.get("visual_similarity"),
        reason=match["reason"],
        screenshot_rel=screenshot_rel,
        snapshot_rel=snapshot_rel,
        image_rel=scanner_module.save_matched_image(image),
        reference_rel=scanner_module.save_reference(entry_for_match),
        platform=platform,
        scan_url=page_url,
        capture_tier=capture_tier,
        discovered_via="browser capture",
        found_phash=analysis.phash_hex,
        capture_policy="user's own browser session — the parent was looking at this page",
        pdq_hash=analysis.pdq or "",
        pdq_quality=analysis.pdq_quality,
        pdq_distance=match.get("pdq_distance"),
        review_tier=match.get("review_tier", ""),
        best_score=scores.get("best"),
        second_best_score=scores.get("second_best"),
        margin=scores.get("margin"),
        vault_size=scores.get("vault_size"),
        comparisons_count=scores.get("comparisons_count"),
        score_metric=scores.get("metric", ""),
        faces_detected=len(analysis.faces),
        faces_scored=len(vision_engine.scored_faces(analysis.faces)),
        gated_faces=json.dumps(gated) if gated else "",
        scoring_model=match.get("model_id") or "",
        coverage_json=json.dumps(result.as_dict()["coverage"]),
    )
    result.findings.append(
        {
            "id": record["id"],
            "already_flagged": False,
            "review_tier": record.get("review_tier"),
            "confidence": record.get("confidence"),
            "match_type": record.get("match_type"),
        }
    )
    return record


# --------------------------------------------------------------------------- #
# Browser capture
# --------------------------------------------------------------------------- #
def process_capture(payload: dict[str, Any]) -> dict[str, Any]:
    """Score images the parent's browser collected on a page they can see."""
    settings = database.get_settings()
    vault_index = database.vault_index()
    result = IngestResult()

    page_url = str(payload.get("url") or "").strip()
    if not page_url:
        raise ValueError("a capture must name the page it came from")
    page_title = str(payload.get("page_title") or "").strip()[:300]
    account = str(payload.get("account_name") or "").strip()[:200]
    platform = str(payload.get("platform") or "").strip()[:60]
    if not platform:
        detected = platforms.detect(page_url)
        platform = detected.key

    screenshot_rel = None
    screenshot = payload.get("screenshot_data_url")
    if screenshot:
        try:
            raw, _mime = decode_data_url(str(screenshot))
            screenshot_rel = scanner_module.save_capture_screenshot(raw)
        except ValueError as exc:
            result.warnings.append(f"screenshot ignored: {exc}")

    snapshot_rel = None
    page_html = payload.get("page_html")
    if page_html:
        stamp = time.strftime("%Y%m%d_%H%M%S")
        target = (
            paths.pending_evidence_dir()
            / f"snapshot_{stamp}_{uuid.uuid4().hex[:8]}.html"
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(str(page_html)[:5_000_000], encoding="utf-8")
        snapshot_rel = paths.to_rel(target)

    images = payload.get("images") or []
    if not isinstance(images, list):
        raise ValueError("images must be a list")
    for index, item in enumerate(images[:MAX_CAPTURE_IMAGES]):
        result.images_seen += 1
        try:
            if isinstance(item, str):
                raw, mime = decode_data_url(item)
                image_url = f"capture:{index}"
            else:
                data = item.get("data_url") or item.get("data")
                image_url = str(item.get("url") or f"capture:{index}")
                if not data:
                    result.warnings.append(f"image {index} had no data and was skipped")
                    continue
                raw, mime = decode_data_url(str(data))
            tmp_path = _temp_image(raw, _suffix_for(mime))
        except ValueError as exc:
            result.errors.append(f"image {index}: {exc}")
            continue
        try:
            try:
                image = vision_engine.load_image(tmp_path)
            except Exception:
                result.media_gated_out += 1
                result.warnings.append(f"image {index} could not be decoded")
                continue
            min_dimension = int(settings.get("min_image_dimension", 150))
            if image.width < min_dimension or image.height < min_dimension:
                result.media_gated_out += 1
                continue
            _record(
                image,
                page_url=page_url,
                page_title=page_title,
                account=account,
                platform=platform,
                image_url=image_url,
                settings=settings,
                vault_index=vault_index,
                screenshot_rel=screenshot_rel,
                snapshot_rel=snapshot_rel,
                result=result,
            )
        finally:
            tmp_path.unlink(missing_ok=True)

    if result.images_seen == 0:
        result.warnings.append(
            "The browser sent no images, so this capture proves nothing about the page."
        )
    elif result.media_scored == 0:
        result.warnings.append(
            "No captured image could be scored, so this capture proves nothing "
            "about the page."
        )
    return result.as_dict()


# --------------------------------------------------------------------------- #
# Saved pages: .mhtml, .zip exports, .html + _files folders
# --------------------------------------------------------------------------- #
def _images_from_html(text: str, base: Path | None) -> list[Path]:
    found: list[Path] = []
    if base is None:
        return found
    for match in re.finditer(
        r"""(?:src|href)=["']([^"']+\.(?:jpe?g|png|webp|gif))""", text, re.I
    ):
        candidate = (base / match.group(1)).resolve()
        if candidate.is_file() and candidate not in found:
            found.append(candidate)
    return found


def _images_from_mhtml(raw: bytes) -> tuple[list[tuple[bytes, str]], str]:
    message = BytesParser(policy=policy.default).parsebytes(raw)
    images: list[tuple[bytes, str]] = []
    html = ""
    for part in message.walk():
        content_type = part.get_content_type()
        location = part.get("Content-Location") or ""
        if content_type == "text/html" and not html:
            try:
                html = part.get_content()
            except Exception:
                html = ""
        elif content_type.startswith("image/"):
            try:
                payload = part.get_payload(decode=True) or b""
            except Exception:
                continue
            if payload:
                images.append((payload, location or _suffix_for(content_type)))
    return images, html


def _images_from_zip(archive: zipfile.ZipFile) -> tuple[list[tuple[bytes, str]], str]:
    images: list[tuple[bytes, str]] = []
    html = ""
    for name in archive.namelist():
        lowered = name.lower()
        if lowered.endswith((".jpg", ".jpeg", ".png", ".webp", ".gif")):
            images.append((archive.read(name), name))
        elif lowered.endswith((".html", ".htm")) and not html:
            try:
                html = archive.read(name).decode("utf-8", errors="replace")
            except Exception:
                html = ""
    return images, html


def process_archive(
    path: Path, *, platform: str = "", label: str = ""
) -> dict[str, Any]:
    """Score a page the parent saved, without opening any network connection."""
    settings = database.get_settings()
    vault_index = database.vault_index()
    result = IngestResult(capture_mode="saved_page")
    suffix = path.suffix.lower()

    collected: list[tuple[bytes, str]] = []
    html = ""
    page_url = f"file://{path}"

    if suffix in {".mhtml", ".mht"}:
        collected, html = _images_from_mhtml(path.read_bytes())
    elif suffix == ".zip":
        with zipfile.ZipFile(path) as archive:
            collected, html = _images_from_zip(archive)
    elif suffix in {".html", ".htm"}:
        html = path.read_text(encoding="utf-8", errors="replace")
        files_dir = path.with_name(f"{path.stem}_files")
        base = files_dir if files_dir.is_dir() else path.parent
        for local in _images_from_html(html, base):
            collected.append((local.read_bytes(), local.name))
    else:
        raise ValueError("unsupported archive: use .html, .mhtml or .zip")

    title_match = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
    page_title = (title_match.group(1).strip()[:300] if title_match else label) or label
    if platform:
        page_url = f"file://{path}#{platform}"

    screenshot_rel = None
    snapshot_rel = None
    if html:
        stamp = time.strftime("%Y%m%d_%H%M%S")
        target = (
            paths.pending_evidence_dir()
            / f"snapshot_{stamp}_{uuid.uuid4().hex[:8]}.html"
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(html[:5_000_000], encoding="utf-8")
        snapshot_rel = paths.to_rel(target)

    if len(collected) > MAX_ARCHIVE_IMAGES:
        result.warnings.append(
            f"only the first {MAX_ARCHIVE_IMAGES} of {len(collected)} images were checked"
        )
        collected = collected[:MAX_ARCHIVE_IMAGES]

    for index, (raw, name) in enumerate(collected):
        result.images_seen += 1
        if len(raw) > MAX_IMAGE_BYTES:
            result.media_gated_out += 1
            continue
        tmp_path = _temp_image(raw, Path(name).suffix or ".jpg")
        try:
            try:
                image = vision_engine.load_image(tmp_path)
            except Exception:
                result.media_gated_out += 1
                continue
            min_dimension = int(settings.get("min_image_dimension", 150))
            if image.width < min_dimension or image.height < min_dimension:
                result.media_gated_out += 1
                continue
            digest = hashlib.sha256(raw).hexdigest()[:16]
            _record(
                image,
                page_url=page_url,
                page_title=page_title,
                account=label,
                platform=platform,
                image_url=f"{page_url}#{name or index}",
                settings=settings,
                vault_index=vault_index,
                screenshot_rel=screenshot_rel,
                snapshot_rel=snapshot_rel,
                result=result,
                capture_tier="archive_import",
            )
            logger.debug("archive image %s scored (%s)", name, digest)
        finally:
            tmp_path.unlink(missing_ok=True)

    if result.images_seen == 0:
        result.warnings.append(
            "No images were found in this archive, so the import proves nothing."
        )
    elif result.media_scored == 0:
        result.warnings.append(
            "No image in this archive could be scored, so the import proves nothing."
        )
    payload = result.as_dict()
    payload["archive"] = str(path.name)
    payload["page_title"] = page_title
    return payload


def status() -> dict[str, Any]:
    token = local_token()
    return {
        "enabled": True,
        "token": token,
        "token_path": str(token_path()),
        "endpoints": {
            "capture": "/api/ingest/browser-capture",
            "archive": "/api/ingest/archive",
            "bookmarklet": "/api/ingest/bookmarklet.js",
        },
        "extension_dir": str(paths.PROJECT_DIR / "extension"),
        "max_images_per_capture": MAX_CAPTURE_IMAGES,
        "privacy": (
            "Captures are written to this machine only. The token is read from "
            "disk by the extension you installed; no third party is involved."
        ),
    }


def save_upload(data: bytes, filename: str) -> Path:
    """Keep an uploaded archive under the local temp folder while it is scored."""
    paths.tmp_scan_dir().mkdir(parents=True, exist_ok=True)
    suffix = Path(filename or "upload").suffix.lower() or ".bin"
    target = paths.tmp_scan_dir() / f"archive_{uuid.uuid4().hex}{suffix}"
    target.write_bytes(data)
    return target


def image_from_bytes(raw: bytes) -> Image.Image | None:
    """Small helper for tests and callers that already hold bytes."""
    try:
        return Image.open(io.BytesIO(raw)).convert("RGB")
    except Exception:
        return None
