"""Polza.ai. Один журнал расходов с транзакционным резервированием перед POST."""
from contextlib import closing
from decimal import Decimal, ROUND_CEILING
import json
import os
from pathlib import Path
import sqlite3
from time import perf_counter

from dotenv import dotenv_values
import httpx

from agent6.agent import AgentError


BASE = "https://polza.ai/api/v1"
MODEL = "qwen/qwen3-14b"
ROUTE = "deepinfra/fp8"
MAX_OUTPUT = 1024
UNITS = 1_000_000


class BudgetExceeded(AgentError):
    pass


def units(value):
    amount = Decimal(str(value))
    if not amount.is_finite() or amount < 0:
        raise ValueError("Некорректная стоимость.")
    return int((amount * UNITS).to_integral_value(rounding=ROUND_CEILING))


class Budget:
    def __init__(self, path, limit=200):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.limit = units(limit)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS charges (id INTEGER PRIMARY KEY, reserve INTEGER, actual INTEGER)")
            db.execute("CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY CHECK(id=1), ceiling INTEGER)")
            db.execute("INSERT OR IGNORE INTO settings VALUES (1, ?)", (self.limit,))
            if db.execute("SELECT ceiling FROM settings WHERE id=1").fetchone()[0] != self.limit:
                raise ValueError("Лимит не совпадает с существующим журналом расходов.")

    def reserve(self, rub):
        amount = units(rub)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            spent = db.execute("SELECT COALESCE(SUM(COALESCE(actual, reserve)), 0) FROM charges").fetchone()[0]
            if spent + amount > self.limit:
                raise BudgetExceeded("Общий недельный бюджет исчерпан. Запрос не отправлен.")
            return db.execute("INSERT INTO charges(reserve) VALUES (?)", (amount,)).lastrowid

    def settle(self, charge, actual):
        if actual is not None:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("UPDATE charges SET actual=? WHERE id=? AND actual IS NULL", (units(actual), charge))

    def totals(self):
        with closing(sqlite3.connect(self.path)) as db:
            count, confirmed, pending = db.execute(
                "SELECT COUNT(*), COALESCE(SUM(actual),0), "
                "COALESCE(SUM(CASE WHEN actual IS NULL THEN reserve ELSE 0 END),0) FROM charges"
            ).fetchone()
        return {"requests": count, "confirmed_rub": f"{Decimal(confirmed)/UNITS:.6f}",
                "reserved_rub": f"{Decimal(pending)/UNITS:.6f}", "limit_rub": f"{Decimal(self.limit)/UNITS:.6f}"}


def configured_key(root, day):
    if os.environ.get("POLZA_API_KEY"):
        return os.environ["POLZA_API_KEY"]
    week = root / "W4"
    for env in (week / f"D{day - 15}" / ".env", week / ".env", root / "W1" / "D1" / ".env"):
        value = dotenv_values(env, interpolate=False).get("POLZA_API_KEY")
        if value:
            return value
    raise AgentError("Задайте POLZA_API_KEY в окружении или в .env этого дня.")


class Polza:
    def __init__(self, journal, *, day):
        self.journal = journal
        self.metrics = []
        self.first_request = None
        self.tools = []
        checkout_week = Path(__file__).resolve().parents[3]
        week = Path(os.environ.get("CHALLENGE_WEEK", checkout_week))
        self.key = configured_key(Path(os.environ.get("CHALLENGE_ENV_REPO", week.parent)), day)
        self.budget = Budget(week / ".lab" / "budget.sqlite3")
        self.identity = {"name": MODEL, "route": ROUTE}

    def __enter__(self):
        self.http = httpx.Client(timeout=httpx.Timeout(60, connect=10), follow_redirects=False)
        try:
            response = self.http.get(BASE + "/models", params={"include_providers": "true"})
            response.raise_for_status()
            catalog = next(entry for entry in response.json()["data"] if entry["id"] == MODEL)
            route = next(entry for entry in catalog["providers"] if entry["name"] == ROUTE)
            pricing = route["pricing"]
            if pricing["currency"] != "RUB" or not {"tools", "tool_choice", "max_tokens", "reasoning"} <= set(route["supported_parameters"]):
                raise ValueError
            self.context = int(route.get("context_length") or catalog["context_length"])
            self.prices = {key: Decimal(pricing[key + "_per_million"]) * Decimal("1.01")
                           for key in ("prompt", "completion")}
            if self.context <= MAX_OUTPUT or any(not v.is_finite() or v <= 0 for v in self.prices.values()):
                raise ValueError
            self.journal.record("CATALOG", {**self.identity, "context": self.context,
                                             "price_caps_rub_per_million": {k: str(v) for k, v in self.prices.items()}})
            return self
        except (httpx.HTTPError, ValueError, ArithmeticError, KeyError, StopIteration, TypeError) as exc:
            self.http.close()
            raise AgentError(f"Каталог Polza.ai не подтвердил маршрут и тариф ({type(exc).__name__}).") from None

    def __exit__(self, *exc):
        self.http.close()

    def send(self, messages):
        payload = {"model": MODEL, "messages": messages, "stream": False, "temperature": 0.1,
                   "max_tokens": MAX_OUTPUT, "reasoning": {"enabled": False},
                   "provider": {"only": [ROUTE], "allow_fallbacks": False, "require_parameters": True,
                                "max_price": {key: float(value) for key, value in self.prices.items()}}}
        if self.tools:
            payload.update(tools=self.tools, tool_choice="auto")
        serialized = json.dumps(payload, ensure_ascii=False, allow_nan=False)
        if len(serialized.encode()) + 2048 + MAX_OUTPUT > self.context:
            raise AgentError("Оценка входа превышает допустимое окно модели.")
        estimate = (self.context * self.prices["prompt"] + MAX_OUTPUT * self.prices["completion"]) / UNITS
        charge = self.budget.reserve(estimate)
        if self.first_request is None:
            self.first_request = json.loads(serialized)
        self.journal.record("REQUEST", payload)
        started = perf_counter()
        actual = None
        record = {"status": "unknown", "http_status": None, "cost_rub": None}
        try:
            response = self.http.post(BASE + "/chat/completions", json=payload,
                                      headers={"Authorization": f"Bearer {self.key}"})
            record["http_status"] = response.status_code
            response.raise_for_status()
            body = response.json()
            usage = body.get("usage") or {}
            cost = usage.get("cost_rub", usage.get("cost_rub_total", usage.get("cost")))
            if cost is not None:
                units(cost)
                actual = Decimal(str(cost))
                record["cost_rub"] = str(actual)
            record.update({key: usage.get(key) for key in ("prompt_tokens", "completion_tokens", "total_tokens")})
            choice = body["choices"][0]
            message = choice["message"]
            if body.get("model") != MODEL or choice["finish_reason"] not in ("stop", "tool_calls"):
                raise ValueError("Модель или причина остановки не совпала.")
            if message.get("role") != "assistant" or message.get("refusal"):
                raise ValueError("Некорректное сообщение ассистента.")
            result = {"role": "assistant", "content": message.get("content")}
            if message.get("tool_calls"):
                result["tool_calls"] = message["tool_calls"]
            elif choice["finish_reason"] != "stop" or not isinstance(result["content"], str) or not result["content"].strip():
                raise ValueError("Модель вернула пустой ответ.")
            safe = json.loads(json.dumps(result, ensure_ascii=False).replace(self.key, "[REDACTED]"))
            self.journal.record("RESPONSE", safe)
            record["status"] = "complete"
            return safe
        except (httpx.HTTPError, ValueError, ArithmeticError, KeyError, TypeError, IndexError, AttributeError) as exc:
            record["status"] = type(exc).__name__
            raise AgentError(f"Polza.ai: {record['status']}, HTTP {record['http_status']}. Повтор не выполнялся.") from None
        finally:
            record["seconds"] = round(perf_counter() - started, 3)
            self.budget.settle(charge, actual)
            self.metrics.append(record)
            self.journal.record("USAGE", record)
