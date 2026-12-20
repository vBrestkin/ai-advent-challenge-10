from decimal import Decimal
import sqlite3
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
from pytest_bdd import given, scenarios, then, when

from career_api.day34_canary import day34_router
from career_api.monitoring import Monitoring
from career_api.runtime_limits import RuntimeConfig, RuntimeLimits
from career_api.settings import Settings

scenarios("day34_canary.feature")

ENDPOINT = "/internal/monitoring/day34"


def launch(monkeypatch, tmp_path, *, fixtures=False, budget="1", transport=None):
    monkeypatch.delenv("AI_BASE_URL", raising=False)
    monkeypatch.setenv("POLZA_API_KEY", "fixture-data-only")
    monkeypatch.setenv("AI_DAY34_MODEL_FIXTURE", "1" if fixtures else "0")
    monkeypatch.setenv("APP_STATE_DIR", str(tmp_path / "state"))
    settings = Settings.from_env()
    runtime = RuntimeLimits(RuntimeConfig(daily_budget_rub=Decimal(budget)), settings.state_dir)
    monitor = Monitoring(tmp_path / "monitoring", settings.monitoring_pricing)
    requests = []

    def upstream(request):
        requests.append(request)
        if transport is None:
            raise AssertionError("An isolated scenario attempted to contact the provider.")
        return transport(request)

    app = FastAPI()
    app.include_router(day34_router(settings, runtime, monitor, httpx.MockTransport(upstream), lambda *_: None))
    return TestClient(app), monitor, settings.state_dir, requests


def post(client, run_id, *, scenario="catalog", client_id="sample-01", variant="optimized", fault="none", **extra):
    return client.post(ENDPOINT, json={
        "run_id": str(run_id), "client_id": client_id, "scenario": scenario, "variant": variant, "fault": fault, **extra,
    })


@given("an isolated benchmark endpoint with a model fixture", target_fixture="service")
def fixture_server(monkeypatch, tmp_path):
    return launch(monkeypatch, tmp_path, fixtures=True)


@given("an isolated benchmark endpoint with no fixture for healthy requests", target_fixture="service")
def controlled_server(monkeypatch, tmp_path):
    return launch(monkeypatch, tmp_path)


@given("an isolated benchmark endpoint with a protected scripted paid provider", target_fixture="service")
def paid_server(monkeypatch, tmp_path):
    def paid(_request):
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "Пять профессий: контролёр качества, оператор ЧПУ, сварщик, кладовщик и бухгалтер."},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 60, "completion_tokens": 18, "cost_rub": "0.046"},
        })
    return launch(monkeypatch, tmp_path, budget="0.10", transport=paid)


@when("two visitors repeat a public FAQ and then it is requested in a new run", target_fixture="replies")
def run_faq(service):
    client = service[0]
    run_id = uuid4()
    responses = [post(client, run_id), post(client, run_id, client_id="sample-02"), post(client, uuid4())]
    assert [response.status_code for response in responses] == [200, 200, 200]
    return [response.json() for response in responses]


@then("the cache is cold then warm and cold again")
def cache_isolated(replies):
    assert [reply["measurements"]["cache"] for reply in replies] == ["miss", "hit", "miss"]
    assert [reply["measurements"]["calls"] for reply in replies] == [1, 0, 1]
    assert all(reply["quality_ok"] and reply["kind"] == "answer" for reply in replies)
    assert all(reply["measurements"]["billed_cost_micros"] == 0 for reply in replies)
    assert all("session_id" not in reply and "plan" not in reply for reply in replies)


@then("the measurements are isolated from production without writing a session database")
def monitor_isolated(service):
    _, monitor, state_dir, requests = service
    assert monitor.summary(5, "production")["requests"]["count"] == 0
    assert monitor.summary(5, "canary")["requests"]["count"] == 3
    assert not (state_dir / "assistant.sqlite3").exists()
    assert not requests


@when("the trial loses its first model reply", target_fixture="reply")
def timeout(service):
    return post(service[0], uuid4(), scenario="trial", fault="timeout_once").json()


@then("the trial succeeds after one measured retry without a paid call")
def retry(reply, service):
    assert reply["kind"] == "answer" and reply["quality_ok"]
    assert [event["tool"] for event in reply["trace"]] == ["find_professions", "get_trial"]
    metrics = reply["measurements"]
    assert (metrics["calls"], metrics["retries"], metrics["model_errors"]) == (4, 1, 1)
    assert metrics["billed_cost_micros"] == 0
    assert not service[-1]


@when("the trial provider is marked unavailable", target_fixture="reply")
def outage(service):
    response = post(service[0], uuid4(), scenario="trial", fault="unavailable")
    assert response.status_code == 200
    return response.json()


@then("the visitor gets the local explanation and measured failed attempts")
def fallback(reply, service):
    assert reply["kind"] == "degraded" and not reply["quality_ok"]
    assert "недоступен" in reply["message"] and "каталог" in reply["message"].lower()
    assert not reply["trace"]
    metrics = reply["measurements"]
    assert (metrics["calls"], metrics["retries"], metrics["model_errors"]) == (2, 1, 2)
    assert not service[-1]


@when("two different runs ask for two fresh public FAQs", target_fixture="replies")
def budget(service):
    return [post(service[0], uuid4()).json() for _ in range(2)]


@then("only one provider request is allowed and the second reports the budget limit")
def billed(replies, service):
    assert replies[0]["kind"] == "answer" and replies[0]["measurements"]["billed_cost_micros"] == 46_000
    assert replies[1]["kind"] == "budget" and replies[1]["measurements"]["calls"] == 0
    assert len(service[-1]) == 1


@when("the client submits an unsupported scenario or a free-form question", target_fixture="replies")
def bad_request(service):
    return [
        post(service[0], uuid4(), scenario="custom"),
        post(service[0], uuid4(), question="This must never reach the provider."),
    ]


@then("the endpoint rejects both requests without contacting the provider")
def rejected(replies, service):
    assert [reply.status_code for reply in replies] == [422, 422]
    assert not service[-1]


@when("the canary fills the quota and the budget in isolated controls", target_fixture="replies")
def control_limits(service):
    client = service[0]
    run_id = uuid4()
    limited = [post(client, run_id, fault=fault).json() for fault in ("quota_limit", "budget_limit")]
    with sqlite3.connect(service[2] / "ai-runtime.sqlite3") as db:
        assert db.execute("SELECT count(*) FROM visitor_quota").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM daily_spend").fetchone() == (0,)
    return [*limited, post(client, run_id).json()]


@then("each limit returns a useful reply with zero attempts and the regular request still works")
def limits_recovered(replies, service):
    quota, budget, regular = replies
    assert [entry["kind"] for entry in replies] == ["quota", "budget", "answer"]
    assert [entry["provider_mode"] for entry in replies] == ["fixture", "fixture", "live"]
    assert "лимит" in quota["message"].lower() and "бюджет" in budget["message"].lower()
    assert all(entry["measurements"]["calls"] == 0 and not entry["models"] for entry in (quota, budget))
    assert len(service[-1]) == 1 and regular["quality_ok"]


@when("I check the provider mode without posting measurements", target_fixture="ready")
def query_mode(service):
    return service[0].get(ENDPOINT)


@then("the endpoint reports the active fixture without contacting the model")
def active_mode(ready, service):
    assert ready.status_code == 200 and ready.json() == {"provider_mode": "fixture"}
    assert not service[-1] and service[1].summary(5, "canary")["requests"]["count"] == 0
