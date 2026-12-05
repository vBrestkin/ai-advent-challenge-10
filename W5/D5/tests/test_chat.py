import json

import pytest
from pytest_bdd import given, scenarios, then, when
from rag25.chat import Chat

scenarios("chat.feature")

HIT = {"source": "vault.md", "section": "Расписание", "chunk_id": "c1",
       "quote": "Сверка в 06:12.", "text": "Сверка в 06:12.", "score": .81}


class Model:
    def ask(self, messages, **kwargs):
        self.messages = messages
        return json.dumps({"query": "Когда сверка Янтарного хранилища?"})


class Grounder:
    def answer(self, question, *, hits):
        return {"status": "answered", "answer": hits[0]["quote"],
                "sources": [{k: hits[0][k] for k in ("source", "section", "chunk_id", "quote")}]}


def lookup(question):
    return [HIT] if "хранилища" in question.lower() else []


@given("an existing conversation about a vault with a task limit", target_fixture="conversation")
def existing(tmp_path):
    path = tmp_path / "chat.sqlite3"
    with Chat(path, Model(), Grounder(), lookup) as app:
        sid = app.create("Подготовить приёмку", "Времена только в UTC")
        app.ask(sid, "Когда сверка Янтарного хранилища?")
    return path, sid


@when("a colleague reopens it and asks an elliptical question", target_fixture="output")
def answer(conversation):
    path, sid = conversation
    model = Model()
    with Chat(path, model, Grounder(), lookup) as app:
        turn = app.ask(sid, "А во сколько?")
        return turn, app.state(sid), model.messages


@then("the standalone query gets a source and keeps the goal and limit")
def grounded(output):
    turn, state, messages = output
    assert turn["raw_hits"] == []
    assert turn["rewritten_hits"][0]["chunk_id"] == "c1"
    assert turn["sources"][0]["quote"] == "Сверка в 06:12."
    assert len(state["history"]) == 4
    assert state["task"]["goal"] == "Подготовить приёмку"
    assert state["task"]["constraints"] == "Времена только в UTC"
    assert state["task"]["clarified"]
    assert "Подготовить приёмку" in messages[-1]["content"]


@when("the model fails while interpreting the next question")
def failure(conversation):
    class NetworkFailure(Model):
        def ask(self, *args, **kwargs):
            raise TimeoutError("timeout")

    path, sid = conversation
    with Chat(path, NetworkFailure(), Grounder(), lookup) as app, pytest.raises(TimeoutError):
        app.ask(sid, "А во сколько?")


@then("the last committed history remains intact")
def unchanged(conversation):
    path, sid = conversation
    with Chat(path, Model(), Grounder(), lookup) as app:
        assert len(app.state(sid)["history"]) == 2


@when("the model adds a second question to the rewritten query", target_fixture="invalid_query")
def altered(conversation):
    class InventedQuestion(Model):
        def ask(self, *args, **kwargs):
            return json.dumps({"query": "Когда сверка Янтарного хранилища? Кто согласует?"})

    class SafeGrounder:
        def answer(self, question, *, hits):
            return {"status": "abstained", "answer": "Не знаю.", "sources": []}

    path, sid = conversation
    with Chat(path, InventedQuestion(), SafeGrounder(), lookup) as app:
        return app.ask(sid, "А во сколько?")


@then("the original wording is used for retrieval")
def original(invalid_query):
    assert invalid_query["query"] == "А во сколько?"
    assert invalid_query["rewritten_hits"] == []
