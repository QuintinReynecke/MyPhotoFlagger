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
    return results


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


def discover_queries(
    queries: list[str],
    *,
    settings: dict[str, Any] | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """Run the configured engine over explicit query strings."""
    settings = settings or database.get_settings()
    limit = int(limit or settings.get("text_pivot_max_results", 20))
    if not queries:
        return {
            "queries": [],
            "results": [],
            "errors": ["No keywords were given, so nothing was searched."],
        }

    configured = {engine["key"]: engine for engine in engines(settings)}
    use_searx = configured["searxng"]["enabled"]
    use_ddg = configured["duckduckgo"]["enabled"] or not use_searx

    results: list[dict[str, str]] = []
    errors: list[str] = []
    seen: set[str] = set()
    for query in queries:
        try:
            if use_searx:
                found = search_searxng(
                    query,
                    base_url=str(settings.get("searxng_url") or ""),
                    limit=limit,
                )
                engine = "searxng"
            elif use_ddg:
                found = search_duckduckgo(query, limit=limit)
                engine = "duckduckgo"
            else:
                errors.append("No text-pivot engine is switched on.")
                break
        except Exception as exc:
            errors.append(f"{query}: {type(exc).__name__}: {exc}")
            continue
        for item in found:
            if item["url"] in seen:
                continue
            seen.add(item["url"])
            results.append({**item, "query": query, "engine": engine})
    return {"queries": queries, "results": results, "errors": errors}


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
