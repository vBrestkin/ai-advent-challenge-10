"""Persist recent request traces and durable aggregate monitoring counters."""

import asyncio
from collections import defaultdict
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, closing, contextmanager
from dataclasses import asdict
from datetime import UTC, datetime
import json
import logging
from math import ceil
from pathlib import Path
import sqlite3
from threading import Lock
from time import time
from typing import Callable

from starlette.concurrency import run_in_threadpool

from .monitoring_events import MICROS, Observation, Pricing, RequestKind, Scope, ScopeFilter, elapsed_ms
from .monitoring_metrics import measurements, prometheus


RETENTION_MINUTES = 7 * 24 * 60
TOP_LIMIT = 5
TIMELINE_LIMIT = 10
_POLICY_STATUSES = {"quota", "budget"}
_NON_ERROR_STATUSES = _POLICY_STATUSES | {"ok"}
_SCHEMA = """
CREATE TABLE IF NOT EXISTS request_events (
    request_id TEXT PRIMARY KEY,
    occurred_at REAL NOT NULL,
    scope TEXT NOT NULL,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    duration_ms INTEGER NOT NULL,
    attempts_json TEXT NOT NULL,
    tools_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS request_events_time ON request_events (occurred_at);
CREATE TABLE IF NOT EXISTS metrics (
    family TEXT NOT NULL,
    metric TEXT NOT NULL,
    labels_json TEXT NOT NULL,
    value INTEGER NOT NULL,
    PRIMARY KEY (metric, labels_json)
);
"""


def _stamp(value: float) -> str:
    return datetime.fromtimestamp(value, UTC).isoformat(timespec="milliseconds")


def _p95(values: list[int]) -> int | None:
    return sorted(values)[ceil(len(values) * .95) - 1] if values else None


def _costs(attempts: list[dict]) -> dict[str, float | None]:
    priced = any(attempt["billed_cost_micros"] is not None
                 or attempt["estimated_cost_micros"] is not None for attempt in attempts)
    billed = sum(attempt["billed_cost_micros"] or 0 for attempt in attempts)
    estimated = sum(attempt["estimated_cost_micros"] or 0 for attempt in attempts)
    return {"cost_rub": (billed + estimated) / MICROS if priced else None,
            "billed_cost_rub": billed / MICROS, "estimated_cost_rub": estimated / MICROS}


def _model_summary(attempts: list[dict]) -> dict:
    costs = _costs(attempts)
    costs["cost_rub"] = costs["cost_rub"] or 0
    return {
        "calls": len(attempts),
        "errors": sum(attempt["status"] != "ok" for attempt in attempts),
        "retries": sum(attempt["retry"] for attempt in attempts),
        "prompt_tokens": sum(attempt["prompt_tokens"] or 0 for attempt in attempts),
        "completion_tokens": sum(attempt["completion_tokens"] or 0 for attempt in attempts),
        "unpriced_calls": sum(attempt["billed_cost_micros"] is None
                             and attempt["estimated_cost_micros"] is None for attempt in attempts),
        **costs,
    }


def _tool_summary(tools: dict[str, list[dict]]) -> list[dict]:
    return [
        {"name": name, "calls": len(items), "errors": sum(item["status"] == "error" for item in items),
         "pending": sum(item["status"] == "pending" for item in items),
         "p95_ms": _p95([item["duration_ms"] for item in items])}
        for name, items in sorted(tools.items())
    ]


def _request_details(row: sqlite3.Row, calls: list[dict]) -> dict:
    return {
        "request_id": row["request_id"], "occurred_at": _stamp(row["occurred_at"]),
        "scope": row["scope"], "kind": row["kind"], "status": row["status"],
        "duration_ms": row["duration_ms"],
        **_costs(calls),
    }


def _attempt_details(attempt: dict) -> dict:
    return {
        **{name: attempt[name] for name in
           ("model", "provider", "round", "status", "duration_ms", "retry", "prompt_tokens", "completion_tokens")},
        **_costs([attempt]),
    }


def _summarize(rows: list[sqlite3.Row], start: float, end: float, minutes: int, scope: ScopeFilter) -> dict:
    details = []
    timeline = []
    attempts = []
    tools_by_name = defaultdict(list)
    for index, row in enumerate(rows):
        calls = json.loads(row["attempts_json"])
        tools = json.loads(row["tools_json"])
        detail = _request_details(row, calls)
        details.append(detail)
        if index < TIMELINE_LIMIT:
            timeline.append({**detail, "tools": tools, "model_attempts": [_attempt_details(call) for call in calls]})
        attempts.extend(calls)
        for tool in tools:
            tools_by_name[tool["name"]].append(tool)
    errors = sum(item["status"] not in _NON_ERROR_STATUSES for item in details)
    limited = sum(item["status"] in _POLICY_STATUSES for item in details)
    monitored = len(details) - limited
    priced = [item for item in details if item["cost_rub"] is not None]
    return {
        "minutes": minutes, "scope": scope, "window_start": _stamp(start), "window_end": _stamp(end),
        "requests": {"count": len(details), "monitored": monitored, "errors": errors, "limited": limited,
                     "error_rate": errors / monitored if monitored else 0, "p95_ms": _p95([item["duration_ms"] for item in details])},
        "model": _model_summary(attempts),
        "tools": _tool_summary(tools_by_name),
        "expensive": sorted(priced, key=lambda item: item["cost_rub"], reverse=True)[:TOP_LIMIT],
        "slow": sorted(details, key=lambda item: item["duration_ms"], reverse=True)[:TOP_LIMIT],
        "timeline": timeline,
    }


class Monitoring:
    def __init__(self, directory: Path, pricing: Pricing | None):
        self.path = directory / "monitoring.sqlite3"
        self.pricing = pricing
        self._initialized = False
        self._initialization_lock = Lock()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with closing(sqlite3.connect(self.path, timeout=2)) as db:
            db.row_factory = sqlite3.Row
            with self._initialization_lock:
                if not self._initialized:
                    db.execute("PRAGMA journal_mode=WAL")
                    db.executescript(_SCHEMA)
                    self._initialized = True
            with db:
                yield db

    @asynccontextmanager
    async def observe(self, kind: RequestKind, log: Callable[[str, str], None], *, scope: Scope = "production",
                      error_category: Callable[[Exception], str] | None = None) -> AsyncIterator[Observation]:
        observation = Observation(scope, kind, self.pricing)
        try:
            yield observation
        except asyncio.CancelledError:
            observation.status = "interrupted"
            raise
        except Exception as error:
            observation.status = error_category(error) if error_category else "internal_error"
            raise
        finally:
            duration_ms = elapsed_ms(observation.started)
            try:
                await run_in_threadpool(self.save, observation, duration_ms)
            except (sqlite3.Error, OSError):
                try:
                    log("monitoring.write_failed", f"scope={scope} kind={kind}")
                except OSError:
                    logging.getLogger(__name__).warning("Monitoring record unavailable scope=%s kind=%s", scope, kind)

    def save(self, event: Observation, duration_ms: int) -> None:
        now = time()
        with self.connect() as db:
            db.execute(
                "INSERT INTO request_events VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (event.request_id, now, event.scope, event.kind, event.status, duration_ms,
                 json.dumps([asdict(attempt) for attempt in event.model_attempts]),
                 json.dumps([asdict(tool) for tool in event.tools])),
            )
            db.executemany(
                """INSERT INTO metrics VALUES (?, ?, ?, ?)
                   ON CONFLICT(metric, labels_json) DO UPDATE SET value = value + excluded.value""",
                measurements(event, duration_ms),
            )
            db.execute("DELETE FROM request_events WHERE occurred_at < ?", (now - RETENTION_MINUTES * 60,))

    def summary(self, minutes: int, scope: ScopeFilter) -> dict:
        end = time()
        start = end - minutes * 60
        with self.connect() as db:
            rows = db.execute(
                """SELECT * FROM request_events WHERE occurred_at BETWEEN ? AND ?
                   AND (? = 'all' OR scope = ?) ORDER BY occurred_at DESC""",
                (start, end, scope, scope),
            ).fetchall()
        return _summarize(rows, start, end, minutes, scope)

    def metrics(self) -> str:
        with self.connect() as db:
            rows = db.execute("SELECT family, metric, labels_json, value FROM metrics")
            return prometheus(rows)
