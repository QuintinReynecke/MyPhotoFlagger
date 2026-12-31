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
import shutil
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import urlparse

import archive
import browser as browser_module
import database
import deepwalk
import extract
import paths
import platforms
import robots
import snapshot as page_snapshot
import sources
import vision_engine
from PIL import Image

logger = logging.getLogger("kidguard.scanner")

USER_AGENT = browser_module.USER_AGENT
VIEWPORT = browser_module.VIEWPORT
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

  const addImage = (img) => {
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
  };

  // Videos publish their still as a poster or as a <source> URL; both are real
  // pictures a parent would recognise.
  const addVideo = (video) => {
    if (video.poster) push(video.poster, video.videoWidth || video.clientWidth, video.videoHeight || video.clientHeight);
    video.querySelectorAll('source[src]').forEach((source) => {
      if (/\.(jpe?g|png|webp|gif|avif)(\?|$)/i.test(source.src)) push(source.src, 0, 0);
    });
  };

  let framesWalked = 0;
  // Same-origin iframes and open shadow roots hold real feed content that a
  // plain document.querySelectorAll cannot see.
  const visit = (root, depth) => {
    if (!root || depth > 3) return;
    let nodes;
    try { nodes = root.querySelectorAll('*'); } catch (err) { return; }
    for (const el of nodes) {
      const tag = el.tagName;
      if (tag === 'IMG') addImage(el);
      else if (tag === 'VIDEO') addVideo(el);
      else if (tag === 'SOURCE' && el.parentElement && el.parentElement.tagName === 'PICTURE') {
        push(largestFromSrcset(el.getAttribute('srcset')), 0, 0);
      }
      if (tag === 'IFRAME') {
        try {
          const doc = el.contentDocument;
          if (doc && doc.body) { framesWalked += 1; visit(doc, depth + 1); }
        } catch (err) { /* cross-origin frame: nothing to read, and that is fine */ }
      }
      try {
        const bg = getComputedStyle(el).backgroundImage;
        if (bg && bg.startsWith('url(')) {
          push(bg.slice(4, -1).replace(/^["']|["']$/g, ''), el.clientWidth, el.clientHeight);
        }
      } catch (err) { /* detached node */ }
      if (el.shadowRoot) visit(el.shadowRoot, depth + 1);
    }
    root.querySelectorAll('a[href]').forEach((a) => {
      if (/\.(jpe?g|png|webp)(\?.*)?$/i.test(a.href)) push(a.href, 0, 0);
    });
  };
  visit(document, 0);

  // Social cards: og:image and its friends are the picture a page declares as
  // *its* image. On a walled page that preview is the only picture a visitor
  // can see, so it is exactly the one worth comparing.
  [
    'meta[property="og:image"]',
    'meta[property="og:image:secure_url"]',
    'meta[property="og:image:url"]',
    'meta[name="twitter:image"]',
    'meta[name="twitter:image:src"]',
    'link[rel="image_src"]',
  ].forEach((selector) => {
    document.querySelectorAll(selector).forEach((node) => {
      push(node.getAttribute('content') || node.getAttribute('href'), 0, 0);
    });
  });

  // Hydration payloads: Next.js, Nuxt and platform state blobs ship the feed
  // images as JSON strings inside the HTML, with no <img> in sight.
  const looksLikeImage = (value) => /^https?:\/\/[^\s"']+\.(jpe?g|png|webp|avif|gif)(\?[^\s"']*)?$/i.test(value);
  const harvestJson = (text) => {
    let parsed;
    try { parsed = JSON.parse(text || 'null'); } catch (err) { return; }
    const queue = [parsed];
    let guard = 0;
    while (queue.length && guard++ < 5000) {
      const item = queue.shift();
      if (!item) continue;
      if (typeof item === 'string') { if (looksLikeImage(item)) push(item, 0, 0); continue; }
      if (typeof item !== 'object') continue;
      for (const value of Object.values(item)) queue.push(value);
    }
  };
  document.querySelectorAll('script[type="application/json"], script[type="application/ld+json"], script#__NEXT_DATA__').forEach((node) => {
    harvestJson(node.textContent || '');
  });
  try {
    if (window.__INITIAL_STATE__) harvestJson(JSON.stringify(window.__INITIAL_STATE__));
    if (window.__NUXT__) harvestJson(JSON.stringify(window.__NUXT__));
  } catch (err) { /* not serialisable */ }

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
    framesWalked: framesWalked,
    images: images,
  };
}
"""


IMAGE_HARVEST_JS = _IMAGE_SCRIPT
# Photos per page that get the identity check (face embeddings). Hashing is
# cheap; this step is the CPU-heavy one, so it is capped — but high enough to
# cover a whole walked feed in one scan.
DEFAULT_FACE_CHECKS = 400


class _PostScreenshotPage:
    """Opens the post page only when a finding needs a screenshot.

    A feed walk checks dozens of images that mostly do not match. Opening a
    browser page for every one of them would be slow and rude, so the page is
    fetched lazily, at the moment evidence is captured.
    """

    def __init__(self, context: Any, url: str, log: Any) -> None:
        self.context = context
        self.url = url
        self.log = log

    def screenshot(
        self, *, path: str, full_page: bool = True, timeout: int = 30_000
    ) -> None:
        page = self.context.new_page()
        try:
            page.goto(self.url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
            try:
                page.wait_for_load_state("load", timeout=8_000)
            except Exception:
                pass
            page.screenshot(path=path, full_page=full_page, timeout=timeout)
        finally:
            try:
                page.close()
            except Exception:
                pass


# Sites that serve a stub to logged-out visitors. A handful of pictures from
# these is not a scan of the profile, and saying "0 matches" without saying that
# is how a parent concludes the tool is broken.
STUB_PLATFORMS = {"facebook", "instagram"}
STUB_IMAGE_LIMIT = 25


class ImageOutcome(NamedTuple):
    """What one checked image produced, so call sites cannot mis-unpack it."""

    screenshot_rel: str | None
    snapshot_rel: str | None
    face_budget: int


class _RobotsBlocked(Exception):
    """The site's robots.txt asked us not to fetch this page and we complied."""


class ScanStopped(Exception):
    """Raised internally when the parent presses Stop."""


# Structured scan states. "complete" is a promise: the page was read and judged.
# Anything less says exactly which wall stood in the way.
SCAN_STATES = (
    "complete",
    "partial",
    "login_wall",
    "blocked_robots",
    "error",
    "empty",
    "stopped",
)
# Rows written by older versions keep working.
STATUS_ALIASES = {
    "ok": "complete",
    "completed": "complete",
    "blocked_auth": "login_wall",
    "blocked_by_robots": "blocked_robots",
}


def normalize_status(value: str | None) -> str:
    return STATUS_ALIASES.get(value or "", value or "error")


@dataclass
class ScanOutcome:
    pages_scanned: int = 0
    images_scanned: int = 0
    # Every candidate the scan picked up, including dead links and thumbnails it
    # refused. Without this the counter sits still while a page of expired URLs
    # is worked through, which reads as a frozen app.
    images_tried: int = 0
    matches_found: int = 0
    duplicates: int = 0
    login_walls: int = 0
    status: str = "complete"
    message: str = ""
    # Plain sentences about coverage that the summary should carry to the parent.
    notes: list[str] = field(default_factory=list)
    # Exact coverage counters. A scan that saw candidates but scored none is not
    # a clean scan, and these are what prove it.
    candidates_found: int = 0
    media_fetched: int = 0
    media_decoded: int = 0
    media_gated_out: int = 0
    media_scored: int = 0
    faces_detected: int = 0
    faces_scored: int = 0
    faces_gated_out: int = 0
    expired_urls: int = 0
    warnings: list[str] = field(default_factory=list)

    def coverage(
        self, *, capture_mode: str = "automated", public_preview_only: bool = False
    ) -> dict[str, Any]:
        return {
            "capture_mode": capture_mode,
            "public_preview_only": bool(public_preview_only),
            "pages_scanned": self.pages_scanned,
            "candidates_found": self.candidates_found,
            "media_fetched": self.media_fetched,
            "media_decoded": self.media_decoded,
            "media_gated_out": self.media_gated_out,
            "media_scored": self.media_scored,
            "faces_detected": self.faces_detected,
            "faces_scored": self.faces_scored,
            "faces_gated_out": self.faces_gated_out,
            "expired_urls": self.expired_urls,
            "login_walls": self.login_walls,
            "warnings": list(self.warnings),
        }

    def counters(self) -> dict[str, int]:
        return {
            "candidates_found": self.candidates_found,
            "media_fetched": self.media_fetched,
            "media_decoded": self.media_decoded,
            "media_gated_out": self.media_gated_out,
            "media_scored": self.media_scored,
            "faces_detected": self.faces_detected,
            "faces_scored": self.faces_scored,
            "faces_gated_out": self.faces_gated_out,
            "expired_urls": self.expired_urls,
        }


@dataclass
class Scanner:
    settings: dict[str, Any]
    vault_index: list[dict[str, Any]]
    scan_id: int | None = None
    log: Callable[[str, str], None] = lambda level, message: None
    # Called once per source with what it yielded, so the UI can show a checklist.
    on_source: Callable[[dict[str, Any]], None] = lambda source: None
    stop_event: Any = None
    max_pages: int | None = None
    outcome: ScanOutcome = field(default_factory=ScanOutcome)
    # Pages opened, including those that turned out to hold no images.
    pages_visited: int = 0
    current_url: str = ""
    current_label: str = ""
    last_match: dict[str, Any] | None = None
    visual_ready: bool = field(init=False, default=False)
    # Pages already warned that their face-check allowance ran out.
    face_budget_notices: set[str] = field(default_factory=set, init=False)
    # What robots.txt said about the source being scanned, carried into evidence.
    robots_note: str = ""

    def __post_init__(self) -> None:
        self.visual_ready = bool(self.settings.get("use_visual_leads")) and any(
            entry.get("visual_vectors") for entry in self.vault_index
        )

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
            self.outcome.status = "complete"
            self.outcome.message = "No active watchlist URLs to scan."
            self.log("warn", self.outcome.message)
            return self.outcome

        if self.visual_ready:
            self.log(
                "info",
                "Visual similarity pack active — cropped or screenshotted copies can surface as leads.",
            )

        with sync_playwright() as playwright:
            try:
                browser, context, browser_info = browser_module.build_context(
                    playwright, self.settings
                )
            except Exception as exc:  # pragma: no cover - host specific
                self.outcome.status = "error"
                self.outcome.message = str(exc)
                self.log("error", self.outcome.message)
                return self.outcome
            self.log(
                "info",
                f"Scanning anonymously with {browser_info.get('engine', 'chromium')}"
                " — no account, no cookies.",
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
                    matches_before = self.outcome.matches_found
                    source = self._scan_entry(context, entry) or {}
                    source["matches"] = self.outcome.matches_found - matches_before
                    sources.record_outcome(source)
                    self.on_source(source)
                    if index < len(entries) - 1 and not self._stopped():
                        delay = random.uniform(  # noqa: S311 - jitter, not a secret
                            float(self.settings.get("page_delay_min", 1.0)),
                            float(self.settings.get("page_delay_max", 2.0)),
                        )
                        time.sleep(delay)
            finally:
                context.close()
                if browser is not None:
                    browser.close()
        if self.outcome.status == "complete":
            self.outcome.message = self._summary_message()
        return self.outcome

    def _summary_message(self) -> str:
        text = (
            f"Scanned {self.outcome.images_scanned} images across "
            f"{self.outcome.pages_scanned} page(s) — "
            f"{self.outcome.matches_found} match(es) found."
        )
        if self.outcome.faces_gated_out:
            text += (
                f" {self.outcome.faces_gated_out} face(s) were too small, blurred or "
                "turned to judge and were not scored."
            )
        if self.outcome.expired_urls:
            text += (
                f" {self.outcome.expired_urls} image link(s) had already expired before "
                "they could be downloaded."
            )
        if self.outcome.notes:
            text += " " + " ".join(self.outcome.notes[:2])
        elif self.outcome.login_walls:
            text += (
                " A site showed only its public preview because the rest needs a "
                "login — KidGuard never signs in, so that part was not checked."
            )
        return text

    # ------------------------------------------------------------------ #
    # Browser plumbing
    # ------------------------------------------------------------------ #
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
    def _walk_feed(
        self,
        context: Any,
        entry: dict[str, Any],
        platform: platforms.Platform,
        label: str,
    ) -> dict[str, Any]:
        """Continue past page one: walk the public feed and check every still."""
        url = entry.get("url") or ""
        limit = int(self.settings.get("deep_walk_limit", 300))
        cursor = database.get_cursor(url)
        position = 0 if cursor.get("exhausted") else int(cursor.get("position") or 0)
        self.log(
            "info",
            f"{label}: walking the public feed from post {position + 1} "
            f"(up to {limit}) — {platform.name}",
        )
        try:
            walked = deepwalk.walk(
                url, platform_key=platform.key, limit=limit, offset=position
            )
        except Exception as exc:  # pragma: no cover - engine realities
            self.log("warn", f"{label}: feed walk failed ({type(exc).__name__})")
            return {
                "checked": 0,
                "found": 0,
                "walked": 0,
                "walk_total": None,
                "note": "",
            }
        if walked.login_wall or not walked.items:
            note = walked.summary()
            self.log("info", f"{label}: {note}")
            return {
                "checked": 0,
                "found": 0,
                "walked": walked.posts_walked,
                "walk_total": walked.posts_total,
                "note": note,
                "login_wall": walked.login_wall,
            }

        next_position = position + walked.posts_walked
        exhausted = bool(walked.exhausted)
        database.save_cursor(
            url,
            platform.key,
            position=0 if exhausted else next_position,
            exhausted=exhausted,
        )
        if exhausted:
            self.log(
                "info",
                f"{label}: reached the end of the feed — the next scan starts "
                "from the newest post again.",
            )
        else:
            self.log(
                "info",
                f"{label}: feed continues at post {next_position + 1} next scan.",
            )

        cap = int(self.settings.get("max_images_per_page", 120))
        face_budget = int(self.settings.get("max_faces_per_page", DEFAULT_FACE_CHECKS))
        checked = 0
        found = 0
        for item in walked.items:
            if self._stopped():
                raise ScanStopped
            if checked >= max(limit, cap):
                break
            snapshot = {
                "pageUrl": item.post_url,
                "title": item.title or "",
                "domain": urlparse(item.post_url).netloc,
                "images": [],
            }
            candidate = {
                "url": item.image_url,
                "w": item.width or 0,
                "h": item.height or 0,
            }
            account = item.account or platform.name
            checked += 1
            result = self._process_image(
                context,
                candidate,
                snapshot,
                entry,
                account,
                None,
                _PostScreenshotPage(context, item.post_url, self.log),
                label,
                face_budget,
                {
                    "platform": platform.key,
                    "tier": "feed",
                    "scan_url": url,
                    "discovered_via": "feed walk",
                },
            )
            if result is None:
                continue
            face_budget = result.face_budget
            found += 1
        note = walked.summary()
        self.log("info", f"{label}: {note}; {found} finding(s)")
        return {
            "checked": checked,
            "found": found,
            "walked": walked.posts_walked,
            "walk_total": walked.posts_total,
            "note": note,
            "exhausted": exhausted,
        }

    @staticmethod
    def _should_try_archive(
        platform: platforms.Platform,
        attempt: platforms.Attempt,
        checked: int,
        *,
        thumbnails_only: bool = False,
    ) -> bool:
        """A handful of pictures is a stub, not a look at the profile.

        Facebook and Instagram serve a logged-out visitor a preview with most of
        the content missing. When that happens, the archived copy of the same page
        usually holds the real thing — and its pictures are stored by archive.org,
        so they do not expire between discovery and download.

        A page can also answer with plenty of pictures that are all thumbnails.
        Ninety pictures at 206px look like a good read and are worth nothing for a
        face: the archived copy keeps the uploads at full size, so it is the only
        way to judge a face there.
        """
        return (
            platform.key in platforms.ARCHIVE_FALLBACK
            and attempt.tier != "archive"
            and (checked < STUB_IMAGE_LIMIT or thumbnails_only)
        )

    @staticmethod
    def _thumbnail_page_note(platform_name: str, faces: int) -> str:
        return (
            f"{platform_name}: {faces} face(s) were visible here but none were big "
            "enough to compare — the site serves thumbnail-sized pictures, and a face "
            "needs roughly 64 pixels across to be judged."
        )

    def _archive_attempt(
        self,
        entry_url: str,
        platform: platforms.Platform,
        *,
        why: str = "showed nothing public",
    ) -> platforms.Attempt | None:
        """Last resort for a page that only shows a login wall.

        archive.org keeps public captures of Facebook and Instagram pages. Opening
        one is still reading a public page — just the copy a nonprofit preserved.
        """
        if platform.key not in platforms.ARCHIVE_FALLBACK:
            return None
        if not self.settings.get("archive_fallback", True):
            return None
        snapshot = archive.snapshot_for(entry_url)
        if not snapshot:
            return None
        self.log(
            "info",
            f"{platform.name} {why} — opening the archived copy "
            f"from archive.org instead ({snapshot[:90]})",
        )
        return platforms.Attempt(
            snapshot, "archive", "Archived public copy (archive.org)"
        )

    def _scan_entry(self, context: Any, entry: dict[str, Any]) -> dict[str, Any]:
        label = entry.get("label") or entry.get("url", "")
        entry_url = entry.get("url", "")
        platform = platforms.PLATFORMS.get(
            entry.get("platform") or ""
        ) or platforms.detect(entry_url)
        attempts = platforms.plan(
            entry_url, ranking=database.tier_ranking(platform.key)
        )
        self.current_label = label
        self.current_url = entry_url
        # Count entries here, not tiers: a page that yields no images was still opened,
        # and "pages" in the UI means sources the parent asked for.
        self.pages_visited += 1
        self.outcome.pages_scanned += 1
        self.log(
            "info",
            f"Opening “{label}” → {entry_url} [{platform.name}]",
        )

        status = "complete"
        walk: dict[str, Any] = {}
        counters_before = self.outcome.counters()
        messages: list[str] = []
        checked = 0
        blocked_by_wall = False
        wall_banner = False
        success_wall = False
        opened = 0
        failures = 0
        tier_counts: dict[str, int] = {}
        policy = str(self.settings.get("robots_policy") or robots.DEFAULT_POLICY)
        allowed, self.robots_note = robots.check(entry_url, policy)
        self.log("info" if allowed else "warn", f"{label}: {self.robots_note}")
        try:
            if not allowed:
                messages.append(self.robots_note)
                raise _RobotsBlocked
            if self.settings.get("deep_walk") and deepwalk.can_walk(
                entry_url, platform.key
            ):
                walk = self._walk_feed(context, entry, platform, label)
                checked += int(walk.get("checked") or 0)
                if walk.get("note"):
                    messages.append(walk["note"])
                if int(walk.get("checked") or 0) >= 25:
                    attempts = []
                    self.log(
                        "info",
                        f"{label}: the feed walk covered this source, skipping the "
                        "single-page view",
                    )
            for index, attempt in enumerate(attempts):
                if self._stopped():
                    raise ScanStopped
                if index:
                    self.log(
                        "info",
                        f"{label}: trying the {attempt.tier} view — {attempt.note}",
                    )
                if index == len(attempts) - 1 and not checked:
                    archived = self._archive_attempt(entry_url, platform)
                    if archived is not None:
                        attempts.insert(index + 1, archived)
                wall_limits_scan = False
                faces_scored_before = self.outcome.faces_scored
                faces_gated_before = self.outcome.faces_gated_out
                found, checked_now, message, login_wall, failed = self._scan_attempt(
                    context, entry, platform, attempt, label
                )
                thumbnails_only = (
                    self.outcome.faces_scored == faces_scored_before
                    and self.outcome.faces_gated_out > faces_gated_before
                )
                opened += 1
                failures += int(failed)
                checked += checked_now
                if checked_now:
                    tier_counts[attempt.tier] = (
                        tier_counts.get(attempt.tier, 0) + checked_now
                    )
                if login_wall:
                    # A wall only matters when it also hid the content.
                    blocked_by_wall = blocked_by_wall or checked_now == 0
                    wall_banner = True
                    # Plugin/embed/JSON views always carry a login prompt in their
                    # chrome; only the site's own page makes a scan "partial".
                    wall_limits_scan = attempt.tier in {"public", "mobile", "photos"}
                if message:
                    messages.append(message)
                if attempt.tier == "archive" and checked_now:
                    messages.append(
                        "Checked the archived copy — the live page is behind a login wall."
                    )
                if found:
                    success_wall = wall_limits_scan
                    break
                if checked_now:
                    success_wall = wall_limits_scan
                    if self._should_try_archive(
                        platform, attempt, checked, thumbnails_only=thumbnails_only
                    ):
                        archived = self._archive_attempt(
                            entry_url,
                            platform,
                            why=(
                                "only served thumbnail-sized pictures"
                                if thumbnails_only
                                else "showed nothing public"
                            ),
                        )
                        if archived is not None:
                            # Try it next: the page that just answered is the one
                            # that was walled, so there is nothing to gain by
                            # finishing its other views first.
                            attempts.insert(index + 1, archived)
                            time.sleep(0.6)
                            continue
                    break
                if index < len(attempts) - 1 and not self._stopped():
                    time.sleep(0.6)
            else:
                if blocked_by_wall:
                    status = "login_wall"
                elif failures and failures >= len(attempts):
                    status = "error"
                    messages.append("Could not open the page.")
                    self.log("error", f"{label}: could not open the page")
                elif opened:
                    status = "empty"
        except _RobotsBlocked:
            status = "blocked_robots"
        except ScanStopped:
            raise
        except Exception as exc:  # pragma: no cover - defensive
            status = "error"
            messages.append(f"Scan error: {type(exc).__name__}: {exc}")
            self.log("error", f"{label}: {exc}")
        finally:
            if checked and not blocked_by_wall:
                status = "partial" if success_wall else "complete"
            if blocked_by_wall:
                status = "login_wall" if status in {"complete", "empty"} else status
                self.outcome.login_walls += 1
                messages.append("Login wall encountered - partial scan")
                self.log("warn", f"{label}: Login wall encountered - partial scan")
                messages.append(
                    f"{platform.name} blocked the public view. Only the public "
                    "preview could be checked."
                )
            elif success_wall:
                # The site's own view was gated, but the plugin/photo grid still
                # gave us pictures. Count it: the parent should know this scan saw
                # a partial view, not the whole feed.
                self.outcome.login_walls += 1
                messages.append("Login wall encountered - partial scan")
                self.log("warn", f"{label}: Login wall encountered - partial scan")
            elif wall_banner and checked:
                self.log(
                    "info",
                    f"{label}: a login banner was visible, but {checked} public image(s) "
                    "were still checked.",
                )
            stub = (
                platform.key in STUB_PLATFORMS
                and checked < STUB_IMAGE_LIMIT
                and status != "blocked_robots"
            )
            if stub:
                if not (blocked_by_wall or success_wall):
                    self.outcome.login_walls += 1
                # A stub is not a real look at the profile, so the entry must not
                # keep a green "ok" that tells the parent the page was read.
                if status == "complete":
                    status = "partial"
                note = (
                    f"{platform.name} showed only {checked} picture(s), so this was "
                    "not a real look at the profile — wait a few minutes and scan "
                    "again, or paste a direct image link."
                )
                self.outcome.notes.append(note)
                messages.append(note)
                self.log(
                    "warn",
                    f"{label}: {platform.name} served a stub ({checked} image(s)) — "
                    "the profile was not really read.",
                )

            seen = {
                key: self.outcome.counters()[key] - counters_before[key]
                for key in self.outcome.counters()
            }
            if (
                status == "complete"
                and seen["candidates_found"] > 0
                and seen["media_scored"] == 0
            ):
                # A page that offered pictures but produced no judgement was not
                # read, whatever the HTTP status said.
                status = "partial"
                note = (
                    f"{seen['candidates_found']} picture(s) were offered but none could "
                    "be fetched and scored — this was not a real look at the page."
                )
                self.outcome.warnings.append(note)
                self.outcome.notes.append(note)
                messages.append(note)
                self.log("warn", f"{label}: {note}")

            if (
                status == "complete"
                and seen["faces_detected"] > 0
                and seen["faces_scored"] == 0
            ):
                # Plenty of pictures, not one usable face: the site handed over
                # thumbnails, so the page was not really read for faces.
                status = "partial"
                note = self._thumbnail_page_note(platform.name, seen["faces_detected"])
                self.outcome.warnings.append(note)
                self.outcome.notes.append(note)
                messages.append(note)
                self.log("warn", f"{label}: {note}")

            database.record_source_outcome(
                platform.key,
                images=checked,
                walls=bool(blocked_by_wall or success_wall or stub),
                tiers=tier_counts,
            )
            if entry.get("id") is not None:
                database.update_watchlist_entry(
                    int(entry["id"]),
                    last_scanned_at=database.utcnow(),
                    last_scan_status=status,
                    last_scan_message=" ".join(messages)
                    if messages
                    else "Scan finished",
                )
        return {
            "url": entry_url,
            "label": label,
            "site_id": entry.get("site_id"),
            "platform": platform.key,
            "platform_name": platform.name,
            "status": normalize_status(status),
            "images": checked,
            "walked": walk.get("walked", 0),
            "walk_total": walk.get("walk_total"),
            "note": " ".join(messages),
            "coverage": seen if "seen" in locals() else {},
        }

    def _scan_attempt(
        self,
        context: Any,
        entry: dict[str, Any],
        platform: platforms.Platform,
        attempt: platforms.Attempt,
        label: str,
    ) -> tuple[int, int, str, bool, bool]:
        """Try one entry point: (matches, images_checked, message, login_wall, failed)."""
        page = context.new_page()
        page.set_default_timeout(30_000)
        capture: dict[str, Any] = {
            "platform": platform.key,
            "tier": attempt.tier,
            "scan_url": attempt.url,
            "discovered_via": entry.get("discovered_via") or "",
        }
        sink: dict[str, list[str]] = {"images": []}
        handler = self._response_handler(platform, sink)
        page.on("response", handler)
        try:
            try:
                response = page.goto(
                    attempt.url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS
                )
            except Exception as exc:
                self.log(
                    "warn",
                    f"{label}: {attempt.tier} view did not load ({type(exc).__name__})",
                )
                return 0, 0, f"{attempt.tier} view did not load", False, True
            http_status = response.status if response is not None else None
            if http_status and http_status >= 400:
                self.log(
                    "warn", f"{label}: {attempt.tier} view answered HTTP {http_status}"
                )
                return (
                    0,
                    0,
                    f"{attempt.tier} view answered HTTP {http_status}",
                    False,
                    True,
                )
            for state, timeout in (("load", 15_000), ("networkidle", 8_000)):
                try:
                    page.wait_for_load_state(state, timeout=timeout)
                except Exception:
                    pass

            time.sleep(0.4)
            # Check for the gate before dismissing it: a "See more on Facebook"
            # dialog is the site telling us we are seeing a partial view, and the
            # text disappears with the dialog.
            walled_on_arrival = self._login_wall(page, platform.key)
            self._dismiss_popups(page, label)

            login_wall = walled_on_arrival or self._login_wall(page, platform.key)
            capture["public_preview_only"] = bool(login_wall)
            if login_wall:
                self.log(
                    "warn",
                    f"{label}: login wall on the {attempt.tier} view — {attempt.note}",
                )

            self._auto_scroll(page)
            self._dismiss_popups(page, label, quiet=True)

            snapshot = page.evaluate(_IMAGE_SCRIPT)
            page_url = snapshot.get("pageUrl") or attempt.url
            snapshot["pageUrl"] = page_url

            try:
                html = page.content()
            except Exception:
                html = ""
            embedded = platforms.extract_html(platform.key, html)
            candidates = self._merge_candidates(
                snapshot.get("images", []),
                [*embedded, *sink["images"], *entry.get("image_urls", [])],
                page_url,
            )
            self.log(
                "info",
                f"{label}: {attempt.tier} view → {len(candidates)} candidate image(s) "
                f"({len(embedded)} from page data, {len(sink['images'])} from the network)",
            )
            self.outcome.candidates_found += len(candidates)
            if not candidates:
                return 0, 0, "", login_wall, False
            prefetched = self._prefetch_media(context, candidates, page_url)

            account = self._account_name(snapshot) or platforms.account_hint(
                platform.key, html
            )
            if not account or platforms.generic_account_name(account):
                account = (
                    platforms.account_from_url(platform.key, page_url)
                    or platforms.account_from_url(platform.key, entry.get("url") or "")
                    or account
                )
            if not account or platforms.generic_account_name(account):
                # Last resort: the name the page itself declares in its metadata.
                account = extract.best_author(html, page_url) or account
            screenshot_rel = None
            page_snapshot_rel = None
            processed = 0
            found = 0
            page_started = time.monotonic()
            page_budget = int(self.settings.get("max_seconds_per_page", 120))
            face_budget = int(
                self.settings.get("max_faces_per_page", DEFAULT_FACE_CHECKS)
            )
            for candidate in candidates:
                if self._stopped():
                    raise ScanStopped
                if processed >= int(self.settings.get("max_images_per_page", 120)):
                    self.log(
                        "info",
                        f"{label}: image cap reached ({processed}), stopping this page",
                    )
                    break
                if page_budget and time.monotonic() - page_started > page_budget:
                    self.log(
                        "info",
                        f"{label}: spent {page_budget}s on this page and moved on "
                        f"after {processed} of {len(candidates)} pictures",
                    )
                    break
                processed += 1
                self.outcome.images_tried += 1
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
                    capture,
                    page_snapshot_rel=page_snapshot_rel,
                    prefetched=prefetched,
                )
                if result is None:
                    continue
                screenshot_rel = result.screenshot_rel
                page_snapshot_rel = result.snapshot_rel
                face_budget = result.face_budget
                found += 1
            return found, processed, "", login_wall, False
        finally:
            try:
                page.remove_listener("response", handler)
            except Exception:
                pass
            try:
                page.close()
            except Exception:
                pass
            for path in locals().get("prefetched", {}).values():
                try:
                    path.unlink(missing_ok=True)
                except Exception:
                    pass

    @staticmethod
    def _merge_candidates(
        dom_images: list[dict[str, Any]],
        extra_urls: list[str],
        page_url: str,
    ) -> list[dict[str, Any]]:
        merged: list[dict[str, Any]] = []
        seen: set[str] = set()
        for image in dom_images:
            url = (image.get("url") or "").strip()
            if not url or url in seen:
                continue
            seen.add(url)
            merged.append(image)
        for url in extra_urls:
            absolute = Scanner._absolute_url(url, page_url) or url
            if not absolute or absolute in seen:
                continue
            if absolute.startswith("data:"):
                continue
            seen.add(absolute)
            merged.append({"url": absolute, "w": 0, "h": 0})
        return merged

    def _response_handler(
        self, platform: platforms.Platform, sink: dict[str, list[str]]
    ):
        """Collect image responses and images hidden in public JSON responses."""
        patterns = tuple(platform.api_patterns)

        def handler(response: Any) -> None:
            try:
                request = response.request
                url = response.url
                if request.resource_type == "image" and response.status == 200:
                    sink["images"].append(url)
                elif patterns and any(pattern in url for pattern in patterns):
                    try:
                        payload = response.json()
                    except Exception:
                        return
                    sink["images"].extend(platforms.extract_json(platform.key, payload))
            except Exception:
                return
            if len(sink["images"]) > 800:
                del sink["images"][:-500]

        return handler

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
    def _login_wall(page: Any, platform_key: str = "") -> bool:
        try:
            body = (page.inner_text("body", timeout=5_000) or "").lower()
        except Exception:
            body = ""
        markers = LOGIN_WALL_MARKERS + (
            platforms.login_wall_signals(platform_key) if platform_key else ()
        )
        if any(marker in body for marker in markers):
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
    def _note_face_budget(self, label: str, page_url: str) -> None:
        key = page_url or label
        if key in self.face_budget_notices:
            return
        self.face_budget_notices.add(key)
        limit = int(self.settings.get("max_faces_per_page", DEFAULT_FACE_CHECKS))
        self.log(
            "warn",
            f"{label}: face-check allowance for this page used up ({limit}), so the "
            "remaining photos here were compared by hash only. Raise 'Max face "
            "checks / page' to inspect every photo of this page.",
        )

    def _count_faces(self, faces: list[vision_engine.Face], label: str) -> None:
        """Record what was detected, what was judged, and what was gated."""
        if not faces:
            return
        scored = vision_engine.scored_faces(faces)
        gated = vision_engine.gated_faces(faces)
        self.outcome.faces_detected += len(faces)
        self.outcome.faces_scored += len(scored)
        self.outcome.faces_gated_out += len(gated)
        if gated and not scored:
            reasons = sorted({r for face in gated for r in face.quality["reasons"]})
            self.log(
                "info",
                f"{label}: {len(gated)} face(s) seen but not judged ({', '.join(reasons)})",
            )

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
        capture: dict[str, Any] | None = None,
        *,
        page_snapshot_rel: str | None = None,
        prefetched: dict[str, Path] | None = None,
    ) -> ImageOutcome | None:
        url = self._absolute_url(
            candidate.get("url", ""), snapshot.get("pageUrl") or entry["url"]
        )
        if not url:
            return None
        min_dimension = int(self.settings.get("min_image_dimension", 150))
        width = int(candidate.get("w") or 0)
        height = int(candidate.get("h") or 0)
        if width and height and (width < min_dimension or height < min_dimension):
            self.outcome.media_gated_out += 1
            return None

        prefetched = prefetched or {}
        tmp_path = prefetched.get(url)
        borrowed = tmp_path is not None
        if tmp_path is None:
            tmp_path = self._download(
                context, url, snapshot.get("pageUrl") or entry["url"]
            )
        if tmp_path is None:
            return None
        try:
            try:
                image = vision_engine.load_image(tmp_path)
            except Exception:
                self.outcome.media_gated_out += 1
                return None
            if image.width < min_dimension or image.height < min_dimension:
                self.outcome.media_gated_out += 1
                return None

            self.outcome.images_scanned += 1
            self.outcome.media_decoded += 1
            analysis = vision_engine.analyze_hashes(image, path=tmp_path)
            match = vision_engine.match_analysis(
                analysis, self.vault_index, self.settings
            )
            self.outcome.media_scored += 1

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
                analysis.faces = vision_engine.detect_faces(image)
                self._count_faces(analysis.faces, label)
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
            elif (
                match
                and match["match_type"] in {"exact", "edited"}
                and entry_for_match
                and entry_for_match.get("face_count", 0) > 0
                and face_engine_ready
            ):
                self._note_face_budget(label, snapshot.get("pageUrl") or entry["url"])

            if match is None and face_engine_ready and face_budget > 0:
                analysis.faces = vision_engine.detect_faces(image)
                self._count_faces(analysis.faces, label)
                face_budget -= 1
                if analysis.faces:
                    match = vision_engine.match_analysis(
                        analysis, self.vault_index, self.settings
                    )
            elif match is None and face_engine_ready:
                self._note_face_budget(label, snapshot.get("pageUrl") or entry["url"])

            # Last resort: the optional DINOv2 pack compares composition, which
            # survives crops, flips and screenshots that defeat both hashes and
            # face detection. Its findings are leads, never confirmations.
            if match is None and self.visual_ready:
                analysis.visual_embedding = vision_engine.visual_embedding(image)
                if analysis.visual_embedding is not None:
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

            photo_id = int(match["vault_photo_id"])
            page_url = snapshot.get("pageUrl") or entry["url"]
            existing = database.find_match_by_image(photo_id, url, page_url, account)
            if existing is None and (entry_for_match or {}).get("ephemeral"):
                existing = database.find_match_by_site(
                    url, page_url, exclude_photo_id=photo_id, account_name=account
                )
            if existing:
                self.outcome.duplicates += 1
                # Keep the earlier finding reachable: a parent who pastes a link
                # must hear "already in your list", not "no match".
                self.last_match = existing
                self.log(
                    "info",
                    f"{label}: already flagged earlier (finding #{existing['id']}) — not duplicated",
                )
                return None

            # One screenshot and one page copy per page, shared by its findings.
            if screenshot_rel is None:
                screenshot_rel = self._capture_screenshot(page, label)
            if page_snapshot_rel is None:
                page_snapshot_rel = self._capture_snapshot(
                    page, label, snapshot.get("pageUrl") or url
                )
            image_rel = self._save_matched_image(image)
            reference_rel = self._save_reference(entry_for_match)

            scores = match.get("scores") or {}
            gated = [
                {
                    "bbox": [round(float(v), 1) for v in face.bbox],
                    "reasons": face.quality.get("reasons", []),
                    "box_px": face.quality.get("box_px"),
                }
                for face in vision_engine.gated_faces(analysis.faces)
            ]
            record = database.add_match(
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
                visual_similarity=match.get("visual_similarity"),
                reason=match["reason"],
                screenshot_rel=screenshot_rel,
                snapshot_rel=page_snapshot_rel,
                image_rel=image_rel,
                reference_rel=reference_rel,
                platform=(capture or {}).get("platform", ""),
                scan_url=(capture or {}).get("scan_url", ""),
                capture_tier=(capture or {}).get("tier", ""),
                discovered_via=(capture or {}).get("discovered_via", ""),
                found_phash=analysis.phash_hex,
                capture_policy=self.robots_note,
                pdq_hash=analysis.pdq or "",
                pdq_quality=analysis.pdq_quality,
                pdq_distance=match.get("pdq_distance"),
                review_tier=match.get("review_tier", ""),
                best_score=scores.get("best"),
                second_best_score=scores.get("second_best"),
                margin=scores.get("margin"),
                vault_size=scores.get("vault_size"),
                comparisons_count=scores.get("comparisons_count"),
                score_metric=scores.get("metric", ""),
                faces_detected=len(analysis.faces),
                faces_scored=len(vision_engine.scored_faces(analysis.faces)),
                gated_faces=json.dumps(gated) if gated else "",
                scoring_model=match.get("model_id") or "",
                coverage_json=json.dumps(
                    self.outcome.coverage(
                        public_preview_only=bool(
                            (capture or {}).get("public_preview_only")
                        )
                    )
                ),
            )
            self.outcome.matches_found += 1
            self.last_match = record
            self.log(
                "match",
                f"{label}: MATCH — {match['match_type']} ({match['confidence']:.1f}%) "
                f"for {(entry_for_match or {}).get('filename') or 'your photo'} at {url}",
            )
            return ImageOutcome(screenshot_rel, page_snapshot_rel, face_budget)
        finally:
            if not borrowed:
                try:
                    tmp_path.unlink(missing_ok=True)
                except Exception:
                    pass

    def _download(self, context: Any, url: str, page_url: str) -> Path | None:
        path, _status = self._download_checked(context, url, page_url)
        return path

    def _repair_archived(self, context: Any, url: str, page_url: str) -> Any | None:
        """Retry an archived image against its own capture timestamp.

        Only reached when the page's timestamp had nothing, and capped per scan
        so a page full of dead links cannot turn into a run of archive.org
        lookups.
        """
        if not archive.is_archived(url):
            return None
        budget = getattr(self, "_archive_repairs_left", 40)
        if budget <= 0:
            return None
        self._archive_repairs_left = budget - 1
        fixed = archive.repair_media(url)
        if not fixed:
            return None
        try:
            response = context.request.get(
                fixed,
                timeout=20_000,
                headers={
                    "Referer": page_url,
                    "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
                },
            )
        except Exception:
            return None
        return response if response.ok else None

    def _download_checked(
        self, context: Any, url: str, page_url: str
    ) -> tuple[Path | None, int | None]:
        """Download one image and report the HTTP status, so expiry is visible."""
        url = archive.media_url(page_url, url)
        try:
            if url.startswith("data:"):
                header, _, payload = url.partition(",")
                if "base64" not in header:
                    return None, None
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
                    repaired = self._repair_archived(context, url, page_url)
                    if repaired is None:
                        return None, int(response.status or 0)
                    response = repaired
                content_type = (response.headers or {}).get("content-type", "").lower()
                if content_type.startswith("image/svg"):
                    return None, None
                if content_type and not content_type.startswith("image"):
                    return None, None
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
                return None, None
            paths.tmp_scan_dir().mkdir(parents=True, exist_ok=True)
            tmp_path = paths.tmp_scan_dir() / f"candidate_{uuid.uuid4().hex}{suffix}"
            tmp_path.write_bytes(raw)
            return tmp_path, 200
        except Exception:
            return None, None

    def _prefetch_media(
        self, context: Any, candidates: list[dict[str, Any]], page_url: str
    ) -> dict[str, Path]:
        """Fetch every candidate the moment it is discovered.

        Signed CDN links expire in minutes, so waiting until the scoring loop
        reaches an image can turn a real leak into a dead URL. Anything that
        answers 401/403/410 is counted as expired and reported.
        """
        fetched: dict[str, Path] = {}
        cap = int(self.settings.get("max_images_per_page", 120))
        expired = 0
        for candidate in candidates[:cap]:
            url = self._absolute_url(candidate.get("url", ""), page_url)
            if not url or url in fetched:
                continue
            path, status = self._download_checked(context, url, page_url)
            if path is not None:
                fetched[url] = path
                self.outcome.media_fetched += 1
            elif status in {401, 403, 410}:
                expired += 1
        if expired:
            self.outcome.expired_urls += expired
            note = (
                f"{expired} image link(s) had already expired (HTTP 401/403/410) before "
                "they could be downloaded — the page is showing images it will not serve."
            )
            self.outcome.warnings.append(note)
            self.log("warn", note)
        return fetched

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

    def _capture_snapshot(self, page: Any, label: str, url: str) -> str | None:
        """One HTML file holding the page and its images, for when it disappears."""
        data = page_snapshot.capture(page, url=url)
        if not data:
            self.log("warn", f"{label}: could not save the offline page copy")
            return None
        stamp = time.strftime("%Y%m%d_%H%M%S")
        target = (
            paths.pending_evidence_dir()
            / f"snapshot_{stamp}_{uuid.uuid4().hex[:8]}.html"
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            target.write_bytes(data)
        except OSError as exc:
            self.log("warn", f"{label}: could not save the offline page copy: {exc}")
            return None
        self.log("info", f"{label}: saved an offline copy of the page")
        return paths.to_rel(target)

    def _save_reference(self, vault_entry: dict[str, Any] | None) -> str | None:
        return save_reference(vault_entry)

    def _save_matched_image(self, image: Any) -> str:
        return save_matched_image(image)


def save_reference(vault_entry: dict[str, Any] | None) -> str | None:
    """Copy the reference photo beside the finding.

    A quick scan deletes its upload when the scan ends, so the finding has to
    carry the photo it was compared against or the proof is incomplete.
    """
    source = paths.from_rel((vault_entry or {}).get("rel_path"))
    if source is None or not source.exists():
        return None
    stamp = time.strftime("%Y%m%d_%H%M%S")
    target = (
        paths.pending_evidence_dir() / f"reference_{stamp}_{uuid.uuid4().hex[:8]}.jpg"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    return paths.to_rel(target)


def save_matched_image(image: Any) -> str:
    stamp = time.strftime("%Y%m%d_%H%M%S")
    target = paths.pending_evidence_dir() / f"match_{stamp}_{uuid.uuid4().hex[:8]}.jpg"
    target.parent.mkdir(parents=True, exist_ok=True)
    copy = image.copy()
    copy.thumbnail((2400, 2400), Image.LANCZOS)
    copy.save(target, format="JPEG", quality=90, optimize=True)
    return paths.to_rel(target)


def save_capture_screenshot(data: bytes) -> str | None:
    """Store a screenshot the parent's own browser took, as evidence."""
    stamp = time.strftime("%Y%m%d_%H%M%S")
    target = (
        paths.pending_evidence_dir() / f"screenshot_{stamp}_{uuid.uuid4().hex[:8]}.png"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        target.write_bytes(data)
    except OSError:
        return None
    return paths.to_rel(target)


def parse_scan_log(log: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    return log or []


def scan_summary_json(outcome: ScanOutcome) -> str:
    return json.dumps(outcome.__dict__)


def manual_scan_image(
    image_url: str,
    page_url: str,
    *,
    label: str = "Manual image",
    settings: dict[str, Any] | None = None,
    vault_index: list[dict[str, Any]] | None = None,
    log: Callable[[str, str], None] | None = None,
) -> dict[str, Any]:
    """Check one image URL the parent found in their own browser.

    This is the fallback for platforms that refuse anonymous scanning: the parent
    opens the post, copies the image address, and KidGuard compares it locally
    while still recording the page URL as the place it was published.
    """
    from playwright.sync_api import sync_playwright

    settings = settings or database.get_settings()
    vault_index = vault_index if vault_index is not None else database.vault_index()
    emit = log or (lambda level, message: None)
    entry = {"id": None, "label": label, "url": page_url or image_url}
    worker = Scanner(settings=settings, vault_index=vault_index, log=emit)

    with sync_playwright() as playwright:
        browser, context, browser_info = browser_module.build_context(
            playwright, settings
        )
        try:
            page = context.new_page()
            page.set_default_timeout(30_000)
            try:
                page.goto(
                    page_url or image_url,
                    wait_until="domcontentloaded",
                    timeout=NAV_TIMEOUT_MS,
                )
            except Exception:
                pass
            try:
                snapshot = page.evaluate(IMAGE_HARVEST_JS)
            except Exception:
                snapshot = {"images": [], "title": "", "pageUrl": page_url or image_url}
            snapshot.setdefault("pageUrl", page_url or image_url)
            capture = {
                "platform": platforms.detect(page_url or image_url).key,
                "tier": "manual",
                "scan_url": page_url or image_url,
            }
            worker.outcome.pages_scanned = 1
            worker._process_image(
                context,
                {"url": image_url, "w": 0, "h": 0},
                snapshot,
                entry,
                worker._account_name(snapshot),
                None,
                page,
                label,
                int(settings.get("max_faces_per_page", DEFAULT_FACE_CHECKS)),
                capture,
            )
            return {
                "matched": worker.last_match is not None,
                "match": worker.last_match,
                "already_flagged": worker.outcome.duplicates > 0,
                "images_checked": worker.outcome.images_scanned,
                "browser": browser_info["mode"],
            }
        finally:
            context.close()
            if browser is not None:
                browser.close()
