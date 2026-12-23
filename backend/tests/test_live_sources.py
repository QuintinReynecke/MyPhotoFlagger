"""Opt-in coverage probe: does each public entry point still return images?

Run on demand (``pytest -m live``) when a platform redesigns itself and you want
to know what still works from this machine. Never runs as part of the default
suite, and never logs in to anything.
"""

from __future__ import annotations

import platforms
import pytest
from playwright.sync_api import sync_playwright

pytestmark = pytest.mark.live

SAMPLES = [
    ("web", "https://www.wikipedia.org/"),
    ("reddit", "https://www.reddit.com/r/aww/"),
    ("youtube", "https://www.youtube.com/@NASA/videos"),
]


@pytest.mark.parametrize(("key", "url"), SAMPLES)
def test_public_entry_point_still_yields_images(key, url):
    """A source that silently stops returning images is how coverage rots."""
    attempts = platforms.plan(url)
    assert attempts, f"no scan plan for {url}"
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            context = browser.new_context(
                viewport={"width": 1366, "height": 900},
                user_agent=(
                    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
                ),
            )
            page = context.new_page()
            found = 0
            for attempt in attempts:
                try:
                    response = page.goto(
                        attempt.url, wait_until="domcontentloaded", timeout=45_000
                    )
                except Exception:
                    continue
                html = ""
                if response is not None:
                    try:
                        html = response.text()
                    except Exception:
                        html = ""
                html = html or page.content()
                found += len(platforms.extract_html(key, html))
                if found:
                    break
            assert found > 0, (
                f"{key} returned no public images from {url} — adapter needs review"
            )
        finally:
            browser.close()
