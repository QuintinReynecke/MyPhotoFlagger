"""Walk a whole public feed instead of whatever one page happens to render.

A headless browser only sees the first screen of a social profile. This module
asks the site the same way its own apps do — through the public feed endpoints
— so a scan can continue past the first twelve posts.

Two open-source engines do the talking:

* ``yt-dlp`` for feeds it already paginates (TikTok profiles, Pinterest boards).
* ``gallery-dl`` for the image-first sites (Instagram profiles, Facebook photo
  albums), which only answer when the parent's own session is available.

Everything stays on this machine: the engines run in-process or as a local
subprocess, and only public pages are requested. A platform that refuses
anonymous visitors is reported as such instead of being silently skipped.
"""

from __future__ import annotations

import html
import json
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import platforms

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36 KidGuardLocal/1.0"
)

DEFAULT_LIMIT = 300
ENGINE_TIMEOUT = 420

IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".avif")


@dataclass
class WalkItem:
    """One still image found somewhere in a feed."""

    image_url: str
    post_url: str
    account: str | None = None
    title: str | None = None
    remote_id: str | None = None
    width: int | None = None
    height: int | None = None


@dataclass
class WalkResult:
    """What a walk could and could not reach, in words a parent can read."""

    platform: str
    engine: str
    url: str
    items: list[WalkItem] = field(default_factory=list)
    posts_walked: int = 0
    posts_total: int | None = None
    offset: int = 0
    needs_session: bool = False
    exhausted: bool = False
    note: str = ""
    error: str | None = None

    @property
    def count(self) -> int:
        return len(self.items)

    def summary(self) -> str:
        if self.needs_session:
            return self.note or "This site only shows a stub without your own session."
        if self.error:
            return self.error
        posts = f"{self.posts_walked} post{'' if self.posts_walked == 1 else 's'}"
        if self.posts_total:
            posts = f"{self.posts_walked} of ~{self.posts_total} posts"
        where = f" (continuing from post {self.offset + 1})" if self.offset else ""
        end = ", end of feed reached" if self.exhausted else ""
        return (
            f"walked {posts}{where}{end} — {self.count} image(s) queued "
            f"via {self.engine}"
        )


# --------------------------------------------------------------------------- #
# Engine helpers
# --------------------------------------------------------------------------- #
def _ytdlp_entries(
    url: str,
    *,
    first: int,
    last: int,
    cookies: Path | None,
    delay: float = 1.0,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Return flat playlist entries ``first..last`` (1-based) and the playlist info."""
    import yt_dlp

    options: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": "in_playlist",
        "playlist_items": f"{first}-{last}",
        "socket_timeout": 30,
        "retries": 2,
        "sleep_requests": delay,
        "noplaylist": False,
        "ignoreerrors": "only_download",
    }
    if cookies is not None:
        options["cookiefile"] = str(cookies)
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(url, download=False) or {}
    entries = [entry for entry in (info.get("entries") or []) if entry]
    total = info.get("playlist_count") or info.get("n_entries")
    return entries, {"total": total, "title": info.get("title")}


def _largest_thumbnail(
    entry: dict[str, Any],
) -> tuple[str | None, int | None, int | None]:
    best: tuple[str | None, int | None, int | None] = (None, None, None)
    best_area = -1
    for thumb in entry.get("thumbnails") or []:
        src = thumb.get("url")
        if not src or str(src).startswith("data:"):
            continue
        width = int(thumb.get("width") or 0)
        height = int(thumb.get("height") or 0)
        area = width * height
        if area >= best_area:
            best, best_area = (src, width or None, height or None), area
    if best[0] is None and entry.get("thumbnail"):
        best = (entry["thumbnail"], None, None)
    return best


def _iter_json_stream(text: str) -> Iterator[Any]:
    """Read gallery-dl's output, which mixes single objects and arrays."""
    decoder = json.JSONDecoder()
    index = 0
    while index < len(text):
        if text[index] in "{[":
            try:
                value, index = decoder.raw_decode(text, index)
            except json.JSONDecodeError:
                index += 1
                continue
            yield value
        else:
            index += 1


def _flatten_media(payload: Any) -> Iterator[dict[str, Any]]:
    if isinstance(payload, list):
        for entry in payload:
            yield from _flatten_media(entry)
    elif isinstance(payload, dict):
        url = payload.get("url") or payload.get("file_url")
        if url:
            yield {**payload, "url": url}


LOGIN_HINTS = (
    "login",
    "log in",
    "401",
    "403",
    "checkpoint",
    "challenge",
    "authentication",
    "rate limit",
    "429",
)


def _gallery_dl_items(
    url: str,
    *,
    first: int,
    last: int,
    cookies: Path | None,
    delay: float = 2.0,
) -> tuple[list[dict[str, Any]], str]:
    """Run gallery-dl in metadata mode: one dict per image, plus its own log."""
    with tempfile.NamedTemporaryFile(
        "r", prefix="gallery-dl-", suffix=".log", delete=False
    ) as handle:
        log_path = Path(handle.name)
    command = [
        sys.executable,
        "-m",
        "gallery_dl",
        "-j",
        "--no-download",
        "--write-log",
        str(log_path),
        "--range",
        f"{first}-{last}",
        "-o",
        f"extractor.*.sleep-request={delay}",
    ]
    if cookies is not None:
        command += ["--cookies", str(cookies)]
    command.append(url)
    try:
        completed = subprocess.run(  # noqa: S603 - fixed argv, local engine
            command, capture_output=True, text=True, timeout=ENGINE_TIMEOUT, check=False
        )
        log_text = ""
        try:
            log_text = log_path.read_text(errors="ignore")
        except OSError:
            pass
    finally:
        log_path.unlink(missing_ok=True)
    rows: list[dict[str, Any]] = []
    for payload in _iter_json_stream(completed.stdout or ""):
        rows.extend(_flatten_media(payload))
    detail = "\n".join(
        part for part in (completed.stderr or "", log_text) if part
    ).strip()
    if not rows and completed.returncode != 0 and not detail:
        raise RuntimeError("gallery-dl failed")
    return rows, detail


# --------------------------------------------------------------------------- #
# Platform walkers
# --------------------------------------------------------------------------- #
def _walk_ytdlp_feed(
    url: str, platform_key: str, *, limit: int, offset: int, cookies: Path | None
) -> WalkResult:
    entries, info = _ytdlp_entries(
        url, first=offset + 1, last=offset + limit, cookies=cookies
    )
    items: list[WalkItem] = []
    for entry in entries:
        image_url, width, height = _largest_thumbnail(entry)
        if not image_url:
            continue
        post_url = entry.get("webpage_url") or entry.get("url") or url
        items.append(
            WalkItem(
                image_url=image_url,
                post_url=post_url if str(post_url).startswith("http") else url,
                account=entry.get("uploader") or entry.get("channel"),
                title=entry.get("title"),
                remote_id=str(entry.get("id") or ""),
                width=width,
                height=height,
            )
        )
    result = WalkResult(
        platform=platform_key,
        engine="yt-dlp",
        url=url,
        items=items,
        posts_walked=len(entries),
        posts_total=info.get("total"),
        offset=offset,
    )
    result.exhausted = len(entries) < limit
    return result


def _walk_gallery_dl(
    url: str,
    platform_key: str,
    *,
    limit: int,
    offset: int,
    cookies: Path | None,
) -> WalkResult:
    if cookies is None:
        return WalkResult(
            platform=platform_key,
            engine="gallery-dl",
            url=url,
            offset=offset,
            needs_session=True,
            note=(
                f"{platforms.PLATFORMS[platform_key].name} shows only a stub to visitors "
                "without a login. Turn on “Use my own browser session” so the full feed "
                "can be walked."
            ),
        )
    try:
        rows, detail = _gallery_dl_items(
            url, first=offset + 1, last=offset + limit, cookies=cookies
        )
    except (RuntimeError, subprocess.TimeoutExpired, FileNotFoundError) as exc:
        return WalkResult(
            platform=platform_key,
            engine="gallery-dl",
            url=url,
            offset=offset,
            needs_session=True,
            error=f"Could not walk the feed with your session: {exc}",
            note="The feed walk failed; the page scan still ran.",
        )
    if not rows:
        lowered = detail.lower()
        if any(hint in lowered for hint in LOGIN_HINTS):
            return WalkResult(
                platform=platform_key,
                engine="gallery-dl",
                url=url,
                offset=offset,
                needs_session=True,
                note=(
                    f"Your saved {platforms.PLATFORMS[platform_key].name} session "
                    "is not signed in (or has expired). Sign in again under "
                    "'Public scanning first' on the Scan tab to walk the whole feed."
                ),
            )
        return WalkResult(
            platform=platform_key,
            engine="gallery-dl",
            url=url,
            offset=offset,
            needs_session=True,
            note=(
                f"{platforms.PLATFORMS[platform_key].name} returned no posts for "
                "this address — check the link, or use an optional login you "
                "already have."
            ),
        )
    items = [
        WalkItem(
            image_url=row["url"],
            post_url=_post_url(row, url),
            account=row.get("username") or row.get("channel"),
            title=row.get("description") or row.get("title"),
            remote_id=str(row.get("post_shortcode") or row.get("id") or ""),
        )
        for row in rows
        if str(row["url"]).startswith("http")
    ]
    posts = {item.post_url for item in items}
    result = WalkResult(
        platform=platform_key,
        engine="gallery-dl",
        url=url,
        items=items,
        posts_walked=len(posts) or len(items),
        offset=offset,
    )
    result.exhausted = len(items) < limit
    return result


def _walk_reddit(
    url: str, *, limit: int, offset: int, cookies: Path | None
) -> WalkResult:
    """Reddit still paginates through a public ``.json`` listing."""
    path = url.split("?")[0].rstrip("/")
    if not path.endswith(".json"):
        path += ".json"
    items: list[WalkItem] = []
    after: str | None = None
    seen = 0
    walked = 0
    collected = 0
    with httpx.Client(
        timeout=30, headers={"User-Agent": USER_AGENT}, follow_redirects=True
    ) as client:
        while collected < offset + limit and walked < 400:
            params = {"limit": 100, "raw_json": 1}
            if after:
                params["after"] = after
            response = client.get(path, params=params)
            if response.status_code == 403:
                return WalkResult(
                    platform="reddit",
                    engine="reddit-json",
                    url=url,
                    offset=offset,
                    error=(
                        "Reddit blocked this connection. Sign in to Reddit in your own "
                        "browser session, or run the scan from your home network."
                    ),
                )
            response.raise_for_status()
            payload = response.json()
            listing = payload.get("data") or {}
            children = listing.get("children") or []
            for child in children:
                data = child.get("data") or {}
                for image_url in _reddit_images(data):
                    walked += 1
                    if seen < offset:
                        seen += 1
                        continue
                    if collected >= limit:
                        break
                    seen += 1
                    collected += 1
                    items.append(
                        WalkItem(
                            image_url=image_url,
                            post_url=f"https://www.reddit.com{data.get('permalink', '')}",
                            account=data.get("author"),
                            title=data.get("title"),
                            remote_id=str(data.get("id") or ""),
                        )
                    )
            after = listing.get("after")
            if not after or not children:
                break
            time.sleep(1.0)
    result = WalkResult(
        platform="reddit",
        engine="reddit-json",
        url=url,
        items=items,
        posts_walked=walked,
        offset=offset,
    )
    result.exhausted = not after
    return result


def _reddit_images(data: dict[str, Any]) -> list[str]:
    found: list[str] = []
    for meta in (data.get("media_metadata") or {}).values():
        source = ((meta or {}).get("s") or {}).get("u") or ""
        if source:
            found.append(html.unescape(source))
    preview = (data.get("preview") or {}).get("images") or []
    if preview:
        source = ((preview[0] or {}).get("source") or {}).get("url") or ""
        if source:
            found.append(html.unescape(source))
    direct = data.get("url_overridden_by_dest") or data.get("url") or ""
    if direct.lower().split("?")[0].endswith(IMAGE_SUFFIXES):
        found.append(direct)
    unique: list[str] = []
    for url in found:
        if url not in unique:
            unique.append(url)
    return unique[:4]


def _post_url(row: dict[str, Any], fallback: str) -> str:
    for key in ("post_url", "webpage_url", "parent_url"):
        value = row.get(key)
        if value:
            return str(value)
    shortcode = row.get("post_shortcode")
    if shortcode:
        return f"https://www.instagram.com/p/{shortcode}/"
    return fallback


# --------------------------------------------------------------------------- #
# Dispatch
# --------------------------------------------------------------------------- #
WALKABLE = {"pinterest", "tiktok", "instagram", "facebook", "reddit"}


def can_walk(url: str, platform_key: str | None = None) -> bool:
    key = platform_key or platforms.detect(url).key
    return key in WALKABLE


def walk(
    url: str,
    *,
    platform_key: str | None = None,
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
    cookies: Path | None = None,
) -> WalkResult:
    """Walk as much of a public feed as the platform will serve us."""
    key = platform_key or platforms.detect(url).key
    if key not in WALKABLE:
        return WalkResult(
            platform=key,
            engine="none",
            url=url,
            error=f"{key} has no feed walker; the page itself is still scanned.",
        )
    if key in {"tiktok", "pinterest"}:
        try:
            return _walk_ytdlp_feed(
                url, key, limit=limit, offset=offset, cookies=cookies
            )
        except Exception as exc:  # pragma: no cover - network realities
            return WalkResult(
                platform=key,
                engine="yt-dlp",
                url=url,
                offset=offset,
                error=f"Feed walk stopped early: {type(exc).__name__}: {exc}",
            )
    if key == "reddit":
        try:
            return _walk_reddit(url, limit=limit, offset=offset, cookies=cookies)
        except Exception as exc:  # pragma: no cover - network realities
            return WalkResult(
                platform="reddit",
                engine="reddit-json",
                url=url,
                offset=offset,
                error=f"Feed walk stopped early: {type(exc).__name__}: {exc}",
            )
    return _walk_gallery_dl(url, key, limit=limit, offset=offset, cookies=cookies)


def _main(argv: Iterable[str]) -> int:  # pragma: no cover - manual probe
    args = list(argv)
    if not args:
        print("usage: python -m deepwalk <url> [limit] [cookies.txt]")
        return 2
    url = args[0]
    limit = int(args[1]) if len(args) > 1 else 60
    cookies = Path(args[2]) if len(args) > 2 else None
    result = walk(url, limit=limit, cookies=cookies)
    print(f"{result.platform} / {result.engine}: {result.summary()}")
    for item in result.items[:10]:
        print(f"  {item.image_url[:90]}  <- {item.post_url[:70]}")
    return 0 if result.items or result.needs_session else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_main(sys.argv[1:]))
