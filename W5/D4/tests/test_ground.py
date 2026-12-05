import json

from pytest_bdd import given, parsers, scenarios, then, when

from rag24.ground import Grounded


scenarios("grounding.feature")


class Model:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def ask(self, messages, *, max_tokens, json_mode):
        self.calls.append({"messages": messages, "max_tokens": max_tokens, "json_mode": json_mode})
        return json.dumps(self.result, ensure_ascii=False) if not isinstance(self.result, str) else self.result


@given("relevant indexed records", target_fixture="chunks")
def relevant():
    return [{
        "chunk_id": "structure-01",
        "source": "lake.md",
        "title": "Хранилище",
        "section": "Период проверки",
        "text": "Проверку откладывают на три дня. Пробу держат при минус шести градусах.",
        "score": 0.73,
    }]


@given("weak indexed records", target_fixture="chunks")
def weak():
    return [{
        "chunk_id": "structure-02", "source": "air.md", "section": "Шкаф",
        "text": "Пробы воздуха хранят отдельно.", "score": 0.18,
    }]


def correct():
    return {
        "answer": "на три дня",
        "sources": [{
            "chunk_id": "structure-01", "source": "lake.md", "section": "Период проверки",
            "quote": "Проверку откладывают на три дня.",
        }],
    }


def run_case(chunks, reply):
    model = Model(reply)
    assistant = Grounded(model, chunks, threshold=0.45)
    result = assistant.answer("На сколько откладывают проверку?", hits=chunks)
    return result, model


@when("the model returns an extractive answer with a correct citation", target_fixture="outcome")
def run_valid(chunks):
    return run_case(chunks, correct())


@when("the assistant searches for an answer", target_fixture="outcome")
def run_weak(chunks):
    return run_case(chunks, correct())


@when(parsers.parse("the model returns {defect}"), target_fixture="outcome")
def run_invalid(chunks, defect):
    reply = correct()
    citation = reply["sources"][0]
    if defect == "a changed quote":
        citation["quote"] = "Проверку откладывают на четыре дня."
    elif defect == "a quote with bad ID":
        citation["chunk_id"] = "other-archive-19"
    elif defect == "bad source metadata":
        citation["source"] = "other.md"
    elif defect == "a different answer":
        reply["answer"] = "на четыре дня"
    elif defect == "no citations":
        reply["sources"] = []
    elif defect == "malformed JSON":
        reply = "Конечно, ответ — три дня."
    elif defect == "an abstention":
        reply = {"answer": None, "sources": []}
    return run_case(chunks, reply)


@then("the assistant publishes the answer and exact source metadata")
def assert_valid(outcome):
    result, model = outcome
    assert len(model.calls) == 1
    assert model.calls[0]["json_mode"]
    assert result["status"] == "answered"
    assert result["answer"] == "на три дня"
    assert result["sources"] == correct()["sources"]
    assert result["raw_quote_attempts"] == 1
    assert result["raw_quote_mismatches"] == 0


@then("it asks for clarification without calling the model")
def assert_weak(outcome):
    result, model = outcome
    assert not model.calls
    assert result["status"] == "abstained"
    assert result["reason"] == "weak_context"
    assert "Уточните" in result["answer"]
    assert result["sources"] == []


@then(parsers.parse("the assistant refuses and records {mismatches:d} unverified quotes"))
def assert_invalid(outcome, mismatches):
    result, model = outcome
    assert len(model.calls) == 1
    assert result["status"] == "abstained"
    assert result["answer"].startswith("Не знаю")
    assert result["sources"] == []
    assert result["raw_quote_mismatches"] == mismatches
    assert result["reason"] != "weak_context"


@when("the model cites BS-417 in reply to a question about BS-999", target_fixture="outcome")
def run_wrong_id(chunks):
    chunks[0]["text"] += " BS-417 означает «пустое окно снимка»."
    reply = correct()
    reply["answer"] = "пустое окно снимка"
    reply["sources"][0]["quote"] = "BS-417 означает «пустое окно снимка»."
    model = Model(reply)
    return Grounded(model, chunks).answer("Что означает BS-999?", hits=chunks), model


@then("the assistant refuses even though the quote is literal")
def assert_wrong_id(outcome):
    result, model = outcome
    assert len(model.calls) == 1
    assert result["status"] == "abstained"
    assert result["reason"] == "wrong_identifier"
    assert result["raw_quote_mismatches"] == 0
