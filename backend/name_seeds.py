"""Turn a name into public profile addresses, without a search engine.

A search engine is the obvious way from "Adriaan" to a page that mentions him,
and the fragile one: every keyless engine refuses a datacenter address, and a
bare first name returns a million unrelated people. The two platforms that
matter for photographs both publish a directory a logged-out visitor can read,
so this module reads those instead:

* ``facebook.com/public/<Name>`` lists profiles with that name, each with a
  link to its photos.
* ``instagram.com/<handle>/embed/`` renders a public profile without a login
  and says whose it is.

Both are matched against the name the parent typed by comparing *display
names*, never faces. A wrong name costs a wasted page, never a wrong
accusation: the picture comparison still has to agree.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any
from urllib.parse import quote, unquote

FACEBOOK_DIRECTORY = "https://www.facebook.com/public/{name}"
INSTAGRAM_EMBED = "https://www.instagram.com/{handle}/embed/"

# Paths that appear on every Facebook page and are not people.
_SYSTEM_PATHS = frozenset(
    """
    login reg recover help policies privacy terms search public watch marketplace
    groups photo photos reel reels stories about settings lite friends people
    hashtag gaming videos biz ads business pages places events fundraisers
    """.split()
)

_EMBED_NAME = re.compile(r"(?P<name>[^\n•]{2,60}?)\s+[\d.,]+\s*[KMB]?\s*follow", re.I)
_EMBED_GONE = re.compile(
    r"isn't available|is not available|page not found|no longer available|"
    r"this account is private|follow this account to see",
    re.I,
)


def _fold(value: str) -> str:
    """Lowercase, unaccented, single-spaced: 'Båråck  Õbåmå' -> 'barack obama'."""
    decomposed = unicodedata.normalize("NFKD", value or "")
    plain = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(plain.lower().split())


def name_tokens(name: str) -> list[str]:
    """The words a profile has to carry to count as the same name."""
    return [word for word in re.split(r"[^0-9a-z]+", _fold(name)) if len(word) >= 2]


def display_matches(display: str, tokens: list[str]) -> bool:
    """Every word the parent typed must appear in the display name."""
    if not tokens:
        return False
    folded = _fold(display)
    return all(token in folded for token in tokens)


def handle_candidates(name: str, *, limit: int = 4) -> list[str]:
    """Instagram handles a name plausibly produces, most likely first."""
    words = [word for word in re.split(r"[^0-9a-z]+", _fold(name)) if word]
    if not words:
        return []
    joined = "".join(words)
    candidates = [joined]
    if len(words) > 1:
        candidates += [
            ".".join(words),
            "_".join(words),
            words[0] + words[-1],
            "".join(words[:2]) + words[-1] if len(words) > 2 else words[0],
        ]
    else:
        candidates.append(f"{words[0]}_")
    seen: list[str] = []
    for candidate in candidates:
        if 2 <= len(candidate) <= 30 and candidate not in seen:
            seen.append(candidate)
    return seen[:limit]


def parse_facebook_people(
    anchors: list[tuple[str, str]], tokens: list[str], *, limit: int = 8
) -> list[dict[str, str]]:
    """Profiles named like the child, from the anchors of the public directory."""
    people: list[dict[str, str]] = []
    seen: set[str] = set()
    for href, text in anchors:
        url = _facebook_profile_url(href)
        if not url or url in seen:
            continue
        display = " ".join((text or "").split())
        if not display_matches(display, tokens):
            continue
        seen.add(url)
        people.append(
            {
                "url": f"{url}?sk=photos",
                "label": f"Facebook: {display}",
                "platform": "facebook",
                "display_name": display,
            }
        )
        if len(people) >= limit:
            break
    return people


def _facebook_profile_url(href: str) -> str:
    """The profile address behind an anchor, or "" when it is not a person."""
    if not href:
        return ""
    absolute = href if href.startswith("http") else f"https://www.facebook.com{href}"
    absolute = absolute.split("?")[0].split("#")[0].rstrip("/")
    match = re.match(
        r"https://(?:www|m|web)\.facebook\.com/(?:people/([^/]+)/[^/]*|([A-Za-z0-9._-]{3,60}))$",
        absolute,
    )
    if not match:
        return ""
    slug = unquote(match.group(1) or match.group(2) or "")
    if slug.lower() in _SYSTEM_PATHS or slug.lower().startswith(
        ("pfbid", "profile.php")
    ):
        return ""
    if match.group(1):
        return f"https://www.facebook.com/people/{quote(slug)}/"
    return f"https://www.facebook.com/{slug}"


def parse_instagram_embed(
    text: str, handle: str, tokens: list[str]
) -> dict[str, str] | None:
    """The profile an embed view shows, or None when it is gone, private or a stranger."""
    body = text or ""
    if _EMBED_GONE.search(body) or handle.lower() not in body.lower():
        return None
    match = _EMBED_NAME.search(body)
    display = " ".join(match.group("name").split()) if match else ""
    # The embed view can print the handle on its own line above the display
    # name, in which case both lines arrive as one name. Drop the handle only
    # when something else is left: an account called "Oprah" must survive.
    words = display.split()
    if len(words) > 1 and words[0].lower() == handle.lower():
        display = " ".join(words[1:])
    if not display or not display_matches(display, tokens):
        return None
    return {
        "url": INSTAGRAM_EMBED.format(handle=handle),
        "label": f"Instagram: {display} (@{handle})",
        "platform": "instagram",
        "display_name": display,
    }


def facebook_directory_url(name: str) -> str:
    slug = "-".join(part for part in name.split() if part)
    return FACEBOOK_DIRECTORY.format(name=quote(slug))


def preview(name: str) -> list[str]:
    """The addresses the name track would read, in the order it reads them."""
    if not name_tokens(name):
        return []
    addresses = [facebook_directory_url(name).replace("https://", "")]
    for handle in handle_candidates(name):
        addresses.append(INSTAGRAM_EMBED.format(handle=handle).replace("https://", ""))
    return addresses


def find(
    name: str,
    *,
    notes: list[str] | None = None,
    settings: dict[str, Any] | None = None,
) -> list[dict[str, str]]:
    """Every public profile that carries this name, checked by display name."""
    notes = notes if notes is not None else []
    tokens = name_tokens(name)
    if not tokens:
        return []
    try:
        import browser as browser_module
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # pragma: no cover - playwright is a hard dependency
        notes.append(f"The profile directory needs the local browser: {exc}")
        return []

    seeds: list[dict[str, str]] = []
    with sync_playwright() as playwright:
        instance = browser_module.launch_browser(playwright)
        context = instance.new_context(**browser_module.CONTEXT_OPTIONS)
        try:
            page = context.new_page()
            try:
                seeds += _facebook_seeds(page, name, tokens, notes)
            finally:
                page.close()
            page = context.new_page()
            try:
                seeds += _instagram_seeds(page, name, tokens, notes)
            finally:
                page.close()
        finally:
            context.close()
            instance.close()
    return seeds


def _facebook_seeds(
    page: Any, name: str, tokens: list[str], notes: list[str]
) -> list[dict[str, str]]:
    url = facebook_directory_url(name)
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(2500)
        anchors = page.evaluate(
            "() => [...document.querySelectorAll('a[href]')]"
            ".map(a => [a.getAttribute('href'), (a.innerText || '')])"
        )
    except Exception as exc:
        notes.append(f"Facebook's people directory could not be read: {exc}")
        return []
    people = parse_facebook_people([tuple(pair) for pair in anchors], tokens)
    if not people:
        notes.append(
            f"Facebook listed nobody named {name!r} whose photos a visitor can see."
        )
    return people


def _instagram_seeds(
    page: Any, name: str, tokens: list[str], notes: list[str]
) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    for handle in handle_candidates(name):
        try:
            page.goto(
                INSTAGRAM_EMBED.format(handle=handle),
                wait_until="domcontentloaded",
                timeout=45000,
            )
            page.wait_for_timeout(1800)
            body = page.inner_text("body")
        except Exception as exc:
            notes.append(f"Instagram could not be read for @{handle}: {exc}")
            continue
        account = parse_instagram_embed(body, handle, tokens)
        if account:
            found.append(account)
    if not found:
        notes.append(
            "Instagram showed no public account whose name matches "
            f"{name!r} (tried {', '.join('@' + h for h in handle_candidates(name))})."
        )
    return found
