"""robots.txt handling, so a scan can say what it was allowed to fetch.

Facebook and Instagram ask crawlers away from every profile page. A parent
opening one public page in their own browser is not a crawler, so the default
policy fetches it once and records the objection; ``respect`` stops instead.
Either way the decision travels with the evidence.
"""

from __future__ import annotations

import threading
import time
from typing import Any
from urllib.parse import urlsplit

import httpx
from protego import Protego

USER_AGENT = "KidGuardLocal/1.0 (personal photo check on behalf of the parent)"
CACHE_SECONDS = 6 * 3600
FETCH_TIMEOUT = 6.0

POLICIES = ("user_initiated", "respect", "ignore")
DEFAULT_POLICY = "user_initiated"

_lock = threading.Lock()
_cache: dict[str, tuple[float, Any]] = {}


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def _fetch_rules(url: str) -> Any:
    """Download and parse one site's robots.txt, or None when it publishes none."""
    try:
        response = httpx.get(
            _origin(url) + "/robots.txt",
            timeout=FETCH_TIMEOUT,
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT},
        )
        if response.status_code == 200 and response.text.strip():
            return Protego.parse(response.text)
    except Exception:
        return None
    return None


def rules_for(url: str) -> Any:
    origin = _origin(url)
    with _lock:
        cached = _cache.get(origin)
        if cached and time.time() - cached[0] < CACHE_SECONDS:
            return cached[1]
    rules = _fetch_rules(url)
    with _lock:
        _cache[origin] = (time.time(), rules)
    return rules


def clear_cache() -> None:
    with _lock:
        _cache.clear()


def check(url: str, policy: str = DEFAULT_POLICY) -> tuple[bool, str]:
    """(may_fetch, plain-language reason) for one page."""
    if policy not in POLICIES:
        policy = DEFAULT_POLICY
    if policy == "ignore":
        return True, "robots.txt was not checked (the parent turned the check off)."
    rules = rules_for(url)
    if rules is None:
        return True, "No robots.txt published for this site."
    try:
        allowed = bool(rules.can_fetch(url, USER_AGENT))
    except Exception:
        return True, "robots.txt could not be read, so the page was fetched once."
    if allowed:
        return True, "robots.txt allows this page."
    if policy == "respect":
        return False, (
            "robots.txt asks crawlers not to fetch this page. KidGuard stopped. "
            "Open the page yourself in your browser, or allow user-initiated "
            "scans in Settings."
        )
    return True, (
        "robots.txt asks crawlers not to fetch this page; it was fetched once, on "
        "your instruction, as you would in your own browser."
    )
