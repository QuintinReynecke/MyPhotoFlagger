"""The one button: a photo in, every public appearance out.

Zero setup on purpose. There is no account to create, no login, no cookie file to
import and no extension to pair. The parent drops a photo, optionally types a few
words (a school name, a club tag), and presses Scan. KidGuard then:

1. opens every public surface it knows about — the platform front pages, the
   links the parent saved, and the link they pasted;
2. asks a public search engine which pages mention the typed words, one query
   per platform, so nothing is left to "you must log in first";
3. compares every picture it finds against the vault on this computer.

Only words ever leave the machine. The photo does not.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

import database
import discovery
import evidence
import sources
import text_pivot


class ScanAllError(RuntimeError):
    """Shown verbatim to the parent, so keep it a sentence they can act on."""


def queries_preview(keywords: str, settings: dict[str, Any] | None = None) -> list[str]:
    """The exact queries a scan would send, so the parent can see them first."""
    settings = settings or database.get_settings()
    return text_pivot.platform_queries(
        keywords, limit=int(settings.get("scan_all_max_queries", 12))
    )


def add_url(url: str) -> dict[str, Any]:
    """Remember a pasted public link, without creating a duplicate."""
    target = database.normalize_media_url(url)
    for entry in database.list_watchlist():
        if database.normalize_media_url(str(entry.get("url") or "")) == target:
            return entry
    label = (urlparse(url).netloc or url)[:120]
    return database.add_watchlist_entry(label, url, discovered_via="pasted")


def start(*, url: str = "", keywords: str = "") -> dict[str, Any]:
    """Start the one-button scan and return its live status."""
    settings = database.get_settings()
    if not database.list_vault_photos():
        raise ScanAllError("Add a photo first — then KidGuard can look for it.")
    if discovery.discovery_manager.is_running():
        raise ScanAllError(
            "A scan is already running. Wait for it to finish, or press Stop."
        )

    keywords = (keywords or str(settings.get("text_pivot_keywords") or "")).strip()
    seeds = sources.scan_seeds()
    entry: dict[str, Any] | None = None
    if url:
        entry = add_url(url)
        seeds = [entry["url"], *(seed for seed in seeds if seed != entry["url"])]

    cleared = evidence.clear_pending_findings()
    request = discovery.DiscoveryRequest(
        engines=["expand"],
        seed_urls=seeds,
        keywords=keywords,
        fan_out=bool(keywords),
        link_depth=int(settings.get("link_follow_depth", 2)),
        max_pages=int(settings.get("scan_all_max_pages", 60)),
    )
    try:
        scan_id = discovery.discovery_manager.start(request)
    except RuntimeError as exc:
        raise ScanAllError(str(exc)) from exc
    discovery.discovery_manager.mark_cleared(cleared)
    return {
        "scan_id": scan_id,
        "entry": entry,
        "keywords": keywords,
        "queries": queries_preview(keywords, settings),
        "status": discovery.discovery_manager.snapshot(),
    }


def status() -> dict[str, Any]:
    """Live progress plus the settings the home screen echoes back."""
    settings = database.get_settings()
    snapshot = discovery.discovery_manager.snapshot()
    keywords = str(
        snapshot.get("keywords") or settings.get("text_pivot_keywords") or ""
    )
    return {
        **snapshot,
        "keywords": keywords,
        "queries": queries_preview(keywords, settings),
        "saved_sites": len(sources.roster_entries()),
        "vault_photos": len(database.list_vault_photos()),
    }


def stop() -> dict[str, Any]:
    stopped = discovery.discovery_manager.stop()
    return {"stopped": stopped, **status()}


def save_keywords(keywords: str) -> dict[str, Any]:
    """Autosave the optional keyword field, so the next scan reuses it."""
    cleaned = " ".join((keywords or "").split())[:400]
    database.update_settings({"text_pivot_keywords": cleaned})
    return {"keywords": cleaned, "queries": queries_preview(cleaned)}
