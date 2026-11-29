import anyio
from pytest_bdd import given, scenarios, then, when

from day20.cli import run
from mcp_lab.testing import ScriptedModel, call

scenarios("orchestration.feature")


@given("the orchestration demo with three MCP servers", target_fixture="directory")
def directory(tmp_path):
    return tmp_path


def clock():
    return call("clock__convert_time", source_timezone="Europe/Moscow", time="15:30", target_timezone="Asia/Tokyo")


@when("the model completes a cross-server workflow", target_fixture="result")
def complete(directory):
    model = ScriptedModel(
        call("tracker__lookup", order_id="A-104"),
        clock(),
        call("pipeline__lookup", project="mayak"),
        call("pipeline__save_report", title="Маяк",
             summary="Заказ A-104: 2390 RUB. Токио: 21:30. Проверить звук; Подготовить микрофон."),
        "Отчёт сохранён.",
    )
    return anyio.run(run, "ok", directory, model)


@then("the calls are ordered and all sessions close")
def ordered(result):
    assert result["status"] == "ok"
    assert [item["tool"] for item in result["calls"]] == [
        "tracker__lookup", "clock__convert_time", "pipeline__lookup", "pipeline__save_report"]
    assert {"tracker__lookup", "pipeline__lookup"} <= set(result["tools"])
    assert all(state["state"] == "closed" for state in result["servers"].values())


@when("the tracker cannot start", target_fixture="result")
def unavailable(directory):
    model = ScriptedModel(clock(), call("pipeline__lookup", project="mayak"),
                         "Трекер недоступен. В Токио 21:30. Проверить звук; Подготовить микрофон.")
    return anyio.run(run, "outage", directory, model)


@then("the remaining servers work and the missing amount is explicit")
def partial(directory, result):
    assert result["status"] == "partial"
    assert result["order_amount"] is None
    assert "недоступ" in result["answer"].lower()
    assert "tracker__lookup" not in result["tools"]
    assert result["servers"]["tracker"]["state"] == "unavailable"
    assert result["servers"]["clock"]["state"] == "closed"
    assert result["servers"]["pipeline"]["state"] == "closed"
    assert not (directory / "mayak-report.txt").exists()
