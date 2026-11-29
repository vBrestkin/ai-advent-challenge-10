import sqlite3

import anyio
from pytest_bdd import given, scenarios, then, when

from day18.cli import run
from mcp_lab.testing import ScriptedModel, call

scenarios("scheduler.feature")


@given("a clean schedule database", target_fixture="directory")
def directory(tmp_path):
    return tmp_path


@when("the scheduler runs in the background", target_fixture="result")
def schedule(directory):
    def model(task, run_id, period):
        if task == "summary":
            return ScriptedModel(call("samples__read_period", period=period),
                                 "Получены три измерения: 12, 18 и 15 минут; среднее — 15 минут.")
        value = {"t1": 12, "t2": 18, "t3": 15}[run_id]
        return ScriptedModel(call("samples__collect", run_id=run_id),
                             call("samples__save", period=period, run_id=run_id, minutes=value),
                             "Сохранено.")

    return anyio.run(run, directory, model, 0.05)


@then("the summary sees all three distinct collection records")
def verify(directory, result):
    assert [entry["job"] for entry in result["jobs"]] == ["t1", "t2", "t3", "summary"]
    assert [entry["status"] for entry in result["jobs"]] == ["ok"] * 4
    assert [row["minutes"] for row in result["summary"]["rows"]] == [12, 18, 15]
    assert result["summary"]["average_minutes"] == 15
    assert "15" in result["summary"]["answer"]
    with sqlite3.connect(directory / "samples.sqlite3") as db:
        assert db.execute("SELECT count(*) FROM samples").fetchone() == (3,)
