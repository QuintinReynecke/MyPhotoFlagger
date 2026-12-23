"""SQLite persistence layer for KidGuard Local.

The database lives on the parent's own disk (``data/kidguard.db``). Nothing in
this module talks to a network.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

import paths

SCHEMA = """
CREATE TABLE IF NOT EXISTS vault_photos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    filename TEXT NOT NULL,
    rel_path TEXT NOT NULL UNIQUE,
    phash TEXT NOT NULL,
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    face_count INTEGER NOT NULL DEFAULT 0,
    byte_size INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS face_embeddings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vault_photo_id INTEGER NOT NULL REFERENCES vault_photos(id) ON DELETE CASCADE,
    embedding BLOB NOT NULL,
    det_score REAL NOT NULL DEFAULT 0,
    bbox TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS watchlist (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    label TEXT NOT NULL,
    url TEXT NOT NULL UNIQUE,
    active INTEGER NOT NULL DEFAULT 1,
    last_scanned_at TEXT,
    last_scan_status TEXT,
    last_scan_message TEXT,
    platform TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    watchlist_count INTEGER NOT NULL DEFAULT 0,
    pages_scanned INTEGER NOT NULL DEFAULT 0,
    images_scanned INTEGER NOT NULL DEFAULT 0,
    matches_found INTEGER NOT NULL DEFAULT 0,
    login_walls INTEGER NOT NULL DEFAULT 0,
    message TEXT,
    log TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS matches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id INTEGER REFERENCES scans(id) ON DELETE SET NULL,
    vault_photo_id INTEGER NOT NULL REFERENCES vault_photos(id) ON DELETE CASCADE,
    watchlist_id INTEGER REFERENCES watchlist(id) ON DELETE SET NULL,
    watchlist_label TEXT NOT NULL DEFAULT '',
    account_name TEXT NOT NULL DEFAULT '',
    page_title TEXT NOT NULL DEFAULT '',
    page_url TEXT NOT NULL,
    domain TEXT NOT NULL DEFAULT '',
    image_url TEXT NOT NULL,
    match_type TEXT NOT NULL,
    confidence REAL NOT NULL,
    phash_distance INTEGER NOT NULL DEFAULT 64,
    face_similarity REAL,
    reason TEXT NOT NULL DEFAULT '',
    screenshot_rel TEXT,
    image_rel TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    discovered_at TEXT NOT NULL,
    reviewed_at TEXT,
    evidence_dir TEXT,
    bundle_rel TEXT,
    platform TEXT NOT NULL DEFAULT '',
    scan_url TEXT NOT NULL DEFAULT '',
    capture_tier TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS dismissed (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id INTEGER,
    vault_photo_id INTEGER NOT NULL,
    found_phash TEXT NOT NULL,
    image_url TEXT NOT NULL,
    page_url TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_matches_discovered ON matches(discovered_at DESC);
CREATE INDEX IF NOT EXISTS idx_matches_status ON matches(status);
CREATE INDEX IF NOT EXISTS idx_matches_vault ON matches(vault_photo_id);
CREATE INDEX IF NOT EXISTS idx_faces_vault ON face_embeddings(vault_photo_id);
CREATE INDEX IF NOT EXISTS idx_dismissed_vault ON dismissed(vault_photo_id);
"""

DEFAULT_SETTINGS: dict[str, Any] = {
    # Cosine similarity on 512-d InsightFace embeddings required to flag a face.
    "face_similarity_threshold": 0.55,
    # Hamming distance on 64-bit perceptual hashes (0 = identical, 10 = loose).
    "phash_hamming_threshold": 10,
    # Ignore images smaller than this on either side (skips icons and logos).
    "min_image_dimension": 150,
    # Politeness / performance caps.
    "max_images_per_page": 120,
    "max_faces_per_page": 60,
    "scroll_steps": 8,
    # Randomised delay window (seconds) between page visits.
    "page_delay_min": 1.0,
    "page_delay_max": 2.0,
    # Optional local session: reuse the parent's own logged-in browser profile
    # (kept in data/browser_profile) or a Netscape cookies.txt export.
    "use_own_session": False,
    "session_headful": False,
    "session_cookies_file": "",
}

MATCH_STATUSES = ("pending", "verified", "false_positive")


def utcnow() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


@contextlib.contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    paths.db_path().parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(paths.db_path(), check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    paths.ensure_dirs()
    with connect() as conn:
        conn.executescript(SCHEMA)
        _migrate(conn)
        for key, value in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO NOTHING",
                (key, json.dumps(value)),
            )


def _migrate(conn: sqlite3.Connection) -> None:
    """Add columns introduced after the first release without losing data."""
    additions = {
        "matches": (
            ("platform", "TEXT NOT NULL DEFAULT ''"),
            ("scan_url", "TEXT NOT NULL DEFAULT ''"),
            ("capture_tier", "TEXT NOT NULL DEFAULT ''"),
        ),
        "watchlist": (("platform", "TEXT NOT NULL DEFAULT ''"),),
    }
    for table, columns in additions.items():
        existing = {
            row["name"]
            for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        for name, ddl in columns:
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #
def get_settings() -> dict[str, Any]:
    settings = dict(DEFAULT_SETTINGS)
    with connect() as conn:
        for row in conn.execute("SELECT key, value FROM settings"):
            try:
                settings[row["key"]] = json.loads(row["value"])
            except json.JSONDecodeError:
                continue
    return _validated_settings(settings)


def _validated_settings(raw: dict[str, Any]) -> dict[str, Any]:
    """Clamp values so a bad payload can never produce a nonsensical scan."""
    raw["face_similarity_threshold"] = round(
        min(0.95, max(0.30, float(raw.get("face_similarity_threshold", 0.55)))), 3
    )
    raw["phash_hamming_threshold"] = int(
        min(32, max(0, int(raw.get("phash_hamming_threshold", 10))))
    )
    raw["min_image_dimension"] = int(
        min(2000, max(32, int(raw.get("min_image_dimension", 150))))
    )
    raw["max_images_per_page"] = int(
        min(1000, max(5, int(raw.get("max_images_per_page", 120))))
    )
    raw["max_faces_per_page"] = int(
        min(1000, max(1, int(raw.get("max_faces_per_page", 60))))
    )
    raw["scroll_steps"] = int(min(60, max(0, int(raw.get("scroll_steps", 8)))))
    raw["page_delay_min"] = round(
        min(30.0, max(0.0, float(raw.get("page_delay_min", 1.0)))), 2
    )
    raw["page_delay_max"] = round(
        min(60.0, max(raw["page_delay_min"], float(raw.get("page_delay_max", 2.0)))), 2
    )
    raw["use_own_session"] = bool(raw.get("use_own_session", False))
    raw["session_headful"] = bool(raw.get("session_headful", False))
    raw["session_cookies_file"] = str(raw.get("session_cookies_file") or "")[:2048]
    return raw


def update_settings(values: dict[str, Any]) -> dict[str, Any]:
    unknown = set(values) - set(DEFAULT_SETTINGS)
    if unknown:
        raise ValueError(f"Unknown setting(s): {', '.join(sorted(unknown))}")
    merged = get_settings()
    merged.update({k: v for k, v in values.items() if v is not None})
    merged = _validated_settings(merged)
    with connect() as conn:
        for key, value in merged.items():
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value)),
            )
    return merged


# --------------------------------------------------------------------------- #
# Vault
# --------------------------------------------------------------------------- #
def add_vault_photo(
    *,
    filename: str,
    rel_path: str,
    phash: str,
    width: int,
    height: int,
    byte_size: int,
    faces: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    faces = list(faces)
    now = utcnow()
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO vault_photos (filename, rel_path, phash, width, height, face_count, byte_size, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (filename, rel_path, phash, width, height, len(faces), byte_size, now),
        )
        photo_id = int(cur.lastrowid)
        for face in faces:
            conn.execute(
                "INSERT INTO face_embeddings (vault_photo_id, embedding, det_score, bbox, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    photo_id,
                    face["embedding"].astype("float32").tobytes(),
                    float(face.get("det_score", 0.0)),
                    json.dumps([round(float(v), 1) for v in face.get("bbox", [])]),
                    now,
                ),
            )
        row = conn.execute(
            "SELECT * FROM vault_photos WHERE id = ?", (photo_id,)
        ).fetchone()
    return _row(row)  # type: ignore[return-value]


def list_vault_photos() -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM vault_photos ORDER BY created_at DESC, id DESC"
        ).fetchall()
    return [dict(row) for row in rows]


def get_vault_photo(photo_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        return _row(
            conn.execute(
                "SELECT * FROM vault_photos WHERE id = ?", (photo_id,)
            ).fetchone()
        )


def find_vault_photo_by_hash(phash: str) -> dict[str, Any] | None:
    with connect() as conn:
        return _row(
            conn.execute(
                "SELECT * FROM vault_photos WHERE phash = ?", (phash,)
            ).fetchone()
        )


def delete_vault_photo(photo_id: int) -> dict[str, Any] | None:
    photo = get_vault_photo(photo_id)
    if not photo:
        return None
    with connect() as conn:
        conn.execute("DELETE FROM vault_photos WHERE id = ?", (photo_id,))
        conn.execute("DELETE FROM dismissed WHERE vault_photo_id = ?", (photo_id,))
    return photo


def vault_index() -> list[dict[str, Any]]:
    """Reference hashes plus embeddings, ready for the matching loop."""
    index: dict[int, dict[str, Any]] = {}
    with connect() as conn:
        for row in conn.execute(
            "SELECT id, phash, filename, face_count FROM vault_photos"
        ):
            index[row["id"]] = {
                "id": row["id"],
                "phash": row["phash"],
                "filename": row["filename"],
                "face_count": row["face_count"],
                "embeddings": [],
            }
        for row in conn.execute(
            "SELECT vault_photo_id, embedding, det_score FROM face_embeddings"
        ):
            entry = index.get(row["vault_photo_id"])
            if entry is None:
                continue
            import numpy as np

            entry["embeddings"].append(
                {
                    "vector": np.frombuffer(row["embedding"], dtype="float32").copy(),
                    "det_score": row["det_score"],
                }
            )
    return list(index.values())


# --------------------------------------------------------------------------- #
# Watchlist
# --------------------------------------------------------------------------- #
def list_watchlist() -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM watchlist ORDER BY id DESC").fetchall()
    return [dict(row) for row in rows]


def get_watchlist_entry(entry_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        return _row(
            conn.execute("SELECT * FROM watchlist WHERE id = ?", (entry_id,)).fetchone()
        )


def add_watchlist_entry(label: str, url: str, platform: str = "") -> dict[str, Any]:
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO watchlist (label, url, active, platform, created_at)"
            " VALUES (?, ?, 1, ?, ?)",
            (label, url, platform, utcnow()),
        )
        return _row(
            conn.execute(
                "SELECT * FROM watchlist WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
        )  # type: ignore[return-value]


def update_watchlist_entry(entry_id: int, **fields: Any) -> dict[str, Any] | None:
    allowed = {
        "label",
        "url",
        "active",
        "last_scanned_at",
        "last_scan_status",
        "last_scan_message",
        "platform",
    }
    updates = {k: v for k, v in fields.items() if k in allowed and v is not None}
    if updates:
        assignments = ", ".join(f"{key} = ?" for key in updates)
        with connect() as conn:
            conn.execute(
                f"UPDATE watchlist SET {assignments} WHERE id = ?",  # noqa: S608 - columns are allow-listed
                (*updates.values(), entry_id),
            )
    return get_watchlist_entry(entry_id)


def delete_watchlist_entry(entry_id: int) -> bool:
    with connect() as conn:
        cur = conn.execute("DELETE FROM watchlist WHERE id = ?", (entry_id,))
        return cur.rowcount > 0


# --------------------------------------------------------------------------- #
# Scans
# --------------------------------------------------------------------------- #
def create_scan(watchlist_count: int) -> int:
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO scans (started_at, status, watchlist_count) VALUES (?, 'running', ?)",
            (utcnow(), watchlist_count),
        )
        return int(cur.lastrowid)


def finish_scan(
    scan_id: int,
    *,
    status: str,
    pages_scanned: int,
    images_scanned: int,
    matches_found: int,
    login_walls: int,
    message: str,
    log: list[dict[str, Any]],
) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE scans SET finished_at = ?, status = ?, pages_scanned = ?, images_scanned = ?,"
            " matches_found = ?, login_walls = ?, message = ?, log = ? WHERE id = ?",
            (
                utcnow(),
                status,
                pages_scanned,
                images_scanned,
                matches_found,
                login_walls,
                message,
                json.dumps(log[-500:]),
                scan_id,
            ),
        )


def list_scans(limit: int = 20) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM scans ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [_decode_scan(dict(row)) for row in rows]


def get_scan(scan_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM scans WHERE id = ?", (scan_id,)).fetchone()
    return _decode_scan(dict(row)) if row else None


def _decode_scan(scan: dict[str, Any]) -> dict[str, Any]:
    try:
        scan["log"] = json.loads(scan.get("log") or "[]")
    except json.JSONDecodeError:
        scan["log"] = []
    return scan


def mark_interrupted_scans() -> None:
    """A crash mid-scan would otherwise leave a 'running' row forever."""
    with connect() as conn:
        conn.execute(
            "UPDATE scans SET status = 'interrupted', finished_at = ?,"
            " message = COALESCE(message, 'App was closed while scanning')"
            " WHERE status = 'running'",
            (utcnow(),),
        )


# --------------------------------------------------------------------------- #
# Matches
# --------------------------------------------------------------------------- #
def add_match(**fields: Any) -> dict[str, Any]:
    columns = {
        "scan_id",
        "vault_photo_id",
        "watchlist_id",
        "watchlist_label",
        "account_name",
        "page_title",
        "page_url",
        "domain",
        "image_url",
        "match_type",
        "confidence",
        "phash_distance",
        "face_similarity",
        "reason",
        "screenshot_rel",
        "image_rel",
        "status",
        "discovered_at",
        "platform",
        "scan_url",
        "capture_tier",
    }
    payload = {key: fields.get(key) for key in columns}
    for key in (
        "watchlist_label",
        "account_name",
        "page_title",
        "domain",
        "reason",
        "platform",
        "scan_url",
        "capture_tier",
    ):
        payload[key] = payload[key] or ""
    payload["match_type"] = payload["match_type"] or "unknown"
    payload["confidence"] = float(payload["confidence"] or 0.0)
    payload["phash_distance"] = int(
        payload["phash_distance"] if payload["phash_distance"] is not None else 64
    )
    payload["discovered_at"] = payload["discovered_at"] or utcnow()
    payload["status"] = payload["status"] or "pending"
    with connect() as conn:
        placeholders = ", ".join("?" for _ in payload)
        cur = conn.execute(
            f"INSERT INTO matches ({', '.join(payload)}) VALUES ({placeholders})",  # noqa: S608 - allow-listed
            tuple(payload.values()),
        )
        return _row(
            conn.execute(
                "SELECT * FROM matches WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
        )  # type: ignore[return-value]


def list_matches(
    status: str | None = None, include_hidden: bool = False
) -> list[dict[str, Any]]:
    query = "SELECT * FROM matches"
    params: list[Any] = []
    if status and status != "all":
        query += " WHERE status = ?"
        params.append(status)
    elif not include_hidden and status != "all":
        query += " WHERE status != 'false_positive'"
    query += " ORDER BY discovered_at DESC, id DESC"
    with connect() as conn:
        rows = conn.execute(query, params).fetchall()
    return [dict(row) for row in rows]


def normalize_media_url(url: str) -> str:
    """CDN links (TikTok/Instagram/Facebook) carry rotating signature params.

    Comparing the path only keeps re-scans of the same post from creating
    duplicate findings every time the CDN hands out a fresh token.
    """
    parsed = urlparse(url or "")
    if not parsed.scheme:
        return (url or "").split("?")[0].split("#")[0]
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}"


def find_match_by_image(
    vault_photo_id: int, image_url: str, page_url: str
) -> dict[str, Any] | None:
    """Used to avoid stacking duplicate rows every time a page is re-scanned."""
    target = normalize_media_url(image_url)
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM matches WHERE vault_photo_id = ? AND page_url = ?"
            " ORDER BY id",
            (vault_photo_id, page_url),
        ).fetchall()
    for row in rows:
        if normalize_media_url(row["image_url"]) == target:
            return _row(row)
    return None


def get_match(match_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        return _row(
            conn.execute("SELECT * FROM matches WHERE id = ?", (match_id,)).fetchone()
        )


def update_match(match_id: int, **fields: Any) -> dict[str, Any] | None:
    allowed = {
        "status",
        "reviewed_at",
        "screenshot_rel",
        "image_rel",
        "evidence_dir",
        "bundle_rel",
        "reason",
    }
    updates = {k: v for k, v in fields.items() if k in allowed}
    if updates:
        assignments = ", ".join(f"{key} = ?" for key in updates)
        with connect() as conn:
            conn.execute(
                f"UPDATE matches SET {assignments} WHERE id = ?",  # noqa: S608 - columns are allow-listed
                (*updates.values(), match_id),
            )
    return get_match(match_id)


def delete_match(match_id: int) -> dict[str, Any] | None:
    match = get_match(match_id)
    if not match:
        return None
    with connect() as conn:
        conn.execute("DELETE FROM matches WHERE id = ?", (match_id,))
        conn.execute("DELETE FROM dismissed WHERE match_id = ?", (match_id,))
    return match


# --------------------------------------------------------------------------- #
# Dismissals (false positives that future scans should skip)
# --------------------------------------------------------------------------- #
def add_dismissal(
    *,
    match_id: int,
    vault_photo_id: int,
    found_phash: str,
    image_url: str,
    page_url: str,
) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO dismissed (match_id, vault_photo_id, found_phash, image_url, page_url, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (match_id, vault_photo_id, found_phash, image_url, page_url, utcnow()),
        )


def is_dismissed(
    *, vault_photo_id: int, found_phash: str, image_url: str, page_url: str
) -> bool:
    target = normalize_media_url(image_url)
    with connect() as conn:
        for row in conn.execute(
            "SELECT image_url FROM dismissed WHERE vault_photo_id = ? AND page_url = ?",
            (vault_photo_id, page_url),
        ).fetchall():
            if normalize_media_url(row["image_url"]) == target:
                return True
        rows = conn.execute(
            "SELECT found_phash FROM dismissed WHERE vault_photo_id = ?",
            (vault_photo_id,),
        ).fetchall()
    import vision_engine

    found = vision_engine.phash_from_hex(found_phash)
    for row in rows:
        try:
            known = vision_engine.phash_from_hex(row["found_phash"])
        except ValueError:
            continue
        if vision_engine.hamming_distance(found, known) <= 6:
            return True
    return False


# --------------------------------------------------------------------------- #
# Dashboard stats
# --------------------------------------------------------------------------- #
def stats() -> dict[str, Any]:
    with connect() as conn:
        vault_count = conn.execute("SELECT COUNT(*) FROM vault_photos").fetchone()[0]
        face_count = conn.execute("SELECT COUNT(*) FROM face_embeddings").fetchone()[0]
        watch_count = conn.execute(
            "SELECT COUNT(*) FROM watchlist WHERE active = 1"
        ).fetchone()[0]
        pending = conn.execute(
            "SELECT COUNT(*) FROM matches WHERE status = 'pending'"
        ).fetchone()[0]
        verified = conn.execute(
            "SELECT COUNT(*) FROM matches WHERE status = 'verified'"
        ).fetchone()[0]
        false_positives = conn.execute(
            "SELECT COUNT(*) FROM matches WHERE status = 'false_positive'"
        ).fetchone()[0]
        last_scan = conn.execute(
            "SELECT * FROM scans ORDER BY id DESC LIMIT 1"
        ).fetchone()
    return {
        "vault_photos": vault_count,
        "vault_faces": face_count,
        "active_watchlist": watch_count,
        "pending_matches": pending,
        "verified_matches": verified,
        "false_positives": false_positives,
        "last_scan": _decode_scan(dict(last_scan)) if last_scan else None,
    }
