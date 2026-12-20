"""Bounded metric families for Prometheus."""

from collections import defaultdict
from collections.abc import Iterator
import json

from .monitoring_events import MICROS, Observation


_COUNTERS = (
    "career_requests_total",
    "career_faq_cache_total",
    "career_model_attempts_total",
    "career_model_tokens_total",
    "career_model_retries_total",
    "career_model_cost_rub_total",
    "career_model_billed_cost_rub_total",
    "career_model_estimated_cost_rub_total",
    "career_model_unpriced_attempts_total",
    "career_tool_calls_total",
)
_HISTOGRAMS = (
    "career_request_duration_seconds",
    "career_request_queue_duration_seconds",
    "career_model_attempt_duration_seconds",
    "career_tool_duration_seconds",
)
_BUCKETS_MS = (25, 100, 250, 500, 1000, 2000, 5000, 10000, 20000, 35000, 60000)
Sample = tuple[str, str, str, int]


def _sample(family: str, labels: dict, value: int = 1, *, suffix: str = "") -> Sample:
    return family, family + suffix, json.dumps(labels, separators=(",", ":")), value


def _latency(family: str, labels: dict, duration_ms: int) -> Iterator[Sample]:
    for ceiling in _BUCKETS_MS:
        yield _sample(family, {**labels, "le": f"{ceiling / 1000:g}"},
                      int(duration_ms <= ceiling), suffix="_bucket")
    yield _sample(family, {**labels, "le": "+Inf"}, suffix="_bucket")
    yield _sample(family, labels, suffix="_count")
    yield _sample(family, labels, duration_ms, suffix="_sum")


def measurements(event: Observation, duration_ms: int) -> Iterator[Sample]:
    scope = {"scope": event.scope}
    request = dict(scope, kind=event.kind)
    yield _sample("career_requests_total", dict(request, status=event.status))
    yield from _latency("career_request_duration_seconds", request, duration_ms)
    if event.queue_ms or event.model_attempts:
        yield from _latency("career_request_queue_duration_seconds", request, event.queue_ms)
    if event.cache != "bypass":
        yield _sample("career_faq_cache_total", {**scope, "status": event.cache})
    for attempt in event.model_attempts:
        yield _sample("career_model_attempts_total", dict(scope, status=attempt.status))
        yield from _latency("career_model_attempt_duration_seconds", scope, attempt.duration_ms)
        yield _sample("career_model_retries_total", scope, int(attempt.retry))
        yield _sample("career_model_unpriced_attempts_total", scope, int(attempt.unpriced))
        if attempt.prompt_tokens is not None:
            yield _sample("career_model_tokens_total", dict(scope, direction="prompt"), attempt.prompt_tokens)
        if attempt.completion_tokens is not None:
            yield _sample("career_model_tokens_total", dict(scope, direction="completion"), attempt.completion_tokens)
        if not attempt.unpriced:
            yield _sample("career_model_cost_rub_total", scope,
                          (attempt.billed_cost_micros or 0) + (attempt.estimated_cost_micros or 0))
        if attempt.billed_cost_micros is not None:
            yield _sample("career_model_billed_cost_rub_total", scope, attempt.billed_cost_micros)
        if attempt.estimated_cost_micros is not None:
            yield _sample("career_model_estimated_cost_rub_total", scope, attempt.estimated_cost_micros)
    for tool in event.tools:
        labels = dict(scope, tool=tool.name)
        yield _sample("career_tool_calls_total", dict(labels, status=tool.status))
        yield from _latency("career_tool_duration_seconds", labels, tool.duration_ms)


def prometheus(rows: Iterator[Sample]) -> str:
    series = defaultdict(list)
    for family, name, raw_labels, value in rows:
        parsed_labels = json.loads(raw_labels)
        group = tuple((key, item) for key, item in parsed_labels.items() if key != "le")
        presentation_order = {"_bucket": 0, "_count": 1, "_sum": 2}.get(name.removeprefix(family), 0)
        order = group, presentation_order, float(parsed_labels.get("le", 0))
        labels = ",".join(f"{key}={json.dumps(item)}" for key, item in parsed_labels.items())
        if name.endswith("_rub_total"):
            number = f"{value // MICROS}.{value % MICROS:06d}"
        elif name.endswith("_seconds_sum"):
            number = f"{value // 1000}.{value % 1000:03d}"
        else:
            number = str(value)
        series[family].append((order, f"{name}{{{labels}}} {number}"))
    output = []
    for kind, names in (("counter", _COUNTERS), ("histogram", _HISTOGRAMS)):
        for name in names:
            output.append(f"# TYPE {name} {kind}")
            output.extend(line for _, line in sorted(series[name]))
    return "\n".join(output) + "\n"
