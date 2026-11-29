from pathlib import Path

import anyio
from pytest_bdd import given, scenarios, then, when

from mcp_lab.demos import day16
from mcp_lab.testing import ScriptedModel, call

scenarios("agent.feature")


@given("the public clock MCP and the Day 6 calculator", target_fixture="models")
def models():
    return {}


@when("the agent runs a mixed request", target_fixture="result")
def mixed(tmp_path, models):
    model = ScriptedModel(
        call("clock__convert_time", source_timezone="Europe/Moscow", time="15:30", target_timezone="Asia/Tokyo"),
        call("calculate", operation="add", a="21", b="2"),
        "В Токио 21:30, плюс два часа — 23:30.",
    )
    models["mixed"] = model
    return anyio.run(day16, "mixed", tmp_path, model)


@then("both schemas reach the model and both results reach the agent")
def mixed_result(result, models):
    assert [step["tool"] for step in result["steps"]] == ["clock__convert_time", "calculate"]
    assert "21:30" in str(result["steps"][0]["result"])
    assert result["steps"][1]["result"] == {"result": "23"}
    payload = models["mixed"].requests[0]
    assert {tool["function"]["name"] for tool in payload["tools"]} == {"clock__convert_time", "calculate"}
    assert payload["messages"][-1]["role"] == "user"
    assert models["mixed"].requests[-1]["messages"][-1]["role"] == "tool"
    assert result["servers"]["clock"]["state"] == "closed"


@when("the agent asks for an unavailable tool", target_fixture="result")
def missing(tmp_path):
    model = ScriptedModel(
        call("missing__lookup", order_id="A-104"),
        call("calculate", operation="add", a="21", b="2"),
        "Первый инструмент недоступен. Расчёт дал 23.",
    )
    return anyio.run(day16, "mixed", tmp_path, model)


@then("the router returns an explicit error and the local tool still works")
def missing_result(result):
    assert result["steps"][0]["result"]["error"]
    assert result["steps"][1]["result"] == {"result": "23"}
