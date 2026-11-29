import anyio
from pytest_bdd import given, parsers, scenarios, then, when

from day17.cli import run
from mcp_lab.testing import ScriptedModel, call

scenarios("tracker.feature")


@given("a tracker reachable through a mock HTTP API", target_fixture="model")
def model():
    return ScriptedModel


@when(parsers.parse("the agent requests order {order}"), target_fixture="result")
def invoke(tmp_path, model, order):
    scripted = model(call("tracker__lookup", order_id=order), "Проверен ответ трекера.")
    output = anyio.run(run, order, tmp_path, scripted)
    assert scripted.requests[-1]["messages"][-1]["role"] == "tool"
    return output


@then(parsers.parse("the MCP result contains {expected}"))
def result_contains(result, expected):
    assert expected in str(result["steps"][0]["result"])
