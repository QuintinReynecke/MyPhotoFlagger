import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import database
import paths


@pytest.fixture(autouse=True)
def isolated_data(tmp_path, monkeypatch):
    """Every test gets its own throw-away data folder (db, vault, evidence)."""
    data_dir = tmp_path / "data"
    monkeypatch.setenv("KIDGUARD_DATA_DIR", str(data_dir))
    monkeypatch.delenv("KIDGUARD_DB_PATH", raising=False)
    # Models are 20-40 MB each: share one download across the whole run.
    monkeypatch.setenv(
        "KIDGUARD_MODELS_DIR",
        str(Path(__file__).resolve().parents[2] / "data" / "models"),
    )
    paths.ensure_dirs()
    database.init_db()
    # A scan must never upload a fixture photo to a real image index during the
    # test run: reverse image search is exercised directly in
    # test_reverse_image.py, where the engines are stubbed. Written straight to
    # the table so the settings version stays at "never migrated" for the
    # upgrade tests.
    with database.connect() as conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES ('reverse_image_enabled', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (database.json.dumps(False),),
        )
    # The default roster points at real platforms; a test must never open them.
    database.set_all_sites_enabled(False)
    return data_dir


@pytest.fixture
def opencv_faces():
    """Skip (don't fail) when the optional OpenCV face models are absent."""
    import faces_opencv

    if not faces_opencv.models_present():
        pytest.skip("OpenCV face models are not downloaded (data/models).")
    return faces_opencv


@pytest.fixture(scope="session")
def fixtures_dir() -> Path:
    return Path(__file__).resolve().parent / "fixtures"


@pytest.fixture
def face_a(fixtures_dir) -> Path:
    return fixtures_dir / "face_a.jpg"


@pytest.fixture
def face_b(fixtures_dir) -> Path:
    return fixtures_dir / "face_b.jpg"


@pytest.fixture
def client():
    import main
    from fastapi.testclient import TestClient

    with TestClient(main.app) as test_client:
        yield test_client


@pytest.fixture
def roster():
    """Switch the default site catalogue back on for one test."""
    rows = database.restore_default_sites()
    yield rows
    database.set_all_sites_enabled(False)
