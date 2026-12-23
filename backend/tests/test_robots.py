"""robots.txt handling: what the scanner is allowed to fetch, and why."""

from __future__ import annotations

import robots
from protego import Protego

RULES = """
User-agent: *
Disallow: /private
Allow: /public
"""


def _stub(monkeypatch, text: str | None):
    rules = Protego.parse(text) if text else None
    robots.clear_cache()
    monkeypatch.setattr(robots, "_fetch_rules", lambda url: rules)


def test_allowed_page_passes_every_policy(monkeypatch):
    _stub(monkeypatch, RULES)
    for policy in robots.POLICIES:
        allowed, note = robots.check("https://example.com/public/photo", policy)
        assert allowed, policy
        assert "allows" in note or "not checked" in note


def test_respect_policy_stops_at_a_disallowed_page(monkeypatch):
    _stub(monkeypatch, RULES)
    allowed, note = robots.check("https://example.com/private/album", "respect")
    assert allowed is False
    assert "stopped" in note


def test_user_initiated_policy_fetches_once_and_says_so(monkeypatch):
    _stub(monkeypatch, RULES)
    allowed, note = robots.check("https://example.com/private/album", "user_initiated")
    assert allowed is True
    assert "on your instruction" in note


def test_ignore_policy_skips_the_check(monkeypatch):
    _stub(monkeypatch, RULES)
    allowed, note = robots.check("https://example.com/private/album", "ignore")
    assert allowed is True
    assert "not checked" in note


def test_missing_robots_txt_allows_the_page(monkeypatch):
    _stub(monkeypatch, None)
    allowed, note = robots.check("https://example.com/anything", "respect")
    assert allowed is True
    assert "No robots.txt" in note


def test_unknown_policy_falls_back_to_the_default(monkeypatch):
    _stub(monkeypatch, RULES)
    allowed, _ = robots.check("https://example.com/private/x", "nonsense")
    assert allowed is True


def test_rules_are_cached_per_origin(monkeypatch):
    calls: list[str] = []

    def counting(url: str):
        calls.append(url)
        return Protego.parse(RULES)

    monkeypatch.setattr(robots, "_fetch_rules", counting)
    robots.clear_cache()
    robots.check("https://example.com/a", "respect")
    robots.check("https://example.com/b", "respect")
    assert len(calls) == 1
