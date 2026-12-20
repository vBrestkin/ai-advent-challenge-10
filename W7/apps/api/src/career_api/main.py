from datetime import UTC, datetime
from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
import httpx

from .catalog import CATALOG, demo_recommendation
from .models import Catalog, ErrorResponse, Health, Question, Recommendation
from .recommend import UpstreamError, recommend_with_ai
from .settings import Settings


def create_app(*, ai_transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    settings = Settings.from_env()
    app = FastAPI(title="Попробуй профессию", version="0.1.0")
    stamp = datetime.now(UTC).strftime("%Y-%m-%d_%H-%M-%S")
    log_path = settings.log_dir / f"{stamp}_{uuid4().hex[:8]}.log"

    def log(event: str, detail: str):
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as file:
            file.write(f"{datetime.now(UTC).isoformat(timespec='seconds')} {event} {detail}\n")

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, _error: RequestValidationError):
        if request.url.path == "/api/v1/recommendations":
            log("recommendations.invalid", "status=422")
        return JSONResponse(status_code=422, content={"detail": "Введите вопрос длиной от 1 до 400 символов."})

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

    return app


app = create_app()
