"""Privacy-safe measurements of a request, its model attempts and its tools."""

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from time import perf_counter
from typing import Literal
from uuid import uuid4

import httpx


Scope = Literal["production", "canary"]
ScopeFilter = Literal["production", "canary", "all"]
RequestKind = Literal["assistant", "recommendation", "observer", "workday"]
MICROS = 1_000_000


def elapsed_ms(started: float) -> int:
    return round((perf_counter() - started) * 1000)


def parse_money(value: object) -> Decimal | None:
    if type(value) not in {str, int, float, Decimal}:
        return None
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return None
    return amount if amount.is_finite() and 0 <= amount <= 1_000_000 else None


def _whole(value: Decimal) -> int:
    return int(value.to_integral_value(rounding=ROUND_HALF_UP))


def _tokens(value: object) -> int | None:
    return value if type(value) is int and 0 <= value <= 1_000_000_000 else None


@dataclass(frozen=True)
class Pricing:
    model: str
    input_rub_per_million: Decimal
    output_rub_per_million: Decimal

    def estimate(self, attempt: "ModelAttempt") -> int | None:
        if (attempt.model != self.model or attempt.prompt_tokens is None
                or attempt.completion_tokens is None):
            return None
        return _whole(self.input_rub_per_million * attempt.prompt_tokens
                      + self.output_rub_per_million * attempt.completion_tokens)


@dataclass
class ModelAttempt:
    model: str
    provider: Literal["polza", "local"]
    round: int
    retry: bool
    status: str = "ok"
    duration_ms: int = 0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    billed_cost_micros: int | None = None
    estimated_cost_micros: int | None = None

    def capture_usage(self, usage: object) -> None:
        if not isinstance(usage, dict):
            return
        self.prompt_tokens = _tokens(usage.get("prompt_tokens"))
        self.completion_tokens = _tokens(usage.get("completion_tokens"))
        if self.provider == "polza":
            billed = parse_money(usage.get("cost_rub"))
            if billed is not None:
                self.billed_cost_micros = _whole(billed * MICROS)

    @property
    def unpriced(self) -> bool:
        return self.billed_cost_micros is None and self.estimated_cost_micros is None


@dataclass(frozen=True)
class ToolMeasurement:
    name: str
    status: str
    duration_ms: int


def _attempt_status(error: BaseException) -> str:
    if isinstance(error, (TimeoutError, httpx.TimeoutException)):
        return "timeout"
    if isinstance(error, (httpx.RequestError, httpx.HTTPStatusError)):
        return "unavailable"
    if isinstance(error, asyncio.CancelledError):
        return "interrupted"
    return "invalid_response"


@dataclass
class Observation:
    scope: Scope
    kind: RequestKind
    pricing: Pricing | None = field(default=None, repr=False)
    request_id: str = field(default_factory=lambda: uuid4().hex)
    started: float = field(default_factory=perf_counter, repr=False)
    status: str = "ok"
    queue_ms: int = 0
    cache: str = "bypass"
    model_attempts: list[ModelAttempt] = field(default_factory=list)
    tools: list[ToolMeasurement] = field(default_factory=list)

    @contextmanager
    def model_attempt(self, model: str, round_number: int, *, local: bool) -> Iterator[ModelAttempt]:
        started = perf_counter()
        retry = any(attempt.round == round_number for attempt in self.model_attempts)
        attempt = ModelAttempt(model, "local" if local else "polza", round_number, retry)
        try:
            yield attempt
        except (Exception, asyncio.CancelledError) as error:
            attempt.status = _attempt_status(error)
            raise
        finally:
            attempt.duration_ms = elapsed_ms(started)
            if self.pricing and attempt.provider == "polza" and attempt.billed_cost_micros is None:
                attempt.estimated_cost_micros = self.pricing.estimate(attempt)
            self.model_attempts.append(attempt)
