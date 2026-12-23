"""Local browser handling for the scanner: anonymous, always.

KidGuard never asks the parent for a login, a cookie export or a browser
extension. Every scan opens a fresh throwaway browser with no stored profile, so
what it sees is exactly what any visitor sees without an account.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import paths

logger = logging.getLogger("kidguard.browser")

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
VIEWPORT = {"width": 1440, "height": 900}
LAUNCH_ARGS = (
    "--disable-blink-features=AutomationControlled",
    "--disable-dev-shm-usage",
    "--disable-notifications",
)

_STEALTH = """
Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
Object.defineProperty(navigator, 'languages', {get: () => ['en-US', 'en']});
Object.defineProperty(navigator, 'plugins', {get: () => [1, 2, 3, 4, 5]});
window.chrome = window.chrome || {runtime: {}};
"""

CONTEXT_OPTIONS: dict[str, Any] = {
    "user_agent": USER_AGENT,
    "viewport": VIEWPORT,
    "locale": "en-US",
    "timezone_id": "UTC",
    "ignore_https_errors": True,
    "java_script_enabled": True,
    "extra_http_headers": {"Accept-Language": "en-US,en;q=0.9"},
}


class SessionError(RuntimeError):
    pass


# --------------------------------------------------------------------------- #
# Browser engine: Camoufox (anti-detect Firefox) when installed, else Chromium
# --------------------------------------------------------------------------- #
# Camoufox changes its fingerprint surface between releases, so the version is
# pinned: an unexpected build is reported instead of silently trusted.
CAMOUFOX_PINNED_VERSION = "0.4"
BROWSER_ENGINES = ("auto", "camoufox", "chromium")


def camoufox_status() -> dict[str, Any]:
    """Is Camoufox installed, and does it match the pinned major version?"""
    try:
        import camoufox
    except Exception as exc:
        return {
            "available": False,
            "version": None,
            "pinned": CAMOUFOX_PINNED_VERSION,
            "matches_pin": False,
            "detail": f"Camoufox is not installed ({type(exc).__name__}).",
        }
    version = ""
    try:
        from importlib.metadata import version as dist_version

        version = dist_version("camoufox")
    except Exception:
        version = str(getattr(camoufox, "__version__", "") or "")
    matches = bool(version) and version.split(".")[0] == CAMOUFOX_PINNED_VERSION
    return {
        "available": True,
        "version": version or "unknown",
        "pinned": CAMOUFOX_PINNED_VERSION,
        "matches_pin": matches,
        "detail": (
            "Camoufox is installed and matches the pinned version."
            if matches
            else f"Camoufox {version or 'unknown'} differs from the pinned "
            f"{CAMOUFOX_PINNED_VERSION}.x; fingerprints may change between releases."
        ),
    }


def resolve_engine(settings: dict[str, Any]) -> str:
    """Which engine a scan will actually use, given the setting and the host."""
    chosen = str((settings or {}).get("browser_engine") or "auto").strip().lower()
    if chosen not in BROWSER_ENGINES:
        chosen = "auto"
    if chosen == "camoufox":
        return "camoufox" if camoufox_status()["available"] else "chromium"
    if chosen == "chromium":
        return "chromium"
    return "camoufox" if camoufox_status()["available"] else "chromium"


def launch_camoufox(settings: dict[str, Any], *, headless: bool) -> tuple[Any, Any]:
    """Start Camoufox and return ``(browser, context)``.

    ``humanize=True`` adds human-like mouse movement, and the OS fingerprint is
    limited to desktop Windows/macOS so the parent looks like an ordinary
    visitor rather than a headless datacentre client.
    """
    from camoufox.sync_api import Camoufox

    options: dict[str, Any] = {
        "headless": headless,
        "os": ["windows", "macos"],
        "humanize": bool(settings.get("browser_humanize", True)),
        "locale": "en-US",
    }
    manager = Camoufox(**options)
    browser = manager.__enter__()
    context = browser.new_context()
    context.add_init_script(_STEALTH)
    return manager, context


def build_context(
    playwright: Any,
    settings: dict[str, Any],
    *,
    headless: bool | None = None,
) -> tuple[Any, Any, dict[str, Any]]:
    """Return ``(browser, context, info)`` for a scan.

    ``browser`` is ``None`` when Camoufox owns the context, because that manager
    must be shut down instead of the browser.
    """
    if headless is None:
        headless = True
    engine = resolve_engine(settings)
    info: dict[str, Any] = {
        "mode": "anonymous",
        "headless": headless,
        "engine": engine,
    }

    if engine == "camoufox":
        try:
            manager, context = launch_camoufox(settings, headless=headless)
            status = camoufox_status()
            if not status["matches_pin"]:
                logger.warning("%s", status["detail"])
                info["engine_warning"] = status["detail"]
            return manager, context, info
        except Exception as exc:  # pragma: no cover - host specific
            logger.warning(
                "Camoufox could not start (%s); falling back to Chromium", exc
            )
            info["engine"] = "chromium"
            info["engine_warning"] = f"Camoufox could not start: {exc}"

    browser = launch_browser(playwright)
    context = browser.new_context(**CONTEXT_OPTIONS)
    context.add_init_script(_STEALTH)
    return browser, context, info


def launch_browser(playwright: Any) -> Any:
    last_error: Exception | None = None
    for args in (list(LAUNCH_ARGS), [*LAUNCH_ARGS, "--no-sandbox"]):
        try:
            return playwright.chromium.launch(headless=True, args=args)
        except Exception as exc:  # pragma: no cover - host specific
            last_error = exc
    raise SessionError(
        "Could not start the local Chromium browser. Install it with: "
        f"{sys.executable} -m playwright install chromium "
        "(or press 'Download browser' in KidGuard). "
        f"({last_error})"
    )


_CHROMIUM_CACHE: dict[str, Any] = {"checked_at": 0.0, "status": None}
_CHROMIUM_CACHE_SECONDS = 60.0
_INSTALL_LOCK = threading.Lock()


def chromium_status(force: bool = False) -> dict[str, Any]:
    """Is the Playwright Chromium build present on this machine?

    Launching Playwright just to answer that costs a moment, so the answer is
    cached for a minute and refreshed after a download.
    """
    cached = _CHROMIUM_CACHE["status"]
    if (
        cached is not None
        and not force
        and time.time() - _CHROMIUM_CACHE["checked_at"] < _CHROMIUM_CACHE_SECONDS
    ):
        return cached
    status = _probe_chromium()
    _CHROMIUM_CACHE["status"] = status
    _CHROMIUM_CACHE["checked_at"] = time.time()
    return status


def _probe_chromium() -> dict[str, Any]:
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # pragma: no cover - install-time issue
        return {
            "installed": False,
            "path": None,
            "reason": f"Playwright is not installed ({exc})",
        }
    try:
        with sync_playwright() as playwright:
            path = playwright.chromium.executable_path
    except Exception as exc:  # pragma: no cover - host specific
        return {"installed": False, "path": None, "reason": str(exc)[:300]}
    installed = bool(path) and Path(path).exists()
    return {
        "installed": installed,
        "path": path,
        "reason": None
        if installed
        else "The browser download is missing from this machine.",
    }


def install_chromium() -> dict[str, Any]:
    """Download the Chromium build the scanner drives. Roughly 130 MB, once."""
    if not _INSTALL_LOCK.acquire(blocking=False):
        return {
            "ok": False,
            "message": "A browser download is already running.",
            "chromium": chromium_status(),
        }
    try:
        command = [sys.executable, "-m", "playwright", "install", "chromium"]
        try:
            finished = subprocess.run(  # noqa: S603 - fixed command, no user input
                command,
                capture_output=True,
                text=True,
                timeout=1800,
                env={
                    **os.environ,
                    "PLAYWRIGHT_BROWSERS_PATH": str(paths.browsers_dir()),
                },
            )
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "message": "The browser download timed out after 30 minutes.",
                "chromium": chromium_status(force=True),
            }
        except Exception as exc:  # pragma: no cover - host specific
            return {
                "ok": False,
                "message": f"Could not run the download: {exc}",
                "chromium": chromium_status(force=True),
            }
        status = chromium_status(force=True)
        output = (finished.stdout or finished.stderr or "").strip().splitlines()
        ok = finished.returncode == 0 and status["installed"]
        return {
            "ok": ok,
            "message": (
                "Chromium is ready. Scans can open pages now."
                if ok
                else "The download finished but Chromium still is not usable. "
                "Check the log below."
            ),
            "log": output[-8:],
            "chromium": status,
        }
    finally:
        _INSTALL_LOCK.release()
