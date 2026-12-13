import json
import sqlite3
from dataclasses import replace
from http.client import IncompleteRead

import pytest
from pytest_bdd import given, scenarios, then, when

from rag29 import benchmark


scenarios("optimization.feature")


@given("the baseline configuration", target_fixture="baseline")
def baseline():
    return benchmark.variants()[0]


@when("the experiment variants are generated", target_fixture="others")
def variants():
    return benchmark.variants()[1:]


@then("each variant isolates its named factor")
def factor(baseline, others):
    observed = {variant.name: replace(variant, name=baseline.name) for variant in others}
    assert observed == {
        "quant": replace(baseline, tag="qwen3.5:2b-q8_0", quant="Q8_0"),
        "size": replace(baseline, tag="qwen3.5:4b-q4_K_M", parameters="4B"),
        "context": replace(baseline, context=4096),
        "template": replace(baseline, template="extract"),
    }


@pytest.fixture
def events():
    return [
        {"message": {"thinking": "private", "content": ""}},
        {"message": {"content": "Лунная "}},
        {"message": {"content": "скоба."}},
        {
            "done": True,
            "done_reason": "stop",
            "prompt_eval_count": 170,
            "prompt_eval_duration": 190_000_000,
            "eval_count": 20,
            "eval_duration": 500_000_000,
            "load_duration": 10_000_000,
            "total_duration": 730_000_000,
        },
    ]


@given("an Ollama stream with thinking followed by visible text", target_fixture="stream")
def ollama_stream(events):
    return events


@when("the response is measured", target_fixture="result")
def response(stream):
    timers = iter([1_100_000_000, 1_300_000_000])
    return benchmark.measure_stream(stream, 1_000_000_000, clock=lambda: next(timers))


@then("the time starts at request dispatch and ends on the first visible fragment")
def latency(result):
    assert result["answer"] == "Лунная скоба."
    assert result["ttft_ms"] == 100
    assert result["wall_ms"] == 300


@then("the generation rate is calculated from Ollama counters")
def rate(result):
    assert result["decode_tps"] == 40
    assert result["prompt_tokens"] == 170
    assert result["output_tokens"] == 20


@given("process rows for two separate Ollama servers", target_fixture="processes")
def processes():
    return "10 1 8000\n20 10 90000\n21 20 1000\n50 1 6000\n60 50 70000\n"


@when("the benchmark server tree is sampled", target_fixture="memory")
def memory(processes):
    return benchmark.tree_rss(processes, 10)


@then("only RAM from that server and its descendants is counted")
def process_scope(memory):
    assert memory == 99_000 * 1024


@given("an index with neighboring chunks containing similar facts", target_fixture="data")
def fixture_index(tmp_path):
    questions = tmp_path / "questions.json"
    questions.write_text(json.dumps([{
        "id": "test", "question": "Какой срок?", "source": "a.md",
        "anchor": "Срок 38 минут.", "expected": "38 минут.", "terms": ["38 минут"],
    }]), encoding="utf-8")
    index = tmp_path / "index.sqlite3"
    with sqlite3.connect(index) as db:
        db.execute("CREATE TABLE chunks (chunk_id, source, text)")
        db.executemany("INSERT INTO chunks VALUES (?, ?, ?)", [
            ("01", "a.md", "Срок 39 минут."),
            ("02", "b.md", "Срок 38 минут."),
            ("03", "a.md", "Назначение. Срок 38 минут. Контроль."),
        ])
    return questions, index


@when("the control question receives its supporting chunk", target_fixture="question")
def input_case(data):
    return benchmark.load_cases(*data)[0]


@then("the chosen chunk contains the recorded evidence sentence")
def supporting_chunk(question):
    assert question["chunk_id"] == "03"
    assert question["anchor"] in question["evidence"]


@given("a control question with explicitly allowed answer forms", target_fixture="ordinal")
def ordinal():
    return {"id": "q09", "terms": ["пятой минуте"]}


@when("the model answers using a numeric ordinal", target_fixture="correct")
def score(ordinal):
    return benchmark.matches(ordinal, "Сверка проходит на 5-й минуте.")


@then("the answer still receives credit")
def credit(correct):
    assert correct


@pytest.mark.parametrize("event", [{"error": "failed"}, "bad", {"message": {"content": 1}}])
def test_given_broken_stream_when_measuring_then_fails_explicitly(event):
    with pytest.raises(benchmark.BenchmarkError):
        benchmark.measure_stream([event], 0)


def test_given_no_final_counters_when_measuring_then_fails_explicitly(events):
    with pytest.raises(benchmark.BenchmarkError, match="финальной"):
        benchmark.measure_stream(events[:-1], 0)


def test_given_only_hidden_output_when_measuring_then_fails_explicitly(events):
    with pytest.raises(benchmark.BenchmarkError, match="видимый"):
        benchmark.measure_stream([events[0], events[-1]], 0)


def test_given_a_different_resident_model_when_sampling_then_fails_explicitly():
    with pytest.raises(benchmark.BenchmarkError, match="моделей"):
        benchmark.model_memory({"models": [{"name": "other:latest"}]}, benchmark.variants()[0])


def test_given_the_server_is_missing_when_sampling_then_fails_explicitly():
    with pytest.raises(benchmark.BenchmarkError, match="PID 10"):
        benchmark.tree_rss("50 1 6000\n60 50 70000\n", 10)


def test_given_the_prescribed_value_is_only_part_of_a_different_number():
    assert not benchmark.matches({"id": "q", "terms": ["38 минут"]}, "138 минут.")


@pytest.mark.parametrize("answer, expected", [
    ("5", True), ("55", False), ("-5", False), ("Упражнение 5", False),
])
def test_given_numeric_minute_without_unit_only_exact_scalar_counts(answer, expected):
    question = {"id": "q09", "terms": ["пятой минуте"]}
    assert benchmark.matches(question, answer) is expected


@pytest.mark.parametrize("url", ["http://localhost:bad", "http://example.test:11434"])
def test_given_invalid_or_remote_address_when_creating_client_then_refuses(url):
    with pytest.raises(benchmark.BenchmarkError, match="loopback"):
        benchmark.Ollama(url, 1)


def test_given_connection_drops_during_read_when_running_then_reports_failure(monkeypatch, tmp_path):
    def failed_fetch(self, *args):
        raise IncompleteRead(b"partial", 1)

    monkeypatch.setattr(benchmark.Ollama, "fetch", failed_fetch)
    target = tmp_path / "out.json"
    assert benchmark.main(["run", "--ollama-pid", "10", "--output", str(target)]) == 1
    assert not target.exists()
