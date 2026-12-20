import json

import httpx
import pytest
from fastapi.testclient import TestClient
from pytest_bdd import given, scenarios, then, when

from career_api.main import create_app

scenarios("monitoring.feature")

MODEL_KEY = "synthetic-observability-key-example"
QUESTION = "Хочу проверить ширину подставки. Личное сообщение для теста."
SUMMARY = "/internal/monitoring/summary"
CANARY = "/internal/monitoring/canary"


class Model:
    def __init__(self):
        self.replies = []
        self.transport = httpx.MockTransport(self.send)

    def send(self, request):
        value = self.replies.pop(0)
        if value is None:
            raise httpx.ReadTimeout("private timeout", request=request)
        return httpx.Response(200, json=value)

    def client(self):
        return TestClient(create_app(ai_transport=self.transport))

    def find_trial(self):
        self.replies.extend([
            completion({"tool_calls": [call("find_professions", {"query": "ширина подставки"})]}, billed="0.0135"),
            completion({"tool_calls": [call("get_trial", {"profession_id": "quality"})]}),
            completion({"content": "Открой экранную пробу."}, usage=False),
        ])


def call(name, args):
    return {"id": name, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def completion(message, *, billed=None, usage=True):
    result = {"choices": [{"finish_reason": "tool_calls" if "tool_calls" in message else "stop", "message": message}]}
    if usage:
        result["usage"] = {"prompt_tokens": 400, "completion_tokens": 100}
        if billed is not None:
            result["usage"]["cost_rub"] = billed
    return result


@given("an isolated monitored service with a scripted provider", target_fixture="service")
def isolate(monkeypatch, tmp_path):
    monkeypatch.delenv("AI_BASE_URL", raising=False)
    monkeypatch.setenv("POLZA_API_KEY", MODEL_KEY)
    monkeypatch.setenv("POLZA_PRICE_INPUT_RUB_PER_MILLION", "5")
    monkeypatch.setenv("POLZA_PRICE_OUTPUT_RUB_PER_MILLION", "10")
    monkeypatch.setenv("APP_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("APP_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("MONITORING_STATE_DIR", str(tmp_path / "metrics"))
    model = Model()
    return model, model.client()


def summary(client, scope="production"):
    response = client.get(SUMMARY, params={"minutes": 60, "scope": scope})
    assert response.status_code == 200
    return response.json()


@when("an assistant finds a profession and opens the trial with two tools", target_fixture="answer")
def normal(service):
    model, client = service
    model.find_trial()
    result = client.post("/api/v1/assistant", json={"question": QUESTION})
    assert result.status_code == 200
    return result.json()


@then("the summary connects two tools and three provider calls without retries")
def check_chain(service, answer):
    assert [item["status"] for item in answer["trace"]] == ["ok", "ok"]
    metrics = summary(service[1])
    assert metrics["requests"]["count"] == 1
    assert metrics["requests"]["errors"] == 0
    assert metrics["model"]["calls"] == 3
    assert metrics["model"]["retries"] == 0
    assert metrics["model"]["prompt_tokens"] == 800
    assert metrics["model"]["completion_tokens"] == 200
    assert {item["name"]: item["calls"] for item in metrics["tools"]} == {"find_professions": 1, "get_trial": 1}
    detail, = metrics["timeline"]
    assert [item["name"] for item in detail["tools"]] == ["find_professions", "get_trial"]
    assert len(detail["model_attempts"]) == 3
    assert detail["model_attempts"][0]["prompt_tokens"] == 400
    assert detail["model_attempts"][0]["billed_cost_rub"] == pytest.approx(0.0135)
    assert detail["model_attempts"][1]["estimated_cost_rub"] == pytest.approx(0.003)
    assert detail["model_attempts"][2]["cost_rub"] is None
    assert detail["request_id"] != answer["session_id"]


@then("it reports billed and estimated costs without user content")
def check_cost(service, answer, tmp_path):
    metrics = summary(service[1])
    assert metrics["model"]["cost_rub"] == pytest.approx(0.0165)
    assert metrics["model"]["billed_cost_rub"] == pytest.approx(0.0135)
    assert metrics["model"]["estimated_cost_rub"] == pytest.approx(0.003)
    assert metrics["model"]["unpriced_calls"] == 1
    assert metrics["expensive"][0]["request_id"] == metrics["slow"][0]["request_id"]
    database = (tmp_path / "metrics" / "monitoring.sqlite3").read_bytes()
    for value in (QUESTION, MODEL_KEY, answer["session_id"], "ширина подставки"):
        assert value.encode() not in database


@then("the exported metrics survive a process restart")
def check_restart(service):
    restarted = service[0].client()
    response = restarted.get("/metrics")
    assert response.status_code == 200
    lines = response.text.splitlines()
    assert 'career_model_attempts_total{scope="production",status="ok"} 3' in lines
    assert 'career_model_tokens_total{scope="production",direction="prompt"} 800' in lines
    assert 'career_tool_calls_total{scope="production",tool="get_trial",status="ok"} 1' in lines
    assert summary(restarted)["requests"]["count"] == 1


@when("a synthetic trial is opened once successfully and once with an injected failure", target_fixture="canary")
def canary(service):
    model, client = service
    replies = []
    for fault in (False, True):
        model.find_trial()
        response = client.post(CANARY, json={"fault": fault})
        assert response.status_code == 200
        replies.append(response.json())
    return replies


@then("the summary isolates the failed trial from the successful search and model calls")
def check_canary(service, canary):
    assert [item["kind"] for item in canary] == ["answer", "tool_error"]
    metrics = summary(service[1], "canary")
    assert metrics["requests"]["errors"] == 1
    assert metrics["requests"]["error_rate"] == 0.5
    assert metrics["model"]["calls"] == 6
    assert metrics["model"]["errors"] == 0
    assert {item["name"]: item["errors"] for item in metrics["tools"]} == {"find_professions": 0, "get_trial": 1}
    assert metrics["timeline"][0]["status"] == "tool_error"
    assert "session_id" not in canary[0] and "plan" not in canary[0]


@then("production metrics contain no canary requests")
def check_isolation(service):
    assert summary(service[1])["requests"]["count"] == 0


@when("the model times out responding to a recommendation")
def timeout(service):
    model, client = service
    model.replies.append(None)
    response = client.post("/api/v1/recommendations", json={"question": QUESTION})
    assert response.status_code == 504


@then("the inquiry records one failed model attempt with unknown cost")
def check_timeout(service):
    metrics = summary(service[1])
    assert metrics["requests"]["errors"] == 1
    assert metrics["model"]["calls"] == 1
    assert metrics["model"]["errors"] == 1
    assert metrics["model"]["unpriced_calls"] == 1
    assert metrics["expensive"] == []
    assert metrics["timeline"][0]["model_attempts"][0]["status"] == "timeout"
    assert metrics["timeline"][0]["kind"] == "recommendation"


@when("the model answers a synthetic query without calling tools", target_fixture="incomplete")
def skip_trial(service):
    model, client = service
    model.replies.append(completion({"content": "Попробуйте выбрать профессию."}))
    response = client.post(CANARY, json={"fault": False})
    assert response.status_code == 200
    return response.json()


@then("the probe exposes an incomplete run")
def check_incomplete(service, incomplete):
    assert incomplete["kind"] == "probe_incomplete"
    assert summary(service[1], "canary")["requests"]["errors"] == 1


@when("the monitoring database location becomes unavailable")
def block_storage(tmp_path):
    (tmp_path / "metrics").touch()


@then("the assistant still answers and the failure is logged without user content")
def check_fail_open(service, tmp_path):
    model, client = service
    model.find_trial()
    result = client.post("/api/v1/assistant", json={"question": QUESTION})
    assert result.status_code == 200
    assert result.json()["kind"] == "answer"
    assert client.get(SUMMARY).status_code == 503
    logs = "".join(file.read_text() for file in (tmp_path / "logs").glob("*.log"))
    assert "monitoring.write_failed scope=production kind=assistant" in logs
    assert QUESTION not in logs and MODEL_KEY not in logs
