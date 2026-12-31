"""Text-only discovery: search the words a parent typed, never their photo.

Reverse-image search would mean uploading the child's face to Google or Yandex,
which is exactly what this app refuses to do. This module takes the other route:
it asks a search engine for the parent's own keywords — a school name, a club
tag, a public handle — and queues whatever public pages come back for local
inspection. Only words leave the machine; the picture never does.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import database

logger = logging.getLogger("kidguard.text_pivot")

ENGINES = ("duckduckgo", "searxng")
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
MIN_QUERY_GAP_SECONDS = 3.0
_last_query_at = 0.0

# The public surfaces a scan fans out to. `site:` keeps the search engine honest
# about where it looked, and costs one request per platform.
FAN_OUT_SITES = (
    "facebook.com",
    "instagram.com",
    "tiktok.com",
    "x.com",
    "reddit.com",
    "youtube.com",
)

_RESULT_LINK = re.compile(
    r'<a[^>]+class="[^"]*result__a[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
    re.I | re.S,
)
_TAG = re.compile(r"<[^>]+>")

# What DuckDuckGo's bot check looks like. It answers 202 with an "anomaly" page
# instead of results, which parses to zero links — indistinguishable from "no
# results" unless it is named.
_CHALLENGE_MARKERS = ("anomaly", "challenge-form", "are you a robot")


class SearchRefused(RuntimeError):
    """The engine answered with a bot check instead of search results."""


class SearchIgnored(RuntimeError):
    """The engine answered, but with results that are not about the words typed."""


# Bing wraps every result in its own redirect; the real address is base64 in `u`.
_BING_BLOCK = re.compile(
    r'<li class="b_algo".*?<h2>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', re.I | re.S
)
_BING_U = re.compile(r"[?&]u=a1([^&]+)")

# Words that say nothing about what the parent is looking for.
_STOPWORDS = frozenset(
    """
    the and for with from this that was were are its his her their our your
    about into over under after before during between
    """.split()
)
_TOKEN = re.compile(r"[a-z0-9]{4,}")
_SITE_OPERATOR = re.compile(r"site:\S+", re.I)


def engines(settings: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    settings = settings or database.get_settings()
    configured = {
        item.strip().lower()
        for item in str(settings.get("text_pivot_engines") or "").split(",")
        if item.strip()
    }
    searx = str(settings.get("searxng_url") or "").strip()
    return [
        {
            "key": "duckduckgo",
            "name": "DuckDuckGo (HTML endpoint)",
            "needs_setup": False,
            "enabled": "duckduckgo" in configured,
        },
        {
            "key": "bing",
            "name": "Bing (HTML endpoint)",
            "needs_setup": False,
            "enabled": "bing" in configured,
        },
        {
            "key": "searxng",
            "name": "Local SearXNG instance",
            "needs_setup": True,
            "enabled": "searxng" in configured and bool(searx),
            "url": searx,
        },
    ]


def queries_for(keywords: str, *, max_queries: int = 5) -> list[str]:
    """Turn the parent's comma-separated keywords into plain search queries."""
    parts = [part.strip() for part in re.split(r"[,;\n]", keywords or "")]
    return [part for part in parts if part][:max_queries]


def platform_queries(
    keywords: str,
    *,
    limit: int = 12,
    sites: tuple[str, ...] = FAN_OUT_SITES,
    max_keywords: int = 2,
) -> list[str]:
    """One query per public platform, plus a plain web query per keyword.

    Only the parent's words travel; the photo never does.
    """
    terms = queries_for(keywords, max_queries=max_keywords)
    queries: list[str] = []
    for term in terms:
        queries.append(term)
        queries.extend(f"{term} site:{site}" for site in sites)
    return queries[: max(1, int(limit))]


def name_queries(
    name: str,
    *,
    limit: int = 12,
    sites: tuple[str, ...] = FAN_OUT_SITES,
) -> list[str]:
    """The name track: the name itself, then the name on each public platform.

    This is the parent's knowledge, not a guess about a face. Nothing here
    identifies a child from a photograph — the name is typed by the parent, and
    only the name leaves the machine.
    """
    term = " ".join((name or "").split())
    if not term:
        return []
    return platform_queries(term, limit=limit, sites=sites, max_keywords=1)


def _pace() -> None:
    """Keep at most one search every few seconds."""
    global _last_query_at
    elapsed = time.monotonic() - _last_query_at
    if elapsed < MIN_QUERY_GAP_SECONDS:
        time.sleep(MIN_QUERY_GAP_SECONDS - elapsed)
    _last_query_at = time.monotonic()


def _get(url: str, params: dict[str, Any] | None = None) -> Any:
    import httpx

    with httpx.Client(
        timeout=20.0,
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9"},
    ) as client:
        return client.get(url, params=params)


def _clean(html: str) -> str:
    return re.sub(r"\s+", " ", _TAG.sub("", html or "")).strip()


def _unwrap_ddg(href: str) -> str:
    if href.startswith("//"):
        href = f"https:{href}"
    parsed = urlparse(href)
    if "duckduckgo.com" in parsed.netloc and parsed.path.startswith("/l/"):
        target = parse_qs(parsed.query).get("uddg")
        if target:
            return unquote(target[0])
    return href


def search_duckduckgo(query: str, *, limit: int = 20) -> list[dict[str, str]]:
    _pace()
    response = _get("https://html.duckduckgo.com/html/", {"q": query})
    response.raise_for_status()
    results: list[dict[str, str]] = []
    for href, title in _RESULT_LINK.findall(response.text):
        url = _unwrap_ddg(href)
        if not url.startswith("http"):
            continue
        results.append({"url": url, "title": _clean(title)})
        if len(results) >= limit:
            break
    if not results and _is_challenge(response):
        raise SearchRefused(
            "DuckDuckGo answered with a bot check instead of results, so this "
            "search never happened. Try again in a few minutes, or point KidGuard "
            "at your own SearXNG instance in Settings."
        )
    return results


def _is_challenge(response: Any) -> bool:
    if getattr(response, "status_code", 200) == 202:
        return True
    body = (getattr(response, "text", "") or "").lower()
    return any(marker in body for marker in _CHALLENGE_MARKERS)


def search_bing(query: str, *, limit: int = 20) -> list[dict[str, str]]:
    """Bing's HTML endpoint, used when DuckDuckGo turns the search away."""
    _pace()
    response = _get("https://www.bing.com/search", {"q": query})
    response.raise_for_status()
    results: list[dict[str, str]] = []
    for href, title in _BING_BLOCK.findall(response.text):
        url = _unwrap_bing(href)
        if not url.startswith("http"):
            continue
        results.append({"url": url, "title": _clean(title)})
        if len(results) >= limit:
            break
    return results


def _unwrap_bing(href: str) -> str:
    """Turn bing.com/ck/a?…&u=a1<base64> into the address it points at."""
    if "bing.com/ck/a" not in href:
        return href.replace("&amp;", "&")
    match = _BING_U.search(href.replace("&amp;", "&"))
    if not match:
        return ""
    import base64

    raw = match.group(1)
    padded = raw + "=" * (-len(raw) % 4)
    try:
        return base64.urlsafe_b64decode(padded).decode("utf-8", "replace")
    except Exception:
        return ""


def _on_site(url: str, domain: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    domain = domain.lower()
    if domain.startswith("www."):
        domain = domain[4:]
    return host == domain or host.endswith("." + domain)


def _search_platform(
    engine_key: str,
    query: str,
    settings: dict[str, Any],
    limit: int,
) -> list[dict[str, str]]:
    """Ask for one platform's pages, and keep only that platform's pages.

    Two things go wrong with `site:` operators. An engine sometimes ignores the
    operator and answers with pages from anywhere, which would spend the scan
    budget on sites the parent never named; and it sometimes honours it for only
    part of the list, so a genuine platform page is thrown away with the rest.
    The first is answered by filtering on the host, the second by asking the same
    words again without the operator when nothing on the platform came back.
    """
    found = _search_with(engine_key, query, settings, limit)
    site = _SITE_OPERATOR.search(query)
    if site is None:
        return found
    domain = site.group(0).split(":", 1)[1]
    on_site = [item for item in found if _on_site(item["url"], domain)]
    if on_site:
        return on_site
    words = _SITE_OPERATOR.sub(" ", query).strip()
    if not words:
        return []
    retry = _search_with(engine_key, words, settings, limit)
    return [item for item in retry if _on_site(item["url"], domain)]


def query_tokens(query: str) -> list[str]:
    """The words that must show up in a result for the search to be about it."""
    cleaned = _SITE_OPERATOR.sub(" ", query or "").lower()
    return [token for token in _TOKEN.findall(cleaned) if token not in _STOPWORDS]


def results_are_relevant(query: str, results: list[dict[str, str]]) -> bool:
    """Did the engine actually search for the words, or quietly answer another one?

    A blocked or de-ranked endpoint can return a page of results for a shorter
    query. Those pages would waste the whole scan budget, so an engine that
    ignores most of the words is treated as having failed.
    """
    tokens = query_tokens(query)
    if not tokens or not results:
        return True
    haystack = " ".join(
        f"{item.get('title', '')} {item.get('url', '')}".lower() for item in results
    )
    found = sum(1 for token in tokens if token in haystack)
    needed = 1 if len(tokens) == 1 else max(2, (len(tokens) + 1) // 2)
    return found >= needed


def search_searxng(
    query: str, *, base_url: str, limit: int = 20
) -> list[dict[str, str]]:
    if not base_url:
        raise ValueError("SearXNG needs the address of your local instance")
    _pace()
    response = _get(
        f"{base_url.rstrip('/')}/search",
        {"q": query, "format": "json", "safesearch": "1"},
    )
    response.raise_for_status()
    payload = response.json()
    results: list[dict[str, str]] = []
    for item in payload.get("results", [])[:limit]:
        url = str(item.get("url") or "")
        if url.startswith("http"):
            results.append({"url": url, "title": str(item.get("title") or "")})
    return results


def discover(
    keywords: str,
    *,
    settings: dict[str, Any] | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """Run the configured engines over the parent's keywords."""
    queries = queries_for(keywords)
    if not queries:
        return {
            "queries": [],
            "results": [],
            "errors": ["No keywords were given, so nothing was searched."],
        }
    return discover_queries(queries, settings=settings, limit=limit)


def _search_with(
    key: str, query: str, settings: dict[str, Any], limit: int
) -> list[dict[str, str]]:
    if key == "searxng":
        return search_searxng(
            query, base_url=str(settings.get("searxng_url") or ""), limit=limit
        )
    if key == "bing":
        return search_bing(query, limit=limit)
    return search_duckduckgo(query, limit=limit)


def discover_queries(
    queries: list[str],
    *,
    settings: dict[str, Any] | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """Ask every configured engine, then merge what each answered honestly.

    Every engine is asked rather than stopping at the first that replies, because
    they do not index the same pages. In testing DuckDuckGo refused a datacenter
    address outright while Bing answered, and Bing once answered a `site:` query
    with pages from other sites entirely — so one engine's silence says nothing
    about what another one can see.

    An engine that is refused, or that replies with results unrelated to the
    words typed, contributes nothing and the others carry on. Each engine's
    outcome is reported separately so a parent can see which ones actually ran.
    """
    settings = settings or database.get_settings()
    limit = int(limit or settings.get("text_pivot_max_results", 20))
    if not queries:
        return {
            "queries": [],
            "results": [],
            "errors": ["No keywords were given, so nothing was searched."],
            "per_engine": [],
        }

    configured = [engine for engine in engines(settings) if engine["enabled"]]
    if not configured:
        return {
            "queries": queries,
            "results": [],
            "errors": ["No search engine is switched on, so nothing was searched."],
            "per_engine": [],
        }

    errors: list[str] = []
    per_engine: list[dict[str, Any]] = []
    merged: dict[str, dict[str, str]] = {}
    for engine in configured:
        results: list[dict[str, str]] = []
        seen: set[str] = set()
        refused: list[str] = []
        ignored: list[str] = []
        for query in queries:
            try:
                found = _search_platform(engine["key"], query, settings, limit)
            except SearchRefused as exc:
                refused.append(str(exc))
                continue
            except Exception as exc:
                refused.append(f"{type(exc).__name__}: {exc}")
                continue
            if not results_are_relevant(_SITE_OPERATOR.sub(" ", query), found):
                ignored.append(query)
                continue
            for item in found:
                if item["url"] in seen:
                    continue
                seen.add(item["url"])
                results.append({**item, "query": query, "engine": engine["key"]})
        for item in results:
            merged.setdefault(item["url"], item)
        per_engine.append(
            {
                "key": engine["key"],
                "name": engine["name"],
                "results": len(results),
                "status": "ok" if results else ("refused" if refused else "empty"),
                "note": refused[0] if refused else "",
            }
        )
        for message in dict.fromkeys(refused):
            errors.append(f"{engine['name']}: {message}")
        if ignored:
            if results:
                errors.append(
                    f"{engine['name']} ignored the words in {len(ignored)} "
                    f"search(es); those were skipped."
                )
            else:
                errors.append(
                    f"{engine['name']} answered with results that were not about "
                    f"the words typed, so nothing from it was used."
                )

    contributing = [item for item in per_engine if item["results"]]
    if not merged:
        return {
            "queries": queries,
            "results": [],
            "errors": errors,
            "per_engine": per_engine,
        }
    return {
        "queries": queries,
        "results": list(merged.values()),
        "errors": errors,
        "engine": ",".join(item["key"] for item in contributing),
        "engine_name": ", ".join(item["name"] for item in contributing),
        "per_engine": per_engine,
    }


def queue_results(results: list[dict[str, str]]) -> list[dict[str, Any]]:
    """Add discovered pages to the watchlist, skipping ones already there."""
    existing = {
        (entry.get("url") or "").rstrip("/") for entry in database.list_watchlist()
    }
    added: list[dict[str, Any]] = []
    for item in results:
        url = (item.get("url") or "").strip()
        if not url or url.rstrip("/") in existing:
            continue
        domain = urlparse(url).netloc
        label = (item.get("title") or domain or "Discovered page")[:120]
        entry = database.add_watchlist_entry(
            label,
            url,
            discovered_via=f"text pivot: {item.get('query', '')}".strip(),
        )
        existing.add(url.rstrip("/"))
        added.append(entry)
    return added


def run(
    keywords: str, *, settings: dict[str, Any] | None = None, queue: bool = True
) -> dict[str, Any]:
    report = discover(keywords, settings=settings)
    added = queue_results(report["results"]) if queue else []
    report["queued"] = len(added)
    report["queued_urls"] = [entry["url"] for entry in added]
    return report
