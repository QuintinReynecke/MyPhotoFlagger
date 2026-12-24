"""The advisor proposes places to look; the local matcher still decides."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import discovery
import planner

REPLY = {
    "sites": [
        {"label": "Hilltop Primary gallery", "url": "https://hilltop.example/gallery"},
        {"label": "Edina FC photos", "url": "https://edinaclub.example/photos"},
    ],
    "queries": ["Hilltop Primary sports day", "Edina FC team photo"],
}


class _Model:
    """A stand-in for a local model: answers one POST with a canned body."""

    def __init__(self, body, status=200, tags=None):
        self.body = body
        self.status = status
        self.tags = (
            tags if tags is not None else {"models": [{"name": "llama3.1:latest"}]}
        )
        self.requests: list[dict] = []
        model = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self, body):
                payload = json.dumps(body).encode()
                self.send_response(model.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length).decode() if length else "{}"
                model.requests.append({"path": self.path, "body": json.loads(raw)})
                self._answer(model.body)

            def do_GET(self):
                model.requests.append({"path": self.path, "body": None})
                self._answer(model.tags)

            def log_message(self, *_args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_exc):
        self.server.shutdown()
        self.server.server_close()


def _settings(url: str, **extra):
    return {
        "advisor_enabled": True,
        "advisor_url": url,
        "advisor_model": "llama3.1",
        "advisor_max_targets": 12,
        "advisor_timeout_seconds": 10,
        **extra,
    }


def _auto_settings(url: str, **extra):
    """No model name typed: the scan has to find whatever is installed."""
    return _settings(url, advisor_model="", **extra)


def test_no_advisor_configured_means_no_request_and_a_plain_note(monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("no model should be contacted")

    monkeypatch.setattr(planner, "_post", forbidden)
    plan = planner.plan_for("Hilltop Primary", {"advisor_enabled": False})

    assert plan.status == "off"
    assert plan.sites == [] and plan.queries == []
    assert "saved sites" in plan.note


def test_an_ollama_reply_becomes_scan_targets():
    with _Model({"message": {"content": json.dumps(REPLY)}}) as model:
        plan = planner.plan_for("Hilltop Primary", _settings(model.url))

    assert plan.status == "ok"
    assert [site["url"] for site in plan.sites] == [
        "https://hilltop.example/gallery",
        "https://edinaclub.example/photos",
    ]
    assert plan.sites[0]["label"] == "Hilltop Primary gallery"
    assert plan.queries == ["Hilltop Primary sports day", "Edina FC team photo"]
    assert model.requests[0]["path"] == "/api/chat"
    assert model.requests[0]["body"]["model"] == "llama3.1"
    # The prompt carries the parent's words and nothing else.
    prompt = model.requests[0]["body"]["messages"][0]["content"]
    assert "Hilltop Primary" in prompt and "photo" in prompt.lower()


def test_an_openai_compatible_endpoint_is_understood():
    body = {"choices": [{"message": {"content": json.dumps(REPLY)}}]}
    with _Model(body) as model:
        plan = planner.plan_for("Hilltop Primary", _settings(f"{model.url}/v1"))

    assert plan.status == "ok"
    assert len(plan.sites) == 2
    assert model.requests[0]["path"] == "/v1/chat/completions"


def test_a_fenced_reply_is_still_read():
    fenced = {"message": {"content": "```json\n" + json.dumps(REPLY) + "\n```"}}
    with _Model(fenced) as model:
        plan = planner.plan_for("Hilltop Primary", _settings(model.url))
    assert plan.status == "ok" and len(plan.sites) == 2


def test_private_and_invented_addresses_are_refused():
    reply = {
        "sites": [
            {"label": "router", "url": "http://192.168.1.1/admin"},
            {"label": "local", "url": "http://localhost:8000/"},
            {"label": "file", "url": "file:///etc/passwd"},
            {"label": "real", "url": "https://school.example/gallery"},
        ],
        "queries": [],
    }
    plan = planner.parse_reply(json.dumps(reply))

    assert [site["url"] for site in plan.sites] == ["https://school.example/gallery"]


def test_garbage_reply_is_reported_not_crashed():
    with _Model({"message": {"content": "I could not think of any places."}}) as model:
        plan = planner.plan_for("Hilltop Primary", _settings(model.url))

    assert plan.status == "empty"
    assert plan.sites == []
    assert "no list" in plan.note.lower()


def test_a_missing_model_is_a_quiet_skip_not_a_failure():
    """Out of the box there may be no model installed; a scan must still run."""
    plan = planner.plan_for("Hilltop Primary", _settings("http://127.0.0.1:1"))
    assert plan.status == "off"
    assert "saved sites" in plan.note


def test_the_installed_model_is_used_without_typing_a_name():
    with _Model({"message": {"content": json.dumps(REPLY)}}) as model:
        plan = planner.plan_for("Hilltop Primary", _auto_settings(model.url))

    assert plan.status == "ok"
    assert plan.model == "llama3.1:latest"
    paths = [request["path"] for request in model.requests]
    assert "/api/tags" in paths and "/api/chat" in paths
    chat = next(r for r in model.requests if r["path"] == "/api/chat")
    assert chat["body"]["model"] == "llama3.1:latest"


def test_an_openai_compatible_model_list_is_understood():
    tags = {"data": [{"id": "qwen2.5:7b"}, {"id": "other"}]}
    with _Model(
        {"choices": [{"message": {"content": json.dumps(REPLY)}}]}, tags=tags
    ) as model:
        plan = planner.plan_for("Hilltop Primary", _auto_settings(f"{model.url}/v1"))

    assert plan.status == "ok" and plan.model == "qwen2.5:7b"


def test_advisor_status_says_whether_a_model_is_answering():
    with _Model({"message": {"content": json.dumps(REPLY)}}) as model:
        state = planner.advisor_status(_auto_settings(model.url))
    assert state["available"] is True
    assert state["model"] == "llama3.1:latest"

    quiet = planner.advisor_status(_auto_settings("http://127.0.0.1:1"))
    assert quiet["available"] is False and quiet["model"] == ""


def test_the_scan_targets_come_from_the_advisor_plus_the_saved_sites(monkeypatch):
    """The list is built per scan, and its pages are labelled the advisor's way."""
    manager = discovery.DiscoveryManager()
    plan = planner.Plan(
        sites=[
            {
                "label": "Hilltop Primary gallery",
                "url": "https://hilltop.example/gallery",
            },
            {"label": "Edina FC photos", "url": "https://edinaclub.example/photos"},
        ],
        queries=["Hilltop Primary sports day"],
        status="ok",
        note="2 place(s) suggested.",
    )
    monkeypatch.setattr(planner, "plan_for", lambda *_args, **_kwargs: plan)

    run, queries = manager._advisor_run({"advisor_enabled": True}, "Hilltop Primary")

    assert queries == ["Hilltop Primary sports day"]
    assert run is not None and run.key == "advisor" and run.status == "ok"
    entries = manager._entries([run], {"discovery_max_pages": 10})
    labels = {entry["url"]: entry["label"] for entry in entries}
    assert labels["https://hilltop.example/gallery"] == "Hilltop Primary gallery"
    assert labels["https://edinaclub.example/photos"] == "Edina FC photos"


def test_a_scan_without_an_advisor_keeps_its_saved_targets(monkeypatch):
    manager = discovery.DiscoveryManager()
    run, queries = manager._advisor_run({"advisor_enabled": False}, "Hilltop Primary")
    assert run is None and queries == []
