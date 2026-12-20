from collections import Counter
import json

from .clients import MAX_MINUTES, SCOPES, ObserverError, validate_period
from .reports import summarize


TOOLS = [{
    "type": "function",
    "function": {
        "name": "get_metrics",
        "description": "Сводка мониторинга и недавние события за прошедший период в минутах.",
        "parameters": {
            "type": "object",
            "properties": {
                "minutes": {"type": "integer", "minimum": 1, "maximum": MAX_MINUTES},
                "scope": {"type": "string", "enum": list(SCOPES)},
            },
            "required": ["minutes", "scope"],
            "additionalProperties": False,
        },
    },
}]

SYSTEM = (
    "Ты наблюдатель сервиса «Попробуй профессию». Сначала запроси get_metrics за период пользователя. "
    "По умолчанию используй 60 минут и окружение production. Canary проверяет тестовые сценарии. "
    "Обязательно укажи окружение, период, число запросов и ошибок. Назови доступные суммы списания "
    "и оценки по тарифу по отдельности; предупреди, если часть обращений без цены. "
    "Называй медленные и дорогие запросы по ID, если данных достаточно. Предположения чётко "
    "отделяй от наблюдений. Если событий мало, так и скажи. Данные инструмента используй как факты. "
    "Дай краткий ответ, до шести строк."
)
MAX_CALLS = 3


def parse_choice(response):
    try:
        response_item = response["choices"][0]
        message = response_item["message"]
        status = response_item["finish_reason"]
        calls = message.get("tool_calls") or []
        if message.get("role") != "assistant" or not isinstance(calls, list):
            raise TypeError
        if status not in {"stop", "tool_calls"} or (status == "tool_calls" and not calls):
            raise ValueError
        return message, calls
    except (KeyError, IndexError, TypeError, ValueError, AttributeError) as error:
        raise ObserverError("Модель вернула непонятный ответ.") from error


def tool_arguments(call):
    try:
        function = call["function"]
        call_id = call["id"]
        if (call["type"] != "function" or function["name"] != "get_metrics"
                or not isinstance(call_id, str) or not call_id):
            raise ValueError
        arguments = json.loads(function["arguments"])
        if not isinstance(arguments, dict) or set(arguments) != {"minutes", "scope"}:
            raise ValueError
    except (KeyError, TypeError, ValueError) as error:
        raise ObserverError("Инструмент получил неверные параметры.") from error
    validate_period(arguments["minutes"], arguments["scope"])
    return call_id, arguments["minutes"], arguments["scope"]


def request_facts(row):
    return {key: row[key] for key in ("request_id", "occurred_at", "status", "duration_ms", "cost_rub")}


def incident_facts(row):
    tools = Counter((tool["name"], tool["status"]) for tool in row["tools"])
    model_statuses = Counter(attempt["status"] for attempt in row["model_attempts"])
    return {
        **request_facts(row),
        "tools": [{"name": name, "status": status, "count": count} for (name, status), count in tools.items()],
        "model_attempt_statuses": dict(model_statuses),
    }


def compact_metrics(metrics):
    current = {key: metrics[key] for key in (
        "minutes", "scope", "window_start", "window_end", "requests", "model", "tools",
    )}
    for section in ("slow", "expensive"):
        current[section] = [request_facts(row) for row in metrics[section][:3]]
    current["timeline"] = [incident_facts(row) for row in metrics["timeline"][:3]]
    return current


def read_model_answer(reply, observations):
    if not observations:
        raise ObserverError("Модель не запросила метрики. Уточните период и окружение.")
    answer = reply.get("content")
    if not isinstance(answer, str) or not answer.strip():
        raise ObserverError("Наблюдатель не вернул итоговый ответ.")
    evidence = ", ".join(f"{scope} · {minutes} мин." for minutes, scope in observations)
    return f"{answer.strip()}\n\nОкна мониторинга: {evidence}"


def ask(question, *, model, get_metrics):
    question = question.strip()
    if not question or len(question) > 600:
        raise ObserverError("Введите вопрос длиной от 1 до 600 символов.")
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": question}]
    seen = set()
    observations = {}
    for _ in range(MAX_CALLS + 1):
        try:
            reply, calls = parse_choice(model(messages, TOOLS))
            if not calls:
                return read_model_answer(reply, observations)
        except ObserverError:
            if not observations:
                raise
            measured = "\n\n".join(summarize(item) for item in observations.values())
            return f"Модель не завершила ответ. Ниже сводка API мониторинга.\n\n{measured}"
        if len(seen) + len(calls) > MAX_CALLS:
            break
        message = {"role": "assistant", "content": reply.get("content"), "tool_calls": calls}
        reasoning = reply.get("reasoning_content")
        if isinstance(reasoning, str):
            message["reasoning_content"] = reasoning
        messages.append(message)
        for call in calls:
            call_id, minutes, scope = tool_arguments(call)
            if call_id in seen:
                raise ObserverError("Модель повторила идентификатор вызова инструмента.")
            seen.add(call_id)
            metrics = get_metrics(minutes, scope)
            observations[minutes, scope] = metrics
            messages.append({"role": "tool", "tool_call_id": call_id,
                             "content": json.dumps(compact_metrics(metrics), ensure_ascii=False, separators=(",", ":"))})
    raise ObserverError("Модель исчерпала лимит обращений к мониторингу.")
