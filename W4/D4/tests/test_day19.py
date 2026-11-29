import anyio
from pytest_bdd import given, parsers, scenarios, then, when

from day19.cli import run
from mcp_lab.testing import ScriptedModel, call

scenarios("pipeline.feature")


@given("a fresh pipeline directory", target_fixture="directory")
def directory(tmp_path):
    return tmp_path


@when(parsers.parse("the agent runs the {mode} chain"), target_fixture="result")
def pipeline(directory, mode):
    notes = ["Проверить звук", "Подготовить микрофон"]
    name = "unknown" if mode == "empty" else "mayak"
    lookup = call("pipeline__lookup", project=name)
    process = call("pipeline__summarize", notes=["выдумано"] if mode == "wrong" else notes)
    save = call("pipeline__save_report", title="Маяк", summary="Задачи (2): Проверить звук; Подготовить микрофон.")
    replies = {"ok": [lookup, process, save, "Отчёт сохранён."], "empty": [lookup],
               "error": [lookup, process], "skip": [save], "wrong": [lookup, process]}
    return anyio.run(run, "ok" if mode in {"skip", "wrong"} else mode, directory, ScriptedModel(*replies[mode]))


@then(parsers.parse("the completed steps are {count:d} and save status is {saved}"))
def verify(directory, result, count, saved):
    assert len(result["calls"]) == count
    assert (directory / "mayak-report.txt").exists() == (saved == "yes")
    assert (result["status"] == "ok") == (saved == "yes")
    if saved == "no":
        assert result["reason"]
