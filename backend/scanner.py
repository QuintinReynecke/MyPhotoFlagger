"""Local public-web scanner built on Playwright (headless Chromium).

The scanner visits each watchlist URL, dismisses the usual public-site popups,
scrolls to trigger lazy-loaded images, downloads the images into a throw-away
temporary cache, and hands each one to the vision engine. Only matches and
evidence screenshots survive; every other temp file is deleted immediately.
"""

from __future__ import annotations

import base64
import json
import logging
import random
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import database
import paths
import vision_engine
from PIL import Image

logger = logging.getLogger("kidguard.scanner")

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
VIEWPORT = {"width": 1440, "height": 900}
MAX_IMAGE_BYTES = 15 * 1024 * 1024
NAV_TIMEOUT_MS = 45_000
POPUP_CLOSE_SELECTORS = (
    '[aria-label="Close"]',
    '[aria-label="close"]',
    '[aria-label="Dismiss"]',
    '[aria-label="Close dialog"]',
    'div[role="dialog"] button[aria-label="Close"]',
)
POPUP_TEXT_BUTTONS = (
    "Accept all",
    "Accept All",
    "Allow all",
    "I agree",
    "Accept",
    "Reject all",
    "Only allow essential cookies",
    "Not now",
    "No thanks",
    "Later",
)
LOGIN_WALL_MARKERS = (
    "log in to continue",
    "log in to see",
    "log in to view",
    "log into facebook",
    "login to continue",
    "sign in to continue",
    "sign up to see",
    "you must log in",
    "please log in",
    "see more of",
    "anmelden",
    "inicia sesión",
)

_IMAGE_SCRIPT = r"""
() => {
  const images = [];
  const seen = new Set();
  const push = (url, w, h) => {
    if (!url) return;
    const trimmed = String(url).trim();
    if (!trimmed || trimmed.startsWith('blob:') || trimmed.startsWith('javascript:')) return;
    if (seen.has(trimmed)) return;
    seen.add(trimmed);
    images.push({ url: trimmed, w: Math.round(w || 0), h: Math.round(h || 0) });
  };
  const largestFromSrcset = (srcset) => {
    if (!srcset) return null;
    let best = null;
    let bestScore = -1;
    for (const part of srcset.split(',')) {
      const bits = part.trim().split(/\s+/);
      if (!bits[0]) continue;
      const descriptor = bits[1] || '';
      const score = descriptor.endsWith('w') ? parseFloat(descriptor)
        : descriptor.endsWith('x') ? parseFloat(descriptor) * 1000 : 0;
      if (score >= bestScore) { best = bits[0]; bestScore = score; }
    }
    return best;
  };

  document.querySelectorAll('img').forEach((img) => {
    const w = img.naturalWidth || img.width || img.clientWidth;
    const h = img.naturalHeight || img.height || img.clientHeight;
    push(img.currentSrc || img.src, w, h);
    ['data-src', 'data-original', 'data-lazy-src', 'data-full-src', 'data-image'].forEach((attr) => {
      const value = img.getAttribute(attr);
      if (value) push(value, w, h);
    });
    push(largestFromSrcset(img.getAttribute('srcset')), w, h);
    const parentLink = img.closest('a[href]');
    if (parentLink && /\.(jpe?g|png|webp)(\?|$)/i.test(parentLink.href)) push(parentLink.href, w, h);
  });

  document.querySelectorAll('picture source[srcset]').forEach((source) => {
    push(largestFromSrcset(source.getAttribute('srcset')), 0, 0);
  });

  document.querySelectorAll('*').forEach((el) => {
    const bg = getComputedStyle(el).backgroundImage;
    if (bg && bg.startsWith('url(')) {
      const url = bg.slice(4, -1).replace(/^["']|["']$/g, '');
      push(url, el.clientWidth, el.clientHeight);
    }
  });

  document.querySelectorAll('a[href]').forEach((a) => {
    if (/\.(jpe?g|png|webp)(\?.*)?$/i.test(a.href)) push(a.href, 0, 0);
  });

  const meta = (selector) => {
    const el = document.querySelector(selector);
    return el ? (el.getAttribute('content') || '').trim() : '';
  };
  let ldName = '';
  document.querySelectorAll('script[type="application/ld+json"]').forEach((node) => {
    try {
      const parsed = JSON.parse(node.textContent || '{}');
      const queue = Array.isArray(parsed) ? [...parsed] : [parsed];
      while (queue.length) {
        const item = queue.shift();
        if (!item || typeof item !== 'object') continue;
        const type = Array.isArray(item['@type']) ? item['@type'].join(' ') : (item['@type'] || '');
        if (/Person|Organization|ProfilePage|LocalBusiness/i.test(type) && item.name) {
          ldName = ldName || String(item.name).trim();
        }
        if (item.author && item.author.name && !ldName) ldName = String(item.author.name).trim();
        Object.values(item).forEach((value) => { if (value && typeof value === 'object') queue.push(value); });
      }
    } catch (err) { /* malformed JSON-LD is common; ignore */ }
  });

  const heading = document.querySelector('h1');
  return {
    pageUrl: location.href,
    title: (document.title || '').trim(),
    domain: location.hostname,
    siteName: meta('meta[property="og:site_name"]') || meta('meta[name="application-name"]'),
    ogTitle: meta('meta[property="og:title"]'),
    profileUsername: meta('meta[property="profile:username"]') || meta('meta[name="twitter:creator"]'),
    ldName: ldName,
    heading: heading ? (heading.innerText || '').trim().slice(0, 120) : '',
    images: images,
  };
}
"""


class ScanStopped(Exception):
    """Raised internally when the parent presses Stop."""


@dataclass
class ScanOutcome:
    pages_scanned: int = 0
    images_scanned: int = 0
    matches_found: int = 0
    login_walls: int = 0
    status: str = "completed"
    message: str = ""


@dataclass
class Scanner:
    settings: dict[str, Any]
    vault_index: list[dict[str, Any]]
    scan_id: int
    log: Callable[[str, str], None] = lambda level, message: None
    stop_event: Any = None
    max_pages: int | None = None
    outcome: ScanOutcome = field(default_factory=ScanOutcome)
    current_url: str = ""
    current_label: str = ""

    # ------------------------------------------------------------------ #
    # Public entry point
    # ------------------------------------------------------------------ #
    def run(self, entries: list[dict[str, Any]]) -> ScanOutcome:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:  # pragma: no cover - install-time issue
            self.outcome.status = "error"
            self.outcome.message = (
                "Playwright is not installed. Run: pip install -r backend/requirements.txt "
                "&& playwright install chromium"
            )
            self.log("error", self.outcome.message)
            return self.outcome

        if not entries:
            self.outcome.status = "completed"
            self.outcome.message = "No active watchlist URLs to scan."
            self.log("warn", self.outcome.message)
            return self.outcome

        with sync_playwright() as playwright:
            browser = self._launch(playwright)
            if browser is None:
                return self.outcome
            context = browser.new_context(
                user_agent=USER_AGENT,
                viewport=VIEWPORT,
                locale="en-US",
                timezone_id="UTC",
                ignore_https_errors=True,
                java_script_enabled=True,
                extra_http_headers={"Accept-Language": "en-US,en;q=0.9"},
            )
            context.route("**/*", self._route_filter)
            try:
                for index, entry in enumerate(entries):
                    if self._stopped():
                        self.outcome.status = "stopped"
                        self.log("warn", "Scan stopped by user.")
                        break
                    if self.max_pages is not None and index >= self.max_pages:
                        break
                    self._scan_entry(context, entry)
                    if index < len(entries) - 1 and not self._stopped():
                        delay = random.uniform(  # noqa: S311 - jitter, not a secret
                            float(self.settings.get("page_delay_min", 1.0)),
                            float(self.settings.get("page_delay_max", 2.0)),
                        )
                        time.sleep(delay)
            finally:
                context.close()
                browser.close()
        return self.outcome

    # ------------------------------------------------------------------ #
    # Browser plumbing
    # ------------------------------------------------------------------ #
    def _launch(self, playwright: Any) -> Any:
        launch_args = [
            "--disable-blink-features=AutomationControlled",
            "--disable-dev-shm-usage",
        ]
        for args in (launch_args, [*launch_args, "--no-sandbox"]):
            try:
                return playwright.chromium.launch(headless=True, args=args)
            except Exception as exc:  # pragma: no cover - host specific
                last_error = exc
                continue
        self.outcome.status = "error"
        self.outcome.message = (
            "Could not start the local Chromium browser. Run: playwright install chromium "
            f"({last_error})"
        )
        self.log("error", self.outcome.message)
        return None

    @staticmethod
    def _route_filter(route: Any) -> None:
        if route.request.resource_type in {"media", "font"}:
            route.abort()
        else:
            route.continue_()

    def _stopped(self) -> bool:
        return bool(self.stop_event is not None and self.stop_event.is_set())

    # ------------------------------------------------------------------ #
    # One watchlist page
    # ------------------------------------------------------------------ #
    def _scan_entry(self, context: Any, entry: dict[str, Any]) -> None:
        label = entry.get("label") or entry.get("url", "")
        url = entry.get("url", "")
        self.current_label = label
        self.current_url = url
        self.log("info", f"Opening “{label}” → {url}")

        page = context.new_page()
        page.set_default_timeout(30_000)
        status = "ok"
        messages: list[str] = []
        try:
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
            except Exception as exc:
                status = "error"
                messages.append(f"Could not open the page ({type(exc).__name__}).")
                self.log("error", f"{label}: could not open page — {exc}")
                return
            for state, timeout in (("load", 15_000), ("networkidle", 8_000)):
                try:
                    page.wait_for_load_state(state, timeout=timeout)
                except Exception:
                    pass

            time.sleep(0.4)
            self._dismiss_popups(page, label)

            login_wall = self._login_wall(page)
            if login_wall:
                status = "login_wall"
                self.outcome.login_walls += 1
                message = "Login wall encountered - partial scan"
                messages.append(message)
                self.log("warn", f"{label}: {message}")

            self._auto_scroll(page)
            self._dismiss_popups(page, label, quiet=True)

            snapshot = page.evaluate(_IMAGE_SCRIPT)
            images = snapshot.get("images", [])
            self.log("info", f"{label}: {len(images)} candidate images found")

            account = self._account_name(snapshot)
            screenshot_rel = None
            processed = 0
            face_budget = int(self.settings.get("max_faces_per_page", 60))
            for candidate in images:
                if self._stopped():
                    raise ScanStopped
                if processed >= int(self.settings.get("max_images_per_page", 120)):
                    self.log(
                        "info",
                        f"{label}: image cap reached ({processed}), stopping this page",
                    )
                    break
                processed += 1
                result = self._process_image(
                    context,
                    candidate,
                    snapshot,
                    entry,
                    account,
                    screenshot_rel,
                    page,
                    label,
                    face_budget,
                )
                if result is None:
                    continue
                screenshot_rel, face_budget = result
            self.outcome.pages_scanned += 1
        except ScanStopped:
            raise
        except Exception as exc:  # pragma: no cover - defensive
            status = "error"
            messages.append(f"Scan error: {type(exc).__name__}: {exc}")
            self.log("error", f"{label}: {exc}")
        finally:
            try:
                page.close()
            except Exception:
                pass
            if entry.get("id") is not None:
                database.update_watchlist_entry(
                    int(entry["id"]),
                    last_scanned_at=database.utcnow(),
                    last_scan_status=status,
                    last_scan_message=" ".join(messages)
                    if messages
                    else "Scan finished",
                )

    def _dismiss_popups(self, page: Any, label: str, *, quiet: bool = False) -> None:
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
        for selector in POPUP_CLOSE_SELECTORS:
            try:
                locator = page.locator(selector).first
                if locator.count() and locator.is_visible(timeout=400):
                    locator.click(timeout=1_500, force=True)
                    if not quiet:
                        self.log("info", f"{label}: dismissed a popup ({selector})")
                    page.wait_for_timeout(250)
            except Exception:
                continue
        for text in POPUP_TEXT_BUTTONS:
            try:
                button = page.get_by_role("button", name=text, exact=True).first
                if button.count() and button.is_visible(timeout=300):
                    button.click(timeout=1_500)
                    if not quiet:
                        self.log("info", f"{label}: accepted/dismissed “{text}” dialog")
                    page.wait_for_timeout(250)
            except Exception:
                continue

    @staticmethod
    def _login_wall(page: Any) -> bool:
        try:
            body = (page.inner_text("body", timeout=5_000) or "").lower()
        except Exception:
            body = ""
        if any(marker in body for marker in LOGIN_WALL_MARKERS):
            return True
        try:
            has_password = page.locator('input[type="password"]').count() > 0
            dialog = page.locator('div[role="dialog"]').count() > 0
            return bool(has_password and dialog)
        except Exception:
            return False

    def _auto_scroll(self, page: Any) -> None:
        steps = int(self.settings.get("scroll_steps", 8))
        last_height = 0
        for step in range(steps):
            if self._stopped():
                raise ScanStopped
            try:
                page.mouse.wheel(0, VIEWPORT["height"])
            except Exception:
                break
            page.wait_for_timeout(random.randint(250, 450))  # noqa: S311 - human-like jitter
            try:
                height = page.evaluate("document.body ? document.body.scrollHeight : 0")
            except Exception:
                height = last_height
            if step >= 2 and height == last_height:
                break
            last_height = height
        try:
            page.evaluate("window.scrollTo(0, 0)")
            page.wait_for_timeout(200)
        except Exception:
            pass

    @staticmethod
    def _account_name(snapshot: dict[str, Any]) -> str:
        for key in (
            "profileUsername",
            "ldName",
            "ogTitle",
            "siteName",
            "heading",
            "title",
        ):
            value = (snapshot.get(key) or "").strip()
            if value:
                return value[:120]
        return snapshot.get("domain", "")

    # ------------------------------------------------------------------ #
    # One candidate image
    # ------------------------------------------------------------------ #
    def _process_image(
        self,
        context: Any,
        candidate: dict[str, Any],
        snapshot: dict[str, Any],
        entry: dict[str, Any],
        account: str,
        screenshot_rel: str | None,
        page: Any,
        label: str,
        face_budget: int,
    ) -> tuple[str | None, int] | None:
        url = self._absolute_url(
            candidate.get("url", ""), snapshot.get("pageUrl") or entry["url"]
        )
        if not url:
            return None
        min_dimension = int(self.settings.get("min_image_dimension", 150))
        width = int(candidate.get("w") or 0)
        height = int(candidate.get("h") or 0)
        if width and height and (width < min_dimension or height < min_dimension):
            return None

        tmp_path = self._download(context, url, snapshot.get("pageUrl") or entry["url"])
        if tmp_path is None:
            return None
        try:
            try:
                image = vision_engine.load_image(tmp_path)
            except Exception:
                return None
            if image.width < min_dimension or image.height < min_dimension:
                return None

            self.outcome.images_scanned += 1
            analysis = vision_engine.ImageAnalysis(
                path=tmp_path,
                width=image.width,
                height=image.height,
                phash=vision_engine.compute_phash(image),
                faces=[],
            )
            match = vision_engine.match_analysis(
                analysis, self.vault_index, self.settings
            )

            face_engine_ready = vision_engine.engine_status()["face"]["available"]
            entry_for_match = (
                vision_engine.find_vault_entry(
                    self.vault_index, int(match["vault_photo_id"])
                )
                if match
                else None
            )

            # A hash hit on a face-heavy photo must survive a facial cross-check,
            # otherwise layout-similar photos of different people slip through.
            if (
                match
                and match["match_type"] in {"exact", "edited"}
                and entry_for_match
                and entry_for_match.get("face_count", 0) > 0
                and face_engine_ready
                and face_budget > 0
            ):
                analysis.faces = vision_engine.detect_faces(image, max_faces=5)
                face_budget -= 1
                face_similarity = vision_engine.best_face_similarity(
                    analysis.faces, entry_for_match
                )
                if face_similarity is not None:
                    if face_similarity < vision_engine.FACE_CONFLICT_THRESHOLD:
                        self.log(
                            "info",
                            f"{label}: hash coincidence ignored — faces differ "
                            f"({face_similarity * 100:.0f}% similarity) for {url}",
                        )
                        return None
                    match["face_similarity"] = face_similarity
                    match["reason"] += (
                        f" Face cross-check confirms {face_similarity * 100:.1f}% similarity."
                    )

            if match is None and face_engine_ready and face_budget > 0:
                analysis.faces = vision_engine.detect_faces(image, max_faces=5)
                face_budget -= 1
                if analysis.faces:
                    match = vision_engine.match_analysis(
                        analysis, self.vault_index, self.settings
                    )

            if match is None:
                return None

            if database.is_dismissed(
                vault_photo_id=int(match["vault_photo_id"]),
                found_phash=analysis.phash_hex,
                image_url=url,
                page_url=snapshot.get("pageUrl") or entry["url"],
            ):
                self.log("info", f"{label}: skipping a previously dismissed image")
                return None

            existing = database.find_match_by_image(
                int(match["vault_photo_id"]),
                url,
                snapshot.get("pageUrl") or entry["url"],
            )
            if existing:
                self.log(
                    "info",
                    f"{label}: already flagged earlier (finding #{existing['id']}) — not duplicated",
                )
                return None

            if screenshot_rel is None:
                screenshot_rel = self._capture_screenshot(page, label)
            image_rel = self._save_matched_image(image)

            database.add_match(
                scan_id=self.scan_id,
                vault_photo_id=int(match["vault_photo_id"]),
                watchlist_id=int(entry["id"]) if entry.get("id") is not None else None,
                watchlist_label=entry.get("label", ""),
                account_name=account,
                page_title=snapshot.get("title", ""),
                page_url=snapshot.get("pageUrl") or entry["url"],
                domain=snapshot.get("domain") or urlparse(url).netloc,
                image_url=url,
                match_type=match["match_type"],
                confidence=match["confidence"],
                phash_distance=match["phash_distance"],
                face_similarity=match["face_similarity"],
                reason=match["reason"],
                screenshot_rel=screenshot_rel,
                image_rel=image_rel,
            )
            self.outcome.matches_found += 1
            self.log(
                "match",
                f"{label}: MATCH — {match['match_type']} ({match['confidence']:.1f}%) "
                f"for vault photo #{match['vault_photo_id']} at {url}",
            )
            return screenshot_rel, face_budget
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass

    def _download(self, context: Any, url: str, page_url: str) -> Path | None:
        try:
            if url.startswith("data:"):
                header, _, payload = url.partition(",")
                if "base64" not in header:
                    return None
                raw = base64.b64decode(payload)
                suffix = ".png" if "png" in header else ".jpg"
            else:
                response = context.request.get(
                    url,
                    timeout=20_000,
                    headers={
                        "Referer": page_url,
                        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
                    },
                )
                if not response.ok:
                    return None
                content_type = (response.headers or {}).get("content-type", "").lower()
                if content_type.startswith("image/svg"):
                    return None
                if content_type and not content_type.startswith("image"):
                    return None
                raw = response.body()
                suffix = {
                    "image/jpeg": ".jpg",
                    "image/png": ".png",
                    "image/webp": ".webp",
                    "image/gif": ".gif",
                    "image/bmp": ".bmp",
                    "image/avif": ".avif",
                }.get(content_type.split(";")[0].strip(), ".img")
            if not raw or len(raw) > MAX_IMAGE_BYTES or len(raw) < 1024:
                return None
            paths.tmp_scan_dir().mkdir(parents=True, exist_ok=True)
            tmp_path = paths.tmp_scan_dir() / f"candidate_{uuid.uuid4().hex}{suffix}"
            tmp_path.write_bytes(raw)
            return tmp_path
        except Exception:
            return None

    @staticmethod
    def _absolute_url(url: str, base: str) -> str:
        if not url:
            return ""
        if url.startswith(("http://", "https://", "data:")):
            return url
        if url.startswith("//"):
            return f"https:{url}"
        try:
            from urllib.parse import urljoin

            return urljoin(base, url)
        except Exception:
            return ""

    def _capture_screenshot(self, page: Any, label: str) -> str | None:
        stamp = time.strftime("%Y%m%d_%H%M%S")
        target = (
            paths.pending_evidence_dir()
            / f"screenshot_{stamp}_{uuid.uuid4().hex[:8]}.png"
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        for full_page in (True, False):
            try:
                page.screenshot(path=str(target), full_page=full_page, timeout=30_000)
                self.log("info", f"{label}: saved page screenshot evidence")
                return paths.to_rel(target)
            except Exception:
                continue
        self.log("warn", f"{label}: could not capture the page screenshot")
        return None

    def _save_matched_image(self, image: Any) -> str:
        stamp = time.strftime("%Y%m%d_%H%M%S")
        target = (
            paths.pending_evidence_dir() / f"match_{stamp}_{uuid.uuid4().hex[:8]}.jpg"
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        copy = image.copy()
        copy.thumbnail((2400, 2400), Image.LANCZOS)
        copy.save(target, format="JPEG", quality=90, optimize=True)
        return paths.to_rel(target)


def parse_scan_log(log: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    return log or []


def scan_summary_json(outcome: ScanOutcome) -> str:
    return json.dumps(outcome.__dict__)
