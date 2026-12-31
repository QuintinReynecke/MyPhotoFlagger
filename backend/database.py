"""SQLite persistence layer for KidGuard Local.

The database lives on the parent's own disk (``data/kidguard.db``). Nothing in
this module talks to a network.
"""

from __future__ import annotations

import contextlib
import json
import re
import sqlite3
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

import numpy as np
import paths
import vision_engine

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
    created_at TEXT NOT NULL,
    ephemeral INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS vault_hashes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vault_photo_id INTEGER REFERENCES vault_photos(id) ON DELETE SET NULL,
    phash TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'original'
);

CREATE TABLE IF NOT EXISTS visual_embeddings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vault_photo_id INTEGER REFERENCES vault_photos(id) ON DELETE SET NULL,
    variant TEXT NOT NULL DEFAULT 'original',
    embedding BLOB NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS face_embeddings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vault_photo_id INTEGER REFERENCES vault_photos(id) ON DELETE SET NULL,
    embedding BLOB NOT NULL,
    det_score REAL NOT NULL DEFAULT 0,
    bbox TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    engine TEXT NOT NULL DEFAULT 'insightface'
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
    discovered_via TEXT NOT NULL DEFAULT '',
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
    vault_photo_id INTEGER REFERENCES vault_photos(id) ON DELETE SET NULL,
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
    reference_rel TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    discovered_at TEXT NOT NULL,
    reviewed_at TEXT,
    evidence_dir TEXT,
    bundle_rel TEXT,
    platform TEXT NOT NULL DEFAULT '',
    scan_url TEXT NOT NULL DEFAULT '',
    capture_tier TEXT NOT NULL DEFAULT '',
    found_phash TEXT NOT NULL DEFAULT ''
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

CREATE TABLE IF NOT EXISTS sites (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    url TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'platform',
    enabled INTEGER NOT NULL DEFAULT 1,
    builtin INTEGER NOT NULL DEFAULT 0,
    last_checked_at TEXT,
    last_status TEXT,
    last_message TEXT NOT NULL DEFAULT '',
    last_images INTEGER NOT NULL DEFAULT 0,
    last_findings INTEGER NOT NULL DEFAULT 0,
    last_walked INTEGER NOT NULL DEFAULT 0,
    last_walk_total INTEGER,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS source_stats (
    platform TEXT PRIMARY KEY,
    entries_scanned INTEGER NOT NULL DEFAULT 0,
    images_checked INTEGER NOT NULL DEFAULT 0,
    walls INTEGER NOT NULL DEFAULT 0,
    empty_entries INTEGER NOT NULL DEFAULT 0,
    consecutive_empty INTEGER NOT NULL DEFAULT 0,
    last_scan_at TEXT,
    last_success_at TEXT
);

CREATE TABLE IF NOT EXISTS tier_stats (
    platform TEXT NOT NULL,
    tier TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    images INTEGER NOT NULL DEFAULT 0,
    walls INTEGER NOT NULL DEFAULT 0,
    last_attempt_at TEXT,
    PRIMARY KEY (platform, tier)
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- How far into a public feed each source has been walked, so the next scan
-- continues deeper instead of re-reading the same first page forever.
CREATE TABLE IF NOT EXISTS source_cursors (
    url TEXT PRIMARY KEY,
    platform TEXT NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    exhausted INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

-- Recurring-scan bookkeeping: one row per scheduled job, so a restart does not
-- lose when a source was last visited.
CREATE TABLE IF NOT EXISTS scheduler_state (
    key TEXT PRIMARY KEY,
    last_run_at TEXT,
    last_status TEXT NOT NULL DEFAULT '',
    last_message TEXT NOT NULL DEFAULT '',
    next_run_at TEXT,
    runs INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS domain_visits (
    domain TEXT PRIMARY KEY,
    last_visit_at TEXT NOT NULL,
    visits INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_matches_discovered ON matches(discovered_at DESC);
CREATE INDEX IF NOT EXISTS idx_matches_status ON matches(status);
CREATE INDEX IF NOT EXISTS idx_matches_vault ON matches(vault_photo_id);
CREATE INDEX IF NOT EXISTS idx_faces_vault ON face_embeddings(vault_photo_id);
CREATE INDEX IF NOT EXISTS idx_dismissed_vault ON dismissed(vault_photo_id);
"""

SETTINGS_VERSION = 4

DEFAULT_SETTINGS: dict[str, Any] = {
    # Cosine similarity on 512-d InsightFace embeddings required to flag a face.
    "face_similarity_threshold": 0.45,
    # Hamming distance on 64-bit perceptual hashes (0 = identical, 10 = loose).
    "phash_hamming_threshold": 10,
    # Ignore images smaller than this on either side (skips icons and logos).
    "min_image_dimension": 150,
    # Politeness / performance caps.
    "max_images_per_page": 120,
    # A single page can serve hundreds of dead or tiny pictures; a time budget
    # keeps one bad page from eating the whole scan.
    "max_seconds_per_page": 120,
    "max_faces_per_page": 400,
    "scroll_steps": 8,
    # Walk the whole public feed (TikTok/Pinterest/Reddit and, with your own
    # session, Instagram/Facebook) instead of only what the first page renders.
    "deep_walk": True,
    "deep_walk_limit": 300,
    # Randomised delay window (seconds) between page visits.
    "page_delay_min": 1.0,
    "page_delay_max": 2.0,
    # robots.txt policy: "user_initiated" fetches one page on the parent's
    # instruction and records the objection, "respect" stops, "ignore" skips the check.
    "robots_policy": "user_initiated",
    # A walled Facebook/Instagram page can still be read from archive.org's public
    # capture. It costs one lookup to a non-profit archive, so it ships on and can
    # be switched off.
    "archive_fallback": True,
    # Anchor exported bundles in Bitcoin via OpenTimestamps. Only a file digest
    # leaves the machine, never a photo.
    "notarize_bundles": True,
    # Which local face engine turns photos into vectors: InsightFace buffalo
    # (512-d, non-commercial weights) or OpenCV YuNet+SFace (128-d, MIT +
    # Apache-2.0). Vectors from the two are never compared with each other.
    "face_engine": "insightface",
    # Face quality gates: a face that is too small, too soft or too far turned
    # cannot be compared honestly, so it is reported as gated instead of scored.
    "face_min_pixels": 64,
    "face_min_sharpness": 30.0,
    "face_max_yaw": 40.0,
    "face_max_pitch": 35.0,
    "face_min_det_score": 0.55,
    "max_faces_per_image": 15,
    # A face score is only called a strong lead when it clears this bar *and*
    # the runner-up vault photo trails by the margin floor.
    "high_review_threshold": 0.60,
    "margin_floor": 0.05,
    # Optional DINOv2 pack: surfaces heavy crops/rotations as leads to verify.
    "use_visual_leads": True,
    "visual_similarity_threshold": 0.80,
    # Which InsightFace bundle the vault embeddings were built with.
    "face_model": "",
    # Text-only discovery: search pages for the parent's own keywords. No image
    # is ever uploaded; only the words the parent typed leave the machine.
    "text_pivot_engines": "duckduckgo,bing",
    "searxng_url": "",
    "text_pivot_max_results": 20,
    # One-button scan: how many search queries to fan out (one per platform) and
    # how many pages one scan may open in total.
    "scan_all_max_queries": 12,
    "scan_all_max_pages": 60,
    # How many pages one site may contribute to a scan. Without a ceiling a
    # single big site (a wiki, a forum) fills the whole budget through its own
    # links and the scan never reaches anywhere else.
    "max_pages_per_site": 8,
    # Same-site links followed away from a saved page, so a gallery index is
    # read without turning one scan into a crawl of the whole domain.
    "link_follow_depth": 2,
    # The child's name as it might appear in public. It drives the second search
    # track: pages that mention the name are queued beside the photo comparison.
    # Never inferred from a face — only the parent can supply it.
    "child_name": "",
    # The words the parent is willing to search for: a school name, a club tag,
    # a public handle. Images are never uploaded; only these words leave.
    "text_pivot_keywords": "",
    # Where to look, decided per scan: an optional advisor (a local Ollama model
    # or any OpenAI-compatible endpoint the parent points at) names public places
    # and search words from the parent's words. Off until a model is configured,
    # and only ever given words — never a photo.
    "advisor_enabled": True,
    "advisor_url": "http://127.0.0.1:11434",
    # Empty means "use whichever model is already installed on this machine".
    "advisor_model": "",
    "advisor_max_targets": 12,
    # Reverse image search: the only part that hands anything to a third party,
    # and it hands over a small copy with no metadata, never the original.
    "reverse_image_enabled": True,
    "reverse_image_engines": "lens,yandex",
    "reverse_image_derivative_px": 320,
    "reverse_image_max_photos": 5,
    "advisor_timeout_seconds": 60,
    # Recurring scans. Off until the parent switches it on.
    "scheduler_enabled": False,
    "scheduler_interval_minutes": 360,
    # Browser stack: "auto" prefers Camoufox when installed, else Chromium.
    "browser_engine": "auto",
    "browser_humanize": True,
    "discovery_max_pages": 40,
    "discovery_max_candidates": 400,
    # Set once the default site catalogue has been written, so "Clear all"
    # stays cleared instead of coming back on the next start.
    "sites_seeded": False,
    # Bumped when a shipped default is corrected, so existing installs pick the
    # correction up instead of keeping a value the parent never chose.
    "settings_version": 3,
}

# Corrected shipped defaults: (previous default, new default). Applied once, and
# only to installs that still hold the previous default.
SETTING_CORRECTIONS: dict[str, tuple[Any, Any]] = {
    # A second photograph of the same person measured 0.52 on buffalo_s, so 0.55
    # silently missed the case the tool exists for.
    "face_similarity_threshold": (0.55, 0.45),
    # 60 left most of a walked feed compared by hash only.
    "max_faces_per_page": (60, 400),
    # One endpoint is not enough: DuckDuckGo refuses a datacenter address
    # outright, so the shipped list has to carry a second engine to fall back to.
    "text_pivot_engines": ("duckduckgo", "duckduckgo,bing"),
    # A non-technical parent should not have to switch anything on: the accuracy
    # pack, the evidence notarisation and the per-scan planning all ship on.
    "use_visual_leads": (False, True),
    "notarize_bundles": (False, True),
    "archive_fallback": (False, True),
    "advisor_enabled": (False, True),
    "advisor_url": ("", "http://127.0.0.1:11434"),
}

# The places KidGuard can look, in the order the parent sees them. `url` is the
# public front page of the platform: without a profile link there is nothing
# more specific to open, and the front page is where a public post surfaces.
DEFAULT_SITES: tuple[tuple[str, str, str, str], ...] = (
    ("instagram", "Instagram", "https://www.instagram.com/explore/", "platform"),
    ("tiktok", "TikTok", "https://www.tiktok.com/explore", "platform"),
    ("facebook", "Facebook", "https://www.facebook.com/watch/", "platform"),
    ("pinterest", "Pinterest", "https://www.pinterest.com/ideas/", "platform"),
    ("meta", "Meta", "https://www.threads.net/", "platform"),
    ("whatsapp", "WhatsApp", "https://www.whatsapp.com/", "platform"),
    ("reddit", "Reddit", "https://www.reddit.com/r/popular/", "platform"),
    ("twitter", "X / Twitter", "https://x.com/explore", "platform"),
    ("youtube", "YouTube", "https://www.youtube.com/", "platform"),
    ("internet", "Internet", "", "internet"),
)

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
            if key == "settings_version":
                # Seeding this on an old database would hide the upgrade: the
                # corrections run while the stored version is still old.
                continue
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO NOTHING",
                (key, json.dumps(value)),
            )
        _seed_sites(conn)


def _seed_sites(conn: sqlite3.Connection) -> None:
    row = conn.execute(
        "SELECT value FROM settings WHERE key = 'sites_seeded'"
    ).fetchone()
    if row and json.loads(row["value"]):
        return
    now = utcnow()
    for key, name, url, kind in DEFAULT_SITES:
        conn.execute(
            "INSERT INTO sites (key, name, url, kind, enabled, builtin, created_at)"
            " VALUES (?, ?, ?, ?, 1, 1, ?) ON CONFLICT(key) DO NOTHING",
            (key, name, url, kind, now),
        )
    conn.execute(
        "UPDATE settings SET value = ? WHERE key = 'sites_seeded'", (json.dumps(True),)
    )


def _migrate(conn: sqlite3.Connection) -> None:
    """Add columns introduced after the first release without losing data."""
    additions = {
        "watchlist": (
            ("platform", "TEXT NOT NULL DEFAULT ''"),
            ("discovered_via", "TEXT NOT NULL DEFAULT ''"),
        ),
        "vault_photos": (
            ("ephemeral", "INTEGER NOT NULL DEFAULT 0"),
            ("pdq_hash", "TEXT NOT NULL DEFAULT ''"),
            ("pdq_quality", "REAL"),
        ),
        "sites": (
            ("last_walked", "INTEGER NOT NULL DEFAULT 0"),
            ("last_walk_total", "INTEGER"),
        ),
        "matches": (
            ("platform", "TEXT NOT NULL DEFAULT ''"),
            ("scan_url", "TEXT NOT NULL DEFAULT ''"),
            ("capture_tier", "TEXT NOT NULL DEFAULT ''"),
            ("visual_similarity", "REAL"),
            ("discovered_via", "TEXT NOT NULL DEFAULT ''"),
            ("reference_rel", "TEXT"),
            ("found_phash", "TEXT NOT NULL DEFAULT ''"),
            ("capture_policy", "TEXT NOT NULL DEFAULT ''"),
            ("pdq_distance", "INTEGER"),
            ("pdq_quality", "REAL"),
            ("pdq_hash", "TEXT NOT NULL DEFAULT ''"),
            ("ots_rel", "TEXT"),
            ("snapshot_rel", "TEXT"),
            ("review_tier", "TEXT NOT NULL DEFAULT ''"),
            ("best_score", "REAL"),
            ("second_best_score", "REAL"),
            ("margin", "REAL"),
            ("vault_size", "INTEGER"),
            ("comparisons_count", "INTEGER"),
            ("score_metric", "TEXT NOT NULL DEFAULT ''"),
            ("faces_detected", "INTEGER"),
            ("faces_scored", "INTEGER"),
            ("gated_faces", "TEXT NOT NULL DEFAULT ''"),
            ("scoring_model", "TEXT NOT NULL DEFAULT ''"),
            ("coverage_json", "TEXT NOT NULL DEFAULT ''"),
        ),
        "face_embeddings": (
            ("engine", "TEXT NOT NULL DEFAULT 'insightface'"),
            ("model", "TEXT NOT NULL DEFAULT ''"),
        ),
    }
    for table, columns in additions.items():
        existing = {
            row["name"]
            for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        for name, ddl in columns:
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
    _migrate_match_photos_nullable(conn)


def _migrate_match_photos_nullable(conn: sqlite3.Connection) -> None:
    """Let a finding outlive the photo it was found from.

    Quick scans never keep their uploads, so ``vault_photo_id`` must be
    nullable. SQLite cannot drop NOT NULL in place, hence the rebuild.
    """
    info = conn.execute("PRAGMA table_info(matches)").fetchall()
    columns = {row["name"]: row for row in info}
    if "vault_photo_id" not in columns or not columns["vault_photo_id"]["notnull"]:
        return
    conn.executescript(
        """
        CREATE TABLE matches_rebuilt (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scan_id INTEGER REFERENCES scans(id) ON DELETE SET NULL,
            vault_photo_id INTEGER REFERENCES vault_photos(id) ON DELETE SET NULL,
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
            reference_rel TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            discovered_at TEXT NOT NULL,
            reviewed_at TEXT,
            evidence_dir TEXT,
            bundle_rel TEXT,
            platform TEXT NOT NULL DEFAULT '',
            scan_url TEXT NOT NULL DEFAULT '',
            capture_tier TEXT NOT NULL DEFAULT '',
            visual_similarity REAL,
            discovered_via TEXT NOT NULL DEFAULT '',
            found_phash TEXT NOT NULL DEFAULT ''
        );
        INSERT INTO matches_rebuilt (
            id, scan_id, vault_photo_id, watchlist_id, watchlist_label, account_name,
            page_title, page_url, domain, image_url, match_type, confidence,
            phash_distance, face_similarity, reason, screenshot_rel, image_rel,
            status, discovered_at, reviewed_at, evidence_dir, bundle_rel, platform,
            scan_url, capture_tier, visual_similarity, discovered_via, found_phash
        )
        SELECT
            id, scan_id, vault_photo_id, watchlist_id, watchlist_label, account_name,
            page_title, page_url, domain, image_url, match_type, confidence,
            phash_distance, face_similarity, reason, screenshot_rel, image_rel,
            status, discovered_at, reviewed_at, evidence_dir, bundle_rel, platform,
            scan_url, capture_tier, visual_similarity, discovered_via, found_phash
        FROM matches;
        DROP TABLE matches;
        ALTER TABLE matches_rebuilt RENAME TO matches;
        """
    )


def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #
def get_settings() -> dict[str, Any]:
    stored: dict[str, Any] = {}
    with connect() as conn:
        for row in conn.execute("SELECT key, value FROM settings"):
            try:
                stored[row["key"]] = json.loads(row["value"])
            except json.JSONDecodeError:
                continue
        stored = _apply_setting_corrections(conn, stored)
    return _validated_settings({**DEFAULT_SETTINGS, **stored})


def _apply_setting_corrections(
    conn: sqlite3.Connection, stored: dict[str, Any]
) -> dict[str, Any]:
    """Rewrite superseded defaults once, leaving deliberate choices alone."""
    try:
        version = int(stored.get("settings_version", 1))
    except (TypeError, ValueError):
        version = 1
    if version >= SETTINGS_VERSION:
        return stored
    changed = {"settings_version": SETTINGS_VERSION}
    for key, (previous, corrected) in SETTING_CORRECTIONS.items():
        if key in stored and stored[key] == previous:
            changed[key] = corrected
    stored.update(changed)
    for key, value in changed.items():
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value)),
        )
    return stored


def _validated_settings(raw: dict[str, Any]) -> dict[str, Any]:
    """Clamp values so a bad payload can never produce a nonsensical scan."""
    raw["face_similarity_threshold"] = round(
        min(0.95, max(0.30, float(raw.get("face_similarity_threshold", 0.45)))), 3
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
    raw["max_seconds_per_page"] = int(
        min(900, max(30, int(raw.get("max_seconds_per_page", 120))))
    )
    raw["max_faces_per_page"] = int(
        min(1000, max(1, int(raw.get("max_faces_per_page", 400))))
    )
    raw["scroll_steps"] = int(min(60, max(0, int(raw.get("scroll_steps", 8)))))
    raw["deep_walk"] = bool(raw.get("deep_walk", True))
    raw["deep_walk_limit"] = int(
        min(2000, max(20, int(raw.get("deep_walk_limit", 300))))
    )
    raw["page_delay_min"] = round(
        min(30.0, max(0.0, float(raw.get("page_delay_min", 1.0)))), 2
    )
    raw["page_delay_max"] = round(
        min(60.0, max(raw["page_delay_min"], float(raw.get("page_delay_max", 2.0)))), 2
    )
    engine = str(raw.get("face_engine") or "insightface")
    raw["face_engine"] = (
        engine if engine in {"insightface", "opencv"} else "insightface"
    )
    policy = str(raw.get("robots_policy") or "user_initiated")
    raw["robots_policy"] = (
        policy
        if policy in {"user_initiated", "respect", "ignore"}
        else "user_initiated"
    )
    raw["notarize_bundles"] = bool(raw.get("notarize_bundles", True))
    raw["archive_fallback"] = bool(raw.get("archive_fallback", True))
    raw["advisor_enabled"] = bool(raw.get("advisor_enabled", True))
    raw["advisor_url"] = str(raw.get("advisor_url") or "").strip()[:2048]
    raw["advisor_model"] = str(raw.get("advisor_model") or "").strip()[:200]
    raw["advisor_max_targets"] = int(
        min(50, max(1, int(raw.get("advisor_max_targets", 12))))
    )
    raw["advisor_timeout_seconds"] = int(
        min(300, max(5, int(raw.get("advisor_timeout_seconds", 60))))
    )
    raw["reverse_image_enabled"] = bool(raw.get("reverse_image_enabled", True))
    raw["reverse_image_engines"] = str(
        raw.get("reverse_image_engines") or "lens,yandex"
    ).strip()[:120]
    raw["reverse_image_derivative_px"] = int(
        min(1024, max(160, int(raw.get("reverse_image_derivative_px", 320))))
    )
    raw["reverse_image_max_photos"] = int(
        min(20, max(1, int(raw.get("reverse_image_max_photos", 5))))
    )
    raw["use_visual_leads"] = bool(raw.get("use_visual_leads", True))
    raw["face_min_pixels"] = int(min(512, max(16, int(raw.get("face_min_pixels", 64)))))
    raw["max_faces_per_image"] = int(
        min(64, max(1, int(raw.get("max_faces_per_image", 15))))
    )
    raw["face_min_sharpness"] = round(
        min(1000.0, max(0.0, float(raw.get("face_min_sharpness", 30.0)))), 2
    )
    raw["face_max_yaw"] = round(
        min(90.0, max(0.0, float(raw.get("face_max_yaw", 40.0)))), 1
    )
    raw["face_max_pitch"] = round(
        min(90.0, max(0.0, float(raw.get("face_max_pitch", 35.0)))), 1
    )
    raw["face_min_det_score"] = round(
        min(0.99, max(0.0, float(raw.get("face_min_det_score", 0.55)))), 3
    )
    raw["high_review_threshold"] = round(
        min(0.95, max(0.30, float(raw.get("high_review_threshold", 0.60)))), 3
    )
    raw["margin_floor"] = round(
        min(0.50, max(0.0, float(raw.get("margin_floor", 0.05)))), 3
    )
    raw["scheduler_interval_minutes"] = int(
        min(10080, max(5, int(raw.get("scheduler_interval_minutes", 360))))
    )
    raw["text_pivot_max_results"] = int(
        min(100, max(1, int(raw.get("text_pivot_max_results", 20))))
    )
    raw["visual_similarity_threshold"] = round(
        min(0.95, max(0.60, float(raw.get("visual_similarity_threshold", 0.80)))), 3
    )
    raw["face_model"] = str(raw.get("face_model") or "")[:40]
    raw["scan_all_max_queries"] = int(
        min(30, max(1, int(raw.get("scan_all_max_queries", 12))))
    )
    raw["scan_all_max_pages"] = int(
        min(300, max(1, int(raw.get("scan_all_max_pages", 60))))
    )
    raw["link_follow_depth"] = int(min(5, max(0, int(raw.get("link_follow_depth", 2)))))
    raw["discovery_max_pages"] = int(
        min(200, max(1, int(raw.get("discovery_max_pages", 40))))
    )
    raw["discovery_max_candidates"] = int(
        min(2000, max(20, int(raw.get("discovery_max_candidates", 400))))
    )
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
    hashes: dict[str, int] | None = None,
    pdq_hash: str = "",
    pdq_quality: float | None = None,
    face_engine: str = "insightface",
) -> dict[str, Any]:
    faces = list(faces)
    now = utcnow()
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO vault_photos"
            " (filename, rel_path, phash, width, height, face_count, byte_size, created_at,"
            " pdq_hash, pdq_quality)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                filename,
                rel_path,
                phash,
                width,
                height,
                len(faces),
                byte_size,
                now,
                pdq_hash,
                pdq_quality,
            ),
        )
        photo_id = int(cur.lastrowid)
        for kind, value in (hashes or {"original": int(phash, 16)}).items():
            conn.execute(
                "INSERT INTO vault_hashes (vault_photo_id, phash, kind) VALUES (?, ?, ?)",
                (photo_id, f"{int(value):016x}", kind),
            )
        for face in faces:
            conn.execute(
                "INSERT INTO face_embeddings"
                " (vault_photo_id, embedding, det_score, bbox, created_at, engine)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    photo_id,
                    face["embedding"].astype("float32").tobytes(),
                    float(face.get("det_score", 0.0)),
                    json.dumps([round(float(v), 1) for v in face.get("bbox", [])]),
                    now,
                    face_engine,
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


def get_vault_photo(photo_id: int | None) -> dict[str, Any] | None:
    if not photo_id:
        return None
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
                "SELECT * FROM vault_photos WHERE phash = ? ORDER BY id", (phash,)
            ).fetchone()
        )


def delete_vault_photo(photo_id: int) -> dict[str, Any] | None:
    photo = get_vault_photo(photo_id)
    if not photo:
        return None
    with connect() as conn:
        # Deleting a photo from the vault takes its findings with it.
        conn.execute("DELETE FROM matches WHERE vault_photo_id = ?", (photo_id,))
        conn.execute("DELETE FROM vault_photos WHERE id = ?", (photo_id,))
        conn.execute("DELETE FROM dismissed WHERE vault_photo_id = ?", (photo_id,))
    return photo


def vault_hashes(photo_id: int) -> dict[str, str]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT kind, phash FROM vault_hashes WHERE vault_photo_id = ?",
            (photo_id,),
        ).fetchall()
    return {row["kind"]: row["phash"] for row in rows}


def set_vault_hashes(photo_id: int, hashes: dict[str, int]) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM vault_hashes WHERE vault_photo_id = ?", (photo_id,))
        for kind, value in hashes.items():
            conn.execute(
                "INSERT INTO vault_hashes (vault_photo_id, phash, kind) VALUES (?, ?, ?)",
                (photo_id, f"{int(value):016x}", kind),
            )


def set_visual_embeddings(photo_id: int, vectors: Iterable[tuple[str, Any]]) -> int:
    vectors = list(vectors)
    now = utcnow()
    with connect() as conn:
        conn.execute(
            "DELETE FROM visual_embeddings WHERE vault_photo_id = ?", (photo_id,)
        )
        for variant, vector in vectors:
            conn.execute(
                "INSERT INTO visual_embeddings (vault_photo_id, variant, embedding, created_at)"
                " VALUES (?, ?, ?, ?)",
                (
                    photo_id,
                    variant,
                    np.asarray(vector, dtype=np.float32).tobytes(),
                    now,
                ),
            )
    return len(vectors)


def photos_missing_hashes() -> list[int]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT id FROM vault_photos WHERE id NOT IN (SELECT DISTINCT vault_photo_id FROM vault_hashes)"
        ).fetchall()
    return [int(row["id"]) for row in rows]


def photos_missing_visual_vectors() -> list[int]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT id FROM vault_photos WHERE id NOT IN"
            " (SELECT DISTINCT vault_photo_id FROM visual_embeddings)"
        ).fetchall()
    return [int(row["id"]) for row in rows]


def vault_index() -> list[dict[str, Any]]:
    """Reference hashes plus embeddings, ready for the matching loop."""
    index: dict[int, dict[str, Any]] = {}
    with connect() as conn:
        for row in conn.execute(
            "SELECT id, phash, pdq_hash, filename, face_count, rel_path, ephemeral"
            " FROM vault_photos"
        ):
            index[row["id"]] = {
                "id": row["id"],
                "phash": row["phash"],
                "pdq": row["pdq_hash"] or None,
                "filename": row["filename"],
                "face_count": row["face_count"],
                "rel_path": row["rel_path"],
                "ephemeral": bool(row["ephemeral"]),
                "embeddings": [],
                "phashes": [],
                "visual_vectors": [],
            }
        for row in conn.execute("SELECT vault_photo_id, phash FROM vault_hashes"):
            entry = index.get(row["vault_photo_id"])
            if entry is None:
                continue
            try:
                entry["phashes"].append(vision_engine.phash_from_hex(row["phash"]))
            except ValueError:
                continue
        for row in conn.execute(
            "SELECT vault_photo_id, variant, embedding FROM visual_embeddings"
        ):
            entry = index.get(row["vault_photo_id"])
            if entry is None:
                continue
            entry["visual_vectors"].append(
                {
                    "variant": row["variant"],
                    "vector": np.frombuffer(row["embedding"], dtype=np.float32),
                }
            )
        for row in conn.execute(
            "SELECT vault_photo_id, embedding, det_score, engine, model"
            " FROM face_embeddings"
        ):
            entry = index.get(row["vault_photo_id"])
            if entry is None:
                continue
            vector = np.frombuffer(row["embedding"], dtype="float32").copy()
            engine = row["engine"] or "insightface"
            entry["embeddings"].append(
                {
                    "vector": vector,
                    "det_score": row["det_score"],
                    "engine": engine,
                    "model_id": row["model"] or _default_model_id(engine),
                    "dim": int(vector.size),
                }
            )
    return list(index.values())


def _default_model_id(engine: str) -> str:
    """Provenance for vectors stored before the model was recorded."""
    if engine == "opencv":
        return "opencv:sface"
    try:
        import vision_engine

        return f"insightface:{vision_engine.face_model_name()}"
    except Exception:  # pragma: no cover - import cycle guard
        return "insightface:buffalo_s"


def replace_faces(
    photo_id: int, faces: Iterable[dict[str, Any]], *, engine: str
) -> int:
    """Swap one photo's embeddings for a fresh set from `engine`."""
    faces = list(faces)
    now = utcnow()
    with connect() as conn:
        conn.execute(
            "DELETE FROM face_embeddings WHERE vault_photo_id = ?", (photo_id,)
        )
        for face in faces:
            conn.execute(
                "INSERT INTO face_embeddings"
                " (vault_photo_id, embedding, det_score, bbox, created_at, engine,"
                " model) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    photo_id,
                    face["embedding"].astype("float32").tobytes(),
                    float(face.get("det_score", 0.0)),
                    json.dumps([round(float(v), 1) for v in face.get("bbox", [])]),
                    now,
                    engine,
                    face.get("model_id") or _default_model_id(engine),
                ),
            )
        conn.execute(
            "UPDATE vault_photos SET face_count = ? WHERE id = ?",
            (len(faces), photo_id),
        )
    return len(faces)


def face_engines_in_use() -> dict[str, int]:
    """{engine: number of stored face vectors}, for the "your faces are stale" warning."""
    with connect() as conn:
        return {
            str(row["engine"] or "insightface"): int(row["n"])
            for row in conn.execute(
                "SELECT engine, COUNT(*) AS n FROM face_embeddings GROUP BY engine"
            )
        }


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


def add_watchlist_entry(
    label: str, url: str, platform: str = "", *, discovered_via: str = ""
) -> dict[str, Any]:
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO watchlist"
            " (label, url, active, platform, discovered_via, created_at)"
            " VALUES (?, ?, 1, ?, ?, ?)",
            (label, url, platform, discovered_via or "", utcnow()),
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
# Site catalogue (the list of places KidGuard can check)
# --------------------------------------------------------------------------- #
SITE_FIELDS = (
    "name",
    "url",
    "kind",
    "enabled",
    "builtin",
    "last_checked_at",
    "last_status",
    "last_message",
    "last_images",
    "last_walked",
    "last_walk_total",
    "last_findings",
)


def list_sites() -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM sites ORDER BY id").fetchall()
    return [_row(row) or {} for row in rows]


def get_site(site_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM sites WHERE id = ?", (site_id,)).fetchone()
    return _row(row)


def get_site_by_key(key: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM sites WHERE key = ?", (key,)).fetchone()
    return _row(row)


def add_site(
    *,
    key: str,
    name: str,
    url: str = "",
    kind: str = "site",
    enabled: int = 1,
    builtin: int = 0,
) -> dict[str, Any]:
    with connect() as conn:
        conn.execute(
            "INSERT INTO sites (key, name, url, kind, enabled, builtin, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(key) DO UPDATE SET name = excluded.name,"
            " url = excluded.url, enabled = excluded.enabled",
            (key, name, url, kind, int(enabled), int(builtin), utcnow()),
        )
        row = conn.execute("SELECT * FROM sites WHERE key = ?", (key,)).fetchone()
    return _row(row) or {}


def update_site(site_id: int, **fields: Any) -> dict[str, Any] | None:
    unknown = set(fields) - set(SITE_FIELDS)
    if unknown:
        raise ValueError(f"Unknown site field(s): {', '.join(sorted(unknown))}")
    if not fields:
        return get_site(site_id)
    assignments = ", ".join(f"{name} = ?" for name in fields)
    values = [*list(fields.values()), site_id]
    with connect() as conn:
        conn.execute(
            f"UPDATE sites SET {assignments} WHERE id = ?",  # noqa: S608 - allow-listed
            values,
        )
    return get_site(site_id)


def set_all_sites_enabled(enabled: bool) -> int:
    with connect() as conn:
        cur = conn.execute(
            "UPDATE sites SET enabled = ? WHERE builtin = 1 OR kind != 'internet'",
            (1 if enabled else 0,),
        )
        return cur.rowcount or 0


def delete_custom_sites() -> int:
    """Remove everything the parent brought, keeping the built-in roster."""
    with connect() as conn:
        cur = conn.execute("DELETE FROM sites WHERE builtin = 0")
        return cur.rowcount or 0


def delete_site(site_id: int) -> bool:
    with connect() as conn:
        cur = conn.execute("DELETE FROM sites WHERE id = ?", (site_id,))
        return cur.rowcount > 0


def restore_default_sites() -> int:
    """Put the built-in roster back, switched on, after a clear-all."""
    restored = 0
    for key, name, url, kind in DEFAULT_SITES:
        add_site(key=key, name=name, url=url, kind=kind, enabled=1, builtin=1)
        restored += 1
    return restored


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
        "snapshot_rel",
        "image_rel",
        "status",
        "discovered_at",
        "platform",
        "scan_url",
        "capture_tier",
        "visual_similarity",
        "discovered_via",
        "reference_rel",
        "found_phash",
        "capture_policy",
        "pdq_distance",
        "pdq_quality",
        "pdq_hash",
        "review_tier",
        "best_score",
        "second_best_score",
        "margin",
        "vault_size",
        "comparisons_count",
        "score_metric",
        "faces_detected",
        "faces_scored",
        "gated_faces",
        "scoring_model",
        "coverage_json",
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
        "discovered_via",
        "found_phash",
        "capture_policy",
        "pdq_hash",
        "review_tier",
        "score_metric",
        "gated_faces",
        "scoring_model",
        "coverage_json",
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


_SIZE_TOKEN = re.compile(
    r"(?<=/)(?:\d+px|\d+x(?:\d+)?(?:_[A-Za-z]+)?|[wh]_(?:\d+))(?:-|/|_|\.)"
)


def normalize_media_url(url: str) -> str:
    """Reduce an image URL to "the same picture", not the same bytes.

    CDN links (TikTok/Instagram/Facebook) carry rotating signature params, and
    one page usually offers the same photo at several widths. Comparing the path
    with the size token removed keeps both cases from stacking duplicate
    findings, while genuinely different pictures stay different.
    """
    parsed = urlparse(url or "")
    if not parsed.scheme:
        return (url or "").split("?")[0].split("#")[0]
    return _SIZE_TOKEN.sub("", f"{parsed.scheme}://{parsed.netloc}{parsed.path}")


def _same_author(row: dict[str, Any], account_name: str | None) -> bool:
    if account_name is None:
        return True
    want = " ".join((account_name or "").split()).lower()
    have = " ".join((row["account_name"] or "").split()).lower()
    return want == have


def find_match_by_image(
    vault_photo_id: int,
    image_url: str,
    page_url: str,
    account_name: str | None = None,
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
        row = _row(row) or {}
        if normalize_media_url(row["image_url"]) != target:
            continue
        if not _same_author(row, account_name):
            continue
        return row
    return None


def find_match_by_site(
    image_url: str,
    page_url: str,
    exclude_photo_id: int | None = None,
    account_name: str | None = None,
) -> dict[str, Any] | None:
    """Duplicate check that does not depend on which upload found it.

    Quick scans delete their uploads, so the same leak re-found next session
    arrives with a fresh photo id; the link plus the author is the identity.
    """
    target = normalize_media_url(image_url)
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM matches WHERE page_url = ? ORDER BY id", (page_url,)
        ).fetchall()
    for row in rows:
        row = _row(row) or {}
        if exclude_photo_id is not None and row["vault_photo_id"] == exclude_photo_id:
            continue
        if normalize_media_url(row["image_url"]) != target:
            continue
        if not _same_author(row, account_name):
            continue
        return row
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
        "ots_rel",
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


def clear_matches(*, keep_verified: bool = False) -> list[dict[str, Any]]:
    """Remove every finding. The ignore list stays: those images keep being skipped."""
    query = "SELECT * FROM matches"
    params: tuple[Any, ...] = ()
    if keep_verified:
        query += " WHERE status != 'verified'"
    with connect() as conn:
        rows = [dict(row) for row in conn.execute(query, params)]
        ids = [(int(row["id"]),) for row in rows]
        if ids:
            conn.executemany("DELETE FROM matches WHERE id = ?", ids)
            conn.executemany(
                "UPDATE dismissed SET match_id = NULL WHERE match_id = ?", ids
            )
    return rows


def clear_dismissals() -> int:
    """Forget every image the parent dismissed, so a later scan can flag it again."""
    with connect() as conn:
        total = int(conn.execute("SELECT COUNT(*) FROM dismissed").fetchone()[0])
        conn.execute("DELETE FROM dismissed")
    return total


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


def ignored_hash_count() -> int:
    """How many pictures the parent has told KidGuard to stop flagging."""
    with connect() as conn:
        row = conn.execute("SELECT COUNT(*) AS total FROM dismissed").fetchone()
    return int(row["total"] if row else 0)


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


# --------------------------------------------------------------------------- #
# Source health & tier learning
# --------------------------------------------------------------------------- #
def get_cursor(url: str) -> dict[str, Any]:
    """Where the last walk of this feed stopped (0/False when never walked)."""
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM source_cursors WHERE url = ?", (url,)
        ).fetchone()
    return dict(row) if row else {"url": url, "position": 0, "exhausted": 0}


def save_cursor(url: str, platform: str, *, position: int, exhausted: bool) -> None:
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO source_cursors (url, platform, position, exhausted, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(url) DO UPDATE SET
                platform = excluded.platform,
                position = excluded.position,
                exhausted = excluded.exhausted,
                updated_at = excluded.updated_at
            """,
            (url, platform, max(0, int(position)), 1 if exhausted else 0, utcnow()),
        )


def record_source_outcome(
    platform: str,
    *,
    images: int,
    walls: bool = False,
    tiers: dict[str, int] | None = None,
) -> None:
    """Remember how a platform behaved so later scans can adapt to changes."""
    now = utcnow()
    empty = 1 if images == 0 else 0
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO source_stats (
                platform, entries_scanned, images_checked, walls, empty_entries,
                consecutive_empty, last_scan_at, last_success_at
            ) VALUES (?, 1, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(platform) DO UPDATE SET
                entries_scanned = entries_scanned + 1,
                images_checked = images_checked + excluded.images_checked,
                walls = walls + excluded.walls,
                empty_entries = empty_entries + excluded.empty_entries,
                consecutive_empty = CASE
                    WHEN excluded.empty_entries = 1 THEN consecutive_empty + 1
                    ELSE 0
                END,
                last_scan_at = excluded.last_scan_at,
                last_success_at = COALESCE(excluded.last_success_at, last_success_at)
            """,
            (
                platform,
                images,
                int(bool(walls)),
                empty,
                empty,
                now,
                None if empty else now,
            ),
        )
        for tier, count in (tiers or {}).items():
            conn.execute(
                """
                INSERT INTO tier_stats (platform, tier, attempts, images, walls, last_attempt_at)
                VALUES (?, ?, 1, ?, 0, ?)
                ON CONFLICT(platform, tier) DO UPDATE SET
                    attempts = attempts + 1,
                    images = images + excluded.images,
                    last_attempt_at = excluded.last_attempt_at
                """,
                (platform, tier, int(count), now),
            )


def tier_ranking(platform: str) -> list[str]:
    """Tiers ordered by how well they actually worked on this machine.

    A tier earns ranking by returning images; one that keeps coming back empty
    (a renamed embed, a retired endpoint) is pushed behind its alternatives.
    """
    with connect() as conn:
        rows = conn.execute(
            "SELECT tier, attempts, images FROM tier_stats WHERE platform = ?",
            (platform,),
        ).fetchall()
    if not rows:
        return []
    scored = [
        ((row["images"] + 1) / (row["attempts"] + 2), row["attempts"], row["tier"])
        for row in rows
        if row["attempts"] >= 2 or row["images"] > 0
    ]
    scored.sort(key=lambda item: (-item[0], -item[1]))
    return [tier for _, _, tier in scored]


def source_health() -> list[dict[str, Any]]:
    """Per-platform coverage summary for the UI, including drift warnings."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM source_stats ORDER BY last_scan_at DESC"
        ).fetchall()
    report: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        if item["consecutive_empty"] >= 2:
            status = "warning"
            hint = (
                "The last scans opened this site but found no images. Its layout may have "
                "changed — paste an image link from the page."
            )
        elif item["images_checked"] == 0 and item["walls"] > 0:
            status = "blocked"
            hint = (
                "Public views were blocked by a login wall. Enable your own browser session "
                "for this source, or paste image links directly."
            )
        else:
            status = "ok"
            hint = ""
        item.update({"status": status, "hint": hint})
        report.append(item)
    return report


# --------------------------------------------------------------------------- #
# Per-domain politeness
# --------------------------------------------------------------------------- #
def note_domain_visit(domain: str) -> None:
    """Remember when a domain was last visited, so the next visit can wait."""
    if not domain:
        return
    now = utcnow()
    with connect() as conn:
        conn.execute(
            "INSERT INTO domain_visits (domain, last_visit_at, visits)"
            " VALUES (?, ?, 1)"
            " ON CONFLICT(domain) DO UPDATE SET"
            "   last_visit_at = excluded.last_visit_at,"
            "   visits = domain_visits.visits + 1",
            (domain, now),
        )


def last_domain_visit(domain: str) -> str | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT last_visit_at FROM domain_visits WHERE domain = ?", (domain,)
        ).fetchone()
    return row["last_visit_at"] if row else None


def domain_visits(limit: int = 100) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT domain, last_visit_at, visits FROM domain_visits"
            " ORDER BY last_visit_at DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
    return [dict(row) for row in rows]


# --------------------------------------------------------------------------- #
# Scheduler bookkeeping
# --------------------------------------------------------------------------- #
def scheduler_state() -> dict[str, dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM scheduler_state").fetchall()
    return {row["key"]: dict(row) for row in rows}


def record_scheduler_run(
    key: str,
    *,
    status: str,
    message: str = "",
    next_run_at: str | None = None,
) -> None:
    now = utcnow()
    with connect() as conn:
        conn.execute(
            "INSERT INTO scheduler_state"
            " (key, last_run_at, last_status, last_message, next_run_at, runs)"
            " VALUES (?, ?, ?, ?, ?, 1)"
            " ON CONFLICT(key) DO UPDATE SET"
            "   last_run_at = excluded.last_run_at,"
            "   last_status = excluded.last_status,"
            "   last_message = excluded.last_message,"
            "   next_run_at = excluded.next_run_at,"
            "   runs = scheduler_state.runs + 1",
            (key, now, status, message, next_run_at),
        )


def due_scheduled_key(key: str, interval_minutes: int) -> bool:
    state = scheduler_state().get(key)
    if not state or not state.get("last_run_at"):
        return True
    from datetime import datetime, timedelta

    try:
        last = datetime.fromisoformat(str(state["last_run_at"]).replace("Z", "+00:00"))
    except ValueError:
        return True
    return datetime.now(UTC) >= last + timedelta(minutes=max(5, interval_minutes))
