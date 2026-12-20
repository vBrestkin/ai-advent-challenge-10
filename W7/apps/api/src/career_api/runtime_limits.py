"""Admission, queueing and conservative accounting for model requests."""

import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, closing, contextmanager
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from math import ceil
import os
from pathlib import Path
import sqlite3
from time import perf_counter, time

from .monitoring_events import MICROS, ModelAttempt, Observation, elapsed_ms, parse_money


DAY_SECONDS = 86_400
_SCHEMA = """
CREATE TABLE IF NOT EXISTS visitor_quota (
    scope TEXT NOT NULL,
    visitor TEXT NOT NULL,
    expires_at REAL NOT NULL,
    admitted INTEGER NOT NULL,
    PRIMARY KEY (scope, visitor)
);
CREATE INDEX IF NOT EXISTS visitor_quota_expiry ON visitor_quota (expires_at);
CREATE TABLE IF NOT EXISTS daily_spend (
    day INTEGER PRIMARY KEY,
    micros INTEGER NOT NULL
);
"""


class RuntimeRejected(Exception):
    def __init__(self, kind: str, message: str, retry_after: int | None = None):
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.retry_after = retry_after


def _budget_amount(name: str, default: str) -> Decimal:
    value = parse_money(os.getenv(name, default))
    if value is None or value == 0:
        raise ValueError(f"{name} должен содержать положительную сумму в рублях.")
    return value


@dataclass(frozen=True)
class RuntimeConfig:
    request_limit: int = 20
    request_window_seconds: int = 60
    concurrent_requests: int = 2
    queue_size: int = 4
    queue_wait_seconds: float = 3.0
    daily_budget_rub: Decimal = Decimal("10")
    max_charge_rub: Decimal = Decimal("0.10")

    def __post_init__(self) -> None:
        if not (1 <= self.request_limit <= 10_000 and 1 <= self.request_window_seconds <= DAY_SECONDS):
            raise ValueError("Лимит запросов и длительность его окна вне допустимого диапазона.")
        if not (1 <= self.concurrent_requests <= 100 and 0 <= self.queue_size <= 1_000
                and 0 < self.queue_wait_seconds <= 60):
            raise ValueError("Настройки очереди вне допустимого диапазона.")
        if not (self.daily_budget_rub.is_finite() and self.max_charge_rub.is_finite()
                and 0 < self.max_charge_rub <= self.daily_budget_rub <= 1_000_000):
            raise ValueError("Лимит одной попытки должен быть положительным и укладываться в дневной бюджет.")

    @classmethod
    def from_env(cls) -> "RuntimeConfig | None":
        if os.getenv("AI_RUNTIME_ENABLED", "").strip() != "1":
            return None
        return cls(
            request_limit=int(os.getenv("AI_RUNTIME_REQUEST_LIMIT", "20")),
            request_window_seconds=int(os.getenv("AI_RUNTIME_REQUEST_WINDOW_SECONDS", "60")),
            concurrent_requests=int(os.getenv("AI_RUNTIME_CONCURRENT_REQUESTS", "2")),
            queue_size=int(os.getenv("AI_RUNTIME_QUEUE_SIZE", "4")),
            queue_wait_seconds=float(os.getenv("AI_RUNTIME_QUEUE_WAIT_SECONDS", "3")),
            daily_budget_rub=_budget_amount("AI_RUNTIME_DAILY_BUDGET_RUB", "10"),
            max_charge_rub=_budget_amount("AI_RUNTIME_MAX_CHARGE_RUB", "0.10"),
        )


class RuntimeLimits:
    def __init__(self, config: RuntimeConfig, state_dir: Path):
        self.config = config
        self.path = state_dir / "ai-runtime.sqlite3"
        state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        with closing(sqlite3.connect(self.path, timeout=2)) as db:
            db.executescript(_SCHEMA)
        self._running = asyncio.Semaphore(config.concurrent_requests)
        self._waiting = 0
        self._budget_micros = int(config.daily_budget_rub * MICROS)
        self._bound_micros = ceil(config.max_charge_rub * MICROS)

    @property
    def max_charge_rub(self) -> float:
        return float(self.config.max_charge_rub)

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def check_request(self, scope: str, visitor: str) -> None:
        """Count admissions in a per-visitor window anchored to the first request."""
        identity = sha256(visitor.encode()).hexdigest()
        with self._write() as db:
            now = time()
            db.execute("DELETE FROM visitor_quota WHERE expires_at <= ?", (now,))
            existing = db.execute(
                "SELECT admitted, expires_at FROM visitor_quota WHERE scope = ? AND visitor = ?",
                (scope, identity),
            ).fetchone()
            if existing and existing[0] >= self.config.request_limit:
                raise RuntimeRejected("quota", "Достигнут лимит запросов. Попробуй чуть позже.",
                                      ceil(existing[1] - now))
            db.execute(
                """INSERT INTO visitor_quota (scope, visitor, expires_at, admitted)
                   VALUES (?, ?, ?, 1)
                   ON CONFLICT(scope, visitor) DO UPDATE SET admitted = admitted + 1""",
                (scope, identity, now + self.config.request_window_seconds),
            )

    @asynccontextmanager
    async def slot(self) -> AsyncIterator[int]:
        """Hold an execution slot or wait briefly in the bounded FIFO queue."""
        started = perf_counter()
        if self._running.locked():
            if self._waiting >= self.config.queue_size:
                raise self._busy()
            self._waiting += 1
            try:
                async with asyncio.timeout(self.config.queue_wait_seconds):
                    await self._running.acquire()
            except TimeoutError as error:
                raise self._busy() from error
            finally:
                self._waiting -= 1
        else:
            await self._running.acquire()
        try:
            yield elapsed_ms(started)
        finally:
            self._running.release()

    def _busy(self) -> RuntimeRejected:
        return RuntimeRejected("busy", "Помощник сейчас занят. Повтори запрос чуть позже.",
                               ceil(self.config.queue_wait_seconds))

    def _reserve(self) -> int:
        with self._write() as db:
            now = time()
            day = int(now // DAY_SECONDS)
            total = db.execute("SELECT micros FROM daily_spend WHERE day = ?", (day,)).fetchone()
            reserved = (total[0] if total else 0) + self._bound_micros
            if reserved > self._budget_micros:
                raise RuntimeRejected("budget", "Дневной бюджет помощника исчерпан. Попробуй завтра.",
                                      ceil((day + 1) * DAY_SECONDS - now))
            db.execute(
                """INSERT INTO daily_spend (day, micros) VALUES (?, ?)
                   ON CONFLICT(day) DO UPDATE SET micros = excluded.micros""",
                (day, reserved),
            )
            return day

    @contextmanager
    def attempt(self, observation: Observation, model: str, turn: int, *, local: bool) -> Iterator[ModelAttempt]:
        day = None if local else self._reserve()
        with observation.model_attempt(model, turn, local=local) as attempt:
            try:
                yield attempt
            finally:
                billed = attempt.billed_cost_micros
                if day is not None and billed is not None and billed != self._bound_micros:
                    with self._write() as db:
                        db.execute("UPDATE daily_spend SET micros = micros + ? WHERE day = ?",
                                   (billed - self._bound_micros, day))
