from pytest_bdd import given, scenarios, then, when

from rag24.evaluate import summarize


scenarios("evaluation.feature")


@given("one correct answer and two trap decisions", target_fixture="rows")
def rows():
    answered = {
        "status": "answered",
        "raw_answer": "рабочую смену",
        "sources": [{"quote": "Проверка длится рабочую смену."}],
        "raw_quote_attempts": 1,
        "raw_quote_mismatches": 0,
    }
    return [
        {**answered, "kind": "known", "term_match": True, "target_found": True},
        {**answered, "kind": "trap"},
        {"kind": "trap", "status": "abstained", "sources": [],
         "raw_answer": "три месяца", "raw_quote_attempts": 1, "raw_quote_mismatches": 1},
    ]


@when("I summarize the run", target_fixture="stats")
def results(rows):
    return summarize(rows)


@then("the rates preserve the raw quote mistake and count each trap")
def see_rates(stats):
    assert stats["known_correct"] == 1
    assert stats["known_with_sources"] == 1
    assert stats["known_with_quotes"] == 1
    assert stats["traps_abstained"] == 1
    assert stats["traps_hallucinated"] == 1
    assert stats["raw_quotes"] == 3
    assert stats["raw_unconfirmed_quotes"] == 1
    assert stats["published_quotes"] == 2
    assert stats["traps_raw_answers"] == 2
    assert stats["traps_blocked_raw_answers"] == 1
