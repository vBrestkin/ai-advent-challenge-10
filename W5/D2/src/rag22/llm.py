"""Polza GPT transport and a transactional budget shared by the RAG experiments."""
from contextlib import closing
from datetime import datetime
from decimal import Decimal, ROUND_CEILING
import json
import os
from pathlib import Path
import sqlite3
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from dotenv import dotenv_values

BASE = "https://polza.ai/api/v1"
MODEL = "openai/gpt-4.1-mini"
PROVIDER = "azure"
SCALE = 100_000_000


class BudgetExceeded(RuntimeError):
    pass


def units(value):
    value = Decimal(str(value))
    if not value.is_finite() or value < 0:
        raise ValueError("Invalid amount")
    return int((value * SCALE).to_integral_value(rounding=ROUND_CEILING))


class Budget:
    def __init__(self, path, limit=200):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.limit = units(limit)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS budget(id INTEGER PRIMARY KEY, ceiling INTEGER NOT NULL)")
            db.execute("INSERT OR IGNORE INTO budget VALUES(1, ?)", (self.limit,))
            if db.execute("SELECT ceiling FROM budget WHERE id=1").fetchone()[0] != self.limit:
                raise ValueError("Budget limit differs from the existing ledger")
            db.execute("""CREATE TABLE IF NOT EXISTS charges
                          (id INTEGER PRIMARY KEY, reservation INTEGER NOT NULL, actual INTEGER)""")

    def reserve(self, figure):
        amount = units(figure)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            total = db.execute("SELECT coalesce(sum(coalesce(actual,reservation)),0) FROM charges").fetchone()[0]
            if total + amount > self.limit:
                raise BudgetExceeded("Weekly budget limit reached before sending the request")
            return db.execute("INSERT INTO charges(reservation) VALUES(?)", (amount,)).lastrowid

    def settle(self, call, actual):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE charges SET actual=? WHERE id=? AND actual IS NULL", (units(actual), call))

    def totals(self):
        with closing(sqlite3.connect(self.path)) as db:
            count, confirmed, reserved = db.execute("""SELECT count(*), coalesce(sum(actual),0),
                coalesce(sum(CASE WHEN actual IS NULL THEN reservation ELSE 0 END),0) FROM charges""").fetchone()
        return {"requests": count, "confirmed_rub": f"{Decimal(confirmed)/SCALE:.8f}",
                "reserved_rub": f"{Decimal(reserved)/SCALE:.8f}", "limit_rub": f"{Decimal(self.limit)/SCALE:.8f}"}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        return None


class GPT:
    def __init__(self, key, ledger, log):
        self.key = key
        self.budget = ledger
        self.log = log
        self.model = MODEL
        self.provider = PROVIDER
        self.usage = []
        self.opener = build_opener(NoRedirect())
        catalog = self._request("/models?include_providers=true")
        try:
            route = next(p for m in catalog["data"] if m["id"] == self.model
                         for p in m["providers"] if p["name"] == self.provider)
            price = route["pricing"]
            if price["currency"] != "RUB" or "response_format" not in route["supported_parameters"]:
                raise ValueError("Wrong model capabilities or currency")
            self.rates = {k: Decimal(price[f"{k}_per_million"]) * Decimal("1.01")
                          for k in ("prompt", "completion")}
            if not all(Decimal(0) < value < 1000 for value in self.rates.values()):
                raise ValueError("Price outside the supported range")
        except (KeyError, StopIteration, TypeError, ArithmeticError) as exc:
            raise RuntimeError("Polza catalog does not confirm the selected route") from exc
        self._log("CATALOG", {"model": self.model, "provider": self.provider,
                              "price_caps": {k: str(v) for k, v in self.rates.items()}})

    @classmethod
    def from_env(cls):
        week = Path(__file__).resolve().parents[3]
        checkout = Path(os.environ.get("RAG_KEY_ROOT", week.parent))
        key = os.environ.get("POLZA_API_KEY") or next(
            (value for file in (checkout / "W5/.env", checkout / "W1/D1/.env")
             if (value := dotenv_values(file, interpolate=False).get("POLZA_API_KEY"))), None)
        if not key:
            raise RuntimeError("Задайте POLZA_API_KEY или настройте W5/.env")
        local = Path(os.environ.get("RAG_RUNTIME_DIR", week / ".lab"))
        local.mkdir(parents=True, exist_ok=True)
        log = local / (datetime.now().strftime("%Y-%m-%d_%H-%M-%S") + f"_{uuid4().hex[:8]}.log")
        log.touch(mode=0o600, exist_ok=False)
        return cls(key, Budget(local / "budget.sqlite3"), log)

    def _log(self, action, value):
        text = json.dumps(value, ensure_ascii=False, allow_nan=False).replace(self.key, "[REDACTED]")
        with self.log.open("a", encoding="utf-8") as stream:
            stream.write(f"{datetime.now().isoformat(timespec='seconds')} {action} {text}\n")

    def _request(self, path, payload=None):
        headers = {"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"} if payload else {}
        request = Request(BASE + path, data=payload, headers=headers)
        try:
            with self.opener.open(request, timeout=50) as response:
                return json.load(response, parse_float=Decimal)
        except HTTPError as exc:
            exc.close()
            raise RuntimeError(f"Polza HTTP {exc.code}") from None
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            raise RuntimeError(f"Polza connection/response error: {type(exc).__name__}") from None

    def ask(self, messages, *, max_tokens=500, json_mode=False):
        if type(max_tokens) is not int or not 1 <= max_tokens <= 1500:
            raise ValueError("Unsupported output bound")
        payload = {"model": self.model, "messages": messages, "max_tokens": max_tokens, "temperature": 0,
                   "provider": {"only": [self.provider], "allow_fallbacks": False, "require_parameters": True,
                                "max_price": {k: float(v) for k, v in self.rates.items()}}}
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode()
        if len(encoded) > 80000:
            raise ValueError("Request is too large for the budget bound")
        estimate = ((len(encoded) + 4096) * self.rates["prompt"] +
                    max_tokens * self.rates["completion"]) / Decimal(1_000_000)
        call = self.budget.reserve(estimate)
        self._log("REQUEST", {"id": call, **payload})
        try:
            body = self._request("/chat/completions", encoded)
            usage = body.get("usage") or {}
            cost = next((usage[k] for k in ("cost_rub", "cost_rub_total", "cost") if usage.get(k) is not None), None)
            if cost is not None:
                self.budget.settle(call, cost)
            metadata = {k: usage.get(k) for k in ("prompt_tokens", "completion_tokens", "total_tokens")}
            metadata["cost_rub"] = str(cost) if cost is not None else None
            self.usage.append(metadata)
            choice, *_ = body["choices"]
            text = choice["message"]["content"]
            if body.get("model") != self.model or choice["finish_reason"] != "stop" or not isinstance(text, str) or not text.strip():
                raise RuntimeError("Unexpected model, truncated response or empty content")
            self._log("RESPONSE", {"id": call, "usage": metadata, "text": text})
            return text.strip()
        except (RuntimeError, KeyError, ValueError, TypeError, ArithmeticError) as exc:
            self._log("ERROR", {"id": call, "error": type(exc).__name__})
            raise
