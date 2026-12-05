from decimal import Decimal
from pytest_bdd import given, scenarios, then, when
import pytest
from rag22.llm import Budget, BudgetExceeded

scenarios("gpt_budget.feature")


@given("a budget of two rubles", target_fixture="ledgers")
def ledgers(tmp_path):
    return (Budget(tmp_path / "cost.sqlite3", limit=2), Budget(tmp_path / "cost.sqlite3", limit=2))


@when("two processes reserve a ruble each and one reports actual spending of twenty kopecks")
def reserve(ledgers):
    a, b = ledgers
    identifier = a.reserve(1)
    b.reserve(1)
    a.settle(identifier, Decimal("0.20"))


@then("a further ruble is denied and the unresolved amount stays reserved")
def refused(ledgers):
    first, second = ledgers
    assert second.totals()["reserved_rub"] == "1.00000000"
    assert first.totals()["confirmed_rub"] == "0.20000000"
    with pytest.raises(BudgetExceeded):
        second.reserve(1)
