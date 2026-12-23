"""The local scheduler: due jobs, busy scans, and honest state."""

from __future__ import annotations

import database
from scheduler import Scheduler


def _scheduler(scans=None, discovery=None, busy=False):
    calls: list[str] = []

    def run_scans():
        calls.append("scan")
        return scans or {"status": "started", "message": "scan started"}

    def run_discovery():
        calls.append("discovery")
        return discovery or {"status": "ok", "message": "2 queued"}

    scheduler = Scheduler(
        run_scans=run_scans,
        run_discovery=run_discovery,
        is_busy=lambda: busy,
        tick_seconds=3600,
    )
    return scheduler, calls


def test_disabled_scheduler_does_nothing():
    scheduler, calls = _scheduler()
    result = scheduler.run_once()
    assert result["ran"] is False
    assert "switched off" in result["reason"]
    assert calls == []


def test_forced_run_runs_both_jobs_and_records_state():
    database.update_settings({"scheduler_enabled": False})
    scheduler, calls = _scheduler()
    result = scheduler.run_once(force=True)
    assert result["ran"] is True
    assert calls == ["scan", "discovery"]
    state = database.scheduler_state()
    assert state["watchlist"]["last_status"] == "started"
    assert state["text_pivot"]["runs"] == 1


def test_a_running_scan_blocks_the_scheduler():
    scheduler, calls = _scheduler(busy=True)
    result = scheduler.run_once(force=True)
    assert result["ran"] is False
    assert "already running" in result["reason"]
    assert calls == []


def test_enabled_scheduler_runs_when_due_then_waits():
    database.update_settings(
        {"scheduler_enabled": True, "scheduler_interval_minutes": 360}
    )
    scheduler, calls = _scheduler()
    first = scheduler.run_once()
    assert first["ran"] is True
    second = scheduler.run_once()
    assert second["ran"] is False
    assert calls == ["scan", "discovery"]


def test_job_errors_are_recorded_not_raised():
    def broken():
        raise RuntimeError("browser died")

    scheduler = Scheduler(
        run_scans=broken,
        run_discovery=lambda: {"status": "ok"},
        is_busy=lambda: False,
        tick_seconds=3600,
    )
    result = scheduler.run_once(force=True)
    assert result["ran"] is True
    assert result["jobs"][0]["status"] == "error"
    assert "browser died" in database.scheduler_state()["watchlist"]["last_message"]


def test_status_endpoint_reports_state(client):
    database.update_settings(
        {
            "scheduler_enabled": True,
            "scheduler_interval_minutes": 120,
            "text_pivot_keywords": "Little Sprouts",
        }
    )
    response = client.get("/api/scheduler")
    assert response.status_code == 200
    body = response.json()
    assert body["enabled"] is True
    assert body["interval_minutes"] == 120
    assert body["keywords"] == "Little Sprouts"
    assert set(body["jobs"]) == {"watchlist", "text_pivot"}
