"""Text-only discovery: the words leave, the photo does not."""

from __future__ import annotations

import database
import text_pivot

RESULT_HTML = """
<div class="results">
  <a rel="nofollow" class="result__a"
     href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fschool.example%2Fsports-day&amp;rut=abc">
     Sports <b>day</b> photos
  </a>
  <a rel="nofollow" class="result__a" href="https://club.example/gallery">
     Club gallery
  </a>
</div>
"""


class _Response:
    def __init__(self, text="", payload=None, status=200):
        self.text = text
        self._payload = payload or {}
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._payload


def test_queries_are_split_on_commas_and_newlines():
    assert text_pivot.queries_for("Little Sprouts, sports day\nclub tag") == [
        "Little Sprouts",
        "sports day",
        "club tag",
    ]
    assert text_pivot.queries_for("") == []


def test_duckduckgo_redirect_links_are_unwrapped():
    url = text_pivot._unwrap_ddg(
        "//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.test%2Fa%3Fb%3D1"
    )
    assert url == "https://example.test/a?b=1"


def test_duckduckgo_results_are_parsed(monkeypatch):
    monkeypatch.setattr(text_pivot, "_pace", lambda: None)
    monkeypatch.setattr(
        text_pivot, "_get", lambda url, params=None: _Response(RESULT_HTML)
    )

    results = text_pivot.search_duckduckgo("sports day", limit=10)

    assert [item["url"] for item in results] == [
        "https://school.example/sports-day",
        "https://club.example/gallery",
    ]
    assert results[0]["title"] == "Sports day photos"


def test_duckduckgo_bot_check_is_reported_not_silently_empty(monkeypatch):
    """A 202 challenge page parses to zero links — that is a refusal, not 'no results'."""
    monkeypatch.setattr(text_pivot, "_pace", lambda: None)
    monkeypatch.setattr(
        text_pivot,
        "_get",
        lambda url, params=None: _Response(
            '<html><body><form id="challenge-form">anomaly</form></body></html>',
            status=202,
        ),
    )

    try:
        text_pivot.search_duckduckgo("sports day", limit=10)
    except text_pivot.SearchRefused as exc:
        assert "bot check" in str(exc)
    else:  # pragma: no cover - the assertion below is the point
        raise AssertionError("a refused search must not look like an empty one")


def test_duckduckgo_empty_page_without_challenge_is_just_no_results(monkeypatch):
    monkeypatch.setattr(text_pivot, "_pace", lambda: None)
    monkeypatch.setattr(
        text_pivot,
        "_get",
        lambda url, params=None: _Response("<html><body>No results.</body></html>"),
    )

    assert text_pivot.search_duckduckgo("sports day", limit=10) == []


def test_searxng_json_results_are_parsed(monkeypatch):
    monkeypatch.setattr(text_pivot, "_pace", lambda: None)
    monkeypatch.setattr(
        text_pivot,
        "_get",
        lambda url, params=None: _Response(
            payload={
                "results": [
                    {"url": "https://a.example/one", "title": "One"},
                    {"url": "javascript:void(0)", "title": "junk"},
                    {"url": "https://b.example/two", "title": "Two"},
                ]
            }
        ),
    )
    results = text_pivot.search_searxng("q", base_url="http://127.0.0.1:8080")
    assert [item["url"] for item in results] == [
        "https://a.example/one",
        "https://b.example/two",
    ]


def test_discover_prefers_the_local_searxng_instance(monkeypatch):
    settings = {"text_pivot_engines": "searxng", "searxng_url": "http://127.0.0.1:8080"}
    calls: list[str] = []

    def fake_searx(query, *, base_url, limit=20):
        calls.append(query)
        return [{"url": "https://a.example/one", "title": "Sports day photos"}]

    monkeypatch.setattr(text_pivot, "search_searxng", fake_searx)
    report = text_pivot.discover("sports day", settings=settings)
    assert calls == ["sports day"]
    assert report["results"][0]["engine"] == "searxng"
    assert report["errors"] == []


def test_a_refused_engine_falls_through_to_the_next_one(monkeypatch):
    """DuckDuckGo's bot check must not end the search while another engine is on."""

    def refused(*_args, **_kwargs):
        raise text_pivot.SearchRefused("bot check")

    def bing(query, *, limit=20):
        return [{"url": "https://school.example/sports-day", "title": "Sports day"}]

    monkeypatch.setattr(text_pivot, "search_duckduckgo", refused)
    monkeypatch.setattr(text_pivot, "search_bing", bing)
    report = text_pivot.discover(
        "sports day", settings={"text_pivot_engines": "duckduckgo,bing"}
    )

    assert [item["url"] for item in report["results"]] == [
        "https://school.example/sports-day"
    ]
    assert report["engine"] == "bing"
    assert any("bot check" in error for error in report["errors"])


def test_every_configured_engine_is_asked_and_the_pages_are_merged(monkeypatch):
    """Two engines see different sites; stopping at the first would miss half."""

    def duck(query, *, limit=20):
        return [
            {"url": "https://school.example/sports-day", "title": "Sports day"},
            {"url": "https://both.example/shared", "title": "Sports day"},
        ]

    def bing(query, *, limit=20):
        return [
            {"url": "https://both.example/shared", "title": "Sports day"},
            {"url": "https://club.example/sports-day", "title": "Sports day"},
        ]

    monkeypatch.setattr(text_pivot, "search_duckduckgo", duck)
    monkeypatch.setattr(text_pivot, "search_bing", bing)
    report = text_pivot.discover(
        "sports day", settings={"text_pivot_engines": "duckduckgo,bing"}
    )

    urls = [item["url"] for item in report["results"]]
    assert urls == [
        "https://school.example/sports-day",
        "https://both.example/shared",
        "https://club.example/sports-day",
    ]
    assert report["engine"] == "duckduckgo,bing"
    assert {item["key"]: item["results"] for item in report["per_engine"]} == {
        "duckduckgo": 2,
        "bing": 2,
    }


def test_a_refused_engine_does_not_stop_the_others(monkeypatch):
    """The bot check must cost that engine's pages, not the whole search."""

    def refused(*_args, **_kwargs):
        raise text_pivot.SearchRefused("bot check")

    def bing(query, *, limit=20):
        return [{"url": "https://club.example/sports-day", "title": "Sports day"}]

    monkeypatch.setattr(text_pivot, "search_duckduckgo", refused)
    monkeypatch.setattr(text_pivot, "search_bing", bing)
    report = text_pivot.discover(
        "sports day", settings={"text_pivot_engines": "duckduckgo,bing"}
    )

    assert [item["url"] for item in report["results"]] == [
        "https://club.example/sports-day"
    ]
    statuses = {item["key"]: item["status"] for item in report["per_engine"]}
    assert statuses == {"duckduckgo": "refused", "bing": "ok"}


def test_an_ignored_site_operator_still_yields_the_platform_pages(monkeypatch):
    """Bing drops `site:`; the words are asked again and only that host is kept."""

    asked: list[str] = []

    def bing(query, *, limit=20):
        asked.append(query)
        if "site:" in query:
            return [{"url": "https://news.example/lincoln", "title": "Sports day"}]
        return [
            {"url": "https://m.facebook.com/school/posts/1", "title": "Sports day"},
            {"url": "https://news.example/lincoln", "title": "Sports day"},
        ]

    monkeypatch.setattr(text_pivot, "search_bing", bing)
    report = text_pivot.discover(
        "sports day site:facebook.com", settings={"text_pivot_engines": "bing"}
    )

    assert asked == ["sports day site:facebook.com", "sports day"]
    assert [item["url"] for item in report["results"]] == [
        "https://m.facebook.com/school/posts/1"
    ]


def test_a_honoured_site_operator_costs_only_one_search(monkeypatch):
    asked: list[str] = []

    def bing(query, *, limit=20):
        asked.append(query)
        return [{"url": "https://www.facebook.com/school", "title": "Sports day"}]

    monkeypatch.setattr(text_pivot, "search_bing", bing)
    report = text_pivot.discover(
        "sports day site:facebook.com", settings={"text_pivot_engines": "bing"}
    )

    assert asked == ["sports day site:facebook.com"]
    assert [item["url"] for item in report["results"]] == [
        "https://www.facebook.com/school"
    ]


def test_pages_from_other_sites_never_answer_a_platform_query(monkeypatch):
    def bing(query, *, limit=20):
        return [{"url": "https://news.example/lincoln", "title": "Sports day"}]

    monkeypatch.setattr(text_pivot, "search_bing", bing)
    report = text_pivot.discover(
        "sports day site:instagram.com", settings={"text_pivot_engines": "bing"}
    )

    assert report["results"] == []


def test_an_engine_that_ignores_the_words_is_not_used(monkeypatch):
    """Bing answered 'Abraham Lincoln 1860 photograph' with pages about 'Abraham'."""

    def degraded(query, *, limit=20):
        return [
            {"url": "https://en.wikipedia.org/wiki/Abraham", "title": "Abraham"},
            {"url": "https://britannica.example/abraham", "title": "Abraham"},
        ]

    monkeypatch.setattr(text_pivot, "search_bing", degraded)
    report = text_pivot.discover(
        "Abraham Lincoln 1860 photograph", settings={"text_pivot_engines": "bing"}
    )

    assert report["results"] == []
    assert any("not about the words" in error for error in report["errors"])


def test_bing_redirect_links_are_unwrapped():
    href = (
        "https://www.bing.com/ck/a?!&amp;&amp;p=abc&amp;u=a1"
        "aHR0cHM6Ly9zY2hvb2wuZXhhbXBsZS9nYWxsZXJ5&amp;ntb=1"
    )
    assert text_pivot._unwrap_bing(href) == "https://school.example/gallery"


def test_relevance_guard_keeps_matching_results():
    results = [{"url": "https://school.example/x", "title": "Sports day 2026 photos"}]
    assert text_pivot.results_are_relevant("sports day", results)
    assert text_pivot.results_are_relevant("sports day site:facebook.com", results)
    assert not text_pivot.results_are_relevant(
        "sports day", [{"url": "https://x.example", "title": "Unrelated"}]
    )


def test_discover_reports_search_errors_instead_of_raising(monkeypatch):
    settings = {"text_pivot_engines": "duckduckgo"}

    def boom(*_args, **_kwargs):
        raise RuntimeError("blocked")

    monkeypatch.setattr(text_pivot, "search_duckduckgo", boom)
    report = text_pivot.discover("sports day", settings=settings)
    assert report["results"] == []
    assert report["errors"] and "blocked" in report["errors"][0]


def test_discovered_pages_are_queued_once(monkeypatch):
    results = [
        {"url": "https://a.example/one", "title": "One", "query": "sports day"},
        {"url": "https://a.example/one", "title": "One again", "query": "sports day"},
        {"url": "https://b.example/two", "title": "", "query": "sports day"},
    ]
    added = text_pivot.queue_results(results)
    assert len(added) == 2
    stored = database.list_watchlist()
    assert {entry["url"] for entry in stored} == {
        "https://a.example/one",
        "https://b.example/two",
    }
    assert all("text pivot" in entry["discovered_via"] for entry in stored)

    assert text_pivot.queue_results(results) == []


def test_run_without_keywords_searches_nothing(monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("no search should run")

    monkeypatch.setattr(text_pivot, "search_duckduckgo", forbidden)
    report = text_pivot.run("", settings={"text_pivot_engines": "duckduckgo"})
    assert report["queries"] == []
    assert report["queued"] == 0
    assert "No keywords" in report["errors"][0]


def test_api_lists_engines_and_refuses_empty_keywords(client):
    status = client.get("/api/text-pivot")
    assert status.status_code == 200
    keys = {engine["key"] for engine in status.json()["engines"]}
    assert keys == {"duckduckgo", "bing", "searxng"}
    assert "never uploaded" in status.json()["privacy"]

    refused = client.post("/api/text-pivot", json={"keywords": "  "})
    assert refused.status_code == 400


def test_api_runs_a_text_pivot_and_queues_results(client, monkeypatch):
    monkeypatch.setattr(
        text_pivot,
        "search_duckduckgo",
        lambda query, limit=20: [
            {
                "url": "https://school.example/sports-day",
                "title": "Little Sprouts Sports Day",
            }
        ],
    )
    response = client.post(
        "/api/text-pivot", json={"keywords": "Little Sprouts sports day"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["queued"] == 1
    assert database.list_watchlist()[0]["url"] == "https://school.example/sports-day"
