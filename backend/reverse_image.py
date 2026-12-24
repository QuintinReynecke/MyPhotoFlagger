"""Ask a public image index where else this photo appears.

This is the only tool that can find a copy of a photo anywhere on the web,
because it queries an index of billions of images rather than the few pages a
crawl can reach. It is also the only part of KidGuard that has to hand something
to a third party, so it hands over as little as possible:

* a **derivative**, never the vault original — 320 px on the long side by
  default, re-encoded, with every EXIF field (location, device, timestamp)
  dropped;
* written to a temporary file that is deleted in a ``finally`` block, so nothing
  of ours lingers on disk after the search;
* once per photo per engine, so a scan cannot re-upload the same child twenty
  times.

There is no "delete it from their server" step, because no provider offers one.
Deletion is their policy, not our call, which is exactly why the derivative is
small and stripped: the full-resolution photograph never leaves this computer.
"""

from __future__ import annotations

import html as html_module
import logging
import re
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import platforms

LOGGER = logging.getLogger("kidguard.reverse")

# Long side of the copy that is uploaded. Big enough for a perceptual index to
# match, small enough that what lands on their disk is a thumbnail.
DERIVATIVE_PX = 320
DERIVATIVE_QUALITY = 60

_URL_PATTERN = re.compile(r"https?:\\?/\\?/[^\s\"'<>\\\\)]+")
_NOISE_SUFFIXES = (
    ".css",
    ".js",
    ".json",
    ".woff",
    ".woff2",
    ".ttf",
    ".svg",
    ".ico",
    ".mp4",
    ".webm",
)
_NOISE_HOSTS = {
    "gstatic.com",
    "googleusercontent.com",
    "google-analytics.com",
    "googletagmanager.com",
    "doubleclick.net",
    "schema.org",
    "w3.org",
}
_BLOCK_MARKERS = (
    "captcha",
    "unusual traffic",
    "are you a robot",
    "verify you are human",
    "confirm you are not a robot",
)


@dataclass(frozen=True)
class Engine:
    key: str
    name: str
    # Hosts whose own URLs are noise in a result page (the provider's chrome).
    provider_hosts: tuple[str, ...]
    note: str


ENGINES: tuple[Engine, ...] = (
    Engine(
        key="lens",
        name="Google Lens",
        provider_hosts=("google.", "gstatic."),
        note="Finds re-posts, crops and screenshots across Google's image index.",
    ),
    Engine(
        key="yandex",
        name="Yandex Images",
        provider_hosts=("yandex.", "yastatic."),
        note="A second index; often still holds re-posts Google has dropped.",
    ),
)

ENGINES_BY_KEY = {engine.key: engine for engine in ENGINES}


@dataclass
class Result:
    key: str
    name: str
    status: str = "ok"  # ok | empty | blocked | error | skipped
    pages: list[str] = field(default_factory=list)
    images: list[str] = field(default_factory=list)
    note: str = ""

    def absorb(self, other: Result) -> None:
        for url in other.pages:
            if url not in self.pages:
                self.pages.append(url)
        for url in other.images:
            if url not in self.images:
                self.images.append(url)
        if other.status != "ok":
            self.status = other.status
            self.note = other.note or self.note


def enabled_engines(settings: dict[str, Any] | None = None) -> list[Engine]:
    raw = str((settings or {}).get("reverse_image_engines", "lens,yandex"))
    keys = [part.strip().lower() for part in raw.split(",") if part.strip()]
    chosen = [ENGINES_BY_KEY[key] for key in keys if key in ENGINES_BY_KEY]
    return chosen or list(ENGINES)


def derivative(source: Path, dest: Path, px: int = DERIVATIVE_PX) -> Path:
    """Write a small, metadata-free JPEG copy of ``source`` to ``dest``.

    The image is pasted onto a fresh canvas before saving, which drops EXIF,
    XMP, ICC and every other block a camera or phone wrote into the original.
    """
    from PIL import Image

    with Image.open(source) as image:
        image = image.convert("RGB")
        image.thumbnail((px, px), Image.LANCZOS)
        clean = Image.new("RGB", image.size)
        clean.paste(image)
        clean.save(dest, "JPEG", quality=DERIVATIVE_QUALITY, optimize=True)
    return dest


def _unwrap(url: str) -> str:
    """Follow a provider's redirect wrapper to the real address."""
    parsed = urlparse(url)
    if "google." in (parsed.hostname or "") and parsed.path.endswith("/url"):
        from urllib.parse import parse_qs

        target = parse_qs(parsed.query).get("q") or parse_qs(parsed.query).get("url")
        if target and target[0].startswith("http"):
            return target[0]
    return url


def _is_noise(url: str, engine: Engine) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if not host or "." not in host:
        return True
    if any(host == noise or host.endswith(f".{noise}") for noise in _NOISE_HOSTS):
        return True
    if host.startswith("ads."):
        return True
    if any(prefix in host for prefix in engine.provider_hosts):
        return True
    if "quality(" in url or url.endswith(("(", "%22", "%27")):
        return True
    path = (parsed.path or "").lower()
    if path.endswith(_NOISE_SUFFIXES):
        return True
    return any(
        marker in f"{path}?{parsed.query}".lower()
        for marker in ("/gen_204", "/favicon")
    )


def harvest(
    page_html: str, engine_key: str, *, limit: int = 100
) -> tuple[list[str], list[str]]:
    """Split a result page into (pages, direct image URLs), cleaned and unique."""
    engine = ENGINES_BY_KEY.get(engine_key) or ENGINES[0]
    text = html_module.unescape((page_html or "").replace("\\/", "/"))
    found = _URL_PATTERN.findall(text)
    found += re.findall(r'(?:src|href|data-src)=["\']([^"\']+)["\']', text)

    pages: list[str] = []
    images: list[str] = []
    seen: set[str] = set()
    for raw in found:
        url = _unwrap(raw.rstrip(".,;)\\]}\"'").replace("%22", "").replace("%27", ""))
        if not url.startswith("http"):
            continue
        if _is_noise(url, engine):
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
    return pages, images


def _blocked(text: str) -> bool:
    lowered = (text or "").lower()
    return any(marker in lowered for marker in _BLOCK_MARKERS)


def _blocked_url(url: str) -> bool:
    lowered = (url or "").lower()
    return any(marker in lowered for marker in ("captcha", "/sorry/", "showcaptcha"))


def _run_lens(context: Any, path: Path, limit: int) -> Result:
    result = Result("lens", ENGINES_BY_KEY["lens"].name)
    url = f"https://lens.google.com/v3/upload?stcs={int(time.time() * 1000)}&ep=subb"
    try:
        response = context.request.post(
            url,
            multipart={
                "encoded_image": {
                    "name": "search.jpg",
                    "mimeType": "image/jpeg",
                    "buffer": path.read_bytes(),
                }
            },
            timeout=60_000,
        )
    except Exception as exc:
        result.status = "error"
        result.note = f"Google Lens could not be reached ({type(exc).__name__})."
        return result

    if _blocked_url(response.url) or _blocked(response.text()):
        result.status = "blocked"
        result.note = "Google asked for a captcha, so that search stopped."
        return result

    page = context.new_page()
    try:
        page.goto(response.url, wait_until="domcontentloaded", timeout=45_000)
        if _blocked_url(page.url):
            result.status = "blocked"
            result.note = "Google asked for a captcha, so that search stopped."
            return result
        page.wait_for_timeout(2000)
        try:
            page.wait_for_load_state("networkidle", timeout=8_000)
        except Exception:
            pass
        rendered = page.content()
    except Exception as exc:
        result.status = "error"
        result.note = f"Google Lens stopped early ({type(exc).__name__})."
        return result
    finally:
        try:
            page.close()
        except Exception:
            pass

    if _blocked(rendered):
        result.status = "blocked"
        result.note = "Google asked for a captcha, so that search stopped."
        return result
    result.pages, result.images = harvest(rendered, "lens", limit=limit)
    if not result.pages and not result.images:
        result.status = "empty"
        result.note = "Google Lens recognised the photo but named no public copies."
    return result


def _run_yandex(context: Any, path: Path, limit: int) -> Result:
    result = Result("yandex", ENGINES_BY_KEY["yandex"].name)
    page = context.new_page()
    try:
        page.goto(
            "https://yandex.com/images/", wait_until="domcontentloaded", timeout=45_000
        )
        picker = page.query_selector('input[type="file"]')
        if picker is None:
            result.status = "error"
            result.note = "Yandex did not offer an upload field."
            return result
        picker.set_input_files(str(path))
        if not _wait_for_yandex(page):
            result.status = (
                "blocked"
                if _blocked(page.content()) or _blocked_url(page.url)
                else "empty"
            )
            result.note = (
                "Yandex asked for a captcha, so that search stopped."
                if result.status == "blocked"
                else "Yandex accepted the copy but showed no result page."
            )
            return result
        page.wait_for_timeout(2500)
        rendered = page.content()
    except Exception as exc:
        result.status = "error"
        result.note = f"Yandex stopped early ({type(exc).__name__})."
        return result
    finally:
        try:
            page.close()
        except Exception:
            pass

    result.pages, result.images = harvest(rendered, "yandex", limit=limit)
    if not result.pages and not result.images:
        result.status = "empty"
        result.note = "Yandex recognised the photo but named no public copies."
    return result


def _wait_for_yandex(page: Any, timeout_ms: int = 30_000) -> bool:
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        url = page.url or ""
        if "rpt=imageview" in url or "cbir_id" in url:
            return True
        if _blocked_url(url):
            return False
        page.wait_for_timeout(500)
    return False


_RUNNERS: dict[str, Callable[[Any, Path, int], Result]] = {
    "lens": _run_lens,
    "yandex": _run_yandex,
}


def search(
    context: Any,
    photos: list[Path],
    settings: dict[str, Any] | None = None,
    *,
    limit: int = 100,
    runner: Callable[[str, Any, Path, int], Result] | None = None,
    log: Callable[[str, str], None] | None = None,
) -> list[Result]:
    """Run every enabled engine over the first few vault photos.

    One derivative per photo is written, uploaded and deleted; the vault file is
    only ever read. Results are merged per engine so the scan shows one row each.
    """
    settings = settings or {}
    engines = enabled_engines(settings)
    px = _clamp(settings.get("reverse_image_derivative_px", DERIVATIVE_PX), 160, 1024)
    max_photos = _clamp(settings.get("reverse_image_max_photos", 5), 1, 20)
    run = runner or (lambda key, ctx, path, cap: _RUNNERS[key](ctx, path, cap))

    merged: dict[str, Result] = {
        engine.key: Result(engine.key, engine.name) for engine in engines
    }
    chosen = [Path(photo) for photo in photos[:max_photos] if Path(photo).exists()]
    for photo in chosen:
        if log:
            names = ", ".join(engine.name for engine in engines)
            log(
                "info",
                f"Sending a {px}px copy with no metadata to {names} — the original "
                "stays on this computer.",
            )
        with tempfile.TemporaryDirectory(prefix="kidguard-upload-") as tmp:
            copy = Path(tmp) / "search.jpg"
            try:
                derivative(photo, copy, px)
                for engine in engines:
                    merged[engine.key].absorb(run(engine.key, context, copy, limit))
            finally:
                copy.unlink(missing_ok=True)
    return [merged[engine.key] for engine in engines]


def _clamp(value: Any, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return low
    return max(low, min(high, number))
