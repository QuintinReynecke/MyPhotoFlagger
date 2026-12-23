"""KidGuard Local — FastAPI server (runs entirely on the parent's machine)."""

from __future__ import annotations

import contextlib
import logging
import os
import re
import threading
import uuid
import zipfile
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

import browser as browser_module
import database
import discovery as discovery_module
import evidence
import ingest as ingest_module
import models
import paths
import platforms
import probe as probe_module
import scanner as scanner_module
import scheduler as scheduler_module
import self_test
import session as session_module
import sources
import text_pivot
import vision_engine
from fastapi import (
    Body,
    FastAPI,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field
from scanner import Scanner

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)
logger = logging.getLogger("kidguard.main")

APP_VERSION = "1.0.0"
ALLOWED_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
DIST_DIR = paths.PROJECT_DIR / "frontend" / "dist"


# --------------------------------------------------------------------------- #
# Scan job orchestration (background thread + in-memory progress)
# --------------------------------------------------------------------------- #
class ScanManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._scanner: Scanner | None = None
        self._stop = threading.Event()
        self._log: list[dict[str, Any]] = []
        self._status: dict[str, Any] = {
            "state": "idle",
            "scan_id": None,
            "started_at": None,
            "finished_at": None,
            "pages_total": 0,
            "pages_done": 0,
            "images_scanned": 0,
            "matches_found": 0,
            "login_walls": 0,
            "current_label": "",
            "current_url": "",
            "message": "No scan has run yet.",
        }

    # -- helpers ------------------------------------------------------- #
    def is_running(self) -> bool:
        thread = self._thread
        return bool(thread and thread.is_alive())

    def add_log(self, level: str, message: str) -> None:
        with self._lock:
            self._log.append(
                {"ts": database.utcnow(), "level": level, "message": message}
            )
            del self._log[:-300]
        log_method = logger.warning if level in {"warn", "error"} else logger.info
        log_method("%s", message)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            status = dict(self._status)
            status["log"] = list(self._log)
            scanner = self._scanner
        if scanner is not None and self.is_running():
            status["images_scanned"] = scanner.outcome.images_scanned
            status["matches_found"] = scanner.outcome.matches_found
            status["pages_done"] = scanner.outcome.pages_scanned
            status["login_walls"] = scanner.outcome.login_walls
            status["current_label"] = scanner.current_label
            status["current_url"] = scanner.current_url
        if status["state"] == "idle" and status["scan_id"] is None:
            status.update(self._last_scan_summary())
        return status

    @staticmethod
    def _last_scan_summary() -> dict[str, Any]:
        """Keep the dashboard honest after a restart: show the last stored run."""
        history = database.list_scans(limit=1)
        if not history:
            return {}
        record = history[0]
        return {
            "state": "finished" if record["status"] == "completed" else "stopped",
            "scan_id": record["id"],
            "started_at": record["started_at"],
            "finished_at": record["finished_at"],
            "pages_total": record["watchlist_count"],
            "pages_done": record["pages_scanned"],
            "images_scanned": record["images_scanned"],
            "matches_found": record["matches_found"],
            "login_walls": record["login_walls"],
            "message": record.get("message")
            or f"Previous run checked {record['images_scanned']} image(s).",
        }

    # -- lifecycle ----------------------------------------------------- #
    def start(self, entries: list[dict[str, Any]]) -> int:
        if self.is_running():
            raise RuntimeError("A scan is already running.")
        if not entries:
            raise RuntimeError("No watchlist URLs selected.")
        if not database.list_vault_photos():
            raise RuntimeError(
                "Add at least one reference photo to the vault before scanning."
            )

        settings = database.get_settings()
        vault_index = database.vault_index()
        scan_id = database.create_scan(len(entries))
        self._stop.clear()
        with self._lock:
            self._log = []
            self._status = {
                "state": "running",
                "scan_id": scan_id,
                "started_at": database.utcnow(),
                "finished_at": None,
                "pages_total": len(entries),
                "pages_done": 0,
                "images_scanned": 0,
                "matches_found": 0,
                "login_walls": 0,
                "current_label": "",
                "current_url": "",
                "message": f"Scanning {len(entries)} page(s)…",
            }
            self._scanner = Scanner(
                settings=settings,
                vault_index=vault_index,
                scan_id=scan_id,
                log=self.add_log,
                stop_event=self._stop,
            )
            scanner = self._scanner
        self._thread = threading.Thread(
            target=self._worker,
            args=(scan_id, entries, scanner),
            name=f"kidguard-scan-{scan_id}",
            daemon=True,
        )
        self._thread.start()
        return scan_id

    def _worker(
        self, scan_id: int, entries: list[dict[str, Any]], scanner: Scanner
    ) -> None:
        status = "completed"
        message = ""
        try:
            outcome = scanner.run(entries)
            status = outcome.status
            message = outcome.message or (
                f"Scanned {outcome.images_scanned} images across {outcome.pages_scanned} page(s) — "
                f"{outcome.matches_found} match(es) found."
            )
        except Exception as exc:  # pragma: no cover - defensive
            status = "error"
            message = f"Scan failed: {type(exc).__name__}: {exc}"
            self.add_log("error", message)
        finally:
            outcome = scanner.outcome
            if status == "completed":
                message = message or (
                    f"Scanned {outcome.images_scanned} images across {outcome.pages_scanned} page(s) — "
                    f"{outcome.matches_found} match(es) found."
                )
            database.finish_scan(
                scan_id,
                status=status,
                pages_scanned=outcome.pages_scanned,
                images_scanned=outcome.images_scanned,
                matches_found=outcome.matches_found,
                login_walls=outcome.login_walls,
                message=message,
                log=self.snapshot()["log"],
            )
            with self._lock:
                # Job state and per-source state are different vocabularies: the
                # job finished even when a source was blocked.
                state = {
                    "complete": "finished",
                    "partial": "finished",
                    "blocked_auth": "finished",
                    "blocked_robots": "finished",
                    "empty": "finished",
                    "browser_assisted": "finished",
                    "completed": "finished",
                    "stopped": "stopped",
                    "error": "error",
                }.get(status, status)
                self._status.update(
                    {
                        "state": state,
                        "finished_at": database.utcnow(),
                        "message": message,
                        "pages_done": outcome.pages_scanned,
                        "images_scanned": outcome.images_scanned,
                        "matches_found": outcome.matches_found,
                        "login_walls": outcome.login_walls,
                        "coverage": outcome.coverage(),
                        "current_label": "",
                        "current_url": "",
                    }
                )
                self._scanner = None

    def stop(self) -> bool:
        if not self.is_running():
            return False
        self._stop.set()
        self.add_log("warn", "Stop requested — finishing the current image…")
        return True


scan_manager = ScanManager()


def backfill_vault_index() -> dict[str, int]:
    """Give older vault photos crop hashes (and visual vectors once the pack is on)."""
    added_hashes = 0
    added_vectors = 0
    for photo_id in database.photos_missing_hashes():
        photo = database.get_vault_photo(photo_id)
        source = paths.from_rel(photo["rel_path"]) if photo else None
        if source is None or not source.exists():
            continue
        try:
            image = vision_engine.load_image(source)
        except Exception:
            continue
        database.set_vault_hashes(photo_id, vision_engine.hashes_with_crops(image))
        added_hashes += 1
    if models.visual_available():
        for photo_id in database.photos_missing_visual_vectors():
            photo = database.get_vault_photo(photo_id)
            source = paths.from_rel(photo["rel_path"]) if photo else None
            if source is None or not source.exists():
                continue
            try:
                image = vision_engine.load_image(source)
            except Exception:
                continue
            database.set_visual_embeddings(
                photo_id, vision_engine.vault_visual_vectors(image)
            )
            added_vectors += 1
    if added_hashes or added_vectors:
        logger.info(
            "Vault index backfilled: %d photo(s) with framing hashes, %d with visual vectors",
            added_hashes,
            added_vectors,
        )
    return {"hashes": added_hashes, "visual": added_vectors}


@asynccontextmanager
async def lifespan(_: FastAPI):
    database.init_db()
    database.mark_interrupted_scans()
    # Uploads only ever live for one search: a restart is the end of the session.
    session_module.purge_uploads()
    threading.Thread(
        target=vision_engine.warm_up, name="kidguard-warmup", daemon=True
    ).start()
    threading.Thread(
        target=backfill_vault_index, name="kidguard-backfill", daemon=True
    ).start()
    scheduler.start()
    logger.info("KidGuard Local ready — data folder: %s", paths.data_dir())
    yield
    scheduler.stop()
    scan_manager.stop()


app = FastAPI(
    title="KidGuard Local",
    version=APP_VERSION,
    description="Local-only detection of unauthorized public photos of your child.",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# The bookmarklet posts from whatever page the parent is on, so the ingest
# routes answer preflights from any origin. The per-install bearer token, not the
# origin, is what authorises a capture — and only this machine may connect.
_INGEST_CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "authorization, content-type, x-kidguard-token",
    "Access-Control-Allow-Methods": "POST, GET, OPTIONS",
    "Access-Control-Max-Age": "600",
}


@app.middleware("http")
async def ingest_cors(request: Request, call_next: Any) -> Response:
    if not request.url.path.startswith("/api/ingest/"):
        return await call_next(request)
    if request.method == "OPTIONS":
        return Response(status_code=204, headers=_INGEST_CORS)
    response = await call_next(request)
    response.headers.update(_INGEST_CORS)
    return response


# --------------------------------------------------------------------------- #
# Request models
# --------------------------------------------------------------------------- #
class WatchlistIn(BaseModel):
    label: str = Field(min_length=1, max_length=120)
    url: str = Field(min_length=4, max_length=2048)


class WatchlistPatch(BaseModel):
    label: str | None = Field(default=None, max_length=120)
    url: str | None = Field(default=None, max_length=2048)
    active: bool | None = None


class SiteIn(BaseModel):
    name: str = Field(default="", max_length=120)
    url: str = Field(min_length=4, max_length=2048)


class SitePatch(BaseModel):
    enabled: bool


class SiteSelection(BaseModel):
    enabled: bool


class FolderImport(BaseModel):
    path: str
    recursive: bool = True


class ScanRequest(BaseModel):
    watchlist_ids: list[int] | None = None
    urls: list[WatchlistIn] | None = None


class SettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    face_similarity_threshold: float | None = None
    phash_hamming_threshold: int | None = None
    min_image_dimension: int | None = None
    max_images_per_page: int | None = None
    max_faces_per_page: int | None = None
    scroll_steps: int | None = None
    deep_walk: bool | None = None
    deep_walk_limit: int | None = None
    page_delay_min: float | None = None
    page_delay_max: float | None = None
    use_own_session: bool | None = None
    session_headful: bool | None = None
    session_cookies_file: str | None = None
    use_visual_leads: bool | None = None
    visual_similarity_threshold: float | None = None
    allow_photo_upload_for_search: bool | None = None
    discovery_max_pages: int | None = None
    discovery_max_candidates: int | None = None
    robots_policy: str | None = None
    notarize_bundles: bool | None = None
    face_engine: str | None = None


class UrlPayload(BaseModel):
    url: str = Field(min_length=4, max_length=2048)


class ImageScanRequest(BaseModel):
    url: str = Field(min_length=4, max_length=2048)
    page_url: str | None = Field(default=None, max_length=2048)
    label: str | None = Field(default=None, max_length=120)


class CookieFilePayload(BaseModel):
    path: str = Field(default="", max_length=2048)


class MatchReview(BaseModel):
    status: Literal["pending", "verified", "false_positive"]


class ClearMatches(BaseModel):
    keep_verified: bool = False


class BulkReview(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)
    status: Literal["pending", "verified", "false_positive"]


class BulkExport(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=200)


class DiscoverRequest(BaseModel):
    photo_ids: list[int] | None = None
    engines: list[str] | None = None
    seed_urls: list[str] | None = None


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _normalize_url(raw: str) -> str:
    url = (raw or "").strip()
    if not url:
        raise HTTPException(status_code=400, detail="A URL is required.")
    if not re.match(r"^https?://", url, re.IGNORECASE):
        url = f"https://{url}"
    parsed = urlparse(url)
    if not parsed.netloc or "." not in parsed.netloc:
        raise HTTPException(
            status_code=400, detail="That does not look like a public web address."
        )
    return url


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(name).name).strip("._") or "photo"
    return cleaned[-80:]


def _ingest_photo(
    source: Path, original_name: str, *, ephemeral: bool = False
) -> dict[str, Any]:
    """Validate, normalize (strips EXIF), hash and embed a reference photo.

    Ephemeral photos are the ones a quick scan uses and then deletes.
    """
    photo_hash = vision_engine.compute_phash(vision_engine.load_image(source))
    # A session upload is only a duplicate of another session upload: the same
    # picture may legitimately live in the long-term vault at the same time.
    existing = database.find_vault_photo_by_hash(
        vision_engine.phash_to_hex(photo_hash),
        ephemeral=True if ephemeral else None,
    )
    if existing:
        return {
            "added": False,
            "reason": "duplicate",
            "existing_id": existing["id"],
            "filename": original_name,
        }

    stored_name = f"{uuid.uuid4().hex[:10]}_{_safe_filename(original_name)}"
    stored_name = str(Path(stored_name).with_suffix(".jpg"))
    folder = paths.session_dir() if ephemeral else paths.vault_dir()
    destination = folder / stored_name
    image = vision_engine.normalize_image(source, destination)
    analysis = vision_engine.analyze_image(destination, max_faces=10)
    record = database.add_vault_photo(
        filename=original_name,
        ephemeral=ephemeral,
        rel_path=paths.to_rel(destination),
        phash=analysis.phash_hex,
        width=analysis.width,
        height=analysis.height,
        byte_size=destination.stat().st_size,
        faces=[
            {
                "embedding": face.embedding,
                "det_score": face.det_score,
                "bbox": face.bbox,
            }
            for face in analysis.faces
        ],
        hashes=vision_engine.hashes_with_crops(image),
        pdq_hash=analysis.pdq or "",
        pdq_quality=analysis.pdq_quality,
        face_engine=vision_engine.active_engine(),
    )
    if models.visual_available():
        database.set_visual_embeddings(
            int(record["id"]), vision_engine.vault_visual_vectors(image)
        )
    return {
        "added": True,
        "photo": record,
        "faces": len(analysis.faces),
        "filename": original_name,
    }


def _thumb_path(photo: dict[str, Any]) -> Path:
    source = paths.from_rel(photo["rel_path"])
    if source is None or not source.exists():
        raise HTTPException(status_code=404, detail="Photo file is missing on disk.")
    cache_path = (
        paths.thumb_cache_dir() / f"vault_{photo['id']}_{source.stat().st_mtime_ns}.jpg"
    )
    if not cache_path.exists():
        image = vision_engine.load_image(source)
        image.thumbnail((640, 640), Image.LANCZOS)
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        image.save(cache_path, format="JPEG", quality=84, optimize=True)
    return cache_path


# --------------------------------------------------------------------------- #
# Health / settings / engine
# --------------------------------------------------------------------------- #
@app.get("/api/sources")
def get_sources() -> dict[str, Any]:
    """Coverage health per platform: which sources still return public images."""
    return {"sources": database.source_health()}


@app.get("/api/models")
def list_models() -> dict[str, Any]:
    settings = database.get_settings()
    return {
        "packs": models.all_statuses(),
        "visual_available": models.visual_available(),
        "visual_error": models.visual_error(),
        "use_visual_leads": bool(settings.get("use_visual_leads")),
        "visual_similarity_threshold": float(
            settings.get("visual_similarity_threshold", 0.8)
        ),
        "face_model": settings.get("face_model") or vision_engine.FACE_MODEL_NAME,
        "face_engine": vision_engine.face_engine_name(),
        "face_engines_in_use": database.face_engines_in_use(),
    }


@app.post("/api/models/{key}/install")
def install_model(key: str) -> dict[str, Any]:
    if models.get(key) is None:
        raise HTTPException(status_code=404, detail="Unknown model pack.")
    if scan_manager.is_running():
        raise HTTPException(
            status_code=409, detail="Wait for the current scan to finish first."
        )
    try:
        pack = models.install(key)
    except Exception as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    rebuilt = {"hashes": 0, "visual": 0}
    if key == models.VISUAL_PACK:
        rebuilt = backfill_vault_index()
    return {"pack": pack, "rebuilt": rebuilt}


@app.delete("/api/models/{key}")
def remove_model(key: str) -> dict[str, Any]:
    if models.get(key) is None:
        raise HTTPException(status_code=404, detail="Unknown model pack.")
    return {"pack": models.remove(key)}


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "version": APP_VERSION,
        "data_dir": str(paths.data_dir()),
        "engine": vision_engine.engine_status(),
        "face_engines_in_use": database.face_engines_in_use(),
        "scan": {"running": scan_manager.is_running()},
        "platforms": len(platforms.PLATFORMS),
        "visual_pack": models.visual_available(),
        "sources": database.source_health(),
        "session": browser_module.session_status(database.get_settings()),
        "chromium": browser_module.chromium_status(),
    }


@app.post("/api/browser/install")
async def install_browser() -> dict[str, Any]:
    return await run_in_threadpool(browser_module.install_chromium)


@app.get("/api/settings")
def get_settings() -> dict[str, Any]:
    return database.get_settings()


@app.put("/api/settings")
def put_settings(patch: SettingsPatch) -> dict[str, Any]:
    try:
        return database.update_settings(patch.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/stats")
def stats() -> dict[str, Any]:
    return database.stats()


# --------------------------------------------------------------------------- #
# Vault
# --------------------------------------------------------------------------- #
@app.get("/api/vault")
def list_vault() -> dict[str, Any]:
    photos = database.list_vault_photos()
    return {
        "photos": photos,
        "privacy": "100% Local Storage: Photos never leave your device.",
    }


@app.post("/api/vault/upload")
async def upload_photos(files: list[UploadFile] = File(...)) -> dict[str, Any]:
    results = await _store_uploads(files, ephemeral=False)
    return {"results": results, "vault": database.list_vault_photos()}


async def _store_uploads(
    files: list[UploadFile], *, ephemeral: bool
) -> list[dict[str, Any]]:
    if not files:
        raise HTTPException(status_code=400, detail="No files received.")

    def process() -> list[dict[str, Any]]:
        processed: list[dict[str, Any]] = []
        tmp_dir = paths.tmp_scan_dir()
        tmp_dir.mkdir(parents=True, exist_ok=True)
        for upload in files:
            suffix = Path(upload.filename or "").suffix.lower()
            if suffix not in ALLOWED_IMAGE_SUFFIXES:
                processed.append(
                    {
                        "added": False,
                        "filename": upload.filename,
                        "reason": f"Unsupported file type '{suffix or 'none'}'",
                    }
                )
                continue
            payload = upload.file.read()
            if len(payload) > MAX_UPLOAD_BYTES:
                processed.append(
                    {
                        "added": False,
                        "filename": upload.filename,
                        "reason": "File is larger than 25 MB",
                    }
                )
                continue
            tmp_file = tmp_dir / f"upload_{uuid.uuid4().hex}{suffix}"
            tmp_file.write_bytes(payload)
            try:
                Image.open(tmp_file).verify()
            except Exception:
                tmp_file.unlink(missing_ok=True)
                processed.append(
                    {
                        "added": False,
                        "filename": upload.filename,
                        "reason": "Not a readable image",
                    }
                )
                continue
            try:
                processed.append(
                    _ingest_photo(
                        tmp_file, upload.filename or "photo", ephemeral=ephemeral
                    )
                )
            except Exception as exc:
                processed.append(
                    {
                        "added": False,
                        "filename": upload.filename,
                        "reason": f"{type(exc).__name__}: {exc}",
                    }
                )
            finally:
                tmp_file.unlink(missing_ok=True)
        return processed

    return await run_in_threadpool(process)


@app.post("/api/vault/import-folder")
async def import_folder(payload: FolderImport) -> dict[str, Any]:
    folder = Path(payload.path).expanduser()
    if not folder.exists() or not folder.is_dir():
        raise HTTPException(status_code=400, detail=f"Folder not found: {folder}")

    def process() -> list[dict[str, Any]]:
        pattern = "**/*" if payload.recursive else "*"
        files = [
            item
            for item in sorted(folder.glob(pattern))
            if item.is_file() and item.suffix.lower() in ALLOWED_IMAGE_SUFFIXES
        ][:500]
        if not files:
            return []
        results = []
        for item in files:
            if item.stat().st_size > MAX_UPLOAD_BYTES:
                results.append(
                    {
                        "added": False,
                        "filename": item.name,
                        "reason": "File is larger than 25 MB",
                    }
                )
                continue
            try:
                results.append(_ingest_photo(item, item.name))
            except Exception as exc:
                results.append(
                    {
                        "added": False,
                        "filename": item.name,
                        "reason": f"{type(exc).__name__}: {exc}",
                    }
                )
        return results

    results = await run_in_threadpool(process)
    if not results:
        raise HTTPException(
            status_code=400, detail="No supported images were found in that folder."
        )
    return {"results": results, "vault": database.list_vault_photos()}


@app.post("/api/vault/faces/rebuild")
async def rebuild_vault_faces() -> dict[str, Any]:
    """Re-read every vault photo with the face engine now selected.

    Switching engines leaves the old vectors unusable (512-d vs 128-d), and a
    photo whose faces were never found would silently fall back to hash-only
    matching. This makes the switch honest in one click.
    """

    def process() -> dict[str, Any]:
        engine = vision_engine.active_engine()
        photos = [p for p in database.list_vault_photos() if not p.get("ephemeral")]
        total = 0
        failed: list[str] = []
        for photo in photos:
            path = paths.from_rel(photo.get("rel_path"))
            if path is None or not path.exists():
                failed.append(photo["filename"])
                continue
            try:
                image = vision_engine.load_image(path)
                faces = vision_engine.detect_faces(image)
                total += database.replace_faces(
                    int(photo["id"]),
                    [
                        {
                            "embedding": face.embedding,
                            "det_score": face.det_score,
                            "bbox": list(face.bbox),
                        }
                        for face in faces
                    ],
                    engine=engine,
                )
            except Exception as exc:
                logger.warning("Could not re-read %s: %s", photo["filename"], exc)
                failed.append(photo["filename"])
        return {
            "engine": engine,
            "photos": len(photos),
            "faces": total,
            "failed": failed,
            "vault": database.list_vault_photos(),
        }

    return await run_in_threadpool(process)


@app.delete("/api/vault/{photo_id}")
def delete_vault_photo(photo_id: int) -> dict[str, Any]:
    photo = database.get_vault_photo(photo_id)
    if not photo:
        raise HTTPException(status_code=404, detail="Vault photo not found.")
    for match in database.list_matches(status="all", include_hidden=True):
        if match["vault_photo_id"] == photo_id:
            evidence.remove_evidence(match)
    deleted = database.delete_vault_photo(photo_id)
    if deleted:
        path = paths.from_rel(deleted["rel_path"])
        if path and path.exists():
            path.unlink(missing_ok=True)
    return {"deleted": True}


@app.get("/api/vault/{photo_id}/image")
def vault_image(
    photo_id: int, variant: Literal["thumb", "full"] = "thumb"
) -> FileResponse:
    photo = database.get_vault_photo(photo_id)
    if not photo:
        raise HTTPException(status_code=404, detail="Vault photo not found.")
    if variant == "thumb":
        return FileResponse(_thumb_path(photo), media_type="image/jpeg")
    source = paths.from_rel(photo["rel_path"])
    if source is None or not source.exists():
        raise HTTPException(status_code=404, detail="Photo file is missing on disk.")
    return FileResponse(source, media_type="image/jpeg")


@app.get("/api/vault/{photo_id}/reverse-search")
def reverse_search(photo_id: int) -> dict[str, Any]:
    photo = database.get_vault_photo(photo_id)
    if not photo:
        raise HTTPException(status_code=404, detail="Vault photo not found.")
    engines = [
        {
            "id": "google_lens",
            "name": "Google Lens",
            "url": "https://lens.google.com/",
            "note": "Click the camera icon, then drag the photo from the vault grid into the box.",
        },
        {
            "id": "yandex",
            "name": "Yandex Images",
            "url": "https://yandex.com/images/",
            "note": "Click the camera icon and upload the photo. Strong at finding resized copies.",
        },
        {
            "id": "bing",
            "name": "Bing Visual Search",
            "url": "https://www.bing.com/visualsearch",
            "note": "Drag the photo into the visual search box.",
        },
        {
            "id": "tineye",
            "name": "TinEye",
            "url": "https://tineye.com/",
            "note": "Upload the photo to look for older copies across the web.",
        },
        {
            "id": "duckduckgo",
            "name": "DuckDuckGo Images",
            "url": "https://duckduckgo.com/?iax=images&ia=images",
            "note": "Use it for keyword searches once you have a suspect name or page.",
        },
    ]
    return {
        "photo": {"id": photo["id"], "filename": photo["filename"]},
        "engines": engines,
        "privacy_note": (
            "These engines are ordinary websites you open yourself. Nothing is uploaded by KidGuard — "
            "you choose what to drop into the browser."
        ),
    }


# --------------------------------------------------------------------------- #
# Watchlist
# --------------------------------------------------------------------------- #
@app.get("/api/watchlist")
def get_watchlist() -> dict[str, Any]:
    return {"entries": database.list_watchlist()}


@app.post("/api/watchlist")
def create_watchlist(payload: WatchlistIn) -> dict[str, Any]:
    url = _normalize_url(payload.url)
    try:
        entry = database.add_watchlist_entry(
            payload.label.strip(), url, platform=platforms.detect(url).key
        )
    except Exception as exc:
        if "UNIQUE" in str(exc):
            raise HTTPException(
                status_code=409, detail="That URL is already on your watchlist."
            ) from exc
        raise
    return {"entry": entry}


@app.patch("/api/watchlist/{entry_id}")
def patch_watchlist(entry_id: int, payload: WatchlistPatch) -> dict[str, Any]:
    if not database.get_watchlist_entry(entry_id):
        raise HTTPException(status_code=404, detail="Watchlist entry not found.")
    fields: dict[str, Any] = {}
    if payload.label is not None:
        fields["label"] = payload.label.strip()
    if payload.url is not None:
        fields["url"] = _normalize_url(payload.url)
        fields["platform"] = platforms.detect(fields["url"]).key
    if payload.active is not None:
        fields["active"] = 1 if payload.active else 0
    try:
        entry = database.update_watchlist_entry(entry_id, **fields)
    except Exception as exc:
        if "UNIQUE" in str(exc):
            raise HTTPException(
                status_code=409, detail="That URL is already on your watchlist."
            ) from exc
        raise
    return {"entry": entry}


@app.delete("/api/watchlist/{entry_id}")
def remove_watchlist(entry_id: int) -> dict[str, Any]:
    if not database.delete_watchlist_entry(entry_id):
        raise HTTPException(status_code=404, detail="Watchlist entry not found.")
    return {"deleted": True}


# --------------------------------------------------------------------------- #
# Site catalogue (Settings: the places KidGuard can check)
# --------------------------------------------------------------------------- #
@app.get("/api/sites")
def get_sites() -> dict[str, Any]:
    sites = sources.list_sites()
    return {
        "sites": sites,
        "selected": sum(1 for site in sites if site["enabled"]),
        "consent": bool(
            database.get_settings().get("allow_photo_upload_for_search", False)
        ),
    }


@app.post("/api/sites")
def create_site(payload: SiteIn) -> dict[str, Any]:
    try:
        result = sources.add_site(payload.name, payload.url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {**result, "sites": sources.list_sites()}


@app.patch("/api/sites/{site_id}")
def patch_site(site_id: int, payload: SitePatch) -> dict[str, Any]:
    if not sources.set_enabled(site_id, payload.enabled):
        raise HTTPException(status_code=404, detail="That site is not in the list.")
    return {"sites": sources.list_sites()}


@app.delete("/api/sites/{site_id}")
def remove_site(site_id: int) -> dict[str, Any]:
    row = database.get_site(site_id)
    if row is None:
        raise HTTPException(status_code=404, detail="That site is not in the list.")
    if row.get("builtin"):
        database.update_site(site_id, enabled=0)
    else:
        database.delete_site(site_id)
    return {"deleted": True, "sites": sources.list_sites()}


@app.post("/api/sites/select-all")
def select_all_sites(payload: SiteSelection) -> dict[str, Any]:
    changed = sources.select_all(payload.enabled)
    return {"changed": changed, "sites": sources.list_sites()}


@app.post("/api/sites/clear-all")
def clear_all_sites() -> dict[str, Any]:
    """Start from scratch: everything the parent added goes, the rest switches off."""
    result = sources.clear_all()
    return {
        **result,
        "sites": sources.list_sites(),
        "saved_sites": len(
            [entry for entry in database.list_watchlist() if entry["active"]]
        ),
    }


@app.post("/api/sites/restore-defaults")
def restore_sites() -> dict[str, Any]:
    restored = sources.restore_defaults()
    return {"restored": restored, "sites": sources.list_sites()}


# --------------------------------------------------------------------------- #
# Scanning
# --------------------------------------------------------------------------- #
@app.post("/api/scans/run")
def run_scan(payload: ScanRequest | None = Body(default=None)) -> dict[str, Any]:
    if discovery_module.discovery_manager.is_running():
        raise HTTPException(
            status_code=409,
            detail="An automatic search is running — wait for it to finish.",
        )
    payload = payload or ScanRequest()
    entries: list[dict[str, Any]] = []
    if payload.watchlist_ids:
        for entry_id in payload.watchlist_ids:
            entry = database.get_watchlist_entry(int(entry_id))
            if entry:
                entries.append(entry)
    elif payload.urls is None:
        entries = [entry for entry in database.list_watchlist() if entry["active"]]

    for item in payload.urls or []:
        entries.append(
            {
                "id": None,
                "label": item.label.strip(),
                "url": _normalize_url(item.url),
                "active": 1,
            }
        )

    if not entries:
        raise HTTPException(
            status_code=400,
            detail="Add a watchlist URL (or paste one) before starting a scan.",
        )
    if not entries:
        # No explicit choice: scan everything the roster has switched on.
        entries = sources.roster_entries()
    cleared = session_module.clear_earlier_findings()
    try:
        scan_id = scan_manager.start(entries)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {
        "scan_id": scan_id,
        "cleared": cleared,
        "status": scan_manager.snapshot(),
    }


@app.post("/api/scans/stop")
def stop_scan() -> dict[str, Any]:
    stopped = scan_manager.stop()
    return {"stopped": stopped, "status": scan_manager.snapshot()}


@app.get("/api/scans/status")
def scan_status() -> dict[str, Any]:
    return scan_manager.snapshot()


@app.get("/api/scans")
def scan_history(limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
    return {"scans": database.list_scans(limit)}


# --------------------------------------------------------------------------- #
# Recurring work: a background scheduler and text-only discovery
# --------------------------------------------------------------------------- #
def _scheduled_scan() -> dict[str, Any]:
    """Start one full watchlist scan the way the Run button does."""
    entries = [entry for entry in database.list_watchlist() if entry["active"]]
    if not entries:
        return {"status": "empty", "message": "No active watchlist URLs."}
    if scan_manager.is_running():
        return {"status": "busy", "message": "A scan is already running."}
    scan_id = scan_manager.start(entries)
    return {
        "status": "started",
        "message": f"Scheduled scan #{scan_id} started over {len(entries)} source(s).",
    }


def _scheduled_discovery() -> dict[str, Any]:
    keywords = str(database.get_settings().get("text_pivot_keywords") or "").strip()
    if not keywords:
        return {"status": "skipped", "message": "No text-pivot keywords are set."}
    report = text_pivot.run(keywords)
    return {
        "status": "error" if report["errors"] and not report["results"] else "ok",
        "message": (
            f"{len(report['results'])} result(s), {report['queued']} queued"
            + (f" ({report['errors'][0]})" if report["errors"] else "")
        ),
    }


scheduler = scheduler_module.Scheduler(
    run_scans=_scheduled_scan,
    run_discovery=_scheduled_discovery,
    is_busy=lambda: (
        scan_manager.is_running() or discovery_module.discovery_manager.is_running()
    ),
)


@app.get("/api/scheduler")
def scheduler_status() -> dict[str, Any]:
    return scheduler.status()


@app.post("/api/scheduler/run")
async def scheduler_run_now() -> dict[str, Any]:
    return await run_in_threadpool(scheduler.run_once, force=True)


@app.get("/api/text-pivot")
def text_pivot_status() -> dict[str, Any]:
    settings = database.get_settings()
    return {
        "engines": text_pivot.engines(settings),
        "keywords": str(settings.get("text_pivot_keywords") or ""),
        "max_results": int(settings.get("text_pivot_max_results", 20)),
        "privacy": (
            "Only the words you type are sent to the search engine. Your child's "
            "photo is never uploaded anywhere."
        ),
    }


@app.post("/api/text-pivot")
async def text_pivot_run(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    keywords = str(payload.get("keywords") or "").strip()
    if not keywords:
        keywords = str(database.get_settings().get("text_pivot_keywords") or "")
    if not keywords.strip():
        raise HTTPException(
            status_code=400,
            detail="Type at least one keyword (a school name, a club tag, a handle).",
        )
    report = await run_in_threadpool(
        text_pivot.run, keywords, queue=bool(payload.get("queue", True))
    )
    return report


# --------------------------------------------------------------------------- #
# Local ingestion: the parent's own browser, and saved pages
# --------------------------------------------------------------------------- #
def _require_local_caller(request: Request) -> None:
    host = request.client.host if request.client else None
    if not ingest_module.is_local_client(host):
        raise HTTPException(
            status_code=403,
            detail="Ingestion is only available to programs running on this machine.",
        )


def _require_ingest_token(request: Request) -> None:
    header = request.headers.get("authorization") or request.headers.get(
        "x-kidguard-token"
    )
    if not ingest_module.token_matches(header):
        raise HTTPException(
            status_code=401,
            detail=(
                "Missing or wrong local token. Open KidGuard, copy the token from "
                "the Browser Capture panel, and paste it into the extension."
            ),
        )


@app.get("/api/ingest")
def ingest_status(request: Request) -> dict[str, Any]:
    _require_local_caller(request)
    return ingest_module.status()


@app.post("/api/ingest/browser-capture")
def ingest_browser_capture(
    request: Request, payload: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    _require_local_caller(request)
    _require_ingest_token(request)
    try:
        return ingest_module.process_capture(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/ingest/archive")
async def ingest_archive(
    request: Request,
    file: UploadFile = File(...),
    platform: str = Form(default=""),
    label: str = Form(default=""),
) -> dict[str, Any]:
    _require_local_caller(request)
    _require_ingest_token(request)
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="The uploaded archive is empty.")
    if len(data) > 200 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Archives over 200 MB are refused.")
    saved = ingest_module.save_upload(data, file.filename or "upload")
    try:
        return await run_in_threadpool(
            ingest_module.process_archive, saved, platform=platform, label=label
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        saved.unlink(missing_ok=True)


@app.get("/api/ingest/bookmarklet.js", include_in_schema=False)
def ingest_bookmarklet() -> Response:
    script = paths.PROJECT_DIR / "extension" / "bookmarklet.js"
    if not script.exists():
        raise HTTPException(status_code=404, detail="bookmarklet.js is missing")
    return Response(
        content=script.read_text(encoding="utf-8"),
        media_type="application/javascript",
    )


# --------------------------------------------------------------------------- #
# Automatic discovery: engines propose sources, the local matcher verifies them
# --------------------------------------------------------------------------- #
@app.get("/api/discovery/engines")
def discovery_engines() -> dict[str, Any]:
    settings = database.get_settings()
    return {
        "engines": discovery_module.catalogue(settings),
        "allow_photo_upload_for_search": bool(
            settings.get("allow_photo_upload_for_search", False)
        ),
        "running": discovery_module.discovery_manager.is_running(),
    }


@app.post("/api/discover")
def start_discovery(
    payload: DiscoverRequest | None = Body(default=None),
) -> dict[str, Any]:
    if scan_manager.is_running():
        raise HTTPException(
            status_code=409,
            detail="A watchlist scan is running — wait for it to finish.",
        )
    request = discovery_module.DiscoveryRequest(
        photo_ids=(payload.photo_ids if payload else None),
        engines=(payload.engines if payload else None),
        seed_urls=(payload.seed_urls if payload else None),
    )
    try:
        scan_id = discovery_module.discovery_manager.start(request)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"scan_id": scan_id, "status": discovery_module.discovery_manager.snapshot()}


@app.get("/api/discover/status")
def discovery_status() -> dict[str, Any]:
    status = discovery_module.discovery_manager.snapshot()
    status["scan_running"] = scan_manager.is_running()
    status["engines_available"] = discovery_module.catalogue(database.get_settings())
    return status


@app.post("/api/discover/stop")
def stop_discovery() -> dict[str, Any]:
    stopped = discovery_module.discovery_manager.stop()
    return {"stopped": stopped, "status": discovery_module.discovery_manager.snapshot()}


# --------------------------------------------------------------------------- #
# One-button flow: upload photos, search, then forget the uploads
# --------------------------------------------------------------------------- #
class QuickConsent(BaseModel):
    allow: bool


class QuickScanOptions(BaseModel):
    engines: list[str] | None = None


@app.get("/api/quick")
def quick_state() -> dict[str, Any]:
    return session_module.state()


@app.post("/api/quick/photos")
async def quick_photos(files: list[UploadFile] = File(...)) -> dict[str, Any]:
    results = await _store_uploads(files, ephemeral=True)
    return {"results": results, **session_module.state()}


@app.delete("/api/quick/photos")
def quick_clear_photos() -> dict[str, Any]:
    session_module.purge_uploads()
    return session_module.state()


@app.post("/api/quick/consent")
def quick_consent(payload: QuickConsent) -> dict[str, Any]:
    database.update_settings({"allow_photo_upload_for_search": payload.allow})
    return session_module.state()


@app.post("/api/quick/scan")
def quick_scan(payload: QuickScanOptions | None = None) -> dict[str, Any]:
    try:
        scan_id = session_module.start_quick_scan(payload.engines if payload else None)
    except session_module.QuickScanError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"scan_id": scan_id, **session_module.state()}


@app.post("/api/quick/stop")
def quick_stop() -> dict[str, Any]:
    stopped = session_module.stop_quick_scan()
    return {"stopped": stopped, **session_module.state()}


@app.post("/api/quick/finish")
def quick_finish() -> dict[str, Any]:
    try:
        return session_module.finish()
    except session_module.QuickScanError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


# --------------------------------------------------------------------------- #
# Matches & evidence
# --------------------------------------------------------------------------- #
@app.get("/api/matches")
def list_matches(
    status: Literal["all", "pending", "verified", "false_positive"] | None = None,
    include_hidden: bool = False,
) -> dict[str, Any]:
    matches = database.list_matches(status=status, include_hidden=include_hidden)
    enriched = []
    for match in matches:
        match["reference"] = _reference_info(match)
        screenshot = paths.from_rel(match.get("screenshot_rel"))
        found = paths.from_rel(match.get("image_rel"))
        match["has_screenshot"] = bool(screenshot and screenshot.exists())
        page_copy = paths.from_rel(match.get("snapshot_rel"))
        match["has_snapshot"] = bool(page_copy and page_copy.exists())
        match["has_image"] = bool(found and found.exists())
        match["bundle_ready"] = bool(match.get("bundle_rel"))
        enriched.append(match)
    return {"matches": enriched}


@app.get("/api/matches/{match_id}")
def get_match(match_id: int) -> dict[str, Any]:
    match = database.get_match(match_id)
    if not match:
        raise HTTPException(status_code=404, detail="Match not found.")
    match["reference"] = _reference_info(match)
    return {"match": match}


def _reference_info(match: dict[str, Any]) -> dict[str, Any]:
    photo = database.get_vault_photo(match.get("vault_photo_id")) or {}
    return {
        "photo_id": photo.get("id"),
        "filename": photo.get("filename") or "the photo you uploaded",
        "face_count": photo.get("face_count", 0),
        "phash": photo.get("phash"),
        "copied": bool(match.get("reference_rel")),
    }


def _apply_review(match: dict[str, Any], status: str) -> dict[str, Any]:
    """Record the parent's verdict, moving evidence with it."""
    match_id = int(match["id"])
    if status == "verified":
        match = evidence.lock_verified_evidence(match)
        return (
            database.update_match(
                match_id, status="verified", reviewed_at=database.utcnow()
            )
            or match
        )
    if status == "false_positive":
        database.add_dismissal(
            match_id=match_id,
            vault_photo_id=int(match["vault_photo_id"] or 0),
            found_phash=_found_phash(match),
            image_url=match["image_url"],
            page_url=match["page_url"],
        )
        return (
            database.update_match(
                match_id, status="false_positive", reviewed_at=database.utcnow()
            )
            or match
        )
    return database.update_match(match_id, status="pending", reviewed_at=None) or match


@app.patch("/api/matches/{match_id}")
def review_match(match_id: int, payload: MatchReview) -> dict[str, Any]:
    match = database.get_match(match_id)
    if not match:
        raise HTTPException(status_code=404, detail="Match not found.")
    return {"match": _apply_review(match, payload.status)}


@app.post("/api/matches/bulk")
def review_matches_bulk(payload: BulkReview) -> dict[str, Any]:
    """One verdict for many findings — the results table's select-all action."""
    updated: list[dict[str, Any]] = []
    missing: list[int] = []
    for match_id in payload.ids:
        match = database.get_match(match_id)
        if not match:
            missing.append(match_id)
            continue
        with contextlib.suppress(Exception):
            updated.append(_apply_review(match, payload.status))
    return {"updated": len(updated), "missing": missing, "matches": updated}


@app.post("/api/matches/bulk/export")
def export_matches_bulk(payload: BulkExport) -> FileResponse:
    """Zip every evidence bundle in one download, one folder per finding."""
    verified = [
        match
        for match in (database.get_match(match_id) for match_id in payload.ids)
        if match and match.get("status") == "verified"
    ]
    if not verified:
        raise HTTPException(
            status_code=409,
            detail="Mark findings as verified leaks before exporting their bundles.",
        )
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    target = paths.data_dir() / "evidence" / f"kidguard_bundle_{stamp}.zip"
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for match in verified:
            bundle = evidence.build_bundle(match)
            prefix = f"finding-{match['id']:04d}"
            with zipfile.ZipFile(bundle) as inner:
                for name in inner.namelist():
                    if name.endswith("/"):
                        continue
                    # Drop only the bag's own folder name, so each folder in
                    # this export still validates as a BagIt bag on its own.
                    relative = name.split("/", 1)[1]
                    archive.writestr(f"{prefix}/{relative}", inner.read(name))
    return FileResponse(target, media_type="application/zip", filename=target.name)


def _found_phash(match: dict[str, Any]) -> str:
    """Hash of the found image, as stored, else recomputed (used for dismissals)."""
    if match.get("found_phash"):
        return match["found_phash"]
    path = paths.from_rel(match.get("image_rel"))
    if path and path.exists():
        try:
            return vision_engine.phash_to_hex(
                vision_engine.compute_phash(vision_engine.load_image(path))
            )
        except Exception:
            pass
    return vision_engine.phash_to_hex((1 << 64) - 1)


@app.post("/api/matches/clear")
def clear_matches(payload: ClearMatches) -> dict[str, Any]:
    """Wipe the findings list; evidence copies go with it."""
    removed = database.clear_matches(keep_verified=payload.keep_verified)
    for match in removed:
        evidence.remove_evidence(match)
    remaining = len(database.list_matches(status="all"))
    return {"cleared": len(removed), "remaining": remaining}


@app.delete("/api/matches/{match_id}")
def delete_match(match_id: int) -> dict[str, Any]:
    match = database.get_match(match_id)
    if not match:
        raise HTTPException(status_code=404, detail="Match not found.")
    evidence.remove_evidence(match)
    database.delete_match(match_id)
    return {"deleted": True}


@app.get("/api/matches/{match_id}/evidence")
def match_evidence(
    match_id: int,
    kind: Literal["reference", "matched", "screenshot", "snapshot", "bundle"],
) -> FileResponse:
    match = database.get_match(match_id)
    if not match:
        raise HTTPException(status_code=404, detail="Match not found.")
    if kind == "reference":
        photo = database.get_vault_photo(match.get("vault_photo_id"))
        if photo:
            return FileResponse(_thumb_path(photo), media_type="image/jpeg")
        copied = evidence.reference_path(match)
        if copied is None or not copied.exists():
            raise HTTPException(
                status_code=404, detail="The reference photo for this finding is gone."
            )
        return FileResponse(copied, media_type="image/jpeg")
    if kind == "bundle":
        if match["status"] != "verified":
            raise HTTPException(
                status_code=409,
                detail="Mark this finding as a verified leak before exporting the evidence bundle.",
            )
        bundle_path = evidence.build_bundle(match)
        return FileResponse(
            bundle_path,
            media_type="application/zip",
            filename=bundle_path.name,
        )
    if kind == "snapshot":
        page_copy = paths.from_rel(match.get("snapshot_rel"))
        if page_copy is None or not page_copy.exists():
            raise HTTPException(
                status_code=404, detail="No offline page copy stored for this match."
            )
        # Serving it as an attachment keeps the saved HTML from running in the
        # dashboard's origin, where it could touch the local API.
        return FileResponse(
            page_copy,
            media_type="text/html",
            filename=f"page_snapshot_{match_id}.html",
            content_disposition_type="attachment",
        )
    path = paths.from_rel(
        match.get("image_rel") if kind == "matched" else match.get("screenshot_rel")
    )
    if path is None or not path.exists():
        raise HTTPException(
            status_code=404, detail=f"No {kind} file stored for this match."
        )
    media_type = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    return FileResponse(path, media_type=media_type)


@app.get("/api/matches/{match_id}/report")
def match_report(match_id: int) -> JSONResponse:
    match = database.get_match(match_id)
    if not match:
        raise HTTPException(status_code=404, detail="Match not found.")
    return JSONResponse(
        {
            "metadata": evidence.build_metadata(match),
            "report": evidence.build_report(match),
        }
    )


# --------------------------------------------------------------------------- #
# Self-test
# --------------------------------------------------------------------------- #
@app.post("/api/test-pipeline")
async def test_pipeline() -> dict[str, Any]:
    if not database.list_vault_photos():
        logger.info("Self-test running with bundled sample portraits (vault is empty)")
    return await run_in_threadpool(self_test.run_self_test)


# --------------------------------------------------------------------------- #
# Platforms, access probe and manual captures
# --------------------------------------------------------------------------- #
@app.get("/api/platforms")
def list_platforms() -> dict[str, Any]:
    return {
        "platforms": platforms.catalogue(),
        "session": browser_module.session_status(database.get_settings()),
    }


@app.post("/api/platforms/probe")
async def probe_platform(payload: UrlPayload) -> dict[str, Any]:
    url = _normalize_url(payload.url)
    if scan_manager.is_running():
        raise HTTPException(
            status_code=409,
            detail="A scan is running — check access after it finishes.",
        )
    return await run_in_threadpool(probe_module.probe, url, database.get_settings())


@app.post("/api/scans/image")
async def scan_image(payload: ImageScanRequest) -> dict[str, Any]:
    """Compare one image URL the parent copied from their own browser."""
    if scan_manager.is_running():
        raise HTTPException(
            status_code=409, detail="A scan is running — try again when it finishes."
        )
    if not database.list_vault_photos():
        raise HTTPException(
            status_code=400,
            detail="Add at least one reference photo to the vault first.",
        )
    image_url = _normalize_url(payload.url)
    page_url = _normalize_url(payload.page_url) if payload.page_url else image_url
    label = (payload.label or "").strip() or platforms.detect(page_url).name
    try:
        result = await run_in_threadpool(
            scanner_module.manual_scan_image,
            image_url,
            page_url,
            label=label,
            settings=database.get_settings(),
            vault_index=database.vault_index(),
            log=scan_manager.add_log,
        )
    except Exception as exc:  # pragma: no cover - browser/network specific
        raise HTTPException(
            status_code=502,
            detail=f"Could not analyse that image: {type(exc).__name__}: {exc}",
        ) from exc
    return {
        "image_url": image_url,
        "page_url": page_url,
        "label": label,
        "platform": platforms.detect(page_url).key,
        **result,
    }


# --------------------------------------------------------------------------- #
# Optional local session (the parent's own login, kept on this machine)
# --------------------------------------------------------------------------- #
@app.get("/api/session")
def get_session() -> dict[str, Any]:
    return browser_module.session_status(database.get_settings())


@app.post("/api/session/login")
async def open_session_login(
    payload: UrlPayload | None = Body(default=None),
) -> dict[str, Any]:
    if scan_manager.is_running():
        raise HTTPException(
            status_code=409, detail="Wait for the running scan to finish first."
        )
    url = (
        _normalize_url(payload.url)
        if payload and payload.url
        else "https://www.instagram.com/accounts/login/"
    )
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            result = await run_in_threadpool(
                browser_module.open_login_window, playwright, url
            )
    except Exception as exc:  # pragma: no cover - needs a desktop session
        raise HTTPException(
            status_code=502,
            detail=(
                "Could not open a visible browser window "
                f"({type(exc).__name__}: {exc}). Run KidGuard on your own desktop, "
                "or point KidGuard at a cookies.txt export instead."
            ),
        ) from exc
    database.update_settings({"use_own_session": True})
    return {
        "login": result,
        "session": browser_module.session_status(database.get_settings()),
    }


@app.put("/api/session/cookies")
def set_cookie_file(payload: CookieFilePayload) -> dict[str, Any]:
    path = (payload.path or "").strip()
    if path:
        candidate = Path(path).expanduser()
        if not candidate.exists():
            raise HTTPException(
                status_code=400,
                detail="That cookies file does not exist on this computer.",
            )
        if not candidate.is_file():
            raise HTTPException(status_code=400, detail="That path is not a file.")
    settings = database.update_settings({"session_cookies_file": path})
    return {"settings": settings, "session": browser_module.session_status(settings)}


@app.delete("/api/session")
def clear_session() -> dict[str, Any]:
    cleared = browser_module.clear_session()
    settings = database.update_settings(
        {"use_own_session": False, "session_cookies_file": ""}
    )
    return {"cleared": cleared, "session": browser_module.session_status(settings)}


# --------------------------------------------------------------------------- #
# Frontend (built React app) — served from the same local server
# --------------------------------------------------------------------------- #
if (DIST_DIR / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=DIST_DIR / "assets"), name="assets")


@app.get("/{full_path:path}", include_in_schema=False)
def spa(full_path: str) -> Any:
    if full_path.startswith(("api/", "docs", "openapi.json", "redoc")):
        raise HTTPException(status_code=404, detail="Not found")
    if not DIST_DIR.exists():
        return JSONResponse(
            {
                "detail": "The dashboard has not been built yet. Run: cd frontend && npm install && npm run build",
            },
            status_code=503,
        )
    candidate = (DIST_DIR / full_path).resolve()
    if full_path and candidate.is_file() and DIST_DIR.resolve() in candidate.parents:
        return FileResponse(candidate)
    return FileResponse(DIST_DIR / "index.html", media_type="text/html")


def serve() -> None:  # pragma: no cover - manual entry point
    import uvicorn

    uvicorn.run("main:app", host="127.0.0.1", port=int(os.environ.get("PORT", "8000")))


if __name__ == "__main__":  # pragma: no cover
    serve()
