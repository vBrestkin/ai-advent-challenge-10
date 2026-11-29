"""Общий CLI, журнал и запуск агента в рабочем потоке."""
import argparse
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import sys
from uuid import uuid4

import anyio

from agent6.agent import Agent, AgentError


SYSTEM = (
    "Ты помощник проекта Маяк. Выполни явно указанную последовательность. "
    "Вызывай инструменты по одному, в отдельных ходах. "
    "Следующие аргументы бери из результата предыдущего инструмента. "
    "Опирайся только на полученные данные, ошибки сообщай явно. Отвечай по-русски."
)


def json_text(value, *, indent=None):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, indent=indent)


class Journal:
    def __init__(self, directory):
        self.path = directory / (datetime.now().strftime("%Y-%m-%d_%H-%M-%S") + f"_{uuid4().hex[:8]}.log")
        self.path.touch(mode=0o600, exist_ok=False)

    def record(self, event, data):
        timestamp = datetime.now().astimezone().isoformat(timespec="seconds")
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(f"{timestamp} {event} {json_text(data)}\n")


async def ask(router, model, prompt, *, dispatch=None, allowed=None):
    schemas = deepcopy([schema for name, schema in router.schemas.items() if allowed is None or name in allowed])
    model.tools = schemas
    agent = Agent(model, max_rounds=7, dispatch=dispatch or router.dispatch, system=SYSTEM)
    return await anyio.to_thread.run_sync(agent.run, prompt)


class StopFlow(AgentError):
    def __init__(self, step, reason):
        super().__init__(reason)
        self.step = step


class Sequence:
    """Обязывает соблюдать порядок и проверяет входы по реально полученным данным."""
    def __init__(self, router, stages):
        self.router = router
        self.stages = stages
        self.results = []

    def __call__(self, name, arguments):
        index = len(self.results)
        if index >= len(self.stages) or name != self.stages[index][0]:
            raise StopFlow(name, "Инструмент вызван вне разрешённого порядка.")
        check = self.stages[index][1]
        if not check(arguments, self.results):
            raise StopFlow(name, "Аргументы отличаются от подтверждённых данных.")
        result = self.router.dispatch(name, arguments)
        if result.get("error"):
            raise StopFlow(name, result["error"])
        if not result or result.get("notes") == [] or result.get("rows") == []:
            raise StopFlow(name, "Инструмент вернул пустые данные.")
        self.results.append(result)
        return result

    def require_complete(self):
        if len(self.results) != len(self.stages):
            raise StopFlow(self.stages[len(self.results)][0], "Модель закончила до выполнения всей цепочки.")


def exact(**expected):
    return lambda args, _: args == expected


def print_result(result):
    print(json_text(result, indent=2), flush=True)


def run_cli(day, modes, runner, *, live_factory=None):
    from .provider import Polza

    parser = argparse.ArgumentParser(description=f"«Маяк» · День {day}")
    parser.add_argument("mode", choices=modes)
    parser.add_argument("--out", type=Path, required=True,
                        help="Новый каталог для результата и журнала")
    if day == 18:
        parser.add_argument("--interval", type=float, default=4, help="Минимальный интервал между фоновыми запусками")
    args = parser.parse_args()
    if day == 18 and not 0 < args.interval <= 3600:
        parser.error("--interval должен быть больше 0 и не больше 3600 секунд")
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=False)
    journal = Journal(args.out)
    journal.record("START", {"day": day, "mode": args.mode})
    model = None
    try:
        with Polza(journal, day=day) as model:
            if day == 18:
                result = anyio.run(runner, args.out, live_factory(model), args.interval)
            else:
                result = anyio.run(runner, args.mode, args.out, model)
    except (AgentError, OSError, ValueError) as exc:
        result = {"status": "error", "reason": str(exc)}
    if model is not None:
        result["model"] = model.identity
        result["api"] = model.metrics
        result["first_request"] = model.first_request
        result["budget"] = model.budget.totals()
    journal.record("RESULT", result)
    (args.out / "result.json").write_text(json_text(result, indent=2) + "\n", encoding="utf-8")
    print_result(result)
    if result.get("status") == "error":
        sys.exit(1)
