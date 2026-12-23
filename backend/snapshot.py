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

_IMG_SRC = re.compile(
    r"""(<img\b[^>]*?\bsrc\s*=\s*)(["'])(.*?)\2""", re.IGNORECASE | re.DOTALL
)
_SRCSET = re.compile(r"""\s\bsrcset\s*=\s*(["']).*?\1""", re.IGNORECASE | re.DOTALL)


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


def inline_images(
    html: str,
    fetch: Callable[[str], bytes | None],
    *,
    base_url: str = "",
    max_images: int = MAX_IMAGES,
    max_total_bytes: int = MAX_TOTAL_BYTES,
) -> tuple[str, int]:
    """Replace remote <img src> values with data URIs. Returns (html, inlined)."""
    seen: dict[str, str] = {}
    budget = max_total_bytes
    inlined = 0

    def replace(match: re.Match[str]) -> str:
        nonlocal budget, inlined
        prefix, quote, src = match.group(1), match.group(2), match.group(3).strip()
        if not src or src.startswith("data:"):
            return match.group(0)
        absolute = urljoin(base_url, src) if base_url else src
        if absolute in seen:
            return f"{prefix}{quote}{seen[absolute]}{quote}"
        if inlined >= max_images or budget <= 0:
            return match.group(0)
        try:
            raw = fetch(absolute)
        except Exception as exc:
            logger.debug("snapshot: could not fetch %s: %s", absolute, exc)
            return match.group(0)
        if not raw or len(raw) > budget:
            return match.group(0)
        uri = _as_data_uri(raw)
        if uri is None:
            return match.group(0)
        budget -= len(raw)
        inlined += 1
        seen[absolute] = uri
        return f"{prefix}{quote}{uri}{quote}"

    result = _SRCSET.sub("", html)
    result = _IMG_SRC.sub(replace, result)
    return result, inlined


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
