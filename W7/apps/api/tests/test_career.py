import json
import re

import httpx
from fastapi.testclient import TestClient
from pytest_bdd import given, scenarios, then, when

from career_api.main import create_app

scenarios("career.feature")

QUESTION = "Люблю проверять размеры. Подскажи роль."
KEY = "made-up-test-key-not-for-logs"
MODEL = "example/test-model"
ANSWER = "Попробуй сравнить две карточки изделия и найти расхождения."
ROLE_IDS = ["quality", "cnc", "welder", "warehouse", "accounting"]


def _valid_completion():
    return _completion({"answer": ANSWER, "profession_ids": ["quality"]})


def _completion(content, *, finish_reason="stop"):
    return httpx.Response(200, json={"choices": [{"finish_reason": finish_reason,
                                                   "message": {"content": json.dumps(content)}}]})


@given("the demo server is configured for this release", target_fixture="demo")
def demo_server(monkeypatch, tmp_path):
    monkeypatch.delenv("POLZA_API_KEY", raising=False)
    monkeypatch.delenv("AI_BASE_URL", raising=False)
    monkeypatch.setenv("APP_LOG_DIR", str(tmp_path))
    monkeypatch.setenv("APP_VERSION", "test-release")
    return TestClient(create_app())


@given("an AI server with the model transport under observation", target_fixture="ai")
def ai_server(monkeypatch, tmp_path):
    monkeypatch.delenv("AI_BASE_URL", raising=False)
    return _watched_server(monkeypatch, tmp_path)


def _watched_server(monkeypatch, tmp_path):
    monkeypatch.setenv("POLZA_API_KEY", KEY)
    monkeypatch.setenv("POLZA_MODEL", MODEL)
    monkeypatch.setenv("APP_LOG_DIR", str(tmp_path))
    requests = []
    replies = []

    def send(request):
        requests.append(request)
        reply = replies.pop(0) if replies else _valid_completion()
        if isinstance(reply, Exception):
            raise reply
        return reply

    client = TestClient(create_app(ai_transport=httpx.MockTransport(send)))
    return client, requests, replies


@given("an AI server backed by a local Ollama endpoint", target_fixture="ai")
def ollama_server(monkeypatch, tmp_path):
    monkeypatch.setenv("AI_BASE_URL", "http://127.0.0.1:11556/v1/")
    return _watched_server(monkeypatch, tmp_path)


@when("a client opens the career catalog", target_fixture="catalog_response")
def open_catalog(demo):
    return demo.get("/api/v1/professions")


@then("the catalog describes five roles and each trial has a valid answer")
def check_catalog(catalog_response):
    assert catalog_response.status_code == 200
    data = catalog_response.json()
    assert "24" in data["order"]["summary"]
    assert [role["id"] for role in data["professions"]] == ROLE_IDS
    for role in data["professions"]:
        assert len(role["activities"]) >= 2
        assert role["interests"] and role["question"]
        trial = role["trial"]
        assert len(trial["options"]) >= 2
        assert 0 <= trial["correct_index"] < len(trial["options"])
        assert trial["prompt"] and trial["explanation"]


@then("the health endpoint identifies this release")
def check_health(demo):
    assert demo.get("/healthz").json() == {"status": "ok", "version": "test-release"}


@when("a client asks what role fits organizing stock", target_fixture="recommendation")
def ask_demo(demo):
    return demo.post("/api/v1/recommendations", json={"question": "Люблю раскладывать товар на складе"})


@then("the answer recommends the warehouse role in demo mode")
def check_demo(recommendation):
    assert recommendation.status_code == 200
    assert recommendation.json()["mode"] == "demo"
    assert recommendation.json()["profession_ids"] == ["warehouse"]
    assert "кладовщик" in recommendation.json()["answer"].lower()


@when("a client submits blank, oversized, and malformed questions", target_fixture="rejections")
def send_invalid(ai):
    client, _, _ = ai
    return [client.post("/api/v1/recommendations", json=body) for body in (
        {"question": "  "}, {"question": "х" * 401}, {"question": 123},
        {"question": QUESTION, "ai_base_url": "http://127.0.0.1:1"},
    )]


@then("each validation failure is controlled and there was no model call")
def check_rejections(ai, rejections):
    _, requests, _ = ai
    assert len(requests) == 0
    for response in rejections:
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)
        assert QUESTION not in response.text


@when("a client sends a valid question", target_fixture="recommendation")
def ask_ai(ai):
    client, _, _ = ai
    return client.post("/api/v1/recommendations", json={"question": QUESTION})


@then("the upstream request uses the configured model and constrained JSON mode")
def check_upstream_request(ai):
    _, requests, _ = ai
    request, = requests
    assert str(request.url) == "https://polza.ai/api/v1/chat/completions"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    body = json.loads(request.content)
    assert body["model"] == MODEL
    assert body["response_format"] == {"type": "json_object"}
    assert 1 <= body["max_tokens"] <= 400
    assert body["messages"][-1] == {"role": "user", "content": QUESTION}
    instruction = body["messages"][0]["content"]
    assert '"profession_ids": []' in instruction
    assert set(ROLE_IDS).issubset(instruction.split('"'))


@then("the reply exposes only the public grounded recommendation")
def check_recommendation(recommendation):
    assert recommendation.status_code == 200
    assert recommendation.json() == {"answer": ANSWER, "profession_ids": ["quality"], "mode": "ai"}


@given("the upstream model selects no role but adds speculative prose")
def provider_no_matches(ai):
    _, _, replies = ai
    replies.append(_completion({"answer": "В этом случае можно рассмотреть все профессии.", "profession_ids": []}))


@then("the client sees a short clarification with an empty list of roles")
def check_no_matches(recommendation):
    assert recommendation.status_code == 200
    assert recommendation.json() == {
        "answer": "Какая работа в мастерской кажется тебе интересной? Можно начать с любой карточки.",
        "profession_ids": [],
        "mode": "ai",
    }


@then("the dated log records the event without credentials or question text")
def check_log(tmp_path):
    log, = tmp_path.glob("*.log")
    assert re.match(r"\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}", log.name)
    entries = log.read_text(encoding="utf-8")
    assert "recommendations." in entries
    assert QUESTION not in entries
    assert KEY not in entries


@when("the upstream response is slow, unreachable, erroneous, or invalid", target_fixture="failure_responses")
def provoke_errors(ai):
    client, _, replies = ai
    replies.extend([
        httpx.ReadTimeout(KEY), httpx.ConnectError(KEY), httpx.Response(503, text=KEY),
        _completion({"answer": ANSWER, "profession_ids": ["unknown"]}),
        _completion({"answer": ANSWER, "profession_ids": ["quality"]}, finish_reason="length"),
        httpx.Response(200, text=KEY),
    ])
    return [client.post("/api/v1/recommendations", json={"question": QUESTION}) for _ in range(len(replies))]


@then("each failure is reported with a stable status and a public explanation")
def check_failures(failure_responses):
    assert [r.status_code for r in failure_responses] == [504, 502, 502, 502, 502, 502]
    for response in failure_responses:
        assert isinstance(response.json()["detail"], str)
        assert KEY not in response.text
        assert QUESTION not in response.text


@then("the result uses AI mode and the request never carries the cloud credential")
def check_ollama(ai, recommendation):
    _, requests, _ = ai
    request, = requests
    assert recommendation.status_code == 200
    assert recommendation.json()["mode"] == "ai"
    assert str(request.url) == "http://127.0.0.1:11556/v1/chat/completions"
    assert "authorization" not in request.headers
    body = json.loads(request.content)
    assert body["reasoning_effort"] == "none"
    assert body["response_format"]["type"] == "json_schema"
    schema = body["response_format"]["json_schema"]["schema"]
    assert schema["properties"]["profession_ids"]["items"]["enum"] == ROLE_IDS
