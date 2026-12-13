import pytest
from pytest_bdd import given, scenarios, then, when

from rag26 import benchmark

scenarios("benchmark.feature")


@pytest.fixture
def metrics():
    return {
        "done": True,
        "response": "Готово.",
        "load_duration": 2000000000,
        "prompt_eval_count": 60,
        "prompt_eval_duration": 500000000,
        "eval_count": 30,
        "eval_duration": 1000000000,
        "total_duration": 3500000000,
    }


@given("a complete generation with raw Ollama metrics")
def complete_generation(metrics):
    assert metrics["done"]


@when("the counters are converted to a benchmark row", target_fixture="row")
def convert(metrics):
    return benchmark.parse_generation(metrics, 3.75)


@then("load, prompt evaluation and decoding are reported independently")
def measured(row):
    assert row["load_s"] == 2
    assert row["prefill_s"] == 0.5
    assert row["prefill_tps"] == 120
    assert row["decode_tps"] == 30
    assert row["wall_s"] == 3.75


@given("a process list for two independent Ollama instances", target_fixture="processes")
def processes():
    return "10 1 8000\n20 10 90000\n21 20 1000\n50 1 6000\n60 50 70000\n"


@when("RSS is summed for the dedicated listener", target_fixture="memory")
def scope(processes):
    return benchmark.tree_rss(processes, 10)


@then("the other Ollama generation is excluded")
def exclude(memory):
    assert memory == 99000 * 1024


@pytest.mark.parametrize("overrides", [{"done": False}, {"response": ""}, {"eval_duration": 0}])
def test_given_broken_generation_when_parsed_then_row_is_not_reported_as_success(metrics, overrides):
    with pytest.raises(benchmark.BenchmarkError):
        benchmark.parse_generation(metrics | overrides, 1)


def test_given_context_cases_when_prepared_then_guard_against_silent_truncation():
    prompt = benchmark.context_prompt(4096)
    assert prompt.startswith("Начальная метка:")
    assert "Конечная метка:" in prompt
    assert len(benchmark.context_prompt(8192)) > len(prompt)
