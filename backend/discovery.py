"""Find candidate pages for a vault photo instead of waiting for pasted URLs.

Two families of engine live here:

* **Reverse image search** (``lens``, ``yandex``) asks a provider's own image
  index where else a photo appears. No such index is public or free-standing, so
  the reference photo has to be uploaded to that provider for the query to exist
  at all. These engines therefore only run when the parent switched
  ``allow_photo_upload_for_search`` on.
* **Site expansion** (``expand``) never sends the photo anywhere: it reads a
  site's sitemap and front-page links to reach more public galleries on a domain
  that is already on the watchlist.

Engines only ever *propose* pages. The scanner then opens every one of them and
the local vision engine decides what actually matches, so a wrong suggestion
costs a page view, never a false finding.
"""

from __future__ import annotations

import html as html_module
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import browser as browser_module
import database
import paths
import platforms
import sources as sources_module
from playwright.sync_api import sync_playwright

# Wording a provider uses when it refuses an automated query.
BLOCK_MARKERS = (
    "captcha",
    "/sorry/",
    "our systems have detected",
    "are you a robot",
    "unusual traffic",
    "verify you are human",
    "confirm you are not a robot",
    "confirm you're not a robot",
    "pardon our interruption",
)

# Never worth downloading or crawling.
NOISE_SUFFIXES = (
    ".css",
    ".js",
    ".json",
    ".ico",
    ".woff",
    ".woff2",
    ".svg",
    ".mp4",
    ".webm",
    ".mp3",
    ".pdf",
    ".zip",
    ".xml",
)

# Provider chrome and policy pages that are not someone's photo album.
NOISE_PATHS = (
    "/accounts",
    "/policies",
    "/support",
    "/preferences",
    "/advanced_search",
    "/images/settings",
    "/search?",
    "/url?",
    "/intl/",
    "/maps",
    "/translate",
    "/webhp",
    "/doodles",
)

GALLERY_HINTS = (
    "gallery",
    "galleries",
    "photo",
    "photos",
    "album",
    "albums",
    "media",
    "images",
    "pictures",
    "uploads",
    "blog",
    "news",
    "events",
    "team",
    "players",
    "squad",
    "class",
    "classes",
    "grade",
    "kindergarten",
    "daycare",
    "school",
    "camp",
)

_URL_PATTERN = re.compile(r"https?:\\?/\\?/[^\s\"'<>\\\\)]+")


@dataclass(frozen=True)
class Engine:
    key: str
    name: str
    uploads_photo: bool
    note: str


ENGINES: tuple[Engine, ...] = (
    Engine(
        key="lens",
        name="Google Lens",
        uploads_photo=True,
        note="Sends this photo to Google and reads the public 'find image source' list.",
    ),
    Engine(
        key="yandex",
        name="Yandex Images",
        uploads_photo=True,
        note="Sends this photo to Yandex, whose index often still holds re-posts Lens has dropped.",
    ),
    Engine(
        key="expand",
        name="Site expansion (no upload)",
        uploads_photo=False,
        note="Walks a sitemap and page links to reach more public galleries. Nothing is uploaded.",
    ),
)

ENGINES_BY_KEY = {engine.key: engine for engine in ENGINES}


@dataclass
class EngineRun:
    key: str
    name: str
    status: str = "ok"  # ok | empty | blocked | error | skipped
    pages: list[str] = field(default_factory=list)
    images: list[str] = field(default_factory=list)
    note: str = ""

    def as_json(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "name": self.name,
            "status": self.status,
            "pages": len(self.pages),
            "images": len(self.images),
            "note": self.note,
        }


def catalogue(settings: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    settings = settings or database.get_settings()
    consent = bool(settings.get("allow_photo_upload_for_search", False))
    return [
        {
            "key": engine.key,
            "name": engine.name,
            "uploads_photo": engine.uploads_photo,
            "note": engine.note,
            "ready": consent or not engine.uploads_photo,
        }
        for engine in ENGINES
    ]


# --------------------------------------------------------------------------- #
# Harvesting result pages
# --------------------------------------------------------------------------- #
def _unwrap(url: str) -> str:
    """Pull the real destination out of a provider's redirect wrapper."""
    parsed = urlparse(url)
    for key in ("q", "url", "img_url", "u", "target"):
        values = parse_qs(parsed.query).get(key)
        if values and values[0].startswith("http"):
            return values[0]
    return url


NOISE_HOSTS = ("www.w3.org", "w3.org", "schema.org", "gstatic.com")


def _is_noise(url: str) -> bool:
    parsed = urlparse(url)
    if not parsed.scheme.startswith("http") or not parsed.netloc:
        return True
    host = parsed.netloc.lower().split(":")[0]
    if "." not in host or host in NOISE_HOSTS or host.startswith("ads."):
        return True
    path = parsed.path.lower()
    if path.endswith(NOISE_SUFFIXES):
        return True
    return any(marker in f"{path}?{parsed.query}".lower() for marker in NOISE_PATHS)


def harvest(
    page_html: str, engine_key: str, *, limit: int = 100
) -> tuple[list[str], list[str]]:
    """Split a result page into (pages, image URLs), de-duplicated and cleaned."""
    engine = ENGINES_BY_KEY.get(engine_key)
    text = html_module.unescape(page_html.replace("\\/", "/"))
    found = _URL_PATTERN.findall(text)
    found += re.findall(r'(?:src|href|data-src)=["\']([^"\']+)["\']', text)

    pages: list[str] = []
    images: list[str] = []
    seen: set[str] = set()
    provider_host = {
        "lens": ("google.",),
        "yandex": ("yandex.", "yastatic."),
    }.get(engine_key, ())

    for raw in found:
        url = raw.rstrip(".,;)\\]}\"'")
        if not url.startswith("http"):
            continue
        url = _unwrap(url)
        if _is_noise(url):
            continue
        host = (urlparse(url).hostname or "").lower()
        if any(
            host.startswith(prefix) or f".{prefix}" in host for prefix in provider_host
        ):
            continue
        key = url.split("#", 1)[0]
        if key in seen:
            continue
        seen.add(key)
        if platforms.image_from_url(url):
            images.append(url)
        else:
            pages.append(url)
        if len(pages) + len(images) >= limit:
            break

    if engine is not None and engine.key == "yandex":
        # Yandex result pages carry the full-size original in JSON blobs.
        images = [
            url for url in images if "yandex" not in (urlparse(url).hostname or "")
        ]
    return pages, images


SOCIAL_PLATFORMS = (
    "instagram",
    "tiktok",
    "facebook",
    "pinterest",
    "meta",
    "whatsapp",
    "reddit",
    "twitter",
    "youtube",
)


def platform_coverage(
    sources: list[dict[str, Any]], saved_keys: set[str] | None = None
) -> list[dict[str, Any]]:
    """One row per platform: was this social site actually looked at?

    ``checked``/``blocked``/``failed``/``waiting`` come from the pages that were
    opened; ``saved`` means the parent gave us a profile there but this scan did
    not reach it; ``missing`` means nothing pointing at that platform was in the
    scan at all — the honest answer, and the one the parent can act on.
    """
    saved = set(saved_keys or ())
    tally: dict[str, dict[str, int]] = {}
    for source in sources or []:
        key = source.get("platform") or "web"
        row = tally.setdefault(
            key,
            {
                "sources": 0,
                "images": 0,
                "matches": 0,
                "opened": 0,
                "walls": 0,
                "errors": 0,
                "waiting": 0,
            },
        )
        row["sources"] += 1
        row["images"] += int(source.get("images") or 0)
        row["matches"] += int(source.get("matches") or 0)
        status = source.get("status") or "queued"
        if status in {"ok", "partial", "empty"}:
            row["opened"] += 1
        elif status == "login_wall":
            row["walls"] += 1
            row["opened"] += 1
        elif status in {"error", "stopped"}:
            row["errors"] += 1
        else:
            row["waiting"] += 1

    report: list[dict[str, Any]] = []
    for key in (*SOCIAL_PLATFORMS, "web"):
        platform = platforms.PLATFORMS.get(key)
        row = tally.get(key, {})
        if row.get("opened"):
            state = "checked"
        elif row.get("waiting"):
            state = "waiting"
        elif row.get("errors"):
            state = "failed"
        elif key in saved:
            state = "saved"
        else:
            state = "missing"
        report.append(
            {
                "key": key,
                "name": platform.name
                if platform
                else key.replace("web", "The open web"),
                "state": state,
                "saved": key in saved,
                "sources": int(row.get("sources") or 0),
                "images": int(row.get("images") or 0),
                "matches": int(row.get("matches") or 0),
                "hint": platform.login_hint if platform else "",
            }
        )
    return report


def _blocked(page_html: str) -> bool:
    lowered = page_html[:200_000].lower()
    return any(marker in lowered for marker in BLOCK_MARKERS)


def _blocked_url(url: str) -> bool:
    return any(marker in (url or "").lower() for marker in BLOCK_MARKERS)


# --------------------------------------------------------------------------- #
# Engines
# --------------------------------------------------------------------------- #
def _post_file(context: Any, url: str, field_name: str, image_path: str) -> Any:
    with open(image_path, "rb") as handle:
        payload = handle.read()
    return context.request.post(
        url,
        multipart={
            field_name: {
                "name": Path(image_path).name or "photo.jpg",
                "mimeType": "image/jpeg",
                "buffer": payload,
            }
        },
        timeout=60_000,
        max_redirects=8,
    )


def _run_lens(context: Any, image_path: str, limit: int) -> EngineRun:
    run = EngineRun(ENGINES_BY_KEY["lens"].key, ENGINES_BY_KEY["lens"].name)
    url = f"https://lens.google.com/v3/upload?stcs={int(time.time() * 1000)}&ep=subb"
    response = _post_file(context, url, "encoded_image", image_path)
    if _blocked_url(response.url):
        return _lens_blocked(run)
    body = response.text()
    if _blocked(body):
        return _lens_blocked(run)
    # The upload answer is a JavaScript shell: the results only exist once the
    # page runs, so open it like a visitor instead of reading the raw response.
    page = context.new_page()
    try:
        page.goto(response.url, wait_until="domcontentloaded", timeout=45_000)
        if _blocked_url(page.url):
            return _lens_blocked(run)
        page.wait_for_timeout(2000)
        try:
            page.wait_for_load_state("networkidle", timeout=10_000)
        except Exception:
            pass
        rendered = page.content()
    finally:
        page.close()
    if _blocked(rendered):
        return _lens_blocked(run)
    run.pages, run.images = harvest(rendered, "lens", limit=limit)
    return _finish(run)


def _lens_blocked(run: EngineRun) -> EngineRun:
    run.status = "blocked"
    run.note = "Google asked for a captcha — solve it in the login window, then retry."
    return run


def _run_yandex(context: Any, image_path: str, limit: int) -> EngineRun:
    run = EngineRun(ENGINES_BY_KEY["yandex"].key, ENGINES_BY_KEY["yandex"].name)
    page = context.new_page()
    try:
        # The old apphost upload endpoint now answers "Incorrect avatar size", so
        # upload through the search page the way a visitor does.
        page.goto(
            "https://yandex.com/images/", wait_until="domcontentloaded", timeout=45_000
        )
        picker = page.query_selector('input[type="file"]')
        if picker is None:
            run.status = "error"
            run.note = "Yandex did not offer an upload field."
            return run
        picker.set_input_files(image_path)
        if not _wait_for_yandex_results(page):
            blocked = _blocked(page.content()) or _blocked_url(page.url)
            if blocked:
                return _yandex_blocked(run)
            run.status = "empty"
            run.note = "Yandex accepted the upload but showed no result page."
            return run
        page.wait_for_timeout(2500)
        result_html = page.content()
        result_url = page.url
    finally:
        page.close()
    if _blocked(result_html) or _blocked_url(result_url):
        return _yandex_blocked(run)
    run.pages, run.images = harvest(result_html, "yandex", limit=limit)
    return _finish(run)


def _wait_for_yandex_results(page: Any, timeout_ms: int = 30_000) -> bool:
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        url = page.url or ""
        if "rpt=imageview" in url or "cbir_id" in url:
            return True
        if _blocked_url(url):
            return False
        page.wait_for_timeout(500)
    return False


def _yandex_blocked(run: EngineRun) -> EngineRun:
    run.status = "blocked"
    run.note = "Yandex asked for a captcha — solve it in the login window, then retry."
    return run


def _same_site(url: str, base: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    base_host = (urlparse(base).hostname or "").lower()
    if not host or not base_host:
        return False
    return (
        host == base_host
        or host.endswith(f".{base_host}")
        or base_host.endswith(f".{host}")
    )


def _gallery_url(url: str) -> bool:
    lowered = url.lower()
    return any(hint in lowered for hint in GALLERY_HINTS)


def _sitemap_pages(context: Any, seed: str, limit: int) -> list[str]:
    """Read a site's sitemap for pages that look like galleries."""
    parsed = urlparse(seed)
    root = f"{parsed.scheme}://{parsed.netloc}"
    locations: list[str] = []
    for name in ("sitemap.xml", "sitemap_index.xml", "sitemap-index.xml"):
        if len(locations) >= limit * 3:
            break
        try:
            response = context.request.get(f"{root}/{name}", timeout=20_000)
        except Exception:
            continue
        if not response.ok:
            continue
        body = response.text()
        locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", body)
        if not locs:
            continue
        child_maps = [loc for loc in locs if loc.endswith(".xml")]
        for child in child_maps[:5]:
            try:
                child_response = context.request.get(child, timeout=20_000)
            except Exception:
                continue
            if child_response.ok:
                locations.extend(
                    re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", child_response.text())
                )
        locations.extend(loc for loc in locs if not loc.endswith(".xml"))
        if locations:
            break

    chosen: list[str] = []
    for location in locations:
        if _is_noise(location) or not _same_site(location, seed):
            continue
        if not _gallery_url(location):
            continue
        chosen.append(location)
        if len(chosen) >= limit:
            break
    return chosen


def _page_links(context: Any, seed: str, limit: int) -> list[str]:
    """Fall back to the links a page itself offers when there is no sitemap."""
    page = context.new_page()
    try:
        page.goto(seed, wait_until="domcontentloaded", timeout=45_000)
        page.wait_for_timeout(800)
        hrefs = page.eval_on_selector_all(
            "a[href]", "nodes => nodes.map(node => node.href)"
        )
    except Exception:
        return []
    finally:
        page.close()

    chosen: list[str] = []
    seen: set[str] = set()
    for href in hrefs or []:
        if not isinstance(href, str) or href in seen:
            continue
        seen.add(href)
        if _is_noise(href) or not _same_site(href, seed):
            continue
        if not _gallery_url(href):
            continue
        chosen.append(href.split("#", 1)[0])
        if len(chosen) >= limit:
            break
    return chosen


def _run_expand(context: Any, seed: str, limit: int) -> EngineRun:
    run = EngineRun(ENGINES_BY_KEY["expand"].key, ENGINES_BY_KEY["expand"].name)
    pages = _sitemap_pages(context, seed, limit)
    if len(pages) < limit:
        for candidate in _page_links(context, seed, limit - len(pages)):
            if candidate not in pages:
                pages.append(candidate)
    if seed not in pages:
        pages.insert(0, seed)
    run.pages = pages[:limit]
    return _finish(run)


def _finish(run: EngineRun) -> EngineRun:
    if run.pages or run.images:
        run.note = run.note or (
            f"{len(run.pages)} page(s) and {len(run.images)} direct image(s) to verify."
        )
    else:
        run.status = "empty"
        run.note = run.note or "No public source came back for this photo."
    return run


def run_engine(
    engine_key: str,
    context: Any,
    *,
    image_path: str | None = None,
    seed_url: str | None = None,
    limit: int = 100,
    log: Callable[[str, str], None] | None = None,
) -> EngineRun:
    """Run one engine and never raise: a broken provider must not kill a job."""
    engine = ENGINES_BY_KEY.get(engine_key)
    if engine is None:
        return EngineRun(engine_key, engine_key, "error", note="Unknown engine.")

    def say(level: str, message: str) -> None:
        if log is not None:
            log(level, message)

    try:
        if engine.key == "expand":
            if not seed_url:
                return EngineRun(
                    engine.key, engine.name, "skipped", note="Needs a seed site URL."
                )
            return _run_expand(context, seed_url, limit)
        if not image_path:
            return EngineRun(
                engine.key, engine.name, "skipped", note="Needs a vault photo."
            )
        if engine.key == "lens":
            run = _run_lens(context, image_path, limit)
        elif engine.key == "yandex":
            run = _run_yandex(context, image_path, limit)
        else:  # pragma: no cover - guarded by the registry above
            return EngineRun(engine.key, engine.name, "error", note="Not implemented.")
    except Exception as exc:
        say("warn", f"{engine.name} failed: {type(exc).__name__}: {exc}")
        return EngineRun(
            engine.key, engine.name, "error", note=f"{type(exc).__name__}: {exc}"
        )

    if run.status == "blocked":
        say("warn", f"{engine.name}: {run.note}")
    elif run.status == "empty":
        say("info", f"{engine.name}: {run.note}")
    else:
        say("info", f"{engine.name}: {run.note}")
    return run


# --------------------------------------------------------------------------- #
# Job orchestration
# --------------------------------------------------------------------------- #
def _host(url: str) -> str:
    return (urlparse(url).hostname or url)[:60]


def entry_label(run: EngineRun, url: str) -> str:
    if platforms.image_from_url(url):
        return f"{run.name} · direct image"
    return f"{run.name} · {_host(url)}"


def photo_path(photo: dict[str, Any]) -> Path:
    """`rel_path` is relative to the data folder, not to the vault folder."""
    path = paths.from_rel(photo.get("rel_path"))
    if path is None or not path.exists():
        raise FileNotFoundError(f"reference photo for #{photo.get('id')} is gone")
    return path


def plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


@dataclass
class DiscoveryRequest:
    photo_ids: list[int] | None = None
    engines: list[str] | None = None
    seed_urls: list[str] | None = None


class DiscoveryManager:
    """Background job: engines propose pages, the scanner verifies them."""

    def __init__(self, scanner_class: Any | None = None) -> None:
        self._scanner_class = scanner_class
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._scanner: Any | None = None
        self._stop = threading.Event()
        self._log: list[dict[str, Any]] = []
        self._saved_platforms: set[str] = set()
        self._status: dict[str, Any] = {
            "state": "idle",
            "scan_id": None,
            "stage": "idle",
            "started_at": None,
            "finished_at": None,
            "engines": [],
            "sources_found": 0,
            "pages_total": 0,
            "pages_done": 0,
            "images_scanned": 0,
            "matches_found": 0,
            "duplicates": 0,
            "login_walls": 0,
            "current_label": "",
            "current_url": "",
            "sources": [],
            "platforms": [],
            "cleared": 0,
            "message": "No automatic search has run yet.",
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

    def _scanner_class_(self) -> Any:
        if self._scanner_class is None:
            import scanner as scanner_module

            self._scanner_class = scanner_module.Scanner
        return self._scanner_class

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            status = dict(self._status)
            status["log"] = list(self._log)
            status["engines"] = [dict(engine) for engine in status["engines"]]
            status["sources"] = [dict(source) for source in status.get("sources", [])]
            status["platforms"] = (
                platform_coverage(status["sources"], self._saved_platforms)
                if status["sources"]
                else []
            )
            scanner = self._scanner
        if scanner is not None and self.is_running():
            outcome = scanner.outcome
            status["pages_done"] = min(
                scanner.pages_visited, status["pages_total"] or scanner.pages_visited
            )
            status["images_scanned"] = outcome.images_scanned
            status["matches_found"] = outcome.matches_found
            status["duplicates"] = outcome.duplicates
            status["login_walls"] = outcome.login_walls
            status["current_label"] = scanner.current_label
            status["current_url"] = scanner.current_url
        # Read live: the UI unlocks the upload engines the moment consent is granted.
        status["allow_photo_upload_for_search"] = bool(
            database.get_settings().get("allow_photo_upload_for_search", False)
        )
        return status

    # -- lifecycle ----------------------------------------------------- #
    def start(self, request: DiscoveryRequest) -> int:
        if self.is_running():
            raise RuntimeError("A search is already running.")
        settings = database.get_settings()
        photos = database.list_vault_photos()
        if not photos:
            raise RuntimeError("Add at least one reference photo to the vault first.")

        if request.photo_ids:
            chosen = [
                photo for photo in photos if photo["id"] in set(request.photo_ids)
            ]
        else:
            chosen = photos
        if not chosen:
            raise RuntimeError("Those vault photos no longer exist.")

        requested = request.engines or ["lens", "yandex", "expand"]
        engines = [key for key in requested if key in ENGINES_BY_KEY]
        if not engines:
            raise RuntimeError("Pick at least one engine.")
        uploads = [
            ENGINES_BY_KEY[key] for key in engines if ENGINES_BY_KEY[key].uploads_photo
        ]
        if uploads and not settings.get("allow_photo_upload_for_search", False):
            names = ", ".join(engine.name for engine in uploads)
            raise RuntimeError(
                f"{names} can only answer if the photo is uploaded to them. "
                "Turn on 'Send photos to search engines' first, or search without upload."
            )

        seeds = [seed for seed in (request.seed_urls or []) if seed.startswith("http")]
        if "expand" in engines and not seeds:
            seeds = sources_module.scan_seeds()
            if not seeds:
                engines = [key for key in engines if key != "expand"]
                if not engines:
                    raise RuntimeError(
                        "There is nothing to check yet: switch a site on under "
                        "More options → Sites & settings, or allow the internet search "
                        "engines to look for the photo across the whole web."
                    )

        scan_id = database.create_scan(max(1, len(engines) + len(seeds)))
        self._stop.clear()
        with self._lock:
            self._log = []
            self._status = {
                "state": "running",
                "scan_id": scan_id,
                "stage": "discovering",
                "started_at": database.utcnow(),
                "finished_at": None,
                "engines": [],
                "sources_found": 0,
                "pages_total": 0,
                "pages_done": 0,
                "images_scanned": 0,
                "matches_found": 0,
                "login_walls": 0,
                "current_label": "",
                "current_url": "",
                "sources": [],
                "platforms": [],
                "cleared": 0,
                "message": "Asking the search engines where this photo appears…",
            }
            self._scanner = None

        self._thread = threading.Thread(
            target=self._worker,
            args=(scan_id, settings, chosen, engines, seeds),
            name=f"kidguard-discover-{scan_id}",
            daemon=True,
        )
        self._thread.start()
        return scan_id

    def stop(self) -> bool:
        if not self.is_running():
            return False
        self._stop.set()
        scanner = self._scanner
        if scanner is not None and getattr(scanner, "stop_event", None) is not None:
            scanner.stop_event.set()
        self.add_log("warn", "Stop requested — finishing the current page…")
        return True

    def reset(self) -> None:
        """Clear the last report so the next session starts from a blank page."""
        if self.is_running():
            return
        with self._lock:
            self._scanner = None
            self._saved_platforms = set()
            self._log.clear()
            self._status = {
                "state": "idle",
                "scan_id": None,
                "stage": "idle",
                "started_at": None,
                "finished_at": None,
                "engines": [],
                "sources_found": 0,
                "pages_total": 0,
                "pages_done": 0,
                "images_scanned": 0,
                "matches_found": 0,
                "duplicates": 0,
                "login_walls": 0,
                "current_label": "",
                "current_url": "",
                "sources": [],
                "platforms": [],
                "cleared": 0,
                "message": "No automatic search has run yet.",
            }

    # -- worker -------------------------------------------------------- #
    def _set(self, **fields: Any) -> None:
        with self._lock:
            self._status.update(fields)

    def _worker(
        self,
        scan_id: int,
        settings: dict[str, Any],
        photos: list[dict[str, Any]],
        engines: list[str],
        seeds: list[str],
    ) -> None:
        runs: list[EngineRun] = []
        status = "completed"
        message = ""
        limit = int(settings.get("discovery_max_candidates", 400))
        try:
            runs = self._discover(settings, photos, engines, seeds, limit)
            entries = self._entries(runs, settings, seeds)
            if not entries:
                status = "empty"
                message = "The engines returned no public sources to check."
                self.add_log("warn", message)
                return
            self._scan(scan_id, settings, entries)
            sources_module.record_engines(runs)
            outcome = self._scanner.outcome if self._scanner is not None else None
            if outcome is not None:
                status = outcome.status
                message = (
                    f"Checked {plural(outcome.pages_scanned, 'page')} and "
                    f"{plural(outcome.images_scanned, 'photo')} — "
                    f"{plural(outcome.matches_found, 'new finding')}"
                )
                if outcome.duplicates:
                    message += f", {outcome.duplicates} already in your list"
                message += "."
                if outcome.login_walls:
                    message += (
                        f" {plural(outcome.login_walls, 'site')} showed a login wall, "
                        "so only the public part was checked."
                    )
        except Exception as exc:  # pragma: no cover - defensive
            status = "error"
            message = f"Search failed: {type(exc).__name__}: {exc}"
            self.add_log("error", message)
        finally:
            outcome = self._scanner.outcome if self._scanner is not None else None
            scanner = self._scanner
            database.finish_scan(
                scan_id,
                status=status,
                pages_scanned=outcome.pages_scanned if outcome else 0,
                images_scanned=outcome.images_scanned if outcome else 0,
                matches_found=outcome.matches_found if outcome else 0,
                login_walls=outcome.login_walls if outcome else 0,
                message=message or "Search finished.",
                log=self.snapshot()["log"],
            )
            # Job state stays "finished" even when a source was blocked; the
            # per-source vocabulary lives in the scan rows and coverage counters.
            state = {
                "completed": "finished",
                "complete": "finished",
                "partial": "finished",
                "blocked_auth": "finished",
                "blocked_robots": "finished",
                "browser_assisted": "finished",
                "empty": "finished",
                "stopped": "stopped",
                "error": "error",
            }.get(status, status)
            self._set(
                state=state,
                stage="finished",
                finished_at=database.utcnow(),
                message=message or "Search finished.",
                pages_done=(scanner.pages_visited if scanner else 0),
                images_scanned=outcome.images_scanned if outcome else 0,
                matches_found=outcome.matches_found if outcome else 0,
                duplicates=outcome.duplicates if outcome else 0,
                login_walls=outcome.login_walls if outcome else 0,
                current_label="",
                current_url="",
            )
            with self._lock:
                self._scanner = None
            kept = database.list_ephemeral_photos()
            if kept:
                self.add_log(
                    "info",
                    f"Kept the {plural(len(kept), 'photo')} you uploaded so you can "
                    "compare it with the findings. Delete it with “Finish session”.",
                )

    def _discover(
        self,
        settings: dict[str, Any],
        photos: list[dict[str, Any]],
        engines: list[str],
        seeds: list[str],
        limit: int,
    ) -> list[EngineRun]:
        runs: list[EngineRun] = []
        with sync_playwright() as playwright:
            browser, context, info = browser_module.build_context(playwright, settings)
            self.add_log(
                "info",
                "Searching as "
                + (
                    "your own logged-in browser"
                    if info.get("own_session")
                    else "an anonymous visitor"
                )
                + ".",
            )
            try:
                for engine_key in engines:
                    if self._stop.is_set():
                        break
                    engine = ENGINES_BY_KEY[engine_key]
                    if engine.key == "expand":
                        for seed in seeds:
                            if self._stop.is_set():
                                break
                            self._set(current_label=seed, current_url=seed)
                            run = run_engine(
                                engine.key,
                                context,
                                seed_url=seed,
                                limit=limit,
                                log=self.add_log,
                            )
                            runs.append(run)
                            self._record(run)
                        continue

                    for photo in photos[:3]:
                        if self._stop.is_set():
                            break
                        try:
                            image_path = str(photo_path(photo))
                        except FileNotFoundError as error:
                            self.add_log(
                                "warn", f"Skipping photo #{photo['id']}: {error}"
                            )
                            continue
                        self._set(current_label=engine.name, current_url="")
                        self.add_log(
                            "info",
                            f"Asking {engine.name} where photo #{photo['id']} appears…",
                        )
                        run = run_engine(
                            engine.key,
                            context,
                            image_path=image_path,
                            limit=limit,
                            log=self.add_log,
                        )
                        if len(photos) > 1:
                            run.name = f"{engine.name} · photo #{photo['id']}"
                        runs.append(run)
                        self._record(run)
            finally:
                try:
                    context.close()
                except Exception:
                    pass
                if browser is not None:
                    try:
                        browser.close()
                    except Exception:
                        pass
        return runs

    def mark_cleared(self, count: int) -> None:
        """How many findings of the previous search this one swept away."""
        self._set(cleared=int(count))
        if count:
            self.add_log(
                "info",
                f"Cleared {count} finding{'' if count == 1 else 's'} from the previous "
                "search — verified leaks and false positives were kept.",
            )

    def _source_done(self, source: dict[str, Any]) -> None:
        with self._lock:
            sources = self._status.get("sources") or []
            for item in sources:
                if item.get("url") == source.get("url"):
                    item.update(
                        platform=source.get("platform") or item.get("platform", ""),
                        platform_name=source.get("platform_name") or "",
                        status=source.get("status") or "ok",
                        images=int(source.get("images") or 0),
                        matches=int(source.get("matches") or 0),
                        note=source.get("note") or "",
                    )
                    break
            self._status["sources"] = sources

    def _record(self, run: EngineRun) -> None:
        with self._lock:
            self._status["engines"].append(run.as_json())
            self._status["sources_found"] += len(run.pages) + len(run.images)

    def _entries(
        self,
        runs: list[EngineRun],
        settings: dict[str, Any],
        seeds: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        cap = int(settings.get("discovery_max_pages", 40))
        entries: list[dict[str, Any]] = []
        seen: set[str] = set()
        # The places the parent chose are scanned even when the engines propose
        # more pages than the cap allows.
        for seed in sources_module.seed_entries(list(seeds or [])):
            key = database.normalize_media_url(seed["url"])
            if key in seen:
                continue
            seen.add(key)
            entries.append({**seed, "discovered_via": "saved"})
        for run in runs:
            for url in run.pages:
                key = database.normalize_media_url(url)
                if key in seen:
                    continue
                seen.add(key)
                entries.append(
                    {
                        "label": entry_label(run, url),
                        "url": url,
                        "discovered_via": run.key,
                    }
                )
            for url in run.images:
                key = database.normalize_media_url(url)
                if key in seen:
                    continue
                seen.add(key)
                entries.append(
                    {
                        "label": entry_label(run, url),
                        "url": url,
                        "discovered_via": run.key,
                    }
                )
            if len(entries) >= cap:
                break
        return entries[:cap]

    def _scan(
        self, scan_id: int, settings: dict[str, Any], entries: list[dict[str, Any]]
    ) -> None:
        # Which platforms the parent pointed us at, so an unchecked one can be
        # told apart from one they never added.
        saved = {
            row["key"]
            for row in database.list_sites()
            if row.get("enabled") and row.get("kind") == "platform"
        }
        for entry in database.list_watchlist():
            if entry.get("active") and str(entry.get("url", "")).startswith("http"):
                saved.add(platforms.detect(entry["url"]).key)
        with self._lock:
            self._saved_platforms = saved
        scanner_class = self._scanner_class_()
        # The whole list is visible up front so the parent can see exactly which
        # sites are being checked, and watch them get ticked off.
        self._set(
            sources=[
                {
                    "url": entry.get("url", ""),
                    "label": entry.get("label") or entry.get("url", ""),
                    "platform": entry.get("platform") or "",
                    "status": "queued",
                    "images": 0,
                    "matches": 0,
                    "note": "",
                }
                for entry in entries
            ]
        )
        scanner = scanner_class(
            settings=settings,
            vault_index=database.vault_index(),
            scan_id=scan_id,
            log=self.add_log,
            on_source=self._source_done,
            stop_event=self._stop,
        )
        with self._lock:
            self._scanner = scanner
        self._set(
            stage="scanning",
            pages_total=len(entries),
            message=f"Checking {len(entries)} source(s) the engines proposed…",
        )
        self.add_log(
            "info",
            f"Opening {len(entries)} source(s) to verify with the local matcher…",
        )
        scanner.run(entries)


discovery_manager = DiscoveryManager()
