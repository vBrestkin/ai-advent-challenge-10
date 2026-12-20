from collections import deque
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pytest_bdd import given, scenarios, then, when

from career_api.main import create_app


scenarios("assistant.feature")

ASSISTANT = "/api/v1/assistant"
QUESTION = "Хочу проверить ширину подставки и открыть пробу. Не записывай фразу в журнал."
KEY = "synthetic-assistant-transport-key"


def tool(name, arguments, call_id):
    return {"finish_reason": "tool_calls", "message": {"role": "assistant", "content": None, "tool_calls": [
        {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}},
    ]}}


def answer(content="Подходит учебная проба контролёра качества."):
    return {"finish_reason": "stop", "message": {"role": "assistant", "content": content}}


def search_call():
    return tool("find_professions", {"query": "проверять ширину подставок и искать расхождения"}, "find-1")


class ScriptedModel:
    def __init__(self):
        self.replies = deque()
        self.requests = []
        self.transport = httpx.MockTransport(self.send)

    def send(self, request):
        assert request.headers["authorization"] == f"Bearer {KEY}"
        body = json.loads(request.content)
        assert body["tool_choice"] == "auto"
        self.requests.append(body)
        value = self.replies.popleft()
        if isinstance(value, httpx.Response):
            return value
        return httpx.Response(200, json={"choices": [value], "usage": {"prompt_tokens": 71, "completion_tokens": 12}})

    def client(self, **options):
        return TestClient(create_app(ai_transport=self.transport, **options))


@pytest.fixture
def assistant(monkeypatch, tmp_path):
    monkeypatch.delenv("AI_BASE_URL", raising=False)
    monkeypatch.setenv("POLZA_API_KEY", KEY)
    monkeypatch.setenv("APP_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("APP_LOG_DIR", str(tmp_path / "logs"))
    model = ScriptedModel()
    return model, model.client()


@given("a career assistant with an observed model transport")
def agent_server(assistant):
    return assistant


def ask(client, question, session=None):
    result = client.post(ASSISTANT, json={"question": question, "session_id": session})
    assert result.status_code == 200, result.text
    return result.json()


def plan(client, session):
    result = client.get(ASSISTANT + "/plan", headers={"X-Career-Session": session})
    assert result.status_code == 200, result.text
    return result.json()["plan"]


def decide(client, session, action_id, decision):
    return client.post(f"{ASSISTANT}/actions/{action_id}", json={"session_id": session, "decision": decision})


@when("the model requests a search and then the trial it found", target_fixture="reply")
def ask_trial(assistant):
    model, client = assistant
    model.replies.extend([search_call(), tool("get_trial", {"profession_id": "quality"}, "trial-1"),
                          answer("Подходит **учебная проба** контролёра качества.")])
    return ask(client, QUESTION)


@then("both confirmed tool results reach the model with matching call IDs")
def check_sequence(assistant, reply):
    model, _ = assistant
    assert [event["tool"] for event in reply["trace"]] == ["find_professions", "get_trial"]
    assert all(event["status"] == "ok" for event in reply["trace"])
    initial, second, third = model.requests
    assert "response_format" not in initial
    assert second["messages"][-2]["tool_calls"][0]["id"] == "find-1"
    assert second["messages"][-1]["tool_call_id"] == "find-1"
    assert "quality" in second["messages"][-1]["content"]
    assert third["messages"][-2]["tool_calls"][0]["id"] == "trial-1"
    assert third["messages"][-1]["tool_call_id"] == "trial-1"
    assert "252" in third["messages"][-1]["content"]


@then("the reply includes the real role and a curated source")
def check_grounding(reply, tmp_path):
    assert reply["kind"] == "answer"
    assert reply["profession_ids"][0] == "quality"
    assert reply["proposal"] is None and reply["plan"] == []
    assert any(source["id"].startswith("quality-") and source["excerpt"] for source in reply["sources"])
    journal = "".join(log.read_text() for log in Path(tmp_path / "logs").glob("*.log"))
    assert "find_professions" in journal and "prompt_tokens=71" in journal
    assert QUESTION not in journal and KEY not in journal and reply["session_id"] not in journal


@then("the learner sees a plain text introduction without a solved trial in the source")
def check_trial_introduction(reply):
    assert reply["message"] == "Подходит учебная проба контролёра качества."
    width_card = next(source for source in reply["sources"] if source["id"] == "quality-width")
    assert "249 до 251 мм" in width_card["excerpt"] and "252" not in width_card["excerpt"]


@when("a vague question is followed by an interest and a related follow-up", target_fixture="thread")
def clarify_then_continue(assistant):
    model, client = assistant
    model.replies.extend([answer("Что из занятий тебе нравится?"), search_call(), answer(),
                          tool("get_trial", {"profession_id": "quality"}, "trial-2"), answer()])
    initial = ask(client, "Что выбрать?")
    clarified = ask(client, QUESTION, initial["session_id"])
    follow_up = ask(client, "А какая у неё проба?", initial["session_id"])
    return initial, clarified, follow_up


@then("the first reply asks for clarification and the follow-up can open the earlier trial")
def check_thread(thread):
    initial, clarified, follow_up = thread
    assert initial["kind"] == "clarification" and initial["profession_ids"] == []
    assert clarified["kind"] == "answer" and follow_up["kind"] == "answer"
    assert initial["session_id"] == follow_up["session_id"]
    assert follow_up["trace"] == [{"tool": "get_trial", "status": "ok"}]


@when("the model asks to open a role it did not retrieve", target_fixture="reply")
def invalid_tool(assistant):
    model, client = assistant
    model.replies.extend([tool("get_trial", {"profession_id": "unknown"}, "bad-1"), answer("Успешно открыл пробу")])
    return ask(client, "Покажи пробу для моего интереса.")


@then("the model receives a structured tool error and the client sees a truthful status")
def check_tool_error(assistant, reply):
    model, _ = assistant
    assert reply["kind"] == "tool_error" and "Успешно" not in reply["message"]
    assert reply["trace"] == [{"tool": "get_trial", "status": "error"}]
    assert reply["profession_ids"] == [] and reply["plan"] == []
    assert json.loads(model.requests[-1]["messages"][-1]["content"])["ok"] is False


@when("the model proposes saving a found trial", target_fixture="proposal")
def propose_save(assistant):
    model, client = assistant
    model.replies.extend([search_call(), tool("get_trial", {"profession_id": "quality"}, "trial-1"),
                          tool("propose_save_trial", {"profession_id": "quality"}, "save-1"), answer("Уже сохранил")])
    return ask(client, "Хочу проверить ширину подставки. Предложи сохранить подходящую пробу.")


@then("the plan is empty and another session cannot confirm the proposal")
def check_isolation(assistant, proposal):
    model, client = assistant
    assert proposal["kind"] == "confirmation" and "Уже сохранил" not in proposal["message"]
    assert proposal["proposal"]["operation"] == "save" and proposal["plan"] == []
    assert proposal["trace"][-1] == {"tool": "propose_save_trial", "status": "pending"}
    assert plan(client, proposal["session_id"]) == []
    model.replies.append(answer("Что хочется попробовать?"))
    outsider = ask(client, "Что выбрать?")["session_id"]
    assert decide(client, outsider, proposal["proposal"]["id"], "confirm").status_code == 404


@then("confirming twice saves exactly one trial across application restarts")
def confirm_twice(assistant, proposal):
    model, client = assistant
    sid, aid = proposal["session_id"], proposal["proposal"]["id"]
    first = decide(client, sid, aid, "confirm")
    restarted = model.client()
    second = decide(restarted, sid, aid, "confirm")
    assert first.status_code == second.status_code == 200
    assert first.json()["plan"] == second.json()["plan"] == plan(restarted, sid)
    assert [(item["profession_id"], item["status"]) for item in first.json()["plan"]] == [("quality", "want_to_try")]


@when("a saved trial is followed by a proposal to mark it done", target_fixture="proposal")
def propose_update(assistant):
    model, client = assistant
    saved = propose_save(assistant)
    sid = saved["session_id"]
    assert decide(client, sid, saved["proposal"]["id"], "confirm").status_code == 200
    model.replies.extend([tool("read_plan", {}, "read-1"), tool("propose_update_trial", {
        "profession_id": "quality", "status": "done",
    }, "update-1"), answer()])
    return ask(client, "Отметь мою пробу выполненной.", sid)


@then("cancelling twice keeps the original trial status")
def cancel_update(assistant, proposal):
    _, client = assistant
    assert proposal["proposal"]["operation"] == "update"
    sid, aid = proposal["session_id"], proposal["proposal"]["id"]
    assert decide(client, sid, aid, "cancel").status_code == 200
    assert decide(client, sid, aid, "cancel").status_code == 200
    assert decide(client, sid, aid, "confirm").status_code == 409
    assert plan(client, sid)[0]["status"] == "want_to_try"


@when("a save proposal passes its confirmation deadline", target_fixture="proposal")
def expire_proposal(assistant, monkeypatch):
    from career_api import assistant_store

    monkeypatch.setattr(assistant_store, "time", lambda: 1000)
    proposal = propose_save(assistant)
    monkeypatch.setattr(assistant_store, "time", lambda: 2000)
    return proposal


@then("confirmation is rejected and the plan remains empty")
def check_expiry(assistant, proposal):
    _, client = assistant
    assert decide(client, proposal["session_id"], proposal["proposal"]["id"], "confirm").status_code == 410
    assert plan(client, proposal["session_id"]) == []


def test_count_uses_ids_from_a_real_search(assistant):
    model, client = assistant
    model.replies.extend([search_call(), tool("count_trials", {"profession_ids": ["quality"]}, "count-1"), answer()])
    reply = ask(client, QUESTION)
    assert reply["trace"][-1] == {"tool": "count_trials", "status": "ok"}
    assert json.loads(model.requests[-1]["messages"][-1]["content"])["count"] == 1


def test_provider_error_does_not_expose_response_body(assistant):
    model, client = assistant
    model.replies.append(httpx.Response(503, text=KEY))
    response = client.post(ASSISTANT, json={"question": QUESTION})
    assert response.status_code == 502 and KEY not in response.text


def test_a_dependency_failure_reaches_the_model_and_client(assistant):
    model, _ = assistant

    def fail_trial(name):
        if name == "get_trial":
            raise RuntimeError(KEY)

    client = model.client(assistant_tool_hook=fail_trial)
    model.replies.extend([search_call(), tool("get_trial", {"profession_id": "quality"}, "fail-2"), answer()])
    result = ask(client, QUESTION)
    upstream = json.loads(model.requests[-1]["messages"][-1]["content"])
    assert upstream["ok"] is False and KEY not in upstream["error"]
    assert result["kind"] == "tool_error" and result["proposal"] is None


def test_tool_loop_stops_after_three_completed_tools(assistant):
    model, client = assistant
    for number in range(1, 5):
        model.replies.append(tool("find_professions", {"query": "ширина"}, f"find-{number}"))
    result = ask(client, QUESTION)
    assert len(model.requests) == 4 and len(result["trace"]) == 3
    assert result["kind"] == "tool_error" and result["plan"] == []


def test_update_confirmation_survives_restart_and_replayed_save(assistant):
    model, client = assistant
    saved = propose_save(assistant)
    session = saved["session_id"]
    save_id = saved["proposal"]["id"]
    assert decide(client, session, save_id, "confirm").status_code == 200
    model.replies.extend([tool("read_plan", {}, "read-2"), tool("propose_update_trial", {
        "profession_id": "quality", "status": "done",
    }, "update-2"), answer()])
    updated = ask(client, "Отметь пробу выполненной.", session)
    assert updated["plan"][0]["status"] == "want_to_try"
    assert decide(client, session, updated["proposal"]["id"], "confirm").status_code == 200
    restarted = model.client()
    assert decide(restarted, session, save_id, "confirm").status_code == 200
    assert len(plan(restarted, session)) == 1 and plan(restarted, session)[0]["status"] == "done"
