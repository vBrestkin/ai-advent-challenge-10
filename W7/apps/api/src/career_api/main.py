from datetime import UTC, datetime
from time import perf_counter
from typing import Annotated, Callable
from uuid import uuid4

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
import httpx

from .assistant_agent import AssistantAgent
from .assistant_contract import ActionDecision, AssistantQuestion, AssistantReply, Plan, SessionId
from .assistant_store import AssistantStore, StateError
from .catalog import CATALOG, demo_recommendation
from .models import Catalog, ErrorResponse, Health, Question, Recommendation
from .recommend import UpstreamError, recommend_with_ai
from .settings import Settings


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
    assistant = AssistantAgent(settings, assistant_store, ai_transport, log, assistant_tool_hook)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, _error: RequestValidationError):
        if request.url.path == "/api/v1/recommendations":
            log("recommendations.invalid", "status=422")
        elif request.url.path.startswith("/api/v1/assistant"):
            log("assistant.invalid", "status=422")
            return JSONResponse(status_code=422, content={"detail": "Проверьте вопрос, сессию или решение по предложению."})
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
    async def recommendation(body: Question):
        started = perf_counter()
        try:
            if settings.ai_enabled:
                result = await recommend_with_ai(body.question, settings, ai_transport)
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
        session_id, focus = assistant_store.session(body.session_id)
        try:
            reply = await assistant.run(session_id, body.question, focus)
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

    return app


app = create_app()
