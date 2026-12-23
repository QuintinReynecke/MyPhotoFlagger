"""Ask, per scan, where this child's photo could plausibly be — instead of a list.

The places a scan visits used to be a constant: ten platform front pages and a
sitemap expansion. A constant cannot know that this child goes to Hilltop
Primary, plays for a club in Edina and had a sports day last week, so the plan
is produced fresh on every scan from the parent's own words:

* an **advisor** — a local Ollama model, or any OpenAI-compatible endpoint the
  parent points at — is asked to name public pages and profiles where photos of
  this child could appear, and to suggest search words;
* the **deterministic targets** (the saved sites and the platform roster) are
  always part of the plan, so a scan never depends on a model being reachable.

Only the parent's words leave the machine. The advisor never receives a photo,
and it is an idea generator, not an authority: every place it names is opened by
the scanner and the local matcher decides what is actually a match. A wrong
suggestion costs one page view, never a false finding.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

logger = logging.getLogger("kidguard.planner")

MAX_LABEL = 120
MAX_QUERIES = 6
_FENCE = re.compile(r"```(?:json)?|```", re.I)
# Hosts that are never someone's public photo album, and would turn a model's
# suggestion into a request against this machine or the local network.
_PRIVATE_HOSTS = (
    "localhost",
    "127.",
    "0.0.0.0",  # noqa: S104 - a host to refuse, not one to bind
    "10.",
    "192.168.",
    "169.254.",
    "172.16.",
    "172.17.",
    "172.18.",
    "172.19.",
    "172.20.",
    "172.21.",
    "172.22.",
    "172.23.",
    "172.24.",
    "172.25.",
    "172.26.",
    "172.27.",
    "172.28.",
    "172.29.",
    "172.30.",
    "172.31.",
    "[::1]",
)


@dataclass
class Plan:
    """What the advisor proposed for this scan."""

    sites: list[dict[str, str]] = field(default_factory=list)
    queries: list[str] = field(default_factory=list)
    status: str = "off"  # off | ok | empty | error
    note: str = ""
    model: str = ""

    @property
    def ran(self) -> bool:
        return self.status != "off"


def advisor_config(settings: dict[str, Any] | None = None) -> dict[str, Any]:
    settings = settings or {}
    try:
        max_targets = int(settings.get("advisor_max_targets", 12))
    except (TypeError, ValueError):
        max_targets = 12
    try:
        timeout = float(settings.get("advisor_timeout_seconds", 60))
    except (TypeError, ValueError):
        timeout = 60.0
    return {
        "enabled": bool(settings.get("advisor_enabled", False)),
        "url": str(settings.get("advisor_url") or "").strip().rstrip("/"),
        "model": str(settings.get("advisor_model") or "").strip(),
        "max_targets": min(50, max(1, max_targets)),
        "timeout": min(300.0, max(5.0, timeout)),
    }


def build_prompt(keywords: str, *, max_targets: int) -> str:
    words = (keywords or "").strip() or "(the parent typed no words)"
    return (
        "A parent wants to find public web pages that may show a photo of their "
        "child. You never see the photo; you only see the parent's words.\n\n"
        f"Parent's words: {words}\n\n"
        f"Name up to {max_targets} public pages or profiles where photos of this "
        "child could plausibly appear: school or daycare galleries, sports clubs, "
        "local news, community or church groups, public social profiles. Only "
        "pages anyone can open without signing in. Never invent a URL you cannot "
        "justify from the words.\n\n"
        "Also give up to 5 short search queries that would find such pages.\n\n"
        'Reply with JSON only, no commentary: {"sites": [{"label": "short name", '
        '"url": "https://example.com/page"}], "queries": ["search words"]}'
    )


def _is_public_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    if any(host == p or host.startswith(p) for p in _PRIVATE_HOSTS):
        return False
    return "." in host


def parse_reply(text: str, *, max_targets: int = 12) -> Plan:
    """Read the model's JSON, keeping only public pages it can be trusted with."""
    raw = _FENCE.sub("", text or "").strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end <= start:
        return Plan(status="empty", note="The advisor's reply held no list.")
    try:
        payload = json.loads(raw[start : end + 1])
    except json.JSONDecodeError:
        return Plan(status="empty", note="The advisor's reply was not valid JSON.")
    if not isinstance(payload, dict):
        return Plan(status="empty", note="The advisor's reply held no list.")

    sites: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in payload.get("sites") or []:
        if isinstance(item, str):
            item = {"label": "", "url": item}
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        if not _is_public_url(url):
            continue
        key = url.rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        label = str(item.get("label") or "").strip()[:MAX_LABEL]
        sites.append({"label": label or (urlparse(url).hostname or url), "url": url})
        if len(sites) >= max_targets:
            break

    queries: list[str] = []
    for item in payload.get("queries") or []:
        query = " ".join(str(item).split())[:200]
        if query and query not in queries:
            queries.append(query)
        if len(queries) >= MAX_QUERIES:
            break

    if not sites and not queries:
        return Plan(status="empty", note="The advisor named no public page.")
    return Plan(
        sites=sites,
        queries=queries,
        status="ok",
        note=f"{len(sites)} place(s) and {len(queries)} search word(s) suggested.",
    )


def _post(url: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
    import httpx

    with httpx.Client(timeout=timeout) as client:
        response = client.post(url, json=payload)
        response.raise_for_status()
        return response.json()


def _reply_text(body: dict[str, Any]) -> str:
    message = body.get("message")
    if isinstance(message, dict) and message.get("content"):
        return str(message["content"])
    choices = body.get("choices")
    if isinstance(choices, list) and choices:
        first = choices[0] if isinstance(choices[0], dict) else {}
        inner = first.get("message") if isinstance(first.get("message"), dict) else {}
        if inner.get("content"):
            return str(inner["content"])
        if first.get("text"):
            return str(first["text"])
    if isinstance(body.get("response"), str):
        return str(body["response"])
    return ""


def ask_advisor(
    keywords: str, settings: dict[str, Any], *, max_targets: int = 12
) -> Plan:
    """One request to the model the parent pointed at. Never raises."""
    config = advisor_config(settings)
    if not config["enabled"]:
        return Plan(
            status="off",
            note="No advisor is set up, so the scan uses your saved sites and "
            "the search for your words.",
        )
    if not config["url"] or not config["model"]:
        return Plan(
            status="error",
            note="The advisor needs both an address and a model name in Settings.",
        )
    prompt = build_prompt(keywords, max_targets=max_targets)
    openai_style = "/v1" in config["url"]
    endpoint = (
        f"{config['url']}/chat/completions"
        if openai_style
        else f"{config['url']}/api/chat"
    )
    payload: dict[str, Any] = {
        "model": config["model"],
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
    }
    if not openai_style:
        payload["format"] = "json"
    try:
        body = _post(endpoint, payload, config["timeout"])
    except Exception as exc:
        logger.warning("advisor unreachable: %s", exc)
        return Plan(
            status="error",
            model=config["model"],
            note=f"The advisor could not be reached ({type(exc).__name__}).",
        )
    plan = parse_reply(_reply_text(body), max_targets=max_targets)
    plan.model = config["model"]
    return plan


def plan_for(keywords: str, settings: dict[str, Any] | None = None) -> Plan:
    """The advisor step of a scan, or an explicit 'off' plan."""
    settings = settings or {}
    return ask_advisor(
        keywords, settings, max_targets=advisor_config(settings)["max_targets"]
    )
