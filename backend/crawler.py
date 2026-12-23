"""Polite multi-page harvesting, orchestrated by Crawlee when it is installed.

Crawlee gives the crawl a persistent local request queue and a concurrency
limit, so a burst of discovered URLs is walked one polite step at a time and
survives a restart. When Crawlee is absent the same contract is served by a
sequential Playwright loop, because the app must work on a plain install.

Nothing here uploads anything: it opens public pages the parent pointed at and
reads their pictures.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any
from urllib.parse import urlparse

import browser as browser_module
import database
import paths

logger = logging.getLogger("kidguard.crawler")

DEFAULT_PER_PAGE = 60
DEFAULT_MAX_PAGES = 20
# Minimum seconds between two visits to the same domain, whatever the caller asks.
MIN_DOMAIN_GAP_SECONDS = 5.0


def available() -> bool:
    try:
        import crawlee  # noqa: F401

        return True
    except Exception:
        return False


def status() -> dict[str, Any]:
    installed = available()
    return {
        "engine": "crawlee" if installed else "playwright",
        "available": installed,
        "detail": (
            "Crawlee is installed: crawls use a persistent local request queue."
            if installed
            else "Crawlee is not installed; crawls run as a sequential local loop."
        ),
        "storage_dir": str(paths.data_dir() / "crawlee"),
    }


def _wait_for_domain(domain: str, gap: float = MIN_DOMAIN_GAP_SECONDS) -> None:
    """Respect a per-domain gap, using the last visit recorded in SQLite."""
    if not domain:
        return
    last = database.last_domain_visit(domain)
    if not last:
        return
    from datetime import UTC, datetime

    try:
        then = datetime.fromisoformat(str(last).replace("Z", "+00:00"))
    except ValueError:
        return
    elapsed = (datetime.now(UTC) - then).total_seconds()
    if elapsed < gap:
        time.sleep(gap - elapsed)


def _storage_dir() -> str:
    directory = paths.data_dir() / "crawlee"
    directory.mkdir(parents=True, exist_ok=True)
    return str(directory)


async def _crawlee_harvest(
    urls: list[str],
    *,
    per_page: int,
    max_pages: int,
    settings: dict[str, Any],
) -> dict[str, Any]:
    """Walk the URLs with Crawlee's PlaywrightCrawler."""
    os.environ.setdefault("CRAWLEE_STORAGE_DIR", _storage_dir())
    try:
        from crawlee.crawlers import PlaywrightCrawler
    except Exception:  # pragma: no cover - older layout
        from crawlee.playwright_crawler import PlaywrightCrawler

    from scanner import IMAGE_HARVEST_JS

    pages: list[dict[str, Any]] = []

    async def handler(context: Any) -> None:
        page = context.page
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=20_000)
        except Exception:
            pass
        for _ in range(int(settings.get("scroll_steps", 4))):
            try:
                await page.mouse.wheel(0, 1_600)
                await page.wait_for_timeout(350)
            except Exception:
                break
        try:
            snapshot = await page.evaluate(IMAGE_HARVEST_JS)
        except Exception:
            snapshot = {"images": [], "pageUrl": context.request.url}
        images = (snapshot.get("images") or [])[:per_page]
        pages.append(
            {
                "url": snapshot.get("pageUrl") or context.request.url,
                "title": snapshot.get("title") or "",
                "images": [image["url"] for image in images],
            }
        )
        database.note_domain_visit(urlparse(context.request.url).netloc)

    crawler = PlaywrightCrawler(
        request_handler=handler,
        headless=True,
        max_requests_per_crawl=max(1, min(len(urls), max_pages)),
        max_concurrency=1,
    )
    await crawler.run(urls)
    return {"engine": "crawlee", "pages": pages}


def _playwright_harvest(
    urls: list[str],
    *,
    per_page: int,
    max_pages: int,
    settings: dict[str, Any],
) -> dict[str, Any]:
    """Sequential fallback with the same result shape."""
    from playwright.sync_api import sync_playwright
    from scanner import IMAGE_HARVEST_JS

    pages: list[dict[str, Any]] = []
    with sync_playwright() as playwright:
        launched, context, info = browser_module.build_context(playwright, settings)
        try:
            for url in urls[:max_pages]:
                _wait_for_domain(urlparse(url).netloc)
                page = context.new_page()
                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=30_000)
                    for _ in range(int(settings.get("scroll_steps", 4))):
                        page.mouse.wheel(0, 1_600)
                        page.wait_for_timeout(300)
                    snapshot = page.evaluate(IMAGE_HARVEST_JS)
                    pages.append(
                        {
                            "url": snapshot.get("pageUrl") or url,
                            "title": snapshot.get("title") or "",
                            "images": [
                                image["url"]
                                for image in (snapshot.get("images") or [])[:per_page]
                            ],
                        }
                    )
                    database.note_domain_visit(urlparse(url).netloc)
                except Exception as exc:
                    logger.info("Could not harvest %s: %s", url, exc)
                finally:
                    page.close()
        finally:
            try:
                context.close()
            finally:
                if launched is not None:
                    try:
                        launched.close()
                    except Exception:
                        pass
        return {"engine": "playwright", "pages": pages, "browser": info}


def harvest(
    urls: list[str],
    *,
    per_page: int = DEFAULT_PER_PAGE,
    max_pages: int = DEFAULT_MAX_PAGES,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Open each URL politely and return the picture URLs it publishes."""
    urls = [url for url in urls if url]
    if not urls:
        return {"engine": "none", "pages": [], "images": 0}
    settings = settings or database.get_settings()
    if available():
        try:
            result = asyncio.run(
                _crawlee_harvest(
                    urls, per_page=per_page, max_pages=max_pages, settings=settings
                )
            )
        except Exception as exc:  # pragma: no cover - depends on host
            logger.warning("Crawlee crawl failed (%s); using the local loop", exc)
            result = _playwright_harvest(
                urls, per_page=per_page, max_pages=max_pages, settings=settings
            )
            result["warning"] = f"Crawlee failed: {exc}"
    else:
        result = _playwright_harvest(
            urls, per_page=per_page, max_pages=max_pages, settings=settings
        )
    result["images"] = sum(len(page["images"]) for page in result["pages"])
    return result
