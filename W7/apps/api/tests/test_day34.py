import json

import httpx
from fastapi.testclient import TestClient
from pytest_bdd import given, scenarios, then, when

from career_api.main import create_app

scenarios("day34.feature")

ASSISTANT = "/api/v1/assistant"
CATALOG = "Какие профессии есть в мастерской?"
STEPS = "Как начать мини-пробу?"
CATALOG_ANSWER = "В мастерской пять профессий: контролёр качества, оператор ЧПУ, сварщик, кладовщик и бухгалтер."


class Provider:
    def __init__(self):
        self.requests = []
        self.failures = []

    def complete(self, request):
        self.requests.append(json.loads(request.content))
        if self.failures:
            failure = self.failures.pop(0)
            if failure == "timeout":
                raise httpx.ReadTimeout("synthetic read timeout", request=request)
            return httpx.Response(failure)
        content = CATALOG_ANSWER
        if "response_format" in self.requests[-1]:
            content = json.dumps({"answer": "Открой пробу контролёра качества.", "profession_ids": ["quality"]})
        return httpx.Response(200, json={
            "choices": [{"finish_reason": "stop", "message": {"content": content}}],
            "usage": {"prompt_tokens": 73, "completion_tokens": 20, "cost_rub": 0.01},
        })


def start(monkeypatch, tmp_path, *, peer=("testclient", 50000), **options):
    env = {
        "POLZA_API_KEY": "fixture-key",
        "POLZA_MODEL": "deepseek/deepseek-v4-flash",
        "AI_RUNTIME_ENABLED": "1",
        "AI_RUNTIME_MAX_CHARGE_RUB": "0.10",
        "AI_RUNTIME_DAILY_BUDGET_RUB": "1",
        "APP_LOG_DIR": str(tmp_path / "logs"),
        "APP_STATE_DIR": str(tmp_path / "state"),
    }
    for name, value in {**env, **options}.items():
        monkeypatch.setenv(name, value)
    model = Provider()
    return model, TestClient(create_app(ai_transport=httpx.MockTransport(model.complete)), client=peer)


def ask(client, question, session_id=None):
    response = client.post(ASSISTANT, json={"question": question, "session_id": session_id})
    assert response.status_code == 200
    return response.json()


@given("an assistant with Day 34 protections and a scripted model", target_fixture="service")
def service_normal(monkeypatch, tmp_path):
    return start(monkeypatch, tmp_path)


@given("an assistant with a daily budget for a single paid attempt", target_fixture="service")
def service_budget(monkeypatch, tmp_path):
    return start(monkeypatch, tmp_path, AI_RUNTIME_DAILY_BUDGET_RUB="0.10")


@given("an assistant with a one-request session quota", target_fixture="service")
def service_quota(monkeypatch, tmp_path):
    return start(monkeypatch, tmp_path, AI_RUNTIME_REQUEST_LIMIT="1")


@when("two visitors ask the same public catalog question", target_fixture="replies")
def two_visitors(service):
    _, client = service
    return [ask(client, CATALOG), ask(client, CATALOG)]


@then("the cheap model is called once without tools")
def cached(service):
    model, _ = service
    request, = model.requests
    assert request["model"] == "mistralai/mistral-nemo"
    assert "tools" not in request
    assert request["provider"]["max_price"]["request"] == 0.1


@then("each visitor receives their own session and an empty plan")
def output_isolated(replies):
    assert replies[0]["session_id"] != replies[1]["session_id"]
    for reply in replies:
        assert reply["kind"] == "answer"
        assert not reply["plan"] and reply["proposal"] is None
        assert "сварщик" in reply["message"].lower()


@when("the provider times out before returning the public FAQ", target_fixture="response")
def timeout_once(service):
    model, client = service
    model.failures.append("timeout")
    return ask(client, CATALOG)


@then("the assistant answers after one recorded repeat")
def retry(service, response):
    model, client = service
    assert response["kind"] == "answer"
    assert len(model.requests) == 2
    measured = client.get("/internal/monitoring/summary").json()["model"]
    assert (measured["calls"], measured["retries"], measured["errors"]) == (2, 1, 1)


@when("the provider is unavailable for a trial request", target_fixture="response")
def provider_unavailable(service):
    model, client = service
    model.failures.extend([503, 503])
    return ask(client, "Найди профессию, где проверяют ширину подставки, и открой её экранную пробу.")


@then("the visitor gets a clear local response without a plan change")
def degraded(service, response):
    model, _ = service
    assert len(model.requests) == 2
    assert response["kind"] == "tool_error"
    assert "недоступен" in response["message"] and "каталог" in response["message"].lower()
    assert not response["plan"] and response["proposal"] is None


@when("a catalog response spends the available budget")
def spend(service):
    _, client = service
    assert ask(client, CATALOG)["kind"] == "answer"


@then("the legacy recommendation responds without another paid attempt")
def legacy_budget(service):
    model, client = service
    reply = client.post("/api/v1/recommendations", json={"question": "Люблю искать расхождения."})
    assert reply.status_code == 200 and reply.json()["mode"] == "demo"
    assert "бюджет" in reply.json()["answer"].lower() and len(model.requests) == 1
    requests = client.get("/internal/monitoring/summary").json()["requests"]
    assert (requests["count"], requests["monitored"], requests["limited"], requests["errors"]) == (2, 1, 1, 0)


@when("one visitor sends two different public FAQ questions in their session", target_fixture="response")
def same_visitor(service):
    _, client = service
    first = ask(client, CATALOG)
    return ask(client, STEPS, first["session_id"])


@then("the second question gets a useful quota message without a model call")
def session_quota(service, response):
    model, _ = service
    assert "лимит" in response["message"].lower() and len(model.requests) == 1


@given("a legacy API behind the site proxy with a one-request quota", target_fixture="service")
def service_edge(monkeypatch, tmp_path):
    return start(monkeypatch, tmp_path, peer=("172.20.0.7", 10000),
                 AI_RUNTIME_REQUEST_LIMIT="1", AI_RUNTIME_USE_EDGE_IDENTITY="1")


@when("two client addresses use the legacy API and the first repeats", target_fixture="legacy_replies")
def edge_callers(service):
    _, client = service
    return [client.post("/api/v1/recommendations", headers={"X-Forwarded-For": addr},
                        json={"question": "Люблю проверять детали."}).json()
            for addr in ("203.0.113.11", "203.0.113.12", "203.0.113.11")]


@then("each client gets one model call before the repeated request is limited")
def verify_separate_visitors(service, legacy_replies):
    assert len(service[0].requests) == 2
    assert [reply["mode"] for reply in legacy_replies] == ["ai", "ai", "demo"]
    assert "лимит" in legacy_replies[-1]["answer"].lower()
