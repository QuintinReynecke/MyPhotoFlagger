"""Who published this page: author, site name and date from the HTML itself.

The evidence dashboard asks "who posted the photo". A page title is a poor
answer ("Photos | Facebook"); trafilatura reads the author, site name and
publication date the page actually declares.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("kidguard.extract")


# Pages emit junk in author fields (Wikipedia says "Authority control databases").
_GENERIC_AUTHORS = {
    "admin",
    "administrator",
    "anonymous",
    "author",
    "authority control databases",
    "editor",
    "facebook",
    "instagram",
    "unknown",
    "user",
    "webmaster",
    "wordpress",
}


def _clean_author(value: str) -> str:
    name = " ".join(value.split())
    if not 2 <= len(name) <= 60:
        return ""
    if name.lower().strip(".") in _GENERIC_AUTHORS:
        return ""
    if "http" in name.lower() or "|" in name or "©" in name:
        return ""
    if sum(char.isalpha() for char in name) < 2:
        return ""
    return name


def page_identity(html: str, url: str = "") -> dict[str, Any]:
    """Metadata the page declares about its own author. Never raises."""
    identity: dict[str, Any] = {
        "author": "",
        "sitename": "",
        "title": "",
        "date": "",
    }
    if not html:
        return identity
    try:
        from trafilatura.metadata import extract_metadata
    except Exception:
        return identity
    try:
        meta = extract_metadata(html, default_url=url or None, extensive=True)
    except Exception as exc:
        logger.debug("metadata extraction failed for %s: %s", url, exc)
        return identity
    if meta is None:
        return identity
    for field in identity:
        value = getattr(meta, field, None)
        if value:
            identity[field] = str(value).strip()[:200]
    identity["author"] = _clean_author(identity["author"])
    return identity


def best_author(html: str, url: str = "") -> str:
    """The most specific name the page gives for whoever published it."""
    identity = page_identity(html, url)
    return identity["author"] or identity["sitename"] or ""
