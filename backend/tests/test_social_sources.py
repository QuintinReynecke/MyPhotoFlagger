"""Social-source behaviour: JSON-only feeds, plugin/embed pages, login walls.

The pages here stand in for the real platforms: no images in the HTML for the
feed, images behind a JSON payload (like Instagram/TikTok do), an og:image-only
page (like a Facebook plugin/post preview) and a pure login wall. The scanner is
driven through the same adapter code that talks to the real sites.
"""

from __future__ import annotations

import functools
import http.server
import threading
from pathlib import Path

import database
import main
import pytest
import scanner
from PIL import Image

pytest.importorskip("playwright.sync_api")


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args, **kwargs):
        pass


def _feed_html(base: str) -> str:
    """Instagram-style: the grid only exists inside a JSON payload."""
    return f"""<!doctype html>
<html><head><title>Little Sprouts on Example Social</title>
<meta property="og:site_name" content="Example Social"></head>
<body>
<h1>little.sprouts</h1>
<p>Public profile</p>
<script type="application/json">
{{"data":{{"user":{{"edge_owner_to_timeline_media":{{"edges":[
  {{"node":{{"display_url":"{base}/photos/leak_edited.jpg"}}}}
]}}}}}}}}
</script>
</body></html>
"""


def _plugin_html(base: str) -> str:
    """Facebook-plugin style: no <img> in the markup, only a preview image."""
    return f"""<!doctype html>
<html><head><title>Little Sprouts Daycare - Home</title>
<meta property="og:title" content="Little Sprouts Daycare">
<meta property="og:image" content="{base}/photos/lazy.jpg">
</head><body><div id="pagelet"></div></body></html>
"""


def _walled_html() -> str:
    """A login notice *and* one public photo: partial evidence."""
    return """<!doctype html>
<html><head><title>Profile - Example Social</title></head>
<body>
<p>Log in to Instagram to see more photos from little.sprouts.</p>
<img src="photos/face_only.jpg" width="420" height="520" alt="photo">
</body></html>
"""


def _blocked_html() -> str:
    return """<!doctype html>
<html><head><title>Instagram</title></head>
<body><p>Log in to Instagram to continue. Sign up for Instagram.</p></body></html>
"""


def _build_images(root: Path) -> None:
    import vision_engine

    (root / "photos").mkdir(parents=True)
    base = vision_engine.load_image(
        Path(__file__).resolve().parent / "fixtures" / "face_a.jpg"
    )
    base.resize((base.width // 2, base.height // 2), Image.LANCZOS).save(
        root / "photos" / "leak_edited.jpg", quality=72
    )
    base.crop(
        (int(base.width * 0.03), int(base.height * 0.03), base.width, base.height)
    ).save(root / "photos" / "lazy.jpg", quality=80)
    base.crop(
        (int(base.width * 0.15), int(base.height * 0.15), base.width, base.height)
    ).save(root / "photos" / "face_only.jpg", quality=88)


@pytest.fixture
def social_site(tmp_path):
    root = tmp_path / "social"
    root.mkdir()
    _build_images(root)

    handler = functools.partial(_QuietHandler, directory=str(root))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    (root / "feed.html").write_text(_feed_html(base), encoding="utf-8")
    (root / "plugin.html").write_text(_plugin_html(base), encoding="utf-8")
    (root / "walled.html").write_text(_walled_html(), encoding="utf-8")
    (root / "blocked.html").write_text(_blocked_html(), encoding="utf-8")
    try:
        yield base
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def vaulted_child(face_a):
    result = main._ingest_photo(face_a, "child_reference.jpg")
    assert result["added"] is True
    return result["photo"]


def _scan(entry: dict) -> scanner.Scanner:
    settings = database.get_settings()
    settings.update({"page_delay_min": 0, "page_delay_max": 0, "scroll_steps": 0})
    runner = scanner.Scanner(
        settings=settings,
        vault_index=database.vault_index(),
        scan_id=database.create_scan(1),
        log=lambda level, message: None,
        stop_event=threading.Event(),
    )
    runner.run([entry])
    return runner


def test_images_hidden_in_json_are_found_and_matched(social_site, vaulted_child):
    entry = database.add_watchlist_entry(
        "Example Social profile", f"{social_site}/feed.html", platform="instagram"
    )
    runner = _scan(entry)

    matches = database.list_matches(status="all")
    assert runner.outcome.matches_found == len(matches) >= 1
    match = matches[0]
    assert match["platform"] == "instagram"
    assert match["capture_tier"] == "embed" or match["capture_tier"] == "public"
    assert match["image_url"].endswith("/photos/leak_edited.jpg")
    assert match["account_name"]
    # A feed this small is what a stub looks like, so the entry says "partial"
    # rather than claiming the profile was read.
    stored = database.get_watchlist_entry(entry["id"])
    assert stored["last_scan_status"] == "partial"
    assert "not a real look" in stored["last_scan_message"]


def test_plugin_preview_image_is_matched(social_site, vaulted_child):
    entry = database.add_watchlist_entry(
        "Daycare page", f"{social_site}/plugin.html", platform="facebook"
    )
    runner = _scan(entry)

    assert runner.outcome.matches_found >= 1
    match = database.list_matches(status="all")[0]
    assert match["platform"] == "facebook"
    assert match["image_url"].endswith("/photos/lazy.jpg")


def test_login_wall_with_public_photos_is_partial(social_site, vaulted_child):
    entry = database.add_watchlist_entry(
        "Walled profile", f"{social_site}/walled.html", platform="instagram"
    )
    runner = _scan(entry)

    stored = database.get_watchlist_entry(entry["id"])
    assert runner.outcome.matches_found >= 1
    assert stored["last_scan_status"] == "partial"
    assert "Login wall encountered - partial scan" in stored["last_scan_message"]


def test_fully_blocked_page_reports_login_wall(social_site, vaulted_child):
    entry = database.add_watchlist_entry(
        "Blocked profile", f"{social_site}/blocked.html", platform="instagram"
    )
    runner = _scan(entry)

    stored = database.get_watchlist_entry(entry["id"])
    assert runner.outcome.matches_found == 0
    assert stored["last_scan_status"] == "blocked_auth"
    assert "Login wall encountered - partial scan" in stored["last_scan_message"]


def test_platform_catalogue_endpoint(client):
    body = client.get("/api/platforms").json()
    keys = {item["key"] for item in body["platforms"]}
    assert {"facebook", "instagram", "tiktok", "reddit", "pinterest", "youtube"} <= keys
    assert body["session"]["use_own_session"] is False
    instagram = next(item for item in body["platforms"] if item["key"] == "instagram")
    assert "session" in instagram["login_hint"].lower()


def test_watchlist_stores_the_detected_platform(client):
    response = client.post(
        "/api/watchlist",
        json={
            "label": "Grandma public page",
            "url": "https://www.facebook.com/littlesprouts",
        },
    )
    assert response.status_code == 200
    assert response.json()["entry"]["platform"] == "facebook"


def test_access_probe_reports_reachable_images(client, social_site):
    response = client.post(
        "/api/platforms/probe", json={"url": f"{social_site}/plugin.html"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["verdict"] == "public"
    assert body["attempts"][0]["images"] >= 1
    assert body["session"]["mode"] == "anonymous"


def test_manual_image_scan_creates_a_finding(client, social_site, vaulted_child):
    response = client.post(
        "/api/scans/image",
        json={
            "url": f"{social_site}/photos/leak_edited.jpg",
            "page_url": f"{social_site}/feed.html",
            "label": "Pasted from my browser",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["matched"] is True
    assert body["images_checked"] == 1
    assert body["match"]["page_url"] == f"{social_site}/feed.html"
    assert body["match"]["capture_tier"] == "manual"
    assert body["match"]["watchlist_label"] == "Pasted from my browser"


def test_manual_image_scan_of_a_known_leak_points_at_the_finding(
    client, social_site, vaulted_child
):
    """Pasting the same link twice must not read as "no match"."""
    payload = {
        "url": f"{social_site}/photos/leak_edited.jpg",
        "page_url": f"{social_site}/feed.html",
        "label": "Pasted from my browser",
    }
    first = client.post("/api/scans/image", json=payload).json()
    second = client.post("/api/scans/image", json=payload).json()

    assert first["matched"] is True and first["already_flagged"] is False
    assert second["matched"] is True
    assert second["already_flagged"] is True
    assert second["match"]["id"] == first["match"]["id"]


def test_manual_image_scan_needs_a_vault_photo(client, social_site):
    response = client.post(
        "/api/scans/image", json={"url": f"{social_site}/photos/leak_edited.jpg"}
    )
    assert response.status_code == 400
    assert "reference photo" in response.json()["detail"]


def test_session_endpoints(client, tmp_path):
    status = client.get("/api/session").json()
    assert status["use_own_session"] is False
    assert status["profile_exists"] is False

    missing = client.put(
        "/api/session/cookies", json={"path": str(tmp_path / "nope.txt")}
    )
    assert missing.status_code == 400

    cookie_file = tmp_path / "cookies.txt"
    cookie_file.write_text(
        "# Netscape HTTP Cookie File\n"
        ".instagram.com\tTRUE\t/\tTRUE\t1999999999\tsessionid\tdemo123\n",
        encoding="utf-8",
    )
    saved = client.put("/api/session/cookies", json={"path": str(cookie_file)})
    assert saved.status_code == 200
    assert saved.json()["session"]["cookies_file"].endswith("cookies.txt")

    cleared = client.delete("/api/session")
    assert cleared.status_code == 200
    assert cleared.json()["session"]["use_own_session"] is False
