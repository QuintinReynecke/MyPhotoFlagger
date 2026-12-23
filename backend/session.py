"""The one-button flow: upload photos, search everywhere, keep nothing.

Photos added here are marked ephemeral. They live just long enough to be
compared, then the search deletes them — the only copy that survives is the
reference image inside a finding's own evidence folder, because that copy is
the proof.
"""

from __future__ import annotations

from typing import Any

import database
import discovery
import paths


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


def engines_available(settings: dict[str, Any]) -> list[str]:
    """Everything KidGuard is allowed to use right now, widest reach first."""
    consent = bool(settings.get("allow_photo_upload_for_search", False))
    keys = ["expand"]
    if consent:
        keys = ["lens", "yandex", "expand"]
    return keys


def state() -> dict[str, Any]:
    settings = database.get_settings()
    snapshot = discovery.discovery_manager.snapshot()
    return {
        "photos": uploads(),
        "consent": bool(settings.get("allow_photo_upload_for_search", False)),
        "engines": snapshot.get("engines", []),
        "available_engines": engines_available(settings),
        "scan": snapshot,
        "saved_sites": len(
            [entry for entry in database.list_watchlist() if entry.get("active")]
        ),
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

    request = discovery.DiscoveryRequest(
        photo_ids=[int(photo["id"]) for photo in photos],
        engines=engines,
        seed_urls=[],
        purge_uploads=True,
    )
    try:
        return discovery.discovery_manager.start(request)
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
