"""Run preselected measurement requests in the private monitoring scope."""

import asyncio
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter
import httpx
from pydantic import BaseModel, ConfigDict, StringConstraints, UUID4

from .assistant_agent import AssistantAgent
from .assistant_contract import AssistantReply, PlanItem
from .assistant_optimization import FAQS, FaqCache, validate_faq_answer
from .monitoring import Monitoring
from .monitoring_events import Observation, elapsed_ms
from .recommend import UpstreamError
from .runtime_limits import RuntimeLimits
from .settings import POLZA_BASE_URL, Settings


TRIAL = "Найди профессию, где проверяют ширину подставки, и открой её экранную пробу."
READ_ONLY_TOOLS = frozenset({"find_professions", "get_trial", "count_trials"})
MAX_CACHED_RUNS = 16
FIXTURE_DELAY_SECONDS = 0.04
LIMIT_CONTROLS = ("quota_limit", "budget_limit")


class Day34CanaryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: UUID4
    client_id: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=40, pattern=r"^[a-zA-Z0-9_-]+$")]
    scenario: Literal["catalog", "steps", "trial"]
    variant: Literal["baseline", "optimized"]
    fault: Literal["none", "timeout_once", "unavailable", "quota_limit", "budget_limit"]


class _SyntheticStore:
    """The corpus has no saved plan or session history."""

    def plan(self, session_id: str) -> list[PlanItem]:
        return []

    def set_focus(self, session_id: str, profession_ids: list[str]) -> None:
        pass


def _fixture_tool(name, arguments):
    return {
        "id": "fixture-" + name, "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)},
    }


def _fixture_transport(body: Day34CanaryRequest) -> httpx.MockTransport:
    if body.scenario == "trial":
        replies = [
            {"tool_calls": [_fixture_tool("find_professions", {"query": "ширина подставки"})]},
            {"tool_calls": [_fixture_tool("get_trial", {"profession_id": "quality"})]},
            {"content": "Открой мини-пробу контролёра качества и выбери ответ."},
        ]
    else:
        replies = [{"content": FAQS[body.scenario].fallback}]

    first_request = True
    index = 0

    async def respond(request):
        nonlocal first_request, index
        if body.fault in LIMIT_CONTROLS:
            raise AssertionError("A simulated quota or budget rejection reached the model")
        await asyncio.sleep(FIXTURE_DELAY_SECONDS)
        timed_out = first_request and body.fault == "timeout_once"
        first_request = False
        if timed_out:
            raise httpx.ReadTimeout("Controlled Day 34 timeout", request=request)
        if body.fault == "unavailable" or index >= len(replies):
            return httpx.Response(503)
        message = replies[index]
        index += 1
        # These lengths provide repeatable fixture usage. They are unrelated to provider billing.
        completion = len(json.dumps(message, ensure_ascii=False).encode()) // 4
        return httpx.Response(200, json={
            "choices": [{"message": message, "finish_reason": "tool_calls" if "tool_calls" in message else "stop"}],
            "usage": {"prompt_tokens": len(request.content) // 4, "completion_tokens": completion},
        })

    return httpx.MockTransport(respond)


def _quality_answer(scenario: str, reply: AssistantReply) -> bool:
    if reply.kind != "answer" or reply.proposal is not None or reply.plan:
        return False
    if scenario != "trial":
        return validate_faq_answer(FAQS[scenario], reply.message) is not None
    return (
        reply.profession_ids == ["quality"]
        and [(event.tool, event.status) for event in reply.trace] == [("find_professions", "ok"), ("get_trial", "ok")]
        and any(source.id == "quality-width" for source in reply.sources)
    )


def _measurements(observation: Observation) -> dict:
    attempts = observation.model_attempts
    return {
        "duration_ms": elapsed_ms(observation.started),
        "queue_ms": observation.queue_ms,
        "cache": observation.cache,
        "calls": len(attempts),
        "retries": sum(attempt.retry for attempt in attempts),
        "model_errors": sum(attempt.status != "ok" for attempt in attempts),
        "prompt_tokens": sum(attempt.prompt_tokens or 0 for attempt in attempts),
        "completion_tokens": sum(attempt.completion_tokens or 0 for attempt in attempts),
        "billed_cost_micros": sum(attempt.billed_cost_micros or 0 for attempt in attempts),
        "estimated_cost_micros": sum(attempt.estimated_cost_micros or 0 for attempt in attempts),
        "unpriced_calls": sum(attempt.provider == "polza" and attempt.unpriced for attempt in attempts),
    }


def day34_router(settings: Settings, runtime: RuntimeLimits, monitoring: Monitoring,
                 ai_transport: httpx.AsyncBaseTransport | None, log: Callable[[str, str], None]) -> APIRouter:
    router = APIRouter()
    fixture_mode = os.getenv("AI_DAY34_MODEL_FIXTURE", "").strip() == "1"
    fixture_settings = replace(settings, base_url=POLZA_BASE_URL, api_key="day34-fixture")
    if fixture_mode:
        provider_mode = "fixture"
    elif settings.local_ai:
        provider_mode = "local"
    else:
        provider_mode = "live" if settings.ai_enabled else "disabled"
    caches: OrderedDict[tuple[UUID, bool], FaqCache] = OrderedDict()
    store = _SyntheticStore()

    def cache_for(key):
        cache = caches.get(key)
        if cache is None:
            cache = FaqCache()
            caches[key] = cache
            if len(caches) > MAX_CACHED_RUNS:
                caches.popitem(last=False)
        else:
            caches.move_to_end(key)
        return cache

    async def evaluate(body: Day34CanaryRequest, admission: RuntimeLimits, session_id: str):
        fixture = fixture_mode or body.fault != "none"
        optimize = body.variant == "optimized"
        question = TRIAL if body.scenario == "trial" else FAQS[body.scenario].question
        cache = cache_for((body.run_id, fixture)) if optimize and body.fault == "none" else None
        agent = AssistantAgent(
            fixture_settings if fixture else settings, store,
            _fixture_transport(body) if fixture else ai_transport, log,
            tool_names=READ_ONLY_TOOLS, runtime=admission, optimize=optimize, cache=cache,
            fixture=fixture and body.fault != "budget_limit",
            faq_control=not optimize and body.scenario in FAQS,
        )
        async with monitoring.observe("assistant", log, scope="canary") as observation:
            try:
                reply = await agent.run(session_id, question, [], observation)
            except UpstreamError as error:
                observation.status = error.category
                data = {"kind": "error", "message": error.public_detail, "trace": [], "quality_ok": False}
            else:
                if observation.status == "ok" and reply.kind == "tool_error":
                    observation.status = "tool_error"
                kind = observation.status if observation.status in {"degraded", "quota", "budget", "busy"} else reply.kind
                data = {
                    "kind": kind,
                    "message": reply.message,
                    "trace": reply.trace,
                    "quality_ok": kind == "answer" and _quality_answer(body.scenario, reply),
                }
            return {
                "request_id": observation.request_id,
                "measurements": _measurements(observation),
                "models": list(dict.fromkeys(attempt.model for attempt in observation.model_attempts)),
                "provider_mode": "fixture" if fixture else provider_mode,
                **data,
            }

    @router.get("/internal/monitoring/day34", include_in_schema=False)
    async def ready():
        return {"provider_mode": provider_mode}

    @router.post("/internal/monitoring/day34", include_in_schema=False)
    async def measure(body: Day34CanaryRequest):
        session_id = f"{body.run_id.hex}:{body.variant}:{body.client_id}"
        if body.fault not in LIMIT_CONTROLS:
            return await evaluate(body, runtime, session_id)

        simulated_limits = replace(runtime.config, request_limit=1, daily_budget_rub=Decimal("0.10"),
                                   max_charge_rub=Decimal("0.10"))
        # The API container is read-only apart from its existing writable state mount.
        with TemporaryDirectory(prefix="day34-control-", dir=settings.state_dir) as temp:
            isolated = RuntimeLimits(simulated_limits, Path(temp))
            if body.fault == "quota_limit":
                isolated.check_request("canary", session_id)
            else:
                # Hold a worst-case reservation in this disposable ledger without going to a provider.
                seed = Observation("canary", "assistant")
                with isolated.attempt(seed, fixture_settings.assistant_model, 1, local=False):
                    pass
            return await evaluate(body, isolated, session_id)

    return router
