from dataclasses import dataclass
import json
from typing import Annotated, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from .assistant_contract import Source, ToolEvent, TrialStatus
from .assistant_knowledge import role_sources, search_facts
from .assistant_store import AssistantStore, PROFESSIONS, StateError


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Find(Arguments):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]


class Role(Arguments):
    profession_id: Annotated[str, StringConstraints(min_length=1, max_length=40)]


class Count(Arguments):
    profession_ids: list[Annotated[str, StringConstraints(min_length=1, max_length=40)]] = Field(min_length=1, max_length=5)


class Update(Role):
    status: TrialStatus


_SPECS = {
    "find_professions": (Find, "Найти подходящие профессии и источники по словам интереса пользователя."),
    "get_trial": (Role, "Открыть экранную пробу профессии по profession_id, полученному из поиска или истории сессии."),
    "count_trials": (Count, "Посчитать экранные пробы для profession_ids, полученных из поиска или плана."),
    "read_plan": (Arguments, "Прочитать список сохранённых проб пользователя и их статусы."),
    "propose_save_trial": (Role, "При явной просьбе создать предложение сохранить пробу в план. Нужен подтверждающий клик."),
    "propose_update_trial": (Update, "При явной просьбе предложить новый статус сохранённой пробы. Нужен подтверждающий клик."),
}
TOOLS = [
    {"type": "function", "function": {"name": name, "description": description,
                                      "parameters": args.model_json_schema()}}
    for name, (args, description) in _SPECS.items()
]


@dataclass(frozen=True)
class Draft:
    operation: Literal["save", "update"]
    profession_id: str
    target: TrialStatus


class ToolFailure(Exception):
    """A known, user-facing failure while executing a tool."""


class ToolRun:
    def __init__(self, store: AssistantStore, session_id: str, focus: list[str],
                 hook: Callable[[str], None] | None = None):
        self.store = store
        self.session_id = session_id
        self.hook = hook
        self.available = set(focus)
        self.focus = list(focus)
        self.sources: dict[str, Source] = {}
        self.trace: list[ToolEvent] = []
        self.draft: Draft | None = None
        self.failure: str | None = None

    def find(self, args: Find):
        facts = search_facts(args.query)
        ids = list(dict.fromkeys(role_id for role_id, _ in facts))
        sources = [source for _, source in facts]
        self.add_sources(sources)
        if ids:
            self.available.update(ids)
            self.focus = ids
        return {"profession_ids": ids, "professions": [{"id": role_id, "name": PROFESSIONS[role_id].name}
                                                       for role_id in ids],
                "sources": [source.model_dump() for source in sources]}

    def trial(self, args: Role):
        self.require_role(args.profession_id)
        role = PROFESSIONS[args.profession_id]
        self.focus = [role.id]
        self.add_sources(role_sources(role.id))
        return {"profession_id": role.id, "name": role.name, "trial": {
            "prompt": role.trial.prompt, "options": role.trial.options,
        }}

    def count(self, args: Count):
        ids = list(dict.fromkeys(args.profession_ids))
        for role_id in ids:
            self.require_role(role_id)
        self.focus = ids
        for role_id in ids:
            self.add_sources(role_sources(role_id))
        return {"profession_ids": ids, "count": len(ids)}

    def read(self, _args: Arguments):
        plan = self.store.plan(self.session_id)
        self.available.update(item.profession_id for item in plan)
        if plan:
            self.focus = [item.profession_id for item in plan]
        return {"plan": [item.model_dump() for item in plan]}

    def save(self, args: Role):
        self.require_role(args.profession_id)
        if any(item.profession_id == args.profession_id for item in self.store.plan(self.session_id)):
            raise ToolFailure("Эта проба уже есть в вашем плане.")
        return self.set_draft(Draft("save", args.profession_id, "want_to_try"))

    def update(self, args: Update):
        self.require_role(args.profession_id)
        item = next((item for item in self.store.plan(self.session_id) if item.profession_id == args.profession_id), None)
        if item is None:
            raise ToolFailure("Сначала сохраните эту пробу в плане.")
        if item.status == args.status:
            raise ToolFailure("В плане уже указан этот статус.")
        return self.set_draft(Draft("update", args.profession_id, args.status))

    def require_role(self, role_id: str):
        if role_id not in PROFESSIONS or role_id not in self.available:
            raise ToolFailure("Сначала нужно найти эту профессию или открыть ваш план.")

    def set_draft(self, draft: Draft):
        if self.draft:
            raise ToolFailure("Можно подтвердить только одно изменение за раз.")
        self.draft = draft
        self.focus = [draft.profession_id]
        self.add_sources(role_sources(draft.profession_id))
        return {"pending_confirmation": True, "operation": draft.operation, "profession_id": draft.profession_id,
                "title": PROFESSIONS[draft.profession_id].name, "target_status": draft.target}

    def add_sources(self, sources: list[Source]):
        for source in sources:
            self.sources.setdefault(source.id, source)

    def invoke(self, name: str, arguments: str):
        handlers = {"find_professions": self.find, "get_trial": self.trial, "count_trials": self.count,
                    "read_plan": self.read, "propose_save_trial": self.save, "propose_update_trial": self.update}
        visible_name = name if name in handlers else "unknown"
        try:
            if name not in handlers:
                raise ToolFailure("Помощник запросил недоступную операцию.")
            params = _SPECS[name][0].model_validate_json(arguments)
            if self.hook is not None:
                self.hook(name)
            result = handlers[name](params)
        except ToolFailure as error:
            self.failure = str(error)
        except (ValidationError, json.JSONDecodeError):
            self.failure = "Помощник передал инструменту некорректные данные."
        except (StateError, OSError, RuntimeError):
            self.failure = "Инструмент сейчас недоступен. Попробуйте ещё раз."
        else:
            status = "pending" if result.get("pending_confirmation") else "ok"
            self.trace.append(ToolEvent(tool=visible_name, status=status))
            return {"ok": True, **result}
        self.trace.append(ToolEvent(tool=visible_name, status="error"))
        return {"ok": False, "error": self.failure}
