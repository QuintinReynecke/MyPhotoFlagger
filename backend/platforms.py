"""Platform adapters: how to reach publicly visible media on social sites.

Big platforms do not serve a plain HTML gallery to an anonymous visitor. Each
adapter therefore declares, in order of reliability, the public entry points
that still return content without an account (page/post plugin embeds, embed
views, mobile views, public JSON listings) plus the extra extraction rules for
images hidden inside JSON payloads or loaded over XHR.

Everything here is pure parsing: no network access, no login, no API keys.
`plan()` only builds candidate URLs, `extract_html()` / `extract_json()` turn a
fetched document into image URLs, and `detect()` labels a URL for the UI.
"""

from __future__ import annotations

import html as html_lib
import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, unquote, urlencode, urlparse, urlunparse


# --------------------------------------------------------------------------- #
# Data model
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Attempt:
    """One URL to try for a watchlist entry."""

    url: str
    tier: str  # public | plugin | embed | mobile | json
    note: str = ""


@dataclass(frozen=True)
class Platform:
    key: str
    name: str
    hosts: tuple[str, ...]
    coverage: str
    public_hint: str
    plan: Callable[[str], list[Attempt]]
    api_patterns: tuple[str, ...] = ()
    html_extractor: str = "generic"
    labels: dict[str, str] = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #
_ASSET_NOISE = (
    "/rsrc.php/",
    "/emoji.php/",
    "/images/emoji/",
    "static.xx.fbcdn.net/rsrc",
    "/static/",
    "data:image",
)


def _unescape(value: str) -> str:
    text = html_lib.unescape(value)
    text = text.replace("\\/", "/").replace("\\u0026", "&").replace("\\u003d", "=")
    text = text.replace("\\u002F", "/").replace("\\u003D", "=")
    return text.strip().strip("\"'")


def _dedupe(urls: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for url in urls:
        clean = _unescape(url)
        if not clean.startswith("http"):
            continue
        if any(noise in clean for noise in _ASSET_NOISE):
            continue
        if clean in seen:
            continue
        seen.add(clean)
        result.append(clean)
    return result


def _regex_urls(text: str, patterns: tuple[str, ...]) -> list[str]:
    found: list[str] = []
    for pattern in patterns:
        for match in re.finditer(pattern, text, re.IGNORECASE):
            found.append(match.group(1) if match.groups() else match.group(0))
    return found


def _json_blobs(html: str, script_ids: tuple[str, ...]) -> Iterator[object]:
    """Yield parsed JSON from ``<script id="...">`` payloads and inline globals."""
    for script_id in script_ids:
        pattern = (
            rf'<script[^>]+id=["\']{re.escape(script_id)}["\'][^>]*>(.*?)</script>'
        )
        for match in re.finditer(pattern, html, re.DOTALL):
            try:
                yield json.loads(match.group(1))
            except (ValueError, TypeError):
                continue
        inline = re.search(
            rf"(?:window\.)?{re.escape(script_id)}\s*=\s*(\{{.*?\}})\s*;?\s*</script>",
            html,
            re.DOTALL,
        )
        if inline:
            try:
                yield json.loads(inline.group(1))
            except (ValueError, TypeError):
                continue


def _walk(node: object, depth: int = 0) -> Iterator[tuple[str, object]]:
    if depth > 12:
        return
    if isinstance(node, dict):
        for key, value in node.items():
            yield str(key), value
            yield from _walk(value, depth + 1)
    elif isinstance(node, list):
        for item in node:
            yield from _walk(item, depth + 1)


_META_PATTERNS = (
    r'<meta[^>]+property=["\']og:image(?::secure_url|:url)?["\'][^>]+content=["\']([^"\']+)',
    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image',
    r'<meta[^>]+name=["\']twitter:image(?::src)?["\'][^>]+content=["\']([^"\']+)',
    r'<link[^>]+rel=["\']image_src["\'][^>]+href=["\']([^"\']+)',
)

_IMAGE_EXT = re.compile(r"\.(?:jpe?g|png|webp|gif)(?:$|[?#])", re.IGNORECASE)
_IMAGE_HOST_HINT = re.compile(
    r"(?:cdninstagram|fbcdn|tiktokcdn|twimg|pinimg|redd\.it|ytimg|ggpht|googleusercontent"
    r"|cloudfront|imgix|akamai|imgur|blogspot|wp\.com)",
    re.IGNORECASE,
)


def _meta_images(html: str) -> list[str]:
    return _regex_urls(html, _META_PATTERNS)


_IMAGE_KEYS = {
    "url",
    "src",
    "cover",
    "origincover",
    "image",
    "imageurl",
    "display_url",
    "displayurl",
    "thumbnail",
    "picture",
    "source",
    "u",
}


def _looks_like_image_url(value: str) -> bool:
    if not value.startswith("http"):
        return False
    if _IMAGE_EXT.search(value):
        return True
    return bool(_IMAGE_HOST_HINT.search(value))


_SRCSET_RE = re.compile(r"""srcset\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
_CSS_URL_RE = re.compile(
    r"""url\(\s*["']?(https?://[^)"']+)["']?\s*\)""", re.IGNORECASE
)
_JSONLD_RE = re.compile(
    r"""<script[^>]+type=["']application/ld\+json["'][^>]*>(.*?)</script>""",
    re.IGNORECASE | re.DOTALL,
)
_RAW_URL_RE = re.compile(r"https?:(?:\\/\\/|//)[^\"'\\\s<>]{8,600}")


def _srcset_urls(html: str) -> list[str]:
    """<img srcset> / <source srcset>: the 2x entry is the one worth checking."""
    urls: list[str] = []
    for match in _SRCSET_RE.finditer(html):
        entries = [part.strip() for part in match.group(1).split(",")]
        best = ""
        for entry in entries:
            candidate = entry.split(" ")[0]
            if candidate.startswith("http"):
                best = candidate if not best else best
        if best:
            urls.append(best)
    return urls


def _css_background_urls(html: str) -> list[str]:
    return [match.group(1) for match in _CSS_URL_RE.finditer(html)]


def _jsonld_images(html: str) -> list[str]:
    urls: list[str] = []
    for match in _JSONLD_RE.finditer(html):
        try:
            payload = json.loads(match.group(1))
        except (json.JSONDecodeError, TypeError):
            continue
        for key, value in _walk(payload):
            if key.lower() not in {"image", "thumbnailurl", "contenturl"}:
                continue
            values = value if isinstance(value, list) else [value]
            for item in values:
                if isinstance(item, dict):
                    item = item.get("url") or item.get("contentUrl") or ""
                if isinstance(item, str):
                    candidate = _unescape(item)
                    if _looks_like_image_url(candidate):
                        urls.append(candidate)
    return urls


def _adaptive_images(html: str) -> list[str]:
    """A net that catches images even when a site renames its own markup.

    Nothing here depends on a specific layout or JSON key, so a redesign that
    keeps serving pictures still yields pictures.
    """
    urls = _srcset_urls(html)
    urls.extend(_css_background_urls(html))
    urls.extend(_jsonld_images(html))
    for source in (html, _unescape(html)):
        for match in _RAW_URL_RE.finditer(source):
            candidate = _unescape(match.group(0))
            if _looks_like_image_url(candidate):
                urls.append(candidate)
    return [
        url
        for url in _dedupe(urls)
        if not any(noise in url for noise in _ASSET_NOISE)
        and "{" not in url
        and "}" not in url
    ]


def _json_images(payload: object, keys: tuple[str, ...] | None = None) -> list[str]:
    """Collect image-looking URLs from a decoded JSON document."""
    wanted = {key.lower() for key in keys} if keys is not None else _IMAGE_KEYS
    found: list[str] = []
    for key, value in _walk(payload):
        if not isinstance(value, str) or len(value) > 2000:
            continue
        if key.lower() not in wanted:
            continue
        candidate = _unescape(value)
        if _looks_like_image_url(candidate):
            found.append(candidate)
    return found


# --------------------------------------------------------------------------- #
# Extractors
# --------------------------------------------------------------------------- #
def _tiktok_html(html: str) -> list[str]:
    urls: list[str] = []
    for blob in _json_blobs(html, ("__UNIVERSAL_DATA_FOR_REHYDRATION__", "SIGI_STATE")):
        urls.extend(
            _json_images(
                blob, keys=("cover", "originCover", "dynamicCover", "coverUrl")
            )
        )
    urls.extend(
        _regex_urls(
            html,
            (
                r'"(?:originCover|dynamicCover|cover)":"(https:[^"\\]+)"',
                r"https://[a-z0-9.\-]*tiktokcdn[^\"'\\\s]+",
            ),
        )
    )
    urls.extend(_meta_images(html))
    return _dedupe(urls)


def _instagram_html(html: str) -> list[str]:
    urls = _regex_urls(
        html,
        (
            r'"display_url":"(https?:[^"]+)"',
            r'"url":"(https?://[^"]*cdninstagram[^"]+)"',
            r'https://[a-z0-9.\-]*cdninstagram\.com/v/[^"\\\s]+',
        ),
    )
    urls.extend(_meta_images(html))
    return _dedupe(urls)


def _facebook_html(html: str) -> list[str]:
    urls = _regex_urls(
        html,
        (
            r'https://scontent[a-z0-9.\-]*\.fbcdn\.net/v/[^"\\\s]+',
            r'"uri":"(https:\\/\\/scontent[^"]+)"',
        ),
    )
    urls.extend(_meta_images(html))
    return _dedupe(urls)


def _pinterest_html(html: str) -> list[str]:
    urls = _regex_urls(
        html,
        (
            r'"orig":\{"url":"(https:[^"]+)"',
            r'https://i\.pinimg\.com/[^"\\\s]+\.(?:jpe?g|png|webp)',
        ),
    )
    urls.extend(_meta_images(html))
    return _dedupe(urls)


def _reddit_html(html: str) -> list[str]:
    urls = _regex_urls(
        html,
        (
            r'https://(?:preview|i)\.redd\.it/[^"\\\s]+\.(?:jpe?g|png|gif|webp)',
            r'"url_overridden_by_dest":"(https:[^"]+)"',
        ),
    )
    urls.extend(_meta_images(html))
    return _dedupe(urls)


def _youtube_html(html: str) -> list[str]:
    urls = _regex_urls(html, (r'https://i\.ytimg\.com/vi/[^"\\\s]+',))
    urls.extend(_meta_images(html))
    return _dedupe(urls)


def _twitter_html(html: str) -> list[str]:
    urls = _regex_urls(html, (r'https://pbs\.twimg\.com/media/[^"\\\s]+',))
    urls.extend(_meta_images(html))
    return _dedupe(urls)


def _generic_html(html: str) -> list[str]:
    return _dedupe(_meta_images(html) + _adaptive_images(html))


_EXTRACTORS: dict[str, Callable[[str], list[str]]] = {
    "tiktok": _tiktok_html,
    "instagram": _instagram_html,
    "facebook": _facebook_html,
    "pinterest": _pinterest_html,
    "reddit": _reddit_html,
    "youtube": _youtube_html,
    "twitter": _twitter_html,
    "generic": _generic_html,
}


def extract_html(platform_key: str, html: str) -> list[str]:
    """Image URLs embedded in a fetched page (JSON blobs, CDN links, meta tags).

    The platform-specific extractor runs first because its results are the most
    precise; the adaptive net follows so a renamed key or a new embed layout
    still produces image URLs instead of silence.
    """
    extractor = _EXTRACTORS.get(platform_key, _generic_html)
    return _dedupe(extractor(html) + _adaptive_images(html))


def _json_images_anywhere(payload: object) -> list[str]:
    """Every image-looking string in a JSON document, whatever the key is."""
    found: list[str] = []
    for _key, value in _walk(payload):
        if not isinstance(value, str) or len(value) > 2000:
            continue
        candidate = _unescape(value)
        if _looks_like_image_url(candidate):
            found.append(candidate)
    return found


_NAME_PATTERNS = (
    r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)',
    r'<meta[^>]+property=["\']profile:username["\'][^>]+content=["\']([^"\']+)',
)


GENERIC_NAMES = {
    "facebook",
    "instagram",
    "tiktok",
    "x",
    "twitter",
    "reddit",
    "pinterest",
    "youtube",
    "log into facebook",
    "log in to instagram",
    "watch",
    "home",
    "video",
}

_RESERVED_SEGMENTS = {
    "p",
    "reel",
    "reels",
    "explore",
    "watch",
    "photo",
    "photos",
    "video",
    "videos",
    "stories",
    "groups",
    "plugins",
    "share",
    "login",
    "accounts",
    "hashtag",
    "discover",
}


def _handle_from(parsed_url: str) -> str:
    parsed = urlparse(parsed_url)
    segments = [segment for segment in parsed.path.split("/") if segment]
    for segment in segments:
        candidate = segment.lstrip("@")
        if candidate.lower() in _RESERVED_SEGMENTS:
            continue
        if candidate.lower() in {"page.php", "post.php", "embed"}:
            continue
        if candidate and not candidate.lower().endswith((".php", ".html")):
            return unquote(candidate)[:120]
    return ""


def generic_account_name(name: str) -> bool:
    return (name or "").strip().lower() in GENERIC_NAMES


def account_from_url(platform_key: str, page_url: str) -> str:
    """Fallback name for pages whose title is just the platform's own name."""
    inner = page_url
    parsed = urlparse(page_url)
    if "plugins/" in parsed.path or "/embed" in parsed.path:
        for key, value in parse_qsl(parsed.query):
            if key == "href" and value:
                inner = unquote(value)
                break
    handle = _handle_from(inner)
    return handle.replace("-", " ").replace(".", " ").strip() if handle else ""


def account_hint(platform_key: str, html: str) -> str:
    """Best-effort account/site name for a page that was fetched without JS."""
    if platform_key == "tiktok":
        for blob in _json_blobs(html, ("__UNIVERSAL_DATA_FOR_REHYDRATION__",)):
            for key, value in _walk(blob):
                if key == "uniqueId" and isinstance(value, str):
                    return value
    if platform_key == "instagram":
        for blob in _json_blobs(html, ("__UNIVERSAL_DATA_FOR_REHYDRATION__",)):
            for key, value in _walk(blob):
                if key == "username" and isinstance(value, str):
                    return value
    for pattern in _NAME_PATTERNS:
        match = re.search(pattern, html, re.IGNORECASE)
        if match:
            return html_lib.unescape(match.group(1)).strip()[:120]
    return ""


# --------------------------------------------------------------------------- #
# Per-platform plans
# --------------------------------------------------------------------------- #
_FB_POST_MARKERS = ("/photo", "/posts/", "/permalink", "/videos/", "/reel/", "/watch")


def _facebook_photo_attempts(url: str) -> list[Attempt]:
    """The photo tab is the richest view a logged-out visitor gets.

    Facebook renders the profile/page photo grid behind a dismissible "See more
    on Facebook" dialog: the pictures are there, the plain profile URL is not
    where they live. Scanning the tab first is the difference between a handful
    of avatars and the actual photo grid.
    """
    parsed = urlparse(url)
    path = parsed.path.rstrip("/")
    if path.endswith("profile.php"):
        ids = dict(parse_qsl(parsed.query)).get("id")
        if not ids:
            return []
        base = f"https://www.facebook.com/profile.php?id={ids}"
        return [
            Attempt(
                f"{base}&sk=photos", "photos", "Public photo grid (no login needed)"
            ),
            Attempt(f"{base}&sk=photos_by", "photos", "Public photo grid, by date"),
        ]
    segments = [part for part in path.split("/") if part]
    if segments and segments[0] not in _RESERVED_SEGMENTS:
        # ``/someone/about`` still means the profile at ``/someone``.
        base = f"https://www.facebook.com/{segments[0]}"
        return [
            Attempt(f"{base}/photos", "photos", "Public photo grid (no login needed)"),
            Attempt(f"{base}/photos_by", "photos", "Public photo grid, by date"),
        ]
    return []


def _facebook_plan(url: str) -> list[Attempt]:
    parsed = urlparse(url)
    path = parsed.path
    if "/plugins/" in path:
        return [Attempt(url, "plugin", "Facebook plugin view")]

    if any(marker in path for marker in _FB_POST_MARKERS):
        plugin = "https://www.facebook.com/plugins/post.php?" + urlencode(
            {"href": url, "width": 500, "show_text": "true"}
        )
        return [
            Attempt(plugin, "plugin", "Public post plugin (no login needed)"),
            Attempt(url, "public", "Original post page"),
        ]

    if path.startswith("/people/"):
        # A profile found in the people directory. The page plugin is for Pages
        # and returns a one-image stub here, so the grid is read directly: a
        # logged-out visitor does see the photo grid on this address.
        base = f"https://www.facebook.com{path.rstrip('/')}"
        return [
            Attempt(
                f"{base}?sk=photos", "photos", "Public photo grid (no login needed)"
            ),
            Attempt(base, "public", "Original profile page"),
        ]

    attempts: list[Attempt] = list(_facebook_photo_attempts(url))
    page_plugin = "https://www.facebook.com/plugins/page.php?" + urlencode(
        {
            "href": url,
            "tabs": "timeline",
            "width": 500,
            "height": 900,
            "small_header": "true",
            "adapt_container_width": "true",
            "hide_cover": "false",
            "show_facepile": "false",
        }
    )
    attempts += [
        Attempt(page_plugin, "plugin", "Public page plugin (no login needed)"),
        Attempt(url, "public", "Original page"),
    ]
    slug = path.strip("/")
    if slug and "/" not in slug:
        attempts.append(
            Attempt(
                f"https://mbasic.facebook.com/{slug}",
                "mobile",
                "Lightweight mbasic page",
            )
        )
    return attempts


def _instagram_plan(url: str) -> list[Attempt]:
    parsed = urlparse(url)
    path = parsed.path.rstrip("/")
    attempts: list[Attempt] = []
    if re.match(r"^/(?:p|reel|reels|tv)/[^/]+", path):
        attempts.append(
            Attempt(
                f"https://www.instagram.com{path}/embed/captioned/",
                "embed",
                "Public post embed",
            )
        )
    elif path.count("/") == 1 and path:
        attempts.append(
            Attempt(
                f"https://www.instagram.com{path}/embed/",
                "embed",
                "Public profile embed",
            )
        )
    attempts.append(Attempt(url, "public", "Original page (usually login-gated)"))
    return attempts


def _tiktok_plan(url: str) -> list[Attempt]:
    attempts = [Attempt(url, "public", "Original page")]
    parsed = urlparse(url)
    if not parsed.query:
        attempts.append(
            Attempt(
                urlunparse(parsed._replace(query="lang=en")),
                "public",
                "English variant",
            )
        )
    return attempts


def _reddit_plan(url: str) -> list[Attempt]:
    base = url.split("?")[0].rstrip("/")
    attempts = [Attempt(url, "public", "Original page")]
    if not base.endswith(".json"):
        attempts.append(
            Attempt(base + "/.json", "json", "Public JSON listing (no login)")
        )
    if "www.reddit.com" in base:
        attempts.append(
            Attempt(
                base.replace("www.reddit.com", "old.reddit.com"),
                "mobile",
                "Old Reddit view",
            )
        )
    return attempts


def _youtube_plan(url: str) -> list[Attempt]:
    parsed = urlparse(url)
    attempts = [Attempt(url, "public", "Original page")]
    if parsed.path.startswith("/@") or "/channel/" in parsed.path:
        attempts.append(
            Attempt(
                urlunparse(parsed._replace(path=parsed.path.rstrip("/") + "/videos")),
                "public",
                "Videos tab",
            )
        )
    return attempts


def _generic_plan(url: str) -> list[Attempt]:
    return [Attempt(url, "public", "Public page")]


PLATFORMS: dict[str, Platform] = {
    "facebook": Platform(
        key="facebook",
        name="Facebook",
        hosts=("facebook.com", "fb.com", "fb.watch"),
        coverage=(
            "Public Pages and posts are read through Facebook's own public page/post "
            "plugin and the public photo grid. Private groups and friends-only "
            "timelines stay unreadable, because KidGuard never signs in."
        ),
        public_hint="Visitors see a few pictures; the rest of the timeline sits behind a login.",
        plan=_facebook_plan,
        api_patterns=("graph.facebook.com",),
        html_extractor="facebook",
    ),
    "instagram": Platform(
        key="instagram",
        name="Instagram",
        hosts=("instagram.com", "instagr.am"),
        coverage=(
            "Instagram serves almost nothing to anonymous visitors: the public embed "
            "shows a stub grid and profiles show a login page. Post embeds still "
            "yield the post's own pictures."
        ),
        public_hint="Visitors get a login page for profile grids; post embeds stay readable.",
        plan=_instagram_plan,
        api_patterns=("i.instagram.com/api", "instagram.com/graphql"),
        html_extractor="instagram",
    ),
    "tiktok": Platform(
        key="tiktok",
        name="TikTok",
        hosts=("tiktok.com",),
        coverage=(
            "TikTok profile grids are public: the whole profile feed is walked, so every "
            "video cover is checked with its post URL — not just the videos that fit on "
            "the first screen."
        ),
        public_hint="",
        plan=_tiktok_plan,
        api_patterns=(
            "tiktok.com/api/post/item_list",
            "tiktok.com/api/story/item_list",
        ),
        html_extractor="tiktok",
    ),
    "twitter": Platform(
        key="twitter",
        name="X / Twitter",
        hosts=("twitter.com", "x.com"),
        coverage=(
            "X shows only a login wall to anonymous visitors. Use your own browser "
            "session, or paste the image URL you already see in your browser."
        ),
        public_hint="Visitors get a login page; only public previews are readable.",
        plan=_generic_plan,
        html_extractor="twitter",
    ),
    "reddit": Platform(
        key="reddit",
        name="Reddit",
        hosts=("reddit.com", "redd.it"),
        coverage=(
            "Public subreddit and user listings are paginated through Reddit's public JSON "
            "views, so a scan reads far past the first page; galleries and previews are "
            "matched from there."
        ),
        public_hint="",
        plan=_reddit_plan,
        html_extractor="reddit",
    ),
    "pinterest": Platform(
        key="pinterest",
        name="Pinterest",
        hosts=("pinterest.com", "pin.it"),
        coverage=(
            "Public boards are walked pin by pin (300 per scan by default, continuing "
            "where the last scan stopped), and full-size originals are matched directly."
        ),
        public_hint="",
        plan=_generic_plan,
        html_extractor="pinterest",
    ),
    "youtube": Platform(
        key="youtube",
        name="YouTube",
        hosts=("youtube.com", "youtu.be"),
        coverage="Channel pages and video thumbnails are public and matched from the page itself.",
        public_hint="",
        plan=_youtube_plan,
        html_extractor="youtube",
    ),
    "meta": Platform(
        key="meta",
        name="Meta",
        hosts=("meta.com", "threads.net", "threads.com"),
        coverage=(
            "Meta's public surface is Threads profiles and public Meta company pages. "
            "Threads serves a public profile grid to anonymous visitors; Facebook posts "
            "are read through the Facebook adapter."
        ),
        public_hint="A login banner appears, but public profile grids stay readable.",
        plan=_generic_plan,
        html_extractor="generic",
    ),
    "whatsapp": Platform(
        key="whatsapp",
        name="WhatsApp",
        hosts=("whatsapp.com", "wa.me", "chat.whatsapp.com"),
        coverage=(
            "WhatsApp chats and group messages are end-to-end encrypted: no scanner can "
            "read them, and that is by design. Public channel links (whatsapp.com/channel/…) "
            "are readable and are checked when you paste one."
        ),
        public_hint="No public feed exists; only public channel links can be read.",
        plan=_generic_plan,
        html_extractor="generic",
    ),
    "school": Platform(
        key="school",
        name="School / daycare / club site",
        hosts=(
            "school",
            "daycare",
            "preschool",
            "kindergarten",
            "academy",
            "club",
            "blog",
            "wordpress",
            "blogspot",
            "wixsite",
            "squarespace",
            "myshopify",
        ),
        coverage=(
            "Ordinary public websites are read directly: the page, its lazy-loaded images, "
            "CSS backgrounds and social preview images are all scanned."
        ),
        public_hint="",
        plan=_generic_plan,
        html_extractor="generic",
    ),
    "web": Platform(
        key="web",
        name="Public website",
        hosts=(),
        coverage="Any public page is opened in the local browser and every visible image is compared.",
        public_hint="",
        plan=_generic_plan,
        html_extractor="generic",
    ),
}


# Regional domains (pinterest.ca, tiktok.de …) share the brand but not the host.
# These platforms answer a logged-out visitor with a login wall, so an empty
# live view is not the end of the story: archive.org keeps public captures.
ARCHIVE_FALLBACK = frozenset({"facebook", "instagram", "twitter"})

_BRAND_LABELS = {
    "pinterest": "pinterest",
    "tiktok": "tiktok",
    "instagram": "instagram",
    "facebook": "facebook",
    "twitter": "twitter",
    "reddit": "reddit",
    "youtube": "youtube",
    "whatsapp": "whatsapp",
}


def detect(url: str) -> Platform:
    """Pick the adapter for a URL (falls back to the generic web adapter)."""
    host = (urlparse(url).hostname or "").lower()
    for platform in PLATFORMS.values():
        if platform.key in {"school", "web"}:
            continue
        if any(host == h or host.endswith("." + h) for h in platform.hosts):
            return platform
    label = host.removeprefix("www.").split(".")[0]
    for key, brand in _BRAND_LABELS.items():
        if label == brand:
            return PLATFORMS[key]
    return PLATFORMS["web"]


def plan(url: str, ranking: list[str] | None = None) -> list[Attempt]:
    """Ordered public entry points to try for ``url``.

    ``ranking`` holds the tiers that recently worked for this platform, so a
    scan follows the entry points that actually return images today instead of
    the ones that worked when the adapter was written.
    """
    platform = detect(url)
    attempts = platform.plan(url)
    if ranking:
        order = {tier: index for index, tier in enumerate(ranking)}
        attempts = [
            attempt
            for _, attempt in sorted(
                enumerate(attempts),
                key=lambda pair: (order.get(pair[1].tier, len(order)), pair[0]),
            )
        ]
    seen: set[str] = set()
    unique: list[Attempt] = []
    for attempt in attempts:
        if attempt.url in seen:
            continue
        seen.add(attempt.url)
        unique.append(attempt)
    return unique


def api_patterns(url: str) -> tuple[str, ...]:
    return detect(url).api_patterns


def extract_json(platform_key: str, payload: object) -> list[str]:
    """Images inside a JSON response (public listing APIs, JSON documents)."""
    if platform_key == "tiktok":
        urls = _json_images(
            payload, keys=("cover", "originCover", "dynamicCover", "coverUrl")
        )
    elif platform_key == "reddit":
        urls = _json_images(
            payload, keys=("url", "source", "u", "url_overridden_by_dest")
        )
    elif platform_key == "instagram":
        urls = _json_images(payload, keys=("url", "display_url", "src"))
    else:
        urls = _json_images_anywhere(payload)
    return _dedupe(urls + _json_images_anywhere(payload))


def image_from_url(url: str) -> bool:
    """True when a URL itself looks like a direct image file."""
    return bool(_IMAGE_EXT.search((urlparse(url).path or "") + "?x"))


def login_wall_signals(url_or_key: str) -> tuple[str, ...]:
    """Extra login-wall text signals for a platform (key or URL)."""
    key = url_or_key if url_or_key in PLATFORMS else detect(url_or_key).key
    if key == "instagram":
        return ("log in to instagram", "log in • instagram", "sign up for instagram")
    if key == "facebook":
        return (
            "log into facebook",
            "you must log in to continue",
            "see more on facebook",
        )
    if key == "tiktok":
        return ("log in to tiktok",)
    if key == "twitter":
        return ("sign in to x", "log in to x", "don't miss what's happening")
    return ()


def catalogue() -> list[dict[str, object]]:
    """UI-facing description of every adapter."""
    return [
        {
            "key": platform.key,
            "name": platform.name,
            "hosts": list(platform.hosts),
            "coverage": platform.coverage,
            "public_hint": platform.public_hint,
        }
        for platform in PLATFORMS.values()
    ]
