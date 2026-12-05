import pytest
from pytest_bdd import given, scenarios, then, when

from rag22.benchmark import assess
from rag22.rag import Rag, vector_search

scenarios("rag.feature")


def chunk(name, source, text, embedding):
    return {
        "chunk_id": name,
        "source": source,
        "title": source,
        "section": "Приёмка",
        "text": text,
        "embedding": embedding,
    }


class RecordingModel:
    def __init__(self):
        self.requests = []

    def ask(self, messages, **settings):
        self.requests.append((messages, settings))
        return "42 минуты" if "Контекст" in messages[-1]["content"] else "Данных недостаточно"


@given("an archive index and a recording answer model", target_fixture="assistant")
def make_assistant():
    chunks = [chunk("A", "a.md", "Срок — 42 минуты.", [1, 0]), chunk("B", "b.md", "Цвет полосы.", [0, 1])]
    return Rag(RecordingModel(), chunks, embedder=lambda _: [1, 0], top_k=1)


@when("the same question is answered with and without RAG", target_fixture="answers")
def paired(assistant):
    return assistant.ask("Какой срок?", use_rag=False), assistant.ask("Какой срок?", use_rag=True)


@then("the same system instructions are used and only RAG sees the answer chunk")
def prompts(assistant, answers):
    without, with_rag = assistant.llm.requests
    assert without[0][0] == with_rag[0][0]
    assert without[1] == with_rag[1]
    assert without[0][-1]["content"] == "Какой срок?"
    assert "Срок — 42 минуты." in with_rag[0][-1]["content"]
    assert not answers[0]["hits"]
    assert [item["chunk_id"] for item in answers[1]["hits"]] == ["A"]


@given("control questions with a source and an evidence anchor", target_fixture="sample")
def sample():
    return {"source": "a.md", "anchor": "Срок — 42 минуты.", "terms": ["42 минуты"]}


@when("several responses and contexts are evaluated", target_fixture="outcomes")
def outcomes(sample):
    hit = chunk("A", "a.md", "Срок — 42 минуты.", [1, 0])
    same_source_wrong_section = chunk("B", "a.md", "Срок другой операции — 42 минуты.", [1, 0])
    return [
        assess(sample, "42 минуты", [hit]),
        assess(sample, "10 минут", [hit]),
        assess(sample, "10 минут", [same_source_wrong_section]),
        assess(sample, "42 минуты", []),
    ]


@then("an unsupported correct answer and each failure have separate labels")
def labels(outcomes):
    assert [result["classification"] for result in outcomes] == [
        "supported_correct", "generation_miss", "retrieval_miss", "unsupported_correct",
    ]
    assert [result["retrieved"] for result in outcomes] == [True, True, False, False]


@given("a question and a stored vector of the wrong dimension", target_fixture="bad")
def bad_vector():
    return chunk("A", "a.md", "Текст", [1, 0, 1])


@when("the retrieval is requested", target_fixture="error")
def bad_search(bad):
    with pytest.raises(ValueError) as caught:
        vector_search("Вопрос", [bad], top_k=1, embedder=lambda _: [1, 0])
    return str(caught.value)


@then("a vector dimension error is returned")
def dimension(error):
    assert "размерност" in error.lower()


@given("one valid control question and an interrupted paid run", target_fixture="checkpoint")
def checkpoint(tmp_path, sample):
    from rag22.benchmark import evaluate

    class Unavailable:
        def ask(self, question, *, use_rag):
            if use_rag:
                raise RuntimeError("temporary provider failure")
            return {"answer": "Недостаточно данных", "hits": []}

    case = {**sample, "id": "t01", "question": "Какой срок?", "expected": "42 минуты"}
    output = tmp_path / "run.json"
    with pytest.raises(RuntimeError):
        evaluate(Unavailable(), [case], output, {"top_k": 1})
    return case, output


@when("the benchmark resumes", target_fixture="resumed")
def resume(checkpoint):
    from rag22.benchmark import evaluate

    class Recovery:
        def __init__(self):
            self.calls = []

        def ask(self, question, *, use_rag):
            self.calls.append(use_rag)
            return {"answer": "42 минуты", "hits": [chunk("A", "a.md", "Срок — 42 минуты.", [1, 0])]}

    case, output = checkpoint
    client = Recovery()
    result = evaluate(client, [case], output, {"top_k": 1})
    return result, client.calls


@then("it performs only the missing RAG request")
def paid_retry(resumed):
    result, calls = resumed
    assert calls == [True]
    assert result["summary"]["bare_correct"] == 0
    assert result["summary"]["rag_correct"] == 1
