"""Local Chromium session handling for the scanner.

Two ways to be "logged in" without any cloud service:

* ``use_own_session`` keeps a persistent Chromium profile in ``data/browser_profile``.
  The parent logs in once through the in-app login window; the cookies stay in that
  folder on their own disk and later scans reuse them.
* ``cookies_file`` imports a Netscape ``cookies.txt`` export from the parent's
  everyday browser for scans that run headless.

If neither is configured the scanner works anonymously, which is the default and
the friendliest option for public pages.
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


def profile_dir() -> Path:
    return paths.data_dir() / "browser_profile"


def cookies_file(settings: dict[str, Any]) -> Path | None:
    raw = (settings.get("session_cookies_file") or "").strip()
    if not raw:
        return None
    path = Path(raw).expanduser()
    return path if path.exists() else None


def parse_netscape_cookies(text: str) -> list[dict[str, Any]]:
    """Parse a Netscape ``cookies.txt`` export into Playwright cookie dicts."""
    cookies: list[dict[str, Any]] = []
    for line in text.splitlines():
        line = line.strip()
        http_only = line.startswith("#HttpOnly_")
        if not line or (line.startswith("#") and not http_only):
            continue
        if http_only:
            line = line[len("#HttpOnly_") :]
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        domain, _flag, path, secure, expiry, name, value = parts[:7]
        try:
            expires = int(float(expiry)) if expiry else -1
        except ValueError:
            expires = -1
        cookie: dict[str, Any] = {
            "name": name,
            "value": value,
            "domain": domain,
            "path": path or "/",
            "secure": secure.upper() == "TRUE",
            "httpOnly": http_only,
        }
        if expires > 0:
            cookie["expires"] = expires
        cookies.append(cookie)
    return cookies


def write_netscape_cookies(cookies: list[dict[str, Any]], path: Path) -> Path:
    """Save session cookies in the format the feed walkers understand."""
    lines = [
        "# Netscape HTTP Cookie File",
        "# Written by KidGuard Local so local tools can reuse your own session.",
        "",
    ]
    for cookie in cookies:
        domain = str(cookie.get("domain") or "")
        if not domain:
            continue
        expires = cookie.get("expires")
        try:
            expiry = int(float(expires)) if expires and float(expires) > 0 else 0
        except (TypeError, ValueError):
            expiry = 0
        lines.append(
            "\t".join(
                [
                    f"#HttpOnly_{domain}" if cookie.get("httpOnly") else domain,
                    "TRUE" if domain.startswith(".") else "FALSE",
                    str(cookie.get("path") or "/"),
                    "TRUE" if cookie.get("secure") else "FALSE",
                    str(expiry),
                    str(cookie.get("name") or ""),
                    str(cookie.get("value") or ""),
                ]
            )
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return path


def export_context_cookies(context: Any) -> Path | None:
    """Copy the live browser session's cookies to ``data/session/cookies.txt``.

    The file is used only by the local feed walkers (yt-dlp, gallery-dl) and
    never leaves this machine.
    """
    try:
        cookies = context.cookies()
    except Exception:  # pragma: no cover - closed context
        return None
    if not cookies:
        return None
    try:
        return write_netscape_cookies(cookies, exported_cookies_file())
    except OSError as exc:  # pragma: no cover - disk trouble
        logger.warning("Could not save session cookies: %s", exc)
        return None


def _import_cookies(context: Any, settings: dict[str, Any]) -> int:
    path = cookies_file(settings)
    if path is None:
        return 0
    try:
        cookies = parse_netscape_cookies(path.read_text(errors="ignore"))
    except OSError as exc:
        logger.warning("Could not read cookie file %s: %s", path, exc)
        return 0
    if not cookies:
        return 0
    try:
        context.add_cookies(cookies)
    except Exception as exc:  # pragma: no cover - malformed export
        logger.warning("Cookie import failed: %s", exc)
        return 0
    return len(cookies)


def build_context(
    playwright: Any,
    settings: dict[str, Any],
    *,
    headless: bool | None = None,
) -> tuple[Any, Any, dict[str, Any]]:
    """Return ``(browser, context, info)`` for a scan.

    ``browser`` is ``None`` when a persistent profile is used, because Chromium
    owns the context in that mode.
    """
    use_own_session = bool(settings.get("use_own_session"))
    if headless is None:
        headless = not bool(settings.get("session_headful"))
    info: dict[str, Any] = {
        "mode": "anonymous",
        "own_session": use_own_session,
        "cookies_imported": 0,
        "headless": headless,
    }

    if use_own_session:
        directory = profile_dir()
        directory.mkdir(parents=True, exist_ok=True)
        options = dict(CONTEXT_OPTIONS)
        options.pop("user_agent", None)  # let the profile keep its own identity
        context = playwright.chromium.launch_persistent_context(
            str(directory),
            headless=headless,
            args=list(LAUNCH_ARGS),
            **options,
        )
        context.add_init_script(_STEALTH)
        info["mode"] = "own-session"
        info["cookies_imported"] = _import_cookies(context, settings)
        return None, context, info

    browser = launch_browser(playwright)
    context = browser.new_context(**CONTEXT_OPTIONS)
    context.add_init_script(_STEALTH)
    imported = _import_cookies(context, settings)
    if imported:
        info["mode"] = "cookies-file"
        info["cookies_imported"] = imported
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


def open_login_window(
    playwright: Any,
    url: str = "https://www.instagram.com/accounts/login/",
    *,
    timeout_seconds: int = 300,
) -> dict[str, Any]:
    """Open a visible Chromium window with the persistent profile for manual login.

    The parent signs in themselves; cookies stay in ``data/browser_profile``.
    """
    directory = profile_dir()
    directory.mkdir(parents=True, exist_ok=True)
    options = dict(CONTEXT_OPTIONS)
    options.pop("user_agent", None)
    context = playwright.chromium.launch_persistent_context(
        str(directory), headless=False, args=list(LAUNCH_ARGS), **options
    )
    page = context.pages[0] if context.pages else context.new_page()
    started = time.time()
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)
    except Exception as exc:  # pragma: no cover - network dependent
        logger.info("Login window navigation problem: %s", exc)
    try:
        # Closed by the parent, or after the timeout, the session is kept.
        while time.time() - started < timeout_seconds:
            if not context.pages:
                break
            page.wait_for_timeout(1_000)
    finally:
        try:
            context.close()
        except Exception:
            pass
    return {
        "closed": True,
        "profile": str(directory),
        "seconds": round(time.time() - started, 1),
    }


def exported_cookies_file() -> Path:
    """The cookie copy KidGuard writes for its own feed walkers."""
    return paths.session_dir() / "cookies.txt"


def clear_session() -> bool:
    """Delete the stored profile and cookie copy so scans are anonymous again."""
    exported_cookies_file().unlink(missing_ok=True)
    directory = profile_dir()
    if not directory.exists():
        return False
    for child in sorted(directory.rglob("*"), reverse=True):
        try:
            child.unlink() if child.is_file() else child.rmdir()
        except OSError:  # pragma: no cover - locked files
            continue
    try:
        directory.rmdir()
    except OSError:  # pragma: no cover
        return False
    return True


def session_status(settings: dict[str, Any]) -> dict[str, Any]:
    directory = profile_dir()
    cookie_file = cookies_file(settings)
    return {
        "profile_dir": str(directory),
        "profile_exists": directory.exists(),
        "profile_modified_at": (
            time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(directory.stat().st_mtime))
            if directory.exists()
            else None
        ),
        "cookies_file": str(cookie_file) if cookie_file else None,
        "cookies_file_configured": bool(
            (settings.get("session_cookies_file") or "").strip()
        ),
        "exported_cookies": (
            str(exported_cookies_file()) if exported_cookies_file().exists() else None
        ),
        "use_own_session": bool(settings.get("use_own_session")),
        "headful": bool(settings.get("session_headful")),
    }
