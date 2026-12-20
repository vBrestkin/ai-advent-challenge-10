import asyncio
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from career_api import runtime_limits
from career_api.monitoring_events import Observation, Pricing
from career_api.runtime_limits import RuntimeConfig, RuntimeLimits, RuntimeRejected

scenarios("runtime_limits.feature")


@given("default runtime environment")
def default_environment(monkeypatch):
    monkeypatch.delenv("AI_RUNTIME_ENABLED", raising=False)


@then("runtime protections are disabled")
def disabled():
    assert RuntimeConfig.from_env() is None


@when("runtime protections are enabled with a custom quota")
def enable_runtime(monkeypatch):
    monkeypatch.setenv("AI_RUNTIME_ENABLED", "1")
    monkeypatch.setenv("AI_RUNTIME_REQUEST_LIMIT", "12")


@then("the custom quota is loaded")
def assert_config():
    assert RuntimeConfig.from_env().request_limit == 12


@then("invalid or contradictory configuration is rejected")
def config_validation(monkeypatch):
    monkeypatch.setenv("AI_RUNTIME_MAX_CHARGE_RUB", "NaN")
    with pytest.raises(ValueError):
        RuntimeConfig.from_env()
    monkeypatch.setenv("AI_RUNTIME_MAX_CHARGE_RUB", "10.01")
    monkeypatch.setenv("AI_RUNTIME_DAILY_BUDGET_RUB", "10.00")
    with pytest.raises(ValueError):
        RuntimeConfig.from_env()


@given("a runtime with a quota of two per minute", target_fixture="quota")
def quota_state(tmp_path):
    return RuntimeLimits(RuntimeConfig(request_limit=2, request_window_seconds=60), tmp_path)


@when("one visitor sends three requests and the clock passes its window", target_fixture="rejection")
def quota_window(monkeypatch, quota):
    monkeypatch.setattr(runtime_limits, "time", lambda: 10.0)
    quota.check_request("production", "visitor-a")
    quota.check_request("production", "visitor-a")
    monkeypatch.setattr(runtime_limits, "time", lambda: 23.0)
    with pytest.raises(RuntimeRejected) as rejected:
        quota.check_request("production", "visitor-a")
    monkeypatch.setattr(runtime_limits, "time", lambda: 70.0)
    quota.check_request("production", "visitor-a")
    return rejected.value


@then("exactly two requests are admitted before the window resets")
def throttled(rejection):
    assert rejection.kind == "quota"
    assert rejection.retry_after == 47


@then("quota is independent across visitors and scopes")
def independent_visitors(quota):
    quota.check_request("production", "visitor-a")
    with pytest.raises(RuntimeRejected):
        quota.check_request("production", "visitor-a")
    quota.check_request("production", "visitor-b")
    quota.check_request("canary", "visitor-a")


@when("eight requests race for two admissions", target_fixture="results")
def race_requests(quota, tmp_path):
    peers = (quota, RuntimeLimits(RuntimeConfig(request_limit=2), tmp_path))
    ready = Barrier(8)

    def admit(index):
        ready.wait(timeout=5)
        try:
            peers[index % len(peers)].check_request("production", "visitor")
        except RuntimeRejected as error:
            return error.kind
        return "accepted"

    with ThreadPoolExecutor(max_workers=8) as threads:
        return list(threads.map(admit, range(8)))


@then("only two admissions succeed even after reopening the database")
def quota_persistence(results, tmp_path):
    assert results.count("accepted") == 2
    assert results.count("quota") == 6
    reopened = RuntimeLimits(RuntimeConfig(request_limit=2), tmp_path)
    with pytest.raises(RuntimeRejected, match="лимит"):
        reopened.check_request("production", "visitor")


@given(parsers.parse("a runtime with one rouble daily and {cap} per attempt"), target_fixture="budget")
def budget_state(tmp_path, cap):
    bound = {"six tenths": Decimal(".6"), "five tenths": Decimal(".5"), "one rouble": Decimal("1")}[cap]
    return RuntimeLimits(RuntimeConfig(daily_budget_rub=Decimal("1"), max_charge_rub=bound), tmp_path)


@when("a paid attempt settles for two tenths", target_fixture="observation")
def paid_attempt(budget):
    observation = Observation("production", "assistant")
    with budget.attempt(observation, "paid", 1, local=False) as attempt:
        attempt.capture_usage({"cost_rub": "0.2"})
    return observation


@then("a second attempt can start and an overlapping reservation is declined")
def settled_budget(budget, observation):
    with budget.attempt(observation, "paid", 2, local=False):
        with pytest.raises(RuntimeRejected) as blocked:
            with budget.attempt(Observation("canary", "assistant"), "paid", 1, local=False):
                pytest.fail("The provider would have been called without funds")
    assert len(observation.model_attempts) == 2
    assert blocked.value.kind == "budget"
    assert blocked.value.retry_after > 0


@then("the provider price limit is numeric")
def cost_bound(budget):
    assert type(budget.max_charge_rub) is float
    assert budget.max_charge_rub == 0.6


@when("a paid attempt times out and its retry reports tokens without a price", target_fixture="retried")
def retry_with_unknown_cost(budget):
    observation = Observation("production", "assistant", Pricing("paid", Decimal("5"), Decimal("10")))
    with pytest.raises(TimeoutError):
        with budget.attempt(observation, "paid", 1, local=False):
            raise TimeoutError
    with budget.attempt(observation, "paid", 1, local=False) as attempt:
        attempt.capture_usage({"prompt_tokens": 1, "completion_tokens": 1})
    return observation


@then("the timeout and retry are recorded and another paid attempt is declined")
def unknown_budget(budget, retried):
    first, second = retried.model_attempts
    assert first.status == "timeout" and not first.retry
    assert second.retry and second.estimated_cost_micros is not None
    with pytest.raises(RuntimeRejected) as rejected:
        with budget.attempt(retried, "paid", 2, local=False):
            pytest.fail("An estimate must not release a budget reservation")
    assert rejected.value.kind == "budget"
    assert len(retried.model_attempts) == 2


@then("a local attempt still works")
def local_attempt(budget, retried):
    with budget.attempt(retried, "local", 2, local=True):
        pass
    assert retried.model_attempts[-1].provider == "local"


@when("eight paid attempts compete for the daily budget", target_fixture="reservation_results")
def race_budget(budget):
    ready = Barrier(8)

    def reserve(index):
        ready.wait(timeout=5)
        try:
            with budget.attempt(Observation("production", "assistant"), "paid", index, local=False):
                return "started"
        except RuntimeRejected as error:
            return error.kind

    with ThreadPoolExecutor(max_workers=8) as threads:
        return list(threads.map(reserve, range(8)))


@then("only one paid attempt starts and the unknown charge survives reopening")
def budget_persistence(reservation_results, tmp_path):
    assert reservation_results.count("started") == 1
    assert reservation_results.count("budget") == 7
    reopened = RuntimeLimits(RuntimeConfig(daily_budget_rub=Decimal("1"), max_charge_rub=Decimal(".6")), tmp_path)
    with pytest.raises(RuntimeRejected, match="бюджет"):
        with reopened.attempt(Observation("production", "assistant"), "paid", 1, local=False):
            pytest.fail("A process restart must not clear a reservation")


@when("an attempt starts before UTC midnight and settles after UTC midnight")
def cross_midnight(monkeypatch, budget):
    monkeypatch.setattr(runtime_limits, "time", lambda: 86_399.0)
    previous = Observation("production", "assistant")
    with budget.attempt(previous, "paid", 1, local=False) as settling:
        monkeypatch.setattr(runtime_limits, "time", lambda: 86_401.0)
        with budget.attempt(Observation("production", "assistant"), "paid", 1, local=False):
            pass
        settling.capture_usage({"cost_rub": "0.1"})


@then("its settlement does not replenish the new day's budget")
def after_midnight(budget):
    with pytest.raises(RuntimeRejected) as rejected:
        with budget.attempt(Observation("production", "assistant"), "paid", 1, local=False):
            pytest.fail("The new day was already spent")
    assert rejected.value.kind == "budget"
    assert rejected.value.retry_after == 86_399


@given("a runtime with one working slot and one waiting slot", target_fixture="queue")
def queue_state(tmp_path):
    return RuntimeLimits(RuntimeConfig(concurrent_requests=1, queue_size=1), tmp_path)


@when("a caller queues behind a running request and is cancelled", target_fixture="queue_result")
def cancel_queued(queue):
    async def exercise():
        async def queued():
            async with queue.slot() as waited_ms:
                return waited_ms

        async with queue.slot():
            waiting = asyncio.create_task(queued())
            await asyncio.sleep(0)
            with pytest.raises(RuntimeRejected) as full:
                await queued()
            waiting.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiting
            replacement = asyncio.create_task(queued())
            await asyncio.sleep(0)
            assert not replacement.done()
        return full.value, await asyncio.wait_for(replacement, timeout=1)

    return asyncio.run(exercise())


@then("a full queue rejected a third request and a replacement can start after release")
def replacement_runs(queue_result):
    full, time_waited = queue_result
    assert full.kind == "busy"
    assert full.retry_after > 0
    assert time_waited >= 0


@given("a runtime with one working slot and a short queue deadline", target_fixture="queue")
def short_deadline(tmp_path):
    return RuntimeLimits(RuntimeConfig(concurrent_requests=1, queue_size=1, queue_wait_seconds=.01), tmp_path)


@when("a request waits too long for a slot", target_fixture="queue_result")
def queue_timeout(queue):
    async def exercise():
        async with queue.slot():
            with pytest.raises(RuntimeRejected) as rejected:
                async with queue.slot():
                    pytest.fail("The occupied slot must not be shared")
        async with queue.slot() as waited_ms:
            return rejected.value, waited_ms

    return asyncio.run(exercise())


@then("the expired request is rejected and the slot remains usable")
def timeout_frees(queue_result):
    rejected, waited_ms = queue_result
    assert rejected.kind == "busy"
    assert waited_ms >= 0


@given("a runtime with eighty kopecks daily and forty kopecks per attempt", target_fixture="budget")
def small_bound(tmp_path):
    config = RuntimeConfig(daily_budget_rub=Decimal(".8"), max_charge_rub=Decimal(".4"))
    return RuntimeLimits(config, tmp_path)


@when("the provider reports a forty-five kopeck charge")
def above_bound(budget):
    with budget.attempt(Observation("production", "assistant"), "paid", 1, local=False) as attempt:
        attempt.capture_usage({"cost_rub": ".45"})


@then("the next forty kopeck reservation is declined")
def charge_not_clipped(budget):
    with pytest.raises(RuntimeRejected) as rejected:
        with budget.attempt(Observation("production", "assistant"), "paid", 1, local=False):
            pytest.fail("The billed amount must count in full even if it was larger than the bound")
    assert rejected.value.kind == "budget"
