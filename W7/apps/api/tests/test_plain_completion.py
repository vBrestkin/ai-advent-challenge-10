import asyncio
import json

import httpx
from pytest_bdd import given, scenarios, then, when

from career_api.assistant_agent import AssistantAgent
from career_api.assistant_store import AssistantStore
from career_api.monitoring_events import Observation
from career_api.recommend import UpstreamError
from career_api.settings import Settings

scenarios("plain_completion.feature")

MESSAGES = [{"role": "system", "content": "Ответь JSON."}, {"role": "user", "content": "Обычный день."}]


def scenario(monkeypatch, tmp_path, choice):
    monkeypatch.setenv("POLZA_API_KEY", "workday-test")
    monkeypatch.delenv("AI_BASE_URL", raising=False)
    seen = []
    tools = []

    def fake_provider(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={
            "choices": [choice],
            "usage": {"prompt_tokens": 77, "completion_tokens": 15, "cost_rub": 0.004},
        })

    agent = AssistantAgent(Settings.from_env(), AssistantStore(tmp_path), httpx.MockTransport(fake_provider),
                           lambda *_: None, tool_hook=tools.append)
    return agent, Observation("production", "workday"), seen, tools


@given("the model returns an ordinary JSON completion", target_fixture="context")
def normal_completion(monkeypatch, tmp_path):
    return scenario(monkeypatch, tmp_path, {
        "finish_reason": "stop", "message": {"content": '{"message":"Обычная смена."}'},
    })


@given("the model responds with an unexpected mutation tool call", target_fixture="context")
def tool_completion(monkeypatch, tmp_path):
    return scenario(monkeypatch, tmp_path, {
        "finish_reason": "tool_calls",
        "message": {"content": None, "tool_calls": [{
            "id": "unexpected", "type": "function",
            "function": {"name": "propose_save_trial", "arguments": '{"profession_id":"quality"}'},
        }]},
    })


@when("a feature requests one structured answer", target_fixture="reply")
def generate_answer(context):
    agent, event, _, _ = context
    return asyncio.run(agent.generate_text(MESSAGES, event, max_tokens=240, json_output=True))


@then("the provider receives no tool definitions and the attempt is measured")
def check_plain(context, reply):
    _, event, seen, tools = context
    request, = seen
    assert json.loads(reply)["message"] == "Обычная смена."
    assert request["max_tokens"] == 240 and request["response_format"] == {"type": "json_object"}
    assert "tools" not in request and "tool_choice" not in request and not tools
    attempt, = event.model_attempts
    assert (attempt.prompt_tokens, attempt.billed_cost_micros) == (77, 4000)


@when("the feature requests plain content", target_fixture="error")
def generate_tool(context):
    agent, event, _, _ = context
    try:
        asyncio.run(agent.generate_text(MESSAGES, event, max_tokens=240, json_output=False))
    except UpstreamError as error:
        return error


@then("the result is rejected without running an action")
def check_no_action(context, error):
    _, _, seen, tools = context
    assert len(seen) == 1 and "tools" not in seen[0] and not tools
    assert error.category == "invalid_response"
