"""The roster of places KidGuard can check.

Settings shows this list: one row per platform, one for the open Internet, plus
whatever the parent adds. A row is only a target — scanning happens in
``scanner.py``. Switching a row off is how the parent says "do not look there";
that is the only thing standing between the roster and a scan.
"""

from __future__ import annotations

import uuid
from typing import Any
from urllib.parse import urlparse

import database
import platforms

# What the settings list shows next to each row. `healthy` drives the dot:
# green means "this scan can read it", amber means "it will likely block us".
STATUS_LABELS: dict[str, tuple[str, str, bool]] = {
    "connected": ("Connected", "{images} photos checked", True),
    "ready": ("Ready", "Image search engines are switched on", True),
    "empty": ("Opened, no photos", "The page loaded but held no photos", False),
    "blocked": (
        "Login wall",
        "Blocked the public view — your own session can read more",
        False,
    ),
    "error": ("Could not open", "The page did not load", False),
    "never": ("Not checked yet", "Run a scan to test it", False),
    "needs_permission": (
        "Needs your permission",
        "The search engines only answer if the photo is sent to them",
        False,
    ),
}


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").lower().removeprefix("www.")


def _internet_status(consent: bool) -> str:
    return "ready" if consent else "needs_permission"


def _coverage_detail(images: int, walked: int, total: int | None) -> str:
    """Say how deep the scan reached, not just how many images it saw."""
    posts = f"{walked} post{'' if walked == 1 else 's'}"
    if total:
        posts += f" of ~{int(total)}"
    return f"{images} image{'' if images == 1 else 's'} checked from {posts} walked"


def _status_key(row: dict[str, Any], consent: bool) -> str:
    if row.get("kind") == "internet":
        return _internet_status(consent)
    stored = str(row.get("last_status") or "")
    images = int(row.get("last_images") or 0)
    if not stored:
        return "never"
    if stored in {"ok", "partial"}:
        return "connected" if images else "empty"
    if stored == "empty":
        return "empty"
    if stored == "login_wall":
        return "blocked"
    return "error"


def list_sites() -> list[dict[str, Any]]:
    """Catalogue rows with a status the parent can read at a glance."""
    consent = bool(database.get_settings().get("allow_photo_upload_for_search", False))
    report: list[dict[str, Any]] = []
    for row in database.list_sites():
        key = _status_key(row, consent)
        label, detail, healthy = STATUS_LABELS[key]
        enabled = bool(row.get("enabled"))
        if not enabled:
            detail = "Switched off — not checked"
            healthy = False
        elif key == "connected" and int(row.get("last_walked") or 0):
            detail = _coverage_detail(
                int(row.get("last_images") or 0),
                int(row.get("last_walked") or 0),
                row.get("last_walk_total"),
            )
        report.append(
            {
                "id": int(row["id"]),
                "key": row["key"],
                "name": row["name"],
                "url": row.get("url") or "",
                "host": _host(row.get("url") or ""),
                "kind": row.get("kind") or "platform",
                "builtin": bool(row.get("builtin")),
                "enabled": bool(row.get("enabled")),
                "status": key,
                "status_label": label,
                "status_detail": detail.format(images=int(row.get("last_images") or 0)),
                "healthy": healthy,
                "last_checked_at": row.get("last_checked_at"),
                "last_images": int(row.get("last_images") or 0),
                "last_walked": int(row.get("last_walked") or 0),
                "last_walk_total": (
                    int(row["last_walk_total"]) if row.get("last_walk_total") else None
                ),
                "last_findings": int(row.get("last_findings") or 0),
            }
        )
    return report


def add_site(name: str, url: str) -> dict[str, Any]:
    """Add a place the parent found. Re-adding an existing URL just switches it on."""
    url = (url or "").strip()
    name = (name or "").strip()
    if not url.startswith(("http://", "https://")):
        raise ValueError("Paste a full web address, starting with http:// or https://.")
    host = _host(url)
    if not host:
        raise ValueError("That web address does not look like a page.")
    target = database.normalize_media_url(url)
    for row in database.list_sites():
        if row.get("url") and database.normalize_media_url(row["url"]) == target:
            database.update_site(int(row["id"]), enabled=1)
            return {"created": False, "site": database.get_site(int(row["id"]))}
    row = database.add_site(
        key=f"custom-{uuid.uuid4().hex[:8]}",
        name=name or host,
        url=url,
        kind="site",
        enabled=1,
        builtin=0,
    )
    return {"created": True, "site": row}


def set_enabled(site_id: int, enabled: bool) -> dict[str, Any] | None:
    row = database.update_site(site_id, enabled=1 if enabled else 0)
    return row


def select_all(enabled: bool) -> int:
    return database.set_all_sites_enabled(enabled)


def clear_all() -> dict[str, int]:
    """Start from scratch: drop what the parent added and switch the roster off.

    Saved profile links go too — the point is an empty list. The built-in
    roster stays visible (switched off) so the app is not left with nothing to
    switch back on.
    """
    saved = 0
    for entry in database.list_watchlist():
        if database.delete_watchlist_entry(int(entry["id"])):
            saved += 1
    removed = database.delete_custom_sites()
    database.set_all_sites_enabled(False)
    return {"custom_removed": removed, "saved_removed": saved}


def restore_defaults() -> int:
    return database.restore_default_sites()


def internet_enabled() -> bool:
    row = database.get_site_by_key("internet")
    return bool(row and row.get("enabled"))


def engines_for(settings: dict[str, Any]) -> list[str]:
    """Which engines the parent's choices allow right now, widest reach first."""
    consent = bool(settings.get("allow_photo_upload_for_search", False))
    if internet_enabled() and consent:
        return ["lens", "yandex", "expand"]
    return ["expand"]


def scan_seeds(limit: int = 20) -> list[str]:
    """Where a scan starts: the parent's own profile links first, then the roster.

    A platform whose public profile the parent already saved is skipped — the
    profile is a better target than the platform's front page.
    """
    seeds: list[str] = []
    covered: set[str] = set()
    for entry in database.list_watchlist():
        url = str(entry.get("url") or "")
        if entry.get("active") and url.startswith("http"):
            seeds.append(url)
            covered.add(platforms.detect(url).key)
    for row in database.list_sites():
        if not row.get("enabled") or row.get("kind") == "internet":
            continue
        url = str(row.get("url") or "")
        if not url.startswith("http"):
            continue
        if row.get("kind") == "platform" and row.get("key") in covered:
            continue
        seeds.append(url)
    return seeds[:limit]


def roster_entries() -> list[dict[str, Any]]:
    """Scan entries for everything the parent left switched on."""
    covered: set[str] = set()
    saved: list[dict[str, Any]] = []
    for entry in database.list_watchlist():
        url = str(entry.get("url") or "")
        if entry.get("active") and url.startswith("http"):
            saved.append(entry)
            covered.add(platforms.detect(url).key)
    entries: list[dict[str, Any]] = list(saved)
    for row in database.list_sites():
        if not row.get("enabled") or row.get("kind") == "internet":
            continue
        url = str(row.get("url") or "")
        if not url.startswith("http"):
            continue
        if row.get("kind") == "platform" and row.get("key") in covered:
            continue
        entries.append(
            {
                "id": None,
                "label": row["name"],
                "url": url,
                "active": 1,
                "platform": row["key"] if row.get("kind") == "platform" else "",
                "site_id": int(row["id"]),
            }
        )
    return entries


def seed_entries(seeds: list[str]) -> list[dict[str, Any]]:
    """Label each seed so the checklist reads like places, not URLs."""
    sites = database.list_sites()
    saved = {
        database.normalize_media_url(str(entry.get("url") or "")): entry
        for entry in database.list_watchlist()
    }
    entries: list[dict[str, Any]] = []
    for url in seeds:
        target = database.normalize_media_url(url)
        site = next(
            (
                row
                for row in sites
                if row.get("url") and database.normalize_media_url(row["url"]) == target
            ),
            None,
        )
        if site is not None:
            entries.append(
                {
                    "label": site["name"],
                    "url": url,
                    "platform": site["key"] if site.get("kind") == "platform" else "",
                    "site_id": int(site["id"]),
                }
            )
            continue
        saved_entry = saved.get(target)
        if saved_entry is not None:
            entries.append(
                {
                    "label": saved_entry.get("label") or url,
                    "url": url,
                    "platform": saved_entry.get("platform") or "",
                    "watchlist_id": int(saved_entry["id"]),
                }
            )
            continue
        entries.append({"label": _host(url) or url, "url": url, "platform": ""})
    return entries


def record_outcome(source: dict[str, Any]) -> None:
    """Write one finished page's result onto the catalogue row it came from."""
    rows = database.list_sites()
    target: dict[str, Any] | None = None
    site_id = source.get("site_id")
    if site_id:
        target = next((row for row in rows if int(row["id"]) == int(site_id)), None)
    if target is None and source.get("url"):
        wanted = database.normalize_media_url(str(source["url"]))
        target = next(
            (
                row
                for row in rows
                if row.get("url") and database.normalize_media_url(row["url"]) == wanted
            ),
            None,
        )
    if target is None:
        platform_key = str(source.get("platform") or "")
        if not platform_key and source.get("url"):
            platform_key = platforms.detect(str(source["url"])).key
        target = next(
            (
                row
                for row in rows
                if row.get("kind") == "platform"
                and row.get("builtin")
                and row.get("key") == platform_key
            ),
            None,
        )
    if target is None:
        return
    database.update_site(
        int(target["id"]),
        last_checked_at=database.utcnow(),
        last_status=str(source.get("status") or "ok"),
        last_message=str(source.get("note") or ""),
        last_images=int(source.get("images") or 0),
        last_findings=int(source.get("matches") or 0),
        last_walked=int(source.get("walked") or 0),
        last_walk_total=(
            int(source["walk_total"]) if source.get("walk_total") else None
        ),
    )


def record_engines(runs: list[Any]) -> None:
    """Fill the Internet row from what the image-search engines returned."""
    row = database.get_site_by_key("internet")
    if row is None:
        return
    images = 0
    pages = 0
    failed = 0
    for run in runs:
        images += len(getattr(run, "images", []) or [])
        pages += len(getattr(run, "pages", []) or [])
        if getattr(run, "error", None):
            failed += 1
    if not runs:
        status = "error" if failed else "empty"
    else:
        status = "ok" if (pages or images) else "empty"
    database.update_site(
        int(row["id"]),
        last_checked_at=database.utcnow(),
        last_status=status,
        last_message=f"{pages} page(s) and {images} photo(s) proposed",
        last_images=images,
    )
