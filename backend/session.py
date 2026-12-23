"""The one-button flow: upload a photo, search everywhere, compare, then finish.

Photos added here are marked ephemeral. They survive the search so the parent
can hold their own picture next to what was found, and are deleted when the
parent finishes the session — the only copy that outlives that is the reference
image inside a finding's own evidence folder, because that copy is the proof.
"""

from __future__ import annotations

from typing import Any

import database
import discovery
import evidence
import paths
import sources


class QuickScanError(RuntimeError):
    """Shown verbatim to the parent, so keep it a sentence they can act on."""


def uploads() -> list[dict[str, Any]]:
    return database.list_ephemeral_photos()


def purge_uploads() -> dict[str, Any]:
    """Delete the uploaded photos and their derived data. Findings stay."""
    photos = database.list_ephemeral_photos()
    result = database.purge_ephemeral_photos()
    for photo in photos:
        path = paths.from_rel(photo.get("rel_path"))
        if path is not None:
            path.unlink(missing_ok=True)
    return {**result, "photos": len(photos)}


def clear_earlier_findings() -> int:
    """Start a new search from a blank list.

    Pending findings belong to the previous search and would only clutter the
    new one, so they go — with their evidence copies, which are still in
    ``evidence/pending``. Verified leaks keep their locked evidence and false
    positives stay in the ignore list, because the parent made a decision on
    those.
    """
    removed = 0
    for match in database.list_matches(status="pending"):
        evidence.remove_evidence(match)
        if database.delete_match(int(match["id"])):
            removed += 1
    return removed


def engines_available(settings: dict[str, Any]) -> list[str]:
    """Everything KidGuard is allowed to use right now, widest reach first.

    The settings roster decides: with *Internet* switched off only the sites the
    parent chose are opened, and the image search engines stay silent.
    """
    return sources.engines_for(settings)


def state() -> dict[str, Any]:
    settings = database.get_settings()
    snapshot = discovery.discovery_manager.snapshot()
    return {
        "photos": uploads(),
        "consent": bool(settings.get("allow_photo_upload_for_search", False)),
        "engines": snapshot.get("engines", []),
        "available_engines": engines_available(settings),
        "scan": snapshot,
        "saved_sites": len(sources.roster_entries()),
        "vault_photos": len(database.list_vault_photos()),
    }


def start_quick_scan(engine_keys: list[str] | None = None) -> int:
    settings = database.get_settings()
    photos = uploads()
    if not photos:
        raise QuickScanError("Add a photo first — then KidGuard can look for it.")
    if discovery.discovery_manager.is_running():
        raise QuickScanError("A search is already running.")

    engines = [key for key in (engine_keys or []) if key in discovery.ENGINES_BY_KEY]
    if not engines:
        engines = engines_available(settings)

    cleared = clear_earlier_findings()
    request = discovery.DiscoveryRequest(
        photo_ids=[int(photo["id"]) for photo in photos],
        engines=engines,
        seed_urls=[],
    )
    try:
        scan_id = discovery.discovery_manager.start(request)
        discovery.discovery_manager.mark_cleared(cleared)
        return scan_id
    except RuntimeError as exc:
        message = str(exc)
        if "watchlist" in message or "seed URL" in message:
            raise QuickScanError(
                "To look beyond the sites you saved, KidGuard has to ask the "
                "image search engines — that needs the internet search turned on."
            ) from exc
        if "reference photo" in message:
            raise QuickScanError(
                "Add a photo first — then KidGuard can look for it."
            ) from exc
        raise QuickScanError(message) from exc


def stop_quick_scan() -> bool:
    return discovery.discovery_manager.stop()


def finish() -> dict[str, Any]:
    """End the session: delete the uploads and clear the report."""
    if discovery.discovery_manager.is_running():
        raise QuickScanError("Stop the search before finishing the session.")
    deleted = purge_uploads()
    discovery.discovery_manager.reset()
    return {**state(), "deleted_uploads": deleted["photos"]}
