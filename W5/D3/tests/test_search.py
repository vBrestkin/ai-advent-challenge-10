from pytest_bdd import given, scenarios, then, when

from rag23.search import rewrite, search

scenarios("search.feature")


@given("similar passages with confusable error codes", target_fixture="passages")
def passages():
    return [
        {
            "chunk_id": "decoy",
            "source": "preview.md",
            "title": "Коды сканера",
            "section": "Диагностика",
            "text": "BS-471 означает ошибку сканера.",
            "embedding": [0.8, 0.6],
        },
        {
            "chunk_id": "answer",
            "source": "scanner.md",
            "title": "Коды сканера",
            "section": "Диагностика",
            "text": "BS-417 означает пустое окно снимка.",
            "embedding": [0.1, 0.9949874371],
        },
    ]


@when("vector and hybrid search are run at the same output depth", target_fixture="ranks")
def ranks(passages):
    return [search("Что означает BS-417?", passages, mode=mode, top_k=1, embedder=lambda _: [1, 0])
            for mode in ("vector", "hybrid")]


@then("exact evidence displaces the semantic decoy")
def exact_ranking(ranks):
    vector, hybrid = ranks
    assert [row["chunk_id"] for row in vector] == ["decoy"]
    assert [row["chunk_id"] for row in hybrid] == ["answer"]
    assert 0.09 < hybrid[0]["score"] < 0.11


@when("a high similarity threshold is applied", target_fixture="filtered")
def filtered(passages):
    return search("Нет нужного контекста", passages, mode="filtered", top_k=1,
                  minimum_score=0.81, embedder=lambda _: [1, 0])


@then("irrelevant candidates are removed from the returned context")
def nothing(filtered):
    assert filtered == []


@given("an LLM that accidentally omits the technical identifiers", target_fixture="model")
def model():
    class Model:
        def ask(self, messages, **settings):
            assert "перепиши" in messages[0]["content"].lower()
            return "Функция архивирования для актуальной версии клиента"
    return Model()


@when("a technical question is rewritten", target_fixture="query")
def query(model):
    return rewrite("Как работает freeze_label_slot в версии 2.7.14?", model)


@then("the returned query keeps the exact identifiers without answering the question")
def kept(query):
    assert query.startswith("Функция архивирования")
    assert "freeze_label_slot" in query
    assert "2.7.14" in query


@given("a control question and two indexes", target_fixture="experiment")
def experiment(passages):
    case = {"id": "q01", "question": "Что означает BS-417?", "source": "scanner.md",
            "anchor": "пустое окно снимка", "expected": "Пустое окно снимка", "terms": ["пустое окно"]}
    return case, {"fixed": passages, "structure": passages}


@when("the comparison runs twice with the same configuration", target_fixture="comparison")
def comparison(experiment, monkeypatch, tmp_path):
    from rag23 import benchmark

    class Rewrite:
        def __init__(self):
            self.calls = 0

        def ask(self, messages, **settings):
            self.calls += 1
            return "Диагностика BS-417"

    monkeypatch.setattr(benchmark, "search", lambda *args, **kwargs: search(*args, **kwargs, embedder=lambda _: [1, 0]))
    case, indexes = experiment
    model = Rewrite()
    output = tmp_path / "search.json"
    parameters = {"top_k": 1, "candidate_k": 2, "minimum_score": 0.81}
    first = benchmark.evaluate(model, [case], indexes, output, parameters)
    second = benchmark.evaluate(model, [case], indexes, output, parameters)
    assert first == second
    return second, model.calls


@then("only one paid rewrite is used and all variants appear in both indexes")
def grid(comparison):
    result, count = comparison
    assert count == 1
    for index in result["results"].values():
        assert set(index["metrics"]) == {"vector", "filtered", "hybrid", "rewrite"}
        assert index["metrics"]["vector"]["found"] == 0
        assert index["metrics"]["filtered"]["context_chunks"] == 0
        assert index["metrics"]["hybrid"]["found"] == index["metrics"]["rewrite"]["found"] == 1


def test_given_a_query_with_a_quoted_name_when_rewritten_then_its_closing_quote_remains():
    class Rewrite:
        def ask(self, messages, **settings):
            return "полоса конверта маршрута «Полуночная дуга»"

    assert rewrite("Какая полоса у Полуночной дуги?", Rewrite()).endswith("дуга»")


def test_given_an_invented_error_code_when_rewritten_then_search_keeps_the_original_question():
    class Rewrite:
        def ask(self, messages, **settings):
            return "Диагностика ошибки BS-471"

    question = "Что означает BS-417?"
    assert rewrite(question, Rewrite()) == question
