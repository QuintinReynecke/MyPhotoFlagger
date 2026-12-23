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
        return [{"url": "https://a.example/one", "title": "One"}]

    monkeypatch.setattr(text_pivot, "search_searxng", fake_searx)
    report = text_pivot.discover("sports day", settings=settings)
    assert calls == ["sports day"]
    assert report["results"][0]["engine"] == "searxng"
    assert report["errors"] == []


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
    assert keys == {"duckduckgo", "searxng"}
    assert "never uploaded" in status.json()["privacy"]

    refused = client.post("/api/text-pivot", json={"keywords": "  "})
    assert refused.status_code == 400


def test_api_runs_a_text_pivot_and_queues_results(client, monkeypatch):
    monkeypatch.setattr(
        text_pivot,
        "search_duckduckgo",
        lambda query, limit=20: [
            {"url": "https://school.example/sports-day", "title": "Sports day"}
        ],
    )
    response = client.post(
        "/api/text-pivot", json={"keywords": "Little Sprouts sports day"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["queued"] == 1
    assert database.list_watchlist()[0]["url"] == "https://school.example/sports-day"
