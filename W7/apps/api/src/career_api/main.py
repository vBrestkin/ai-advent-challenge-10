from datetime import UTC, datetime
from ipaddress import ip_address
import os
import sqlite3
from time import perf_counter
from typing import Annotated, Callable
from uuid import uuid4

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
import httpx
from pydantic import BaseModel, ConfigDict

from .assistant_agent import AssistantAgent, CATALOG_FALLBACK
from .assistant_contract import ActionDecision, AssistantQuestion, AssistantReply, Plan, SessionId
from .assistant_store import AssistantStore, StateError
from .catalog import CATALOG, demo_recommendation
from .models import Catalog, ErrorResponse, Health, Question, Recommendation
from .monitoring import Monitoring, RETENTION_MINUTES
from .monitoring_events import ScopeFilter
from .recommend import UpstreamError, recommend_with_ai
from .runtime_limits import RuntimeConfig, RuntimeLimits, RuntimeRejected
from .settings import Settings
from .workday import create_workday_router


class CanaryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    fault: bool


def _request_error(error: Exception) -> str:
    if isinstance(error, UpstreamError):
        return error.category
    if isinstance(error, StateError):
        return "state_error"
    return "internal_error"


def _recommendation_visitor(request: Request, *, trust_edge: bool) -> str:
    peer = request.client.host if request.client else "unknown"
    if trust_edge:
        try:
            address = ip_address(peer)
            if address.is_private and not address.is_loopback:
                # In the private deployment network, Caddy is the public edge
                # and replaces any visitor-supplied forwarding address.
                peer = str(ip_address(request.headers.get("X-Forwarded-For", "")))
        except ValueError:
            pass
    return f"recommendation:{peer}"


def create_app(*, ai_transport: httpx.AsyncBaseTransport | None = None,
               assistant_tool_hook: Callable[[str], None] | None = None) -> FastAPI:
    settings = Settings.from_env()
    app = FastAPI(title="Попробуй профессию", version="0.1.0")
    stamp = datetime.now(UTC).strftime("%Y-%m-%d_%H-%M-%S")
    log_path = settings.log_dir / f"{stamp}_{uuid4().hex[:8]}.log"

    def log(event: str, detail: str):
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as file:
            file.write(f"{datetime.now(UTC).isoformat(timespec='seconds')} {event} {detail}\n")

    assistant_store = AssistantStore(settings.state_dir)
    runtime_config = RuntimeConfig.from_env()
    trust_edge = os.environ.get("AI_RUNTIME_USE_EDGE_IDENTITY") == "1"
    runtime = RuntimeLimits(runtime_config, settings.state_dir) if runtime_config else None
    assistant = AssistantAgent(settings, assistant_store, ai_transport, log, assistant_tool_hook, runtime=runtime)
    monitoring = Monitoring(settings.monitoring_state_dir, settings.monitoring_pricing)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, _error: RequestValidationError):
        if request.url.path == "/api/v1/recommendations":
            log("recommendations.invalid", "status=422")
        elif request.url.path.startswith("/api/v1/assistant"):
            log("assistant.invalid", "status=422")
            return JSONResponse(status_code=422, content={"detail": "Проверьте вопрос, сессию или решение по предложению."})
        elif request.url.path == "/api/v1/workday":
            log("workday.invalid", "status=422")
            return JSONResponse(status_code=422, content={"detail": "Проверьте профессию, вопрос и реплики диалога."})
        elif request.url.path.startswith("/internal/monitoring/"):
            return JSONResponse(status_code=422, content={"detail": "Проверьте параметры мониторинга."})
        return JSONResponse(status_code=422, content={"detail": "Введите вопрос длиной от 1 до 400 символов."})

    @app.exception_handler(StateError)
    async def assistant_state_error(_request: Request, error: StateError):
        log("assistant.state_error", f"status={error.status}")
        return JSONResponse(status_code=error.status, content={"detail": error.detail})

    @app.get("/healthz", response_model=Health, operation_id="getHealth")
    async def health():
        return Health(status="ok", version=settings.version)

    @app.get("/api/v1/professions", response_model=Catalog, operation_id="getProfessions")
    async def professions():
        return CATALOG

    @app.post(
        "/api/v1/recommendations",
        response_model=Recommendation,
        operation_id="getRecommendation",
        responses={422: {"model": ErrorResponse, "description": "Неверный вопрос"},
                   502: {"model": ErrorResponse, "description": "Ошибка провайдера модели"},
                   504: {"model": ErrorResponse, "description": "Истекло время ожидания модели"}},
    )
    async def recommendation(body: Question, request: Request):
        started = perf_counter()
        try:
            async with monitoring.observe("recommendation", log, error_category=_request_error) as event:
                if settings.ai_enabled:
                    if runtime is None:
                        result = await recommend_with_ai(body.question, settings, ai_transport, event)
                    else:
                        try:
                            runtime.check_request("production", _recommendation_visitor(request, trust_edge=trust_edge))
                            async with runtime.slot() as queue_ms:
                                event.queue_ms = queue_ms
                                result = await recommend_with_ai(body.question, settings, ai_transport, event, runtime=runtime)
                        except (RuntimeRejected, UpstreamError) as error:
                            event.status = error.kind if isinstance(error, RuntimeRejected) else "degraded"
                            detail = error.message if isinstance(error, RuntimeRejected) else error.public_detail
                            return Recommendation(answer=detail + CATALOG_FALLBACK, profession_ids=[], mode="demo")
                    reply = Recommendation(answer=result.answer, profession_ids=result.profession_ids, mode="ai")
                else:
                    answer, ids = demo_recommendation(body.question)
                    reply = Recommendation(answer=answer, profession_ids=ids, mode="demo")
        except UpstreamError as error:
            log("recommendations.failed", f"mode=ai reason={error.category} status={error.status_code}")
            raise HTTPException(status_code=error.status_code, detail=error.public_detail) from None
        elapsed_ms = round((perf_counter() - started) * 1000)
        log("recommendations.completed", f"mode={reply.mode} status=200 elapsed_ms={elapsed_ms}")
        return reply

    def errors(*codes: int):
        return {code: {"model": ErrorResponse} for code in codes}

    @app.post("/api/v1/assistant", response_model=AssistantReply, operation_id="runAssistant",
              responses=errors(404, 422, 502, 503, 504))
    async def run_assistant(body: AssistantQuestion):
        started = perf_counter()
        try:
            async with monitoring.observe("assistant", log, error_category=_request_error) as event:
                session_id, focus = assistant_store.session(body.session_id)
                reply = await assistant.run(session_id, body.question, focus, event)
                if reply.kind == "tool_error" and event.status == "ok":
                    event.status = reply.kind
        except UpstreamError as error:
            raise HTTPException(status_code=error.status_code, detail=error.public_detail) from None
        log("assistant.completed", f"kind={reply.kind} elapsed_ms={round((perf_counter() - started) * 1000)}")
        return reply

    @app.get("/api/v1/assistant/plan", response_model=Plan, operation_id="getAssistantPlan",
             responses=errors(404, 422, 503))
    async def get_assistant_plan(session_id: Annotated[SessionId, Header(alias="X-Career-Session")]):
        assistant_store.session(session_id)
        return Plan(plan=assistant_store.plan(session_id))

    @app.post("/api/v1/assistant/actions/{action_id}", response_model=AssistantReply, operation_id="decideAssistantAction",
              responses=errors(404, 409, 410, 422, 503))
    async def decide_action(action_id: SessionId, body: ActionDecision):
        assistant_store.decide(body.session_id, action_id, body.decision)
        log("assistant.action_decided", f"decision={body.decision}")
        text = "План обновлён." if body.decision == "confirm" else "Предложение отменено."
        return AssistantReply(session_id=body.session_id, kind="answer", message=text, profession_ids=[],
                              sources=[], trace=[], proposal=None, plan=assistant_store.plan(body.session_id))

    @app.get("/internal/monitoring/summary", include_in_schema=False)
    def get_monitoring_summary(minutes: Annotated[int, Query(ge=1, le=RETENTION_MINUTES)] = 60,
                               scope: ScopeFilter = "production"):
        try:
            return JSONResponse(monitoring.summary(minutes, scope), headers={"Cache-Control": "no-store"})
        except (OSError, sqlite3.Error):
            raise HTTPException(status_code=503, detail="Хранилище метрик недоступно.") from None

    @app.get("/metrics", include_in_schema=False)
    def get_prometheus_metrics():
        try:
            return PlainTextResponse(monitoring.metrics(), media_type="text/plain; version=0.0.4")
        except (OSError, sqlite3.Error):
            raise HTTPException(status_code=503, detail="Хранилище метрик недоступно.") from None

    @app.post("/internal/monitoring/canary", include_in_schema=False)
    async def run_monitoring_canary(body: CanaryRequest):
        fault_triggered = False

        def fault(tool_name: str):
            nonlocal fault_triggered
            if body.fault and tool_name == "get_trial":
                fault_triggered = True
                raise RuntimeError("synthetic get_trial failure")

        # A probe can only read workshop material. It has no persistent user session.
        canary_agent = AssistantAgent(settings, assistant_store, ai_transport, log, fault,
                                      tool_names=frozenset({"find_professions", "get_trial"}))
        try:
            async with monitoring.observe("assistant", log, scope="canary", error_category=_request_error) as event:
                question = "Найди профессию, где проверяют ширину подставки, и открой её экранную пробу."
                reply = await canary_agent.run(event.request_id, question, [], event)
                kind = reply.kind
                if kind == "tool_error":
                    event.status = kind
                elif not any(tool.tool == "get_trial" and tool.status == "ok" for tool in reply.trace):
                    kind = event.status = "probe_incomplete"
        except UpstreamError as error:
            raise HTTPException(status_code=error.status_code, detail=error.public_detail) from None
        return {"request_id": event.request_id, "kind": kind, "trace": reply.trace,
                "fault_triggered": fault_triggered}

    app.include_router(create_workday_router(
        store=assistant_store, settings=settings, monitoring=monitoring, runtime=runtime,
        log=log, generate=assistant.generate_text,
    ))

    if runtime and os.environ.get("AI_DAY34_CANARY_ENABLED") == "1":
        from .day34_canary import day34_router

        app.include_router(day34_router(settings, runtime, monitoring, ai_transport, log))
    return app


app = create_app()
