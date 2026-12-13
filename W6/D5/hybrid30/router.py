"""Route one request without depending on either transport."""
from dataclasses import dataclass, field, replace
import json
import re

LOCAL_CHARS = 2400
PRIVATE_PATTERN = re.compile(
    r"[\w.+-]+@[\w.-]+\.[a-zа-я]{2,}|(?:пароль|password|api[ _-]?key|token|паспорт)\s*[:=]"
    r"|(?:\+7|\+1)\s*\d[\d ()-]{8,}\d",
    re.IGNORECASE,
)
SOURCE_LINE = re.compile(r"^\[([A-Z][A-Z0-9]*)\]\s", re.MULTILINE)
SCHEMA = {
    "type": "object",
    "required": ["answer", "sources"],
    "additionalProperties": False,
    "properties": {
        "answer": {"type": "string"},
        "sources": {"type": "array", "items": {"type": "string"}},
    },
}


@dataclass(frozen=True)
class Request:
    prompt: str
    context: str = ""
    public: bool = False
    integer: bool = False
    verified: bool = False

    def __post_init__(self):
        if type(self.prompt) is not str or not self.prompt.strip() or len(self.prompt) > 1600:
            raise ValueError("Введите от 1 до 1600 символов вопроса")
        if type(self.context) is not str or len(self.context) > 12000:
            raise ValueError("Контекст должен быть строкой до 12000 символов")
        for value in (self.public, self.integer, self.verified):
            if type(value) is not bool:
                raise ValueError("Параметры запроса должны быть булевыми")


@dataclass(frozen=True)
class Outcome:
    mode: str
    answer: str | None
    reason: str
    sent: bool | None = False
    usage: dict = field(default_factory=dict)


class CloudUnavailable(RuntimeError):
    def __init__(self, message, attempted, usage=None):
        super().__init__(message)
        self.attempted = attempted
        self.usage = usage or {}


def allowed(request):
    return request.public and PRIVATE_PATTERN.search(request.prompt + "\n" + request.context) is None


def window(request):
    return replace(request, context=request.context[-LOCAL_CHARS:])


def schema_for(request):
    if not request.integer:
        return SCHEMA
    numeric = {"anyOf": [{"type": "integer"}, {"type": "null"}]}
    return {**SCHEMA, "properties": {**SCHEMA["properties"], "answer": numeric}}


def validate(text, request):
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return None, "формат ответа"
    if (type(data) is not dict or set(data) != {"answer", "sources"}
            or type(data["sources"]) is not list
            or any(type(item) is not str for item in data["sources"])):
        return None, "формат ответа"
    value = data["answer"]
    if value is None:
        return None, "модель сообщила о нехватке данных"
    if request.integer and type(value) is int:
        value = str(value)
    if type(value) is not str or not value.strip() or len(value) > 600:
        return None, "формат ответа"
    answer = value.strip()
    if request.integer and not re.fullmatch(r"-?\d+", answer):
        return None, "ожидалось целое число"
    if request.verified:
        expected = set(SOURCE_LINE.findall(request.context))
        claimed = {source.removeprefix("[").removesuffix("]") for source in data["sources"]}
        if len(claimed) < 2 or claimed != expected:
            return answer, "проверка ссылок"
    return answer, ""


def route(request, local, cloud, *, offline=False):
    local_request = window(request)
    try:
        answer, error = validate(local(local_request), local_request)
    except (RuntimeError, OSError, TimeoutError, ValueError):
        answer, error = None, "локальная модель недоступна"
    if len(request.context) > LOCAL_CHARS:
        error = "контекст не поместился в локальное окно"
    if not error:
        return Outcome("local", answer, "проверка пройдена")
    if not allowed(request):
        return Outcome("private", answer, error)
    if offline:
        return Outcome("offline", answer, error)
    try:
        text, usage = cloud(request)
    except CloudUnavailable as exc:
        mode = "review" if exc.attempted is True else "offline"
        return Outcome(mode, answer, f"{error}. {exc}", exc.attempted, exc.usage)
    confirmed, cloud_error = validate(text, request)
    if cloud_error:
        return Outcome("review", answer, f"{error}. Облако: {cloud_error}", True, usage)
    return Outcome("cloud", confirmed, error, True, usage)
