"""Public archive fallback for pages that only show a login wall.

Facebook and Instagram answer a logged-out visitor with a login wall, but
archive.org keeps public captures of those same pages. When the live view yields
nothing, the scanner opens the archived copy instead — the same public page, as
it was served, preserved by a nonprofit. No account, no cookie, no bypass.
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.parse
import urllib.request
from typing import Any

AVAILABILITY_URL = "https://archive.org/wayback/available"
USER_AGENT = "Mozilla/5.0 (compatible; KidGuardLocal/1.0; local-only)"
TIMEOUT_SECONDS = 15.0

_TRANSIENT = object()

_cache: dict[str, str | None] = {}
_lock = threading.Lock()


def snapshot_for(url: str, *, timeout: float = TIMEOUT_SECONDS) -> str | None:
    """Return an archive.org snapshot URL for this page, or None if there is none."""
    if not url.startswith(("http://", "https://")):
        return None
    if is_archived(url):
        return None
    with _lock:
        if url in _cache:
            return _cache[url]
    snapshot = _lookup(url, timeout=timeout)
    if snapshot is _TRANSIENT:
        # A timeout is not an answer: ask again next time instead of remembering
        # a "no" that was never true.
        return None
    with _lock:
        _cache[url] = snapshot
    return snapshot


def is_archived(url: str) -> bool:
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    return host == "web.archive.org" or host.endswith(".archive.org")


def _lookup(url: str, *, timeout: float) -> str | object | None:
    query = AVAILABILITY_URL + "?" + urllib.parse.urlencode({"url": _query_form(url)})
    for attempt in range(2):
        payload = _fetch(query, timeout=timeout)
        if payload is _TRANSIENT:
            if attempt == 0:
                time.sleep(1.5)
                continue
            return _TRANSIENT
        return _snapshot_from_payload(payload)
    return _TRANSIENT


def _fetch(query: str, *, timeout: float) -> Any:
    request = urllib.request.Request(  # noqa: S310 - fixed https endpoint
        query,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return json.load(response)
    except Exception:
        return _TRANSIENT


def _query_form(url: str) -> str:
    """The archive's own lookup wants the bare address, not a browser URL.

    Asking with the full ``https://www.…`` form makes their service hit its
    five-second client timeout; the bare form answers immediately.
    """
    parsed = urllib.parse.urlparse(url)
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    form = host + (parsed.path or "/")
    if parsed.query:
        form += "?" + parsed.query
    return form


def _snapshot_from_payload(payload: Any) -> str | None:
    if not isinstance(payload, dict):
        return None
    snapshots = payload.get("archived_snapshots")
    if not isinstance(snapshots, dict):
        return None
    closest = snapshots.get("closest")
    if not isinstance(closest, dict):
        return None
    if not closest.get("available"):
        return None
    if str(closest.get("status")) != "200":
        return None
    snapshot = str(closest.get("url") or "")
    if not snapshot.startswith(("http://", "https://")):
        return None
    return snapshot


_ARCHIVE_PAGE = re.compile(
    r"^https?://web\.archive\.org/web/(\d{14})(?:[a-z_]{2,6})?/", re.I
)


def media_url(page_url: str, image_url: str) -> str:
    """Point an image at the archived copy when the page itself is archived.

    An archived profile still lists the original CDN links, and Instagram's are
    signed and expire within minutes. archive.org stores its own copy of every
    image it captured, addressed as ``/web/<stamp>im_/<original>``, and that copy
    does not expire.
    """
    if not image_url.startswith(("http://", "https://")):
        return image_url
    if is_archived(image_url):
        return image_url
    match = _ARCHIVE_PAGE.match(page_url or "")
    if not match:
        return image_url
    return f"https://web.archive.org/web/{match.group(1)}im_/{image_url}"


def repair_media(url: str) -> str | None:
    """Find the image's own capture when the page's crawl timestamp has none.

    Wayback rewrites an image to the timestamp of the page it appeared on.
    Instagram's CDN links are signed and short-lived, so the image is often
    captured in a neighbouring crawl rather than that exact one — the rewritten
    address 404s while the bytes exist one timestamp away.
    """
    match = _ARCHIVE_PAGE.match(url)
    if not match:
        return None
    original = url[match.end() :]
    if not original.startswith(("http://", "https://")):
        return None
    snapshot = snapshot_for(original)
    if not snapshot:
        return None
    found = _ARCHIVE_PAGE.match(snapshot)
    if not found or found.group(1) == match.group(1):
        return None
    return f"https://web.archive.org/web/{found.group(1)}im_/{original}"


def reset_cache() -> None:
    with _lock:
        _cache.clear()
