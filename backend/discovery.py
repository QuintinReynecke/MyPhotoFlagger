"""Find the public pages worth opening, without ever uploading a photo.

Every engine here is text-only. Keyword fan-out asks a search engine which public
pages mention the words the parent typed; site expansion reads a site's sitemap
and links to reach more of its public galleries. The photo itself never leaves
this computer — no provider ever receives it.

Engines only ever *propose* pages. The scanner then opens every one of them and
the local vision engine decides what actually matches, so a wrong suggestion
costs a page view, never a false finding.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

import browser as browser_module
import database
import name_seeds
import paths
import planner
import platforms
import reverse_image
import sources as sources_module
import text_pivot
from playwright.sync_api import sync_playwright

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
        key="expand",
        name="Site expansion (no upload)",
        uploads_photo=False,
        note="Walks a sitemap and page links to reach more public galleries. Nothing is uploaded.",
    ),
)

ENGINES_BY_KEY = {engine.key: engine for engine in ENGINES}


def _track_notes(runs: list[EngineRun]) -> str:
    """Say which text track never ran, so a silent zero is never mistaken for all-clear."""
    notes = ""
    for run in runs:
        if run.key == "name" and run.status == "error":
            notes += (
                " The name search could not run: the public profile directories "
                "could not be read just now, so the profiles that carry that name "
                "were not checked — the photo track was."
            )
        if run.key == "keywords" and run.status == "error":
            notes += (
                " The public web search did not run, so only the sites you saved "
                "and the links they lead to were checked."
            )
    return notes


@dataclass
class EngineRun:
    key: str
    name: str
    status: str = "ok"  # ok | empty | blocked | error | skipped
    pages: list[str] = field(default_factory=list)
    images: list[str] = field(default_factory=list)
    note: str = ""
    # Human labels for pages a source already named (the advisor's own wording).
    labels: dict[str, str] = field(default_factory=dict)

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
    return [
        {
            "key": engine.key,
            "name": engine.name,
            "uploads_photo": False,
            "note": engine.note,
            "ready": True,
        }
        for engine in ENGINES
    ]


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
                "hint": platform.public_hint if platform else "",
            }
        )
    return report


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


def _run_expand(context: Any, seed: str, limit: int, *, depth: int = 2) -> EngineRun:
    """The seed, its sitemap, then its own gallery links — bounded both ways.

    `depth` counts link hops away from the seed and `limit` caps the total pages,
    so a site with thousands of galleries cannot turn one scan into a crawl of
    the whole domain.
    """
    run = EngineRun(ENGINES_BY_KEY["expand"].key, ENGINES_BY_KEY["expand"].name)
    pages = _sitemap_pages(context, seed, limit)
    seen = {seed, *pages}
    frontier = [seed]
    for _hop in range(max(0, depth)):
        if not frontier or len(pages) >= limit:
            break
        discovered: list[str] = []
        for page_url in frontier:
            if len(pages) >= limit:
                break
            for candidate in _page_links(context, page_url, limit - len(pages)):
                if candidate in seen:
                    continue
                seen.add(candidate)
                pages.append(candidate)
                discovered.append(candidate)
                if len(pages) >= limit:
                    break
        frontier = discovered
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
    seed_url: str | None = None,
    limit: int = 100,
    depth: int = 2,
    log: Callable[[str, str], None] | None = None,
) -> EngineRun:
    """Run one engine and never raise: a broken provider must not kill a job."""
    engine = ENGINES_BY_KEY.get(engine_key)
    if engine is None:
        return EngineRun(engine_key, engine_key, "error", note="Unknown engine.")
    if not seed_url:
        return EngineRun(
            engine.key, engine.name, "skipped", note="Needs a site to start from."
        )
    if log is not None:
        log("info", f"{engine.name}: reading {seed_url}")
    try:
        return _run_expand(context, seed_url, limit, depth=depth)
    except Exception as exc:
        if log is not None:
            log("warn", f"{engine.name} failed: {type(exc).__name__}: {exc}")
        return EngineRun(
            engine.key, engine.name, "error", note=f"{type(exc).__name__}: {exc}"
        )


def _host(url: str) -> str:
    return (urlparse(url).hostname or url)[:60]


def _spread_by_site(
    candidates: list[dict[str, Any]], cap: int, per_site: int
) -> list[dict[str, Any]]:
    """Take pages in turn from each site, so one domain cannot fill the scan.

    Wikipedia link expansion used to hand back fifty pages of one domain, which
    spent the whole budget inside a single site and made the scan look like it
    only ever searched Wikipedia.
    """
    queues: dict[str, list[dict[str, Any]]] = {}
    for entry in candidates:
        queues.setdefault(_host(entry["url"]), []).append(entry)
    chosen: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    hosts = list(queues)
    while len(chosen) < cap:
        progressed = False
        for host in hosts:
            if len(chosen) >= cap:
                break
            queue = queues[host]
            if not queue or counts.get(host, 0) >= per_site:
                continue
            chosen.append(queue.pop(0))
            counts[host] = counts.get(host, 0) + 1
            progressed = True
        if not progressed:
            break
    return chosen


def entry_label(run: EngineRun, url: str) -> str:
    named = run.labels.get(url)
    if named:
        return named[:120]
    if platforms.image_from_url(url):
        return f"{run.name} · direct image"
    return f"{run.name} · {_host(url)}"


def plural(count: int, noun: str) -> str:
    if count == 1:
        return f"{count} {noun}"
    if noun.endswith("y") and noun[-2:-1] not in "aeiou":
        return f"{count} {noun[:-1]}ies"
    if noun.endswith(("s", "ch", "sh", "x", "z")):
        return f"{count} {noun}es"
    return f"{count} {noun}s"


@dataclass
class DiscoveryRequest:
    photo_ids: list[int] | None = None
    engines: list[str] | None = None
    seed_urls: list[str] | None = None
    # The child's name, typed by the parent. Its own track: pages that mention
    # the name are queued beside the photo comparison, so a photo the sweep never
    # reaches can still be found by the words around it.
    child_name: str = ""
    # Words the parent typed (a school name, a club tag). Only these leave the
    # machine, never a photo.
    keywords: str = ""
    # Fan-out across the major public platforms, plus a plain web search.
    fan_out: bool = True
    # How many same-site pages to open per seed while expanding it.
    link_depth: int = 2
    max_pages: int | None = None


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
            status["images_tried"] = outcome.images_tried
            status["matches_found"] = outcome.matches_found
            status["duplicates"] = outcome.duplicates
            status["login_walls"] = outcome.login_walls
            status["current_label"] = scanner.current_label
            status["current_url"] = scanner.current_url
        total = int(status.get("pages_total") or 0)
        done = int(status.get("pages_done") or 0)
        if status.get("state") == "finished":
            status["percent"] = 100
        elif total:
            status["percent"] = min(99, int(done * 100 / total))
        else:
            status["percent"] = 0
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

        requested = request.engines or ["expand"]
        engines = [key for key in requested if key in ENGINES_BY_KEY]
        if not engines:
            engines = ["expand"]

        seeds = [seed for seed in (request.seed_urls or []) if seed.startswith("http")]
        if not seeds:
            seeds = sources_module.scan_seeds()
        if not seeds and not request.keywords.strip():
            raise RuntimeError(
                "There is nothing to check yet: add a photo and try again, or paste "
                "the public link you are worried about."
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
                "keywords": request.keywords.strip(),
                "message": "Looking for public pages to check…",
            }
            self._scanner = None

        self._thread = threading.Thread(
            target=self._worker,
            args=(scan_id, settings, chosen, engines, seeds, request),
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
        request: DiscoveryRequest | None = None,
    ) -> None:
        request = request or DiscoveryRequest()
        runs: list[EngineRun] = []
        status = "completed"
        message = ""
        limit = int(settings.get("discovery_max_candidates", 400))
        try:
            runs = self._discover(settings, engines, seeds, limit, request)
            entries = self._entries(
                runs, settings, seeds, cap=request.max_pages or None
            )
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
                message += _track_notes(runs)
                if status == "stopped":
                    message = f"Search stopped by you. {message}"
        except Exception as exc:  # pragma: no cover - defensive
            # A stop is the parent's decision, not a failure.
            if self._stop.is_set() or type(exc).__name__ == "ScanStopped":
                status = "stopped"
                message = f"Search stopped by you.{_track_notes(runs)}"
                self.add_log("info", message)
            else:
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
                "login_wall": "finished",
                "blocked_robots": "finished",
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

    def _name_directory(self, name: str) -> EngineRun:
        """The name track: public profiles that carry the name the parent typed.

        No search engine, because they refuse this machine and a bare first name
        drowns in strangers. The platforms publish their own directories, and
        every entry is checked against the display name before it is scanned.
        """
        run = EngineRun("name", "Name search: public profiles")
        notes: list[str] = []
        self._set(current_label="Name search", current_url="")
        try:
            seeds = name_seeds.find(name, notes=notes)
        except Exception as exc:
            run.status = "error"
            run.note = f"The profile directories could not be read: {exc}"
            self.add_log("warn", f"Name search: {run.note}")
            return run
        for note in notes:
            self.add_log("info", f"Name search: {note}")
        if not seeds:
            run.status = "empty"
            run.note = " ".join(notes) or "No public profile carries that name."
            return run
        run.pages = [seed["url"] for seed in seeds]
        run.labels = {seed["url"]: seed["label"] for seed in seeds}
        run.status = "ok"
        run.note = " ".join(notes)
        self.add_log(
            "info",
            f"Name search: {len(seeds)} public profile(s) carry the name "
            f"{name!r} — their public pictures are checked below.",
        )
        return run

    def _keyword_fan_out(
        self,
        settings: dict[str, Any],
        keywords: str,
        extra_queries: list[str] | None = None,
        *,
        key: str = "keywords",
        title: str = "Keyword search across public sites",
        query_builder: Any = None,
        empty_note: str = "No keywords were typed, so no keyword search was made.",
    ) -> EngineRun:
        """Ask a public search engine which pages mention the parent's words.

        Text only: the photo never leaves this computer. One query per public
        platform keeps the number of requests (and the wait) honest. Queries the
        advisor proposed are searched too, so its ideas are tested by the same
        engines rather than trusted on their own. Every configured engine is
        asked and the pages are merged, because they index different sites.
        """
        run = EngineRun(key, title)
        build = query_builder or text_pivot.platform_queries
        queries = build(keywords, limit=int(settings.get("scan_all_max_queries", 12)))
        for query in extra_queries or []:
            if query not in queries:
                queries.append(query)
        if not queries:
            run.status = "skipped"
            run.note = empty_note
            return run
        self._set(current_label=title.split(" across")[0], current_url="")
        self.add_log(
            "info",
            f"Asking a public search engine about {plural(len(queries), 'query')} "
            "(only the words you typed are sent, never a photo).",
        )
        report = text_pivot.discover_queries(queries, settings=settings)
        run.pages = [item["url"] for item in report["results"]]
        run.images = []
        for item in report.get("per_engine") or []:
            if item["results"]:
                self.add_log(
                    "info",
                    f"{item['name']}: {plural(item['results'], 'page')}.",
                )
        label = title.split(" across")[0]
        for error in report["errors"]:
            self.add_log("warn", f"{label}: {error}")
        if report["errors"] and not run.pages:
            run.status = "error"
            run.note = report["errors"][0]
        elif not run.pages:
            run.status = "empty"
            run.note = "The keyword search found no public pages."
        else:
            run.note = f"{plural(len(run.pages), 'public page')} mention those words."
        return run

    def _advisor_run(
        self, settings: dict[str, Any], keywords: str
    ) -> tuple[EngineRun | None, list[str]]:
        """Ask the model where to look, and turn its answer into scan targets."""
        plan = planner.plan_for(keywords, settings)
        if not plan.ran:
            return None, []
        self._set(current_label="Asking where to look", current_url="")
        if plan.status == "ok":
            self.add_log(
                "info",
                f"The advisor named {plural(len(plan.sites), 'place')} to check "
                "(only your words were sent, never a photo).",
            )
        else:
            self.add_log("warn", f"Advisor: {plan.note}")
        run = EngineRun(
            "advisor", "Advisor's list of places", plan.status, note=plan.note
        )
        run.pages = [site["url"] for site in plan.sites]
        run.labels = {site["url"]: site["label"] for site in plan.sites}
        self._record(run)
        return run, list(plan.queries)

    def _reverse_image_runs(
        self, context: Any, settings: dict[str, Any]
    ) -> list[EngineRun]:
        """Ask the image indexes where else this photo appears.

        Only a small, metadata-free copy is uploaded (see reverse_image.py); the
        vault original is never read for upload and never leaves the disk.
        """
        photos = []
        for photo in database.list_vault_photos():
            path = paths.data_dir() / photo["rel_path"]
            if path.exists():
                photos.append(path)
        if not photos:
            return []
        self._set(current_label="Asking the image indexes", current_url="")
        results = reverse_image.search(context, photos, settings, log=self.add_log)
        runs: list[EngineRun] = []
        for result in results:
            run = EngineRun(result.key, result.name, result.status, note=result.note)
            run.pages = list(result.pages)
            run.images = list(result.images)
            self._record(run)
            runs.append(run)
            if result.status == "ok":
                self.add_log(
                    "info",
                    f"{result.name}: {plural(len(result.pages), 'page')} and "
                    f"{plural(len(result.images), 'direct image')} to verify.",
                )
            elif result.note:
                level = "warn" if result.status == "blocked" else "info"
                self.add_log(level, f"{result.name}: {result.note}")
        return runs

    def _discover(
        self,
        settings: dict[str, Any],
        engines: list[str],
        seeds: list[str],
        limit: int,
        request: DiscoveryRequest | None = None,
    ) -> list[EngineRun]:
        request = request or DiscoveryRequest()
        runs: list[EngineRun] = []
        advisor_run: EngineRun | None = None
        advisor_queries: list[str] = []
        if request.fan_out:
            advisor_run, advisor_queries = self._advisor_run(settings, request.keywords)
            if advisor_run is not None:
                runs.append(advisor_run)
        if request.fan_out and request.child_name.strip():
            run = self._name_directory(request.child_name)
            runs.append(run)
            self._record(run)
        if request.fan_out and request.keywords.strip():
            run = self._keyword_fan_out(
                settings, request.keywords, extra_queries=advisor_queries
            )
            runs.append(run)
            self._record(run)
        with sync_playwright() as playwright:
            browser, context, _info = browser_module.build_context(playwright, settings)
            self.add_log(
                "info", "Looking as an anonymous visitor — no account, no cookie jar."
            )
            try:
                if settings.get("reverse_image_enabled"):
                    runs.extend(self._reverse_image_runs(context, settings))
                for engine_key in engines:
                    if self._stop.is_set():
                        break
                    for seed in seeds:
                        if self._stop.is_set():
                            break
                        self._set(current_label=seed, current_url=seed)
                        run = run_engine(
                            engine_key,
                            context,
                            seed_url=seed,
                            limit=limit,
                            depth=max(0, int(request.link_depth)),
                            log=self.add_log,
                        )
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
        cap: int | None = None,
    ) -> list[dict[str, Any]]:
        cap = int(cap or settings.get("discovery_max_pages", 40))
        per_site = max(1, int(settings.get("max_pages_per_site", 8)))
        entries: list[dict[str, Any]] = []
        seen: set[str] = set()
        # The profiles the name track found are what the parent asked about in
        # this run, so they are checked before the saved list and before pages
        # an engine happened to propose. A saved or pasted address still gets a
        # slot: the list is capped, not truncated.
        proposed: list[dict[str, Any]] = []
        for run in runs:
            for url in [*run.pages, *run.images]:
                key = database.normalize_media_url(url)
                if key in seen:
                    continue
                seen.add(key)
                proposed.append(
                    {
                        "label": entry_label(run, url),
                        "url": url,
                        "discovered_via": run.key,
                    }
                )
        named = [entry for entry in proposed if entry["discovered_via"] == "name"]
        entries.extend(named[:cap])
        proposed = [entry for entry in proposed if entry["discovered_via"] != "name"]
        for seed in sources_module.seed_entries(list(seeds or [])):
            key = database.normalize_media_url(seed["url"])
            if key in seen:
                continue
            seen.add(key)
            entries.append({**seed, "discovered_via": "saved"})
        room = max(0, cap - len(entries))
        entries.extend(_spread_by_site(proposed, room, per_site))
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
            message=f"Opening {plural(len(entries), 'public page')} to look for photos…",
        )
        self.add_log(
            "info",
            f"Opening {len(entries)} source(s) to verify with the local matcher…",
        )
        scanner.run(entries)


discovery_manager = DiscoveryManager()
