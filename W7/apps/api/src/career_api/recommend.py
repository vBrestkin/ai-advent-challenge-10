import asyncio
import json

import httpx

from .catalog import CATALOG
from .models import RecommendationContent
from .monitoring_events import Observation
from .runtime_limits import RuntimeLimits
from .settings import Settings


ROLE_IDS = {role.id for role in CATALOG.professions}
_CLARIFICATION = "Какая работа в мастерской кажется тебе интересной? Можно начать с любой карточки."
_RECOMMENDATION_SCHEMA = RecommendationContent.model_json_schema()
_RECOMMENDATION_SCHEMA["properties"]["profession_ids"]["items"]["enum"] = [role.id for role in CATALOG.professions]
_ROLE_CONTEXT = [
    {"id": role.id, "name": role.name, "description": role.description, "interests": role.interests}
    for role in CATALOG.professions
]
SYSTEM_PROMPT = (
    "Ты помогаешь подростку попробовать профессию на вымышленном заказе учебной мастерской. "
    "Коротко отвечай по-русски простым языком. Используй только сведения из карточек ниже. "
    "Не предлагай работать с оборудованием и не запрашивай личные данные. "
    "Верни только JSON с полями answer (строка) и profession_ids (массив уникальных id из карточек).\n"
    "Если вопрос вне темы пяти ролей или из текста нельзя выбрать карточку, попроси рассказать об интересах. "
    'Для такого вопроса ответ оформляется так: {"answer": "Какая работа в мастерской кажется тебе интересной?", "profession_ids": []}.\n'
    "Если карточка подходит, предложи одну или две роли, объясни связь с интересом и пригласи открыть экранную мини-пробу.\n"
    + json.dumps(_ROLE_CONTEXT, ensure_ascii=False)
)


class UpstreamError(Exception):
    def __init__(self, category: str, status_code: int, public_detail: str):
        super().__init__(category)
        self.category = category
        self.status_code = status_code
        self.public_detail = public_detail


async def recommend_with_ai(
    question: str, settings: Settings, transport: httpx.AsyncBaseTransport | None, observation: Observation,
    *, runtime: RuntimeLimits | None = None,
) -> RecommendationContent:
    headers = {} if settings.local_ai else {"Authorization": f"Bearer {settings.api_key}"}
    body = {
        "model": settings.model,
        "messages": [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": question}],
        "response_format": {"type": "json_object"},
        "max_tokens": 320,
        "temperature": 0,
    }
    if settings.local_ai:
        body["reasoning_effort"] = "none"
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "career_recommendation", "schema": _RECOMMENDATION_SCHEMA, "strict": True},
        }
    if runtime and not settings.local_ai:
        body["provider"] = {"max_price": {"request": runtime.max_charge_rub}}
    attempt_context = (runtime.attempt(observation, settings.model, 1, local=settings.local_ai) if runtime
                       else observation.model_attempt(settings.model, 1, local=settings.local_ai))
    try:
        async with httpx.AsyncClient(transport=transport, timeout=settings.timeout_seconds, trust_env=False) as client:
            with attempt_context as attempt:
                async with asyncio.timeout(settings.timeout_seconds):
                    response = await client.post(settings.base_url + "/chat/completions", json=body, headers=headers)
                    response.raise_for_status()
                try:
                    payload = response.json()
                    if isinstance(payload, dict):
                        attempt.capture_usage(payload.get("usage"))
                    choice = payload["choices"][0]
                    if choice["finish_reason"] != "stop":
                        raise ValueError("Incomplete completion")
                    result = RecommendationContent.model_validate_json(choice["message"]["content"])
                    ids = set(result.profession_ids)
                    if len(ids) != len(result.profession_ids) or not ids.issubset(ROLE_IDS):
                        raise ValueError("Invalid profession IDs")
                except (ValueError, TypeError, KeyError, IndexError):
                    raise UpstreamError("invalid_response", 502, "Модель вернула некорректный ответ. Попробуйте ещё раз.") from None
    except (TimeoutError, httpx.TimeoutException):
        raise UpstreamError("timeout", 504, "Модель не успела ответить. Попробуйте ещё раз.") from None
    except (httpx.RequestError, httpx.HTTPStatusError):
        raise UpstreamError("unavailable", 502, "Модель сейчас недоступна. Попробуйте чуть позже.") from None

    if not result.profession_ids:
        return RecommendationContent(answer=_CLARIFICATION, profession_ids=[])
    return result
