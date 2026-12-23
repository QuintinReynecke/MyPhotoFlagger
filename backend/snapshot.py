"""Self-contained copy of the page that carried a finding.

A screenshot proves what the page *looked* like; it does not survive zooming,
and it is unreadable to a screen reader or a text search. Platforms also take
pages down, so the evidence has to keep working offline. This module saves the
page as one HTML file with its images inlined, the same idea ArchiveBox and
monolith implement, built here on Playwright plus Pillow so nothing extra has
to be installed or trusted.
"""

from __future__ import annotations

import base64
import io
import logging
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import urljoin

from PIL import Image

logger = logging.getLogger("kidguard.snapshot")

INLINE_MAX_PIXELS = 900
INLINE_QUALITY = 72
MAX_IMAGES = 60
MAX_TOTAL_BYTES = 12_000_000

_IMG_TAG = re.compile(r"<img\b[^>]*>", re.IGNORECASE)
# (?<![-\w]) keeps ``data-src`` from being read as ``src``; a lazy-loader that
# leaves both attributes would otherwise keep a remote URL in the saved file.
_SRC_ATTR = re.compile(
    r"""(?<![-\w])src\s*=\s*(["'])(.*?)\1""", re.IGNORECASE | re.DOTALL
)
_SRCSET_ATTR = re.compile(
    r"""\s*(?<![-\w])srcset\s*=\s*(["']).*?\1""", re.IGNORECASE | re.DOTALL
)
_LAZY_ATTR = re.compile(
    r"""\s*data-(?:src|original|lazy-src|srcset)\s*=\s*(["'])(.*?)\1""",
    re.IGNORECASE | re.DOTALL,
)
_STYLE_ATTR = re.compile(r"""(style\s*=\s*)(["'])(.*?)\2""", re.IGNORECASE | re.DOTALL)
_STYLE_URL = re.compile(r"""url\(\s*(["']?)(.*?)\1\s*\)""", re.IGNORECASE)


def _as_data_uri(raw: bytes, *, max_pixels: int = INLINE_MAX_PIXELS) -> str | None:
    """Shrink one image and return it as a JPEG data URI, or None if unusable."""
    try:
        image = Image.open(io.BytesIO(raw))
        image.load()
    except Exception:
        return None
    if image.mode not in ("RGB", "L"):
        image = image.convert("RGB")
    if max(image.size) > max_pixels:
        image.thumbnail((max_pixels, max_pixels), Image.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=INLINE_QUALITY, optimize=True)
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


class _Inliner:
    """Turns remote image URLs into data URIs, once each, within a byte budget."""

    def __init__(
        self,
        fetch: Callable[[str], bytes | None],
        *,
        base_url: str = "",
        max_images: int = MAX_IMAGES,
        max_total_bytes: int = MAX_TOTAL_BYTES,
    ) -> None:
        self.fetch = fetch
        self.base_url = base_url
        self.max_images = max_images
        self.budget = max_total_bytes
        self.count = 0
        self.cache: dict[str, str] = {}

    def data_uri(self, src: str) -> str | None:
        """Return a data URI for one URL, or None to leave it untouched."""
        src = (src or "").strip()
        if not src or src.startswith("data:"):
            return None
        absolute = urljoin(self.base_url, src) if self.base_url else src
        if absolute in self.cache:
            return self.cache[absolute]
        if self.count >= self.max_images or self.budget <= 0:
            return None
        try:
            raw = self.fetch(absolute)
        except Exception as exc:
            logger.debug("snapshot: could not fetch %s: %s", absolute, exc)
            return None
        if not raw or len(raw) > self.budget:
            return None
        uri = _as_data_uri(raw)
        if uri is None:
            return None
        self.budget -= len(raw)
        self.count += 1
        self.cache[absolute] = uri
        return uri


def _rewrite_img(tag: str, inliner: _Inliner) -> str:
    """Inline one <img> and drop every attribute that could reload it remotely."""
    match = _SRC_ATTR.search(tag)
    candidates = [match.group(2)] if match else []
    # Lazy loaders park the real URL in data-src and only copy it into src on
    # scroll, so a page captured mid-load would otherwise lose its images.
    candidates += [lazy.group(2) for lazy in _LAZY_ATTR.finditer(tag)]
    uri = next((found for found in map(inliner.data_uri, candidates) if found), None)

    cleaned = _SRCSET_ATTR.sub("", tag)
    cleaned = _LAZY_ATTR.sub("", cleaned)
    if uri is None:
        return cleaned
    if _SRC_ATTR.search(cleaned):
        return _SRC_ATTR.sub(
            lambda found: f"src={found.group(1)}{uri}{found.group(1)}", cleaned, count=1
        )
    return cleaned.replace("<img", f'<img src="{uri}"', 1)


def _rewrite_style(match: re.Match[str], inliner: _Inliner) -> str:
    """Inline CSS background images so banners are not left as dead links."""

    def replace(url_match: re.Match[str]) -> str:
        uri = inliner.data_uri(url_match.group(2))
        return f'url("{uri}")' if uri else url_match.group(0)

    quote = match.group(2)
    return f"{match.group(1)}{quote}{_STYLE_URL.sub(replace, match.group(3))}{quote}"


def inline_images(
    html: str,
    fetch: Callable[[str], bytes | None],
    *,
    base_url: str = "",
    max_images: int = MAX_IMAGES,
    max_total_bytes: int = MAX_TOTAL_BYTES,
) -> tuple[str, int]:
    """Inline every image reference. Returns (html, number of images inlined)."""
    inliner = _Inliner(
        fetch, base_url=base_url, max_images=max_images, max_total_bytes=max_total_bytes
    )
    result = _IMG_TAG.sub(lambda match: _rewrite_img(match.group(0), inliner), html)
    result = _STYLE_ATTR.sub(lambda match: _rewrite_style(match, inliner), result)
    return result, inliner.count


def _fetch_with(page: Any) -> Callable[[str], bytes | None]:
    """Fetch through the browser context, so cookies and headers match the scan."""

    def fetch(url: str) -> bytes | None:
        if not url.lower().startswith(("http://", "https://")):
            return None
        try:
            response = page.context.request.get(url, timeout=15_000)
        except Exception:
            return None
        if not response.ok:
            return None
        return response.body()

    return fetch


def capture(page: Any, *, url: str = "", max_images: int = MAX_IMAGES) -> bytes | None:
    """Return a single-file HTML snapshot of the current page, or None."""
    try:
        html = page.content()
    except Exception as exc:
        logger.warning("snapshot: could not read page content: %s", exc)
        return None
    if not html:
        return None
    page_url = url or getattr(page, "url", "") or ""
    body, inlined = inline_images(
        html, _fetch_with(page), base_url=page_url, max_images=max_images
    )
    banner = (
        "<!-- KidGuard Local evidence snapshot.\n"
        f"     Page: {page_url}\n"
        "     Images inlined so this file still shows the page after it is taken down.\n"
        "     Nothing in this file was uploaded anywhere. -->\n"
    )
    logger.info("snapshot: %s with %d inlined image(s)", page_url or "(page)", inlined)
    return (banner + body).encode("utf-8", errors="replace")
