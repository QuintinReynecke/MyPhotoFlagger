"""Filesystem layout for KidGuard Local.

Every path resolves lazily so tests (and users with an external drive) can point
KIDGUARD_DATA_DIR somewhere else without reloading the modules.
"""

from __future__ import annotations

import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_DIR = BACKEND_DIR.parent

# Chromium is an application dependency, not user data: keep the download beside
# the app instead of in a home-directory cache that a cleanup tool can delete.
# Playwright reads this when it resolves a browser, so it must be set before the
# first launch — importing this module happens long before that.
BROWSERS_DIR = PROJECT_DIR / ".playwright-browsers"
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(BROWSERS_DIR))


def data_dir() -> Path:
    override = os.environ.get("KIDGUARD_DATA_DIR")
    return Path(override).expanduser().resolve() if override else PROJECT_DIR / "data"


def db_path() -> Path:
    override = os.environ.get("KIDGUARD_DB_PATH")
    return (
        Path(override).expanduser().resolve()
        if override
        else data_dir() / "kidguard.db"
    )


def vault_dir() -> Path:
    return data_dir() / "vault"


def session_dir() -> Path:
    return data_dir() / "session"


def evidence_dir() -> Path:
    return data_dir() / "evidence"


def pending_evidence_dir() -> Path:
    return evidence_dir() / "pending"


def verified_evidence_dir() -> Path:
    return evidence_dir() / "verified"


def bundle_dir() -> Path:
    return evidence_dir() / "bundles"


def browsers_dir() -> Path:
    return Path(os.environ["PLAYWRIGHT_BROWSERS_PATH"]).expanduser()


def models_dir() -> Path:
    """Where ONNX models live. Overridable so tests can share one download."""
    override = os.environ.get("KIDGUARD_MODELS_DIR")
    return Path(override).expanduser().resolve() if override else data_dir() / "models"


def cache_dir() -> Path:
    return data_dir() / "cache"


def thumb_cache_dir() -> Path:
    return cache_dir() / "thumbs"


def tmp_scan_dir() -> Path:
    return data_dir() / "tmp_scan"


def self_test_dir() -> Path:
    return data_dir() / "test_output"


def sample_data_dir() -> Path:
    return BACKEND_DIR / "sample_data"


def ensure_dirs() -> None:
    for path in (
        data_dir(),
        vault_dir(),
        session_dir(),
        pending_evidence_dir(),
        verified_evidence_dir(),
        bundle_dir(),
        thumb_cache_dir(),
        models_dir(),
        tmp_scan_dir(),
        self_test_dir(),
    ):
        path.mkdir(parents=True, exist_ok=True)


def to_rel(path: Path) -> str:
    """Store paths relative to the data directory so the folder stays portable."""
    return str(Path(path).resolve().relative_to(data_dir().resolve())).replace(
        os.sep, "/"
    )


def from_rel(rel: str | None) -> Path | None:
    if not rel:
        return None
    return (data_dir() / rel).resolve()
