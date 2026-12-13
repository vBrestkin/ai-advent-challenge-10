import json
import re

import pytest
from pytest_bdd import given, scenarios, then, when

from localrag28.context import select_context
from localrag28.engine import Ollama, RESPONSE_SCHEMA, answer, local_endpoint

scenarios("local_rag.feature")


def passage(text="Срок — 42 минуты."):
    return {"source": "a.md", "section": "Приёмка", "chunk_id": "archive-1", "score": .82, "text": text}


QUOTE = {"source": "a.md", "section": "Приёмка", "chunk_id": "archive-1", "quote": "Срок — 42 минуты."}


class Scripted:
    def __init__(self, replies, num_ctx=1024, prompt_tokens=444):
        self.replies = iter(replies)
        self.calls = []
        self.num_ctx = num_ctx
        self.last_usage = {"prompt_tokens": prompt_tokens, "completion_tokens": 48, "done_reason": "stop"}

    def ask(self, messages, *, max_tokens, json_mode):
        self.calls.append(messages)
        return json.dumps(next(self.replies), ensure_ascii=False)


@given("a backend that emits one wrong citation and then repairs it", target_fixture="client")
def repairing():
    bad = {**QUOTE, "chunk_id": "not-found"}
    return Scripted([{"answer": "42 минуты", "sources": [bad]}, {"answer": "42 минуты", "sources": [QUOTE]}])


@given("a backend that reports no direct evidence", target_fixture="client")
def refusing():
    return Scripted([{"answer": None, "sources": []}])


@given("a backend that fills the local window", target_fixture="client")
def over_budget():
    return Scripted([{"answer": "42 минуты", "sources": [QUOTE]}], prompt_tokens=900)


@when("the strict local pipeline answers the archive question", target_fixture="result")
def response(client):
    return answer(client, "Какой срок?", [passage()], retries=1, max_tokens=230)


@then("one retry repairs the published citation")
def repaired(client, result):
    assert len(client.calls) == 2
    assert "Предыдущая попытка" in client.calls[1][0]["content"]
    assert result["status"] == "answered"
    assert result["sources"] == [QUOTE]
    assert [attempt["reason"] for attempt in result["attempts"]] == ["invalid_sources", None]


@then("the assistant abstains after one call")
def no_retry(client, result):
    assert len(client.calls) == 1
    assert result["status"] == "abstained"
    assert result["reason"] == "no_evidence"


@then("the resulting answer is withheld")
def excluded(result):
    assert result["status"] == "abstained"
    assert result["reason"] == "context_budget"
    assert result["sources"] == []


@given("a long retrieved fragment about the archive", target_fixture="original")
def long_text():
    return passage("Общие правила работы. Ознакомьтесь со схемой. Срок — 42 минуты. Пример завершён.")


@when("the text is compressed around the query terms", target_fixture="short")
def compact(original):
    return select_context("Какой срок?", [original], "extract")[0]


@then("the compressed text is verbatim and keeps the original chunk ID")
def verbatim(original, short):
    assert short["chunk_id"] == original["chunk_id"]
    assert short["text"] in original["text"]
    assert "42 минуты" in short["text"]
    assert len(short["text"]) < len(original["text"])


@given("a loopback Ollama client and a captured request", target_fixture="transport")
def transport(monkeypatch):
    captured = []
    client = Ollama("qwen3.5:4b-q4_K_M", endpoint="http://127.0.0.1:11556", num_ctx=1024, strict=True)

    def stub(path, payload):
        assert path == "/api/chat"
        captured.append(payload)
        return {"message": {"content": '{"answer": null, "sources": []}'}, "done": True,
                "done_reason": "stop", "prompt_eval_count": 35, "eval_count": 9}

    monkeypatch.setattr(client, "_post_json", stub)
    return client, captured


@when("it generates a structured answer")
def request(transport):
    client, _ = transport
    client.ask([{"role": "user", "content": "Вопрос"}], max_tokens=230, json_mode=True)


@then("the HTTP request carries the JSON schema and local window limits")
def schema(transport):
    client, captured = transport
    payload, = captured
    assert payload["format"] == RESPONSE_SCHEMA
    assert payload["think"] is False
    assert payload["options"]["num_ctx"] == 1024
    assert payload["options"]["num_predict"] == 230
    assert client.last_usage["prompt_tokens"] == 35


def test_retrieval_cannot_be_set_to_an_off_device_endpoint():
    with pytest.raises(ValueError, match="loopback"):
        local_endpoint("http://example.test:11434")


@given("the Week 5 cloud factory is observed without a network request", target_fixture="cloud_route")
def observe_cloud_factory(monkeypatch):
    from rag22 import llm

    defaults = llm.MODEL, llm.PROVIDER
    monkeypatch.setattr(llm.GPT, "from_env", lambda: (llm.MODEL, llm.PROVIDER))
    return llm, defaults


@when("the live Mistral comparison route is selected", target_fixture="selected_cloud")
def select_cloud_route(cloud_route):
    from localrag28.cloud import CLOUD_MODEL, CLOUD_PROVIDER, cloud_backend

    return cloud_backend(CLOUD_MODEL, CLOUD_PROVIDER)


@then("the cloud factory observes that route and the original defaults are restored")
def check_cloud_route(cloud_route, selected_cloud):
    llm, defaults = cloud_route
    assert selected_cloud == ("mistralai/mistral-small-2603", "mistral/zdr")
    assert (llm.MODEL, llm.PROVIDER) == defaults


@given("a saved answer with an exact citation and a fresh work directory")
def saved_result(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("RAG28_LOG_DIR", raising=False)
    (tmp_path / "local-full.json").write_text(json.dumps({"rows": {"q01": {
        "question": "Какой срок?", "answer": "42 минуты", "sources": [QUOTE],
        "generation_seconds": 1.0, "reason": None, "retries": 0,
    }}}), encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["agent28", "show", "--directory", ".", "--case", "q01"])


@when("the saved answer is displayed", target_fixture="screen")
def show_result(capsys):
    from localrag28.cli import main

    main()
    return capsys.readouterr().out


@then("its source is readable in both the terminal and the timestamped log")
def check_log(tmp_path, screen):
    log, = (tmp_path / ".lab" / "logs").glob("*.log")
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}_.+\.log", log.name)
    assert "Источник · a.md · Приёмка · archive-1" in screen
    assert "Цитата · Срок — 42 минуты." in log.read_text(encoding="utf-8")


@given("the local search and generation adapters record a new question", target_fixture="local_calls")
def watch_local_call(tmp_path, monkeypatch):
    from localrag28 import cli

    calls = []
    chunk = passage()

    def search(query, chunks, *, top_k, mode, embedder):
        calls.append((query, top_k, mode))
        assert embedder(query) == [1.0, 0.0]
        return chunks

    def send(_backend, path, payload):
        if path == "/api/embed":
            calls.append((payload["model"], payload["input"]))
            return {"embeddings": [[1.0, 0.0]]}
        assert path == "/api/chat"
        calls.append((payload["model"], payload["format"]))
        return {"done": True, "message": {"content": json.dumps({"answer": "42 минуты", "sources": [QUOTE]})},
                "prompt_eval_count": 220, "eval_count": 55, "done_reason": "stop"}

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "load_index", lambda _: [chunk])
    monkeypatch.setattr(cli, "search", search)
    monkeypatch.setattr(Ollama, "_post_json", send)
    monkeypatch.setattr("sys.argv", ["agent28", "ask", "Какой срок?"])
    return calls


@when("the user asks about the archive", target_fixture="answer_screen")
def ask_archive(capsys, local_calls):
    from localrag28.cli import main

    main()
    return capsys.readouterr().out


@then("the question reaches local search and the displayed answer cites its result")
def verify_archive_answer(answer_screen, local_calls):
    assert local_calls == [("Какой срок?", 4, "hybrid"), ("qwen3-embedding:0.6b", ["Какой срок?"]),
                           ("qwen3.5:4b-q4_K_M", RESPONSE_SCHEMA)]
    assert "Ответ · 42 минуты" in answer_screen
    assert "Цитата · Срок — 42 минуты." in answer_screen
