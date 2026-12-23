"""Ask the platforms what they will give an anonymous visitor.

The probe is deliberately cheap: it opens each public entry point for a URL,
scrolls a little, counts the images that would be scanned, and reports whether a
login wall appeared. Nothing is downloaded, matched or stored, so a parent can
sanity-check a watchlist URL (and see the honest limits of each site) before
running a full scan.
"""

from __future__ import annotations

import time
from typing import Any

import browser as browser_module
import platforms
import scanner

PROBE_SCROLL_STEPS = 2
PROBE_TIMEOUT_MS = 30_000


def _probe_page(
    page: Any, attempt: platforms.Attempt, platform: platforms.Platform
) -> dict[str, Any]:
    sink: dict[str, list[str]] = {"images": []}

    def handler(response: Any) -> None:
        try:
            request = response.request
            if request.resource_type == "image" and response.status == 200:
                sink["images"].append(response.url)
            elif platform.api_patterns and any(
                pattern in response.url for pattern in platform.api_patterns
            ):
                try:
                    sink["images"].extend(
                        platforms.extract_json(platform.key, response.json())
                    )
                except Exception:
                    return
        except Exception:
            return

    page.on("response", handler)
    result: dict[str, Any] = {
        "tier": attempt.tier,
        "note": attempt.note,
        "url": attempt.url,
        "status": None,
        "title": "",
        "images": 0,
        "large_images": 0,
        "page_images": 0,
        "network_images": 0,
        "login_wall": False,
        "error": "",
        "samples": [],
    }
    try:
        try:
            response = page.goto(
                attempt.url, wait_until="domcontentloaded", timeout=PROBE_TIMEOUT_MS
            )
            result["status"] = response.status if response is not None else None
        except Exception as exc:
            result["error"] = f"{type(exc).__name__}"
            return result
        for state, timeout in (("load", 10_000), ("networkidle", 5_000)):
            try:
                page.wait_for_load_state(state, timeout=timeout)
            except Exception:
                pass
        try:
            page.keyboard.press("Escape")
            closer = page.locator('[aria-label="Close"]').first
            if closer.count():
                closer.click(timeout=1_000, force=True)
        except Exception:
            pass
        for _ in range(PROBE_SCROLL_STEPS):
            try:
                page.mouse.wheel(0, 1200)
                page.wait_for_timeout(600)
            except Exception:
                break
        try:
            snapshot = page.evaluate(scanner.IMAGE_HARVEST_JS)
        except Exception:
            snapshot = {"images": [], "title": ""}
        try:
            html = page.content()
        except Exception:
            html = ""

        dom = snapshot.get("images", [])
        embedded = platforms.extract_html(platform.key, html)
        min_dimension = 150
        large = [
            image
            for image in dom
            if int(image.get("w") or 0) >= min_dimension
            and int(image.get("h") or 0) >= min_dimension
        ]
        seen: set[str] = set()
        samples: list[str] = []
        for image in [*dom, *({"url": url} for url in [*embedded, *sink["images"]])]:
            url = (image.get("url") or "").strip()
            if not url.startswith("http") or url in seen:
                continue
            seen.add(url)
            samples.append(url)
            if len(samples) >= 5:
                break

        result.update(
            {
                "title": (snapshot.get("title") or "").strip()[:120],
                "page_images": len(dom),
                "network_images": len(sink["images"]),
                "images": len(seen),
                "large_images": len(large),
                "samples": samples,
                "login_wall": scanner.Scanner._login_wall(page, platform.key),
            }
        )
        return result
    finally:
        try:
            page.remove_listener("response", handler)
        except Exception:
            pass


def _verdict(
    platform: platforms.Platform, results: list[dict[str, Any]], own_session: bool
) -> tuple[str, str]:
    best = max(
        results, key=lambda item: (item["images"], -item["login_wall"]), default=None
    )
    if best and best["images"]:
        where = best["tier"].replace("public", "public page")
        message = f"{platform.name}: {best['images']} image(s) reachable via the {where} view."
        if best["login_wall"]:
            return (
                "partial",
                message
                + " A login wall was also shown, so the list may be incomplete.",
            )
        return "public", message
    if any(item["login_wall"] for item in results):
        if own_session:
            return (
                "session",
                f"{platform.name} blocked the anonymous views. Your saved session is "
                "enabled — run a scan to use it.",
            )
        return (
            "blocked",
            f"{platform.name} only shows a login wall. Enable “Use my own browser "
            "session” in the Scan tab (or paste the image URL directly) to scan it.",
        )
    return (
        "empty",
        f"{platform.name} opened normally but returned no images. Check the URL, or "
        "paste a direct image/page link instead.",
    )


def probe(url: str, settings: dict[str, Any]) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright

    platform = platforms.detect(url)
    attempts = platforms.plan(url)[:3]
    started = time.time()
    results: list[dict[str, Any]] = []
    session: dict[str, Any] = {"mode": "anonymous"}
    try:
        with sync_playwright() as playwright:
            browser, context, session = browser_module.build_context(
                playwright, settings
            )
            try:
                for attempt in attempts:
                    page = context.new_page()
                    try:
                        results.append(_probe_page(page, attempt, platform))
                    finally:
                        try:
                            page.close()
                        except Exception:
                            pass
                    if results[-1]["images"] and not results[-1]["login_wall"]:
                        break
            finally:
                context.close()
                if browser is not None:
                    browser.close()
    except Exception as exc:  # pragma: no cover - host/browser specific
        return {
            "platform": {"key": platform.key, "name": platform.name},
            "attempts": results,
            "verdict": "error",
            "message": f"Could not open a local browser: {type(exc).__name__}: {exc}",
            "session": session,
            "seconds": round(time.time() - started, 1),
        }

    verdict, message = _verdict(
        platform, results, bool(settings.get("use_own_session"))
    )
    return {
        "platform": {
            "key": platform.key,
            "name": platform.name,
            "coverage": platform.coverage,
            "login_hint": platform.login_hint,
        },
        "attempts": results,
        "verdict": verdict,
        "message": message,
        "session": session,
        "seconds": round(time.time() - started, 1),
    }
