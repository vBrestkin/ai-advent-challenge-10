import json
import sys
from threading import Barrier, Lock
from uuid import UUID

import pytest
import day34_benchmark as benchmark
from pytest_bdd import given, scenarios, then, when

from day34_benchmark import run_benchmark, write_report

scenarios("day34_benchmark.feature")


class Endpoint:
    def __init__(self, *, malformed=False, barrier=None, disconnect=False, healthy_mode="fixture"):
        self.malformed = malformed
        self.barrier = barrier
        self.disconnect = disconnect
        self.healthy_mode = healthy_mode
        self.requests = []
        self.active = 0
        self.peak = 0
        self.lock = Lock()

    def __call__(self, payload):
        with self.lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
            self.requests.append(payload)
            index = len(self.requests)
        try:
            if self.barrier is not None and payload["client_id"] in ("bench-01", "bench-02"):
                self.barrier.wait()
            if self.disconnect and index == 1:
                raise ConnectionResetError("private fixture detail")
            scenario = payload["scenario"]
            cache_hit = (payload["variant"] == "optimized" and scenario != "trial"
                         and payload["client_id"] in ("bench-04", "bench-05"))
            outage = payload["fault"] == "unavailable"
            calls = 0 if cache_hit else (3 if scenario == "trial" else 1)
            return {
                "kind": "degraded" if outage else "answer",
                "quality_ok": not outage,
                "models": (["fixture-model" if payload["variant"] == "optimized" else "control-model"]
                           if calls else []),
                "provider_mode": "fixture" if payload["fault"] != "none" else self.healthy_mode,
                "request_id": "fixture-" + str(index),
                "message": "Private synthetic model output",
                "measurements": {
                    "duration_ms": 100 * calls + 10,
                    "queue_ms": 4,
                    "cache": "hit" if cache_hit else "miss",
                    "calls": calls,
                    "retries": 0,
                    "model_errors": int(outage),
                    "prompt_tokens": 250 * calls,
                    "completion_tokens": 25 * calls,
                    "billed_cost_micros": None if self.malformed else 2345 * calls,
                    "estimated_cost_micros": 125 * calls,
                    "unpriced_calls": int(outage),
                },
            }
        finally:
            with self.lock:
                self.active -= 1


@given("a scripted observation endpoint", target_fixture="endpoint")
def endpoint():
    return Endpoint()


@given("a scripted observation endpoint that waits for two simultaneous requests", target_fixture="endpoint")
def concurrent_endpoint():
    return Endpoint(barrier=Barrier(2, timeout=2))


@given("a scripted observation endpoint with missing billing measurements", target_fixture="endpoint")
def malformed_endpoint():
    return Endpoint(malformed=True)


@given("a scripted observation endpoint with one connection failure", target_fixture="endpoint")
def disconnecting_endpoint():
    return Endpoint(disconnect=True)


@when("I benchmark the clean workload", target_fixture="report")
def clean(endpoint):
    return run_benchmark(parallel=1, repetitions=1, send=endpoint)


@when("I benchmark the clean workload with two parallel slots", target_fixture="report")
def concurrent(endpoint):
    return run_benchmark(parallel=2, repetitions=1, send=endpoint)


@when("I benchmark one controlled outage and recovery", target_fixture="report")
def fault(endpoint):
    return run_benchmark(parallel=4, repetitions=1, fault="unavailable", send=endpoint)


@when("I ask for a run above the configured bounds")
def excessive(endpoint):
    for parallel, repetitions in [(5, 1), (1, 6), (0, 1), (1, 0)]:
        with pytest.raises(ValueError):
            run_benchmark(parallel=parallel, repetitions=repetitions, send=endpoint)


@then("the two variants receive identical ordered cases with balanced repetition")
def equal_cases(endpoint, report):
    variants = report["variants"]
    assert [entry["variant"] for entry in variants] == ["baseline", "optimized"]
    assert len(endpoint.requests) == 12
    assert len({case["run_id"] for case in endpoint.requests}) == 1
    assert UUID(endpoint.requests[0]["run_id"]).version == 4
    expected = list(zip(["catalog", "steps", "trial"] * 2, ["none"] * 6))
    for variant in ("baseline", "optimized"):
        cases = [item for item in endpoint.requests if item["variant"] == variant]
        assert [(item["scenario"], item["fault"]) for item in cases] == expected
        assert [item["client_id"] for item in cases] == [f"bench-{i:02d}" for i in range(1, 7)]


@then("the report splits verified answers, cost, and unknown billing")
def scores(report, tmp_path):
    base, optimized = [entry["summary"] for entry in report["variants"]]
    assert base["quality_ok"] == optimized["quality_ok"] == 6
    assert base["calls"] == 10
    assert optimized["calls"] == 8
    assert optimized["cache_hits"] == optimized["warm_cache_hits"] == 2
    assert base["models"] == ["control-model"] and optimized["models"] == ["fixture-model"]
    assert base["provider_modes"] == optimized["provider_modes"] == ["fixture"]
    assert optimized["cold_cache_hits"] == 0
    assert optimized["billed_cost_micros"] == 18760
    assert optimized["estimated_cost_micros"] == 1000
    assert optimized["unpriced_calls"] == 0
    assert optimized["p95_duration_ms"] == 310
    assert optimized["p95_queue_ms"] == 4

    json_path, markdown_path = write_report(report, tmp_path)
    assert json.loads(json_path.read_text()) == report
    markdown = markdown_path.read_text()
    assert "0,018760" in markdown
    assert "0,001000" in markdown
    assert "control-model" in markdown and "fixture-model" in markdown
    assert "Private synthetic model output" not in json_path.read_text()


@then("the benchmark has exactly two requests in flight at its peak")
def peak(endpoint, report):
    assert endpoint.peak == 2
    assert report["parallel"] == 2


@then("only the optimized variant is measured and recovery follows the outage")
def recovery(endpoint, report):
    assert report["phase"] == "fault"
    assert report["parallel"] == 1
    assert [item["variant"] for item in endpoint.requests] == ["optimized", "optimized"]
    assert [item["fault"] for item in endpoint.requests] == ["unavailable", "none"]
    assert [item["kind"] for item in report["variants"][0]["records"]] == ["degraded", "answer"]


@then("the benchmark rejects the configuration before it contacts the endpoint")
def rejected(endpoint):
    assert not endpoint.requests


@then("the report labels malformed responses and excludes their measurements")
def malformed(report):
    for variant in report["variants"]:
        assert variant["summary"]["protocol_errors"] == 6
        assert variant["summary"]["billed_cost_micros"] is None
        assert all(row["measurements"] is None for row in variant["records"])


@then("the report records the failed request without counting any model calls for it")
def disconnected(endpoint, report):
    assert len(endpoint.requests) == 12
    baseline = report["variants"][0]
    assert baseline["summary"]["transport_errors"] == 1
    assert baseline["summary"]["calls"] == 9
    assert baseline["records"][0]["measurements"] is None
    assert "private fixture detail" not in json.dumps(report)


@given("a local HTTP connection stub", target_fixture="connection")
def fake_connection(monkeypatch):
    calls = []

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def read(self, limit):
            calls.append(("read", limit))
            return b'{"fixture": true}'

    class Connection:
        def __init__(self, host, port, timeout):
            calls.append(("connection", host, port, timeout))

        def request(self, method, path, body, headers):
            calls.append(("request", method, path, json.loads(body), headers))

        def getresponse(self):
            return Response()

        def close(self):
            calls.append(("close",))

    monkeypatch.setattr(benchmark, "HTTPConnection", Connection)
    return calls


@when("I send one benchmark observation")
def send_local():
    assert benchmark.call_endpoint({"scenario": "catalog"}) == {"fixture": True}


@then("the request uses the fixed private loopback endpoint")
def fixed_endpoint(connection):
    assert connection == [
        ("connection", "127.0.0.1", 18034, 45),
        ("request", "POST", "/internal/monitoring/day34", {"scenario": "catalog"},
         {"Content-Type": "application/json"}),
        ("read", 65_537),
        ("close",),
    ]


@when("I request a live comparison but observe the fixture", target_fixture="report")
def wrong_provider(endpoint):
    return run_benchmark(parallel=1, source="live", send=endpoint)


@then("fixture responses are identified and rejected as live observations")
def reject_fixture(report):
    assert report["source"] == "live"
    for variant in report["variants"]:
        assert variant["summary"]["provider_mismatches"] == 6
        assert not variant["summary"]["quality_ok"]
        assert variant["summary"]["provider_modes"] == ["fixture"]
        assert all(row["kind"] == "provider_mismatch" for row in variant["records"])
    rendered = benchmark.render_report(report)
    assert "Запрошен" in rendered and "тестовый провайдер" in rendered


@given("the private loopback service reports fixture mode")
def fixture_server_mode(monkeypatch):
    monkeypatch.setattr(benchmark, "read_provider_mode", lambda: "fixture")

    def no_requests(**_):
        raise AssertionError("Sent benchmark requests before confirming the provider")
    monkeypatch.setattr(benchmark, "run_benchmark", no_requests)


@when("I ask the CLI to send live benchmark requests", target_fixture="error")
def wrong_target_mode(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(sys, "argv", ["benchmark", "--source", "live", "--output-dir", str(tmp_path)])
    with pytest.raises(SystemExit) as caught:
        benchmark.main()
    return caught.value, capsys.readouterr().err


@then("the CLI refuses the mode mismatch before posting")
def refused(error):
    exception, message = error
    assert exception.code == 2
    assert "endpoint сообщает fixture" in message


@when("I request a live recovery measurement with a controlled outage", target_fixture="report")
def live_recovery():
    return run_benchmark(parallel=1, source="live", fault="unavailable", send=Endpoint(healthy_mode="live"))


@then("the outage uses the fixture and the healthy check is labeled live")
def live_recovery_modes(report):
    variant, = report["variants"]
    assert [record["provider_mode"] for record in variant["records"]] == ["fixture", "live"]
    assert variant["summary"]["provider_mismatches"] == 0
