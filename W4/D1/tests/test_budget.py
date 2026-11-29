from decimal import Decimal

import pytest
from pytest_bdd import given, scenarios, then, when

from mcp_lab.provider import Budget, BudgetExceeded

scenarios("budget.feature")


@given("an empty two-ruble budget", target_fixture="budget")
def budget(tmp_path):
    return Budget(tmp_path / "budget.sqlite3", limit=2)


@when("a known and an unknown charge are recorded")
def reserve(budget):
    budget.settle(budget.reserve(1), Decimal("0.25"))
    budget.reserve(1)


@then("the second process sees the reservation and cannot overspend")
def verify(budget):
    reopened = Budget(budget.path, limit=2)
    assert reopened.totals() == {"requests": 2, "confirmed_rub": "0.250000", "reserved_rub": "1.000000", "limit_rub": "2.000000"}
    with pytest.raises(BudgetExceeded):
        reopened.reserve(Decimal("0.76"))
