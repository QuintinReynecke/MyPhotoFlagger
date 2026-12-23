"""A small local scheduler for recurring scans and text-pivot searches.

The parent should not have to remember to press a button for monitoring to
happen. This loop wakes once a minute, checks whether a job is due, and runs it
in the background thread it already owns. State lives in SQLite, so a restart
resumes the schedule instead of starting over.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

import database

logger = logging.getLogger("kidguard.scheduler")

WATCHLIST_KEY = "watchlist"
TEXT_PIVOT_KEY = "text_pivot"


class Scheduler:
    def __init__(
        self,
        *,
        run_scans: Callable[[], dict[str, Any]],
        run_discovery: Callable[[], dict[str, Any]],
        is_busy: Callable[[], bool],
        tick_seconds: float = 30.0,
    ) -> None:
        self.run_scans = run_scans
        self.run_discovery = run_discovery
        self.is_busy = is_busy
        self.tick_seconds = tick_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._running_job = ""
        self._lock = threading.Lock()

    # -- lifecycle ------------------------------------------------------- #
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="kidguard-scheduler", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _loop(self) -> None:
        while not self._stop.wait(self.tick_seconds):
            try:
                self.run_once()
            except Exception as exc:  # pragma: no cover - defensive
                logger.warning("Scheduler tick failed: %s", exc)

    # -- one pass -------------------------------------------------------- #
    def run_once(self, *, force: bool = False) -> dict[str, Any]:
        settings = database.get_settings()
        if not force and not settings.get("scheduler_enabled"):
            return {"ran": False, "reason": "The scheduler is switched off."}
        if self.is_busy():
            return {"ran": False, "reason": "A scan is already running."}
        with self._lock:
            if self._running_job:
                return {"ran": False, "reason": "A scheduled job is already running."}

        interval = int(settings.get("scheduler_interval_minutes", 360))
        results: list[dict[str, Any]] = []
        for key in (WATCHLIST_KEY, TEXT_PIVOT_KEY):
            if not force and not database.due_scheduled_key(key, interval):
                continue
            with self._lock:
                self._running_job = key
            try:
                if key == WATCHLIST_KEY:
                    outcome = self.run_scans()
                else:
                    outcome = self.run_discovery()
                status = str(outcome.get("status") or "ok")
                database.record_scheduler_run(
                    key, status=status, message=str(outcome.get("message") or "")
                )
                results.append({"job": key, "status": status, **outcome})
            except Exception as exc:
                database.record_scheduler_run(
                    key, status="error", message=f"{type(exc).__name__}: {exc}"
                )
                results.append({"job": key, "status": "error", "message": str(exc)})
            finally:
                with self._lock:
                    self._running_job = ""
        return {"ran": bool(results), "jobs": results}

    def status(self) -> dict[str, Any]:
        settings = database.get_settings()
        state = database.scheduler_state()
        return {
            "enabled": bool(settings.get("scheduler_enabled")),
            "interval_minutes": int(settings.get("scheduler_interval_minutes", 360)),
            "keywords": str(settings.get("text_pivot_keywords") or ""),
            "running_job": self._running_job,
            "thread_alive": bool(self._thread and self._thread.is_alive()),
            "jobs": {
                key: {
                    "last_run_at": state.get(key, {}).get("last_run_at"),
                    "last_status": state.get(key, {}).get("last_status", ""),
                    "last_message": state.get(key, {}).get("last_message", ""),
                    "runs": state.get(key, {}).get("runs", 0),
                }
                for key in (WATCHLIST_KEY, TEXT_PIVOT_KEY)
            },
        }
