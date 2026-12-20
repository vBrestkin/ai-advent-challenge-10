"""Compare two versions of this service through its private loopback benchmark endpoint."""

from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
from http.client import HTTPConnection, HTTPException
import json
from math import ceil
from pathlib import Path
import re
from time import perf_counter
from uuid import uuid4


LOOPBACK = "127.0.0.1"
PORT = 18034
ENDPOINT = "/internal/monitoring/day34"
MAX_PARALLEL = 4
MAX_REPETITIONS = 5
REQUEST_TIMEOUT_SECONDS = 45
MAX_RESPONSE_BYTES = 64 * 1024
FAULTS = ("timeout_once", "unavailable", "quota_limit", "budget_limit")
SOURCES = ("live", "fixture")
PROVIDER_LABELS = {"live": "живой провайдер", "fixture": "тестовый провайдер",
                   "local": "локальная модель", "disabled": "модель отключена"}
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/:+\-]{0,159}")
SCENARIOS = ("catalog", "steps", "trial")
RESULT_KINDS = {
    "answer", "clarification", "confirmation", "tool_error", "degraded", "quota", "budget", "busy", "error",
}
TOTAL_FIELDS = (
    "calls", "retries", "model_errors", "prompt_tokens", "completion_tokens",
    "billed_cost_micros", "estimated_cost_micros", "unpriced_calls",
)


def _request(method, body=None):
    headers = {"Content-Type": "application/json"} if body is not None else {}
    with closing(HTTPConnection(LOOPBACK, PORT, timeout=REQUEST_TIMEOUT_SECONDS)) as connection:
        connection.request(method, ENDPOINT, body=body, headers=headers)
        with connection.getresponse() as response:
            if not 200 <= response.status < 300:
                raise ValueError("Unexpected benchmark HTTP status")
            body = response.read(MAX_RESPONSE_BYTES + 1)
    if len(body) > MAX_RESPONSE_BYTES:
        raise ValueError("Benchmark response exceeded its size limit")
    return json.loads(body)


def call_endpoint(payload):
    return _request("POST", json.dumps(payload))


def read_provider_mode():
    reply = _request("GET")
    if (not isinstance(reply, dict) or not isinstance(mode := reply.get("provider_mode"), str)
            or mode not in PROVIDER_LABELS):
        raise ValueError("Unknown provider mode")
    return mode


def _validated(reply):
    if not isinstance(reply, dict):
        raise ValueError("Invalid benchmark response")
    kind = reply.get("kind")
    quality = reply.get("quality_ok")
    request_id = reply.get("request_id")
    values = reply.get("measurements")
    provider_mode = reply.get("provider_mode")
    models = reply.get("models")
    if (not isinstance(kind, str) or kind not in RESULT_KINDS or type(quality) is not bool
            or not isinstance(request_id, str) or not 1 <= len(request_id) <= 64 or not isinstance(values, dict)):
        raise ValueError("Invalid benchmark response")
    fields = ("duration_ms", "queue_ms", *TOTAL_FIELDS)
    if any(type(values.get(field)) is not int or values[field] < 0 for field in fields):
        raise ValueError("Missing or invalid measurement")
    if (values["queue_ms"] > values["duration_ms"]
            or any(values[field] > values["calls"] for field in ("retries", "model_errors", "unpriced_calls"))):
        raise ValueError("Inconsistent measurements")
    if (not isinstance(provider_mode, str) or provider_mode not in PROVIDER_LABELS
            or not isinstance(models, list) or len(models) > values["calls"]
            or any(not isinstance(model, str) or MODEL_ID.fullmatch(model) is None for model in models)):
        raise ValueError("Invalid provider metadata")
    cache = values.get("cache")
    if cache not in ("hit", "miss", "bypass"):
        raise ValueError("Invalid cache status")
    return kind, quality, request_id, {"cache": cache, **{field: values[field] for field in fields}}, provider_mode, models


def _one(send, payload, source):
    started = perf_counter()
    provider_mode, models = None, []
    try:
        kind, quality, request_id, measurements, provider_mode, models = _validated(send(payload))
    except (OSError, HTTPException):
        kind, quality, request_id, measurements = "transport_error", None, None, None
    except ValueError:
        kind, quality, request_id, measurements = "protocol_error", None, None, None
    else:
        expected = "fixture" if payload["fault"] != "none" else source
        if expected is not None and provider_mode != expected:
            kind, quality, measurements = "provider_mismatch", None, None
    return {
        "scenario": payload["scenario"], "fault": payload["fault"], "client_id": payload["client_id"],
        "request_id": request_id, "kind": kind, "quality_ok": quality,
        "provider_mode": provider_mode, "models": models,
        "client_duration_ms": round((perf_counter() - started) * 1000), "measurements": measurements,
    }


def _percentile(values, fraction):
    ordered = sorted(values)
    return ordered[ceil(len(ordered) * fraction) - 1] if ordered else None


def _summary(records):
    measured = [row["measurements"] for row in records if row["measurements"] is not None]
    duration = [entry["duration_ms"] for entry in measured]
    hits = Counter(row["cache_phase"] for row in records if (row["measurements"] or {}).get("cache") == "hit")
    return {
        "requests": len(records),
        "quality_ok": sum(row["quality_ok"] is True for row in records),
        "answers": sum(row["kind"] == "answer" for row in records),
        "degraded": sum(row["kind"] == "degraded" for row in records),
        "protocol_errors": sum(row["kind"] == "protocol_error" for row in records),
        "transport_errors": sum(row["kind"] == "transport_error" for row in records),
        "provider_mismatches": sum(row["kind"] == "provider_mismatch" for row in records),
        "models": sorted({model for row in records for model in row["models"]}),
        "provider_modes": sorted({row["provider_mode"] for row in records if row["provider_mode"] is not None}),
        "unmeasured_requests": len(records) - len(measured),
        "cache_hits": sum(hits.values()),
        "cold_cache_hits": hits["cold"],
        "warm_cache_hits": hits["warm"],
        "kinds": dict(Counter(row["kind"] for row in records)),
        "p50_duration_ms": _percentile(duration, .5),
        "p95_duration_ms": _percentile(duration, .95),
        "p95_queue_ms": _percentile([entry["queue_ms"] for entry in measured], .95),
        **{field: sum(entry[field] for entry in measured) if measured else None for field in TOTAL_FIELDS},
    }


def run_benchmark(*, parallel=2, repetitions=1, fault=None, source=None, send=call_endpoint):
    if type(parallel) is not int or not 1 <= parallel <= MAX_PARALLEL:
        raise ValueError(f"Допустимый параллелизм от 1 до {MAX_PARALLEL}.")
    if type(repetitions) is not int or not 1 <= repetitions <= MAX_REPETITIONS:
        raise ValueError(f"Допустимое число повторов серии от 1 до {MAX_REPETITIONS}.")
    if fault is not None and fault not in FAULTS:
        raise ValueError("Неизвестный сценарий отказа.")
    if source is not None and source not in SOURCES:
        raise ValueError("Неизвестный режим провайдера.")

    run_id = str(uuid4())
    if fault is None:
        cases = tuple((scenario, "none") for scenario in SCENARIOS) * (2 * repetitions)
        variants = ("baseline", "optimized")
    else:
        cases = (("trial", fault), ("trial", "none")) * repetitions
        variants = ("optimized",)
        parallel = 1

    result = {
        "run_id": run_id, "started_at_utc": datetime.now(timezone.utc).isoformat(),
        "phase": "fault" if fault else "clean", "source": source, "parallel": parallel,
        "repetitions": repetitions, "variants": [],
    }
    for variant in variants:
        payloads = [
            {"run_id": run_id, "variant": variant, "scenario": scenario, "fault": injected, "client_id": f"bench-{i:02d}"}
            for i, (scenario, injected) in enumerate(cases, 1)
        ]
        batches = [(None, payloads)] if fault else [("cold", payloads[:len(SCENARIOS)]),
                                                     ("warm", payloads[len(SCENARIOS):])]
        records = []
        with ThreadPoolExecutor(max_workers=parallel) as workers:
            for phase, batch in batches:
                jobs = [workers.submit(_one, send, payload, source) for payload in batch]
                records.extend({**job.result(), "cache_phase": phase} for job in jobs)
        result["variants"].append({"variant": variant, "summary": _summary(records), "records": records})
    return result


def _rubles(micros):
    return "—" if micros is None else f"{Decimal(micros) / 1_000_000:.6f}".replace(".", ",")


def _table(headers, rows):
    def row(cells):
        return "| " + " | ".join("—" if cell is None else str(cell) for cell in cells) + " |"

    return "\n".join([row(headers), row(["---"] * len(headers)), *map(row, rows)])


def render_report(report):
    phase = "Сравнение на одинаковых запросах" if report["phase"] == "clean" else "Управляемый отказ и восстановление"
    source = PROVIDER_LABELS.get(report["source"], "режим не указан")
    variants = [(row["variant"], row["summary"]) for row in report["variants"]]
    performance = _table(
        ("Вариант", "Запросов", "Ответов", "Проверку прошли", "Аварийных ответов",
         "Без метрик", "p50, мс", "p95, мс", "Очередь p95, мс"),
        ((label, row["requests"], row["answers"], row["quality_ok"], row["degraded"],
          row["unmeasured_requests"], row["p50_duration_ms"], row["p95_duration_ms"], row["p95_queue_ms"])
         for label, row in variants),
    )
    spend = _table(
        ("Вариант", "Кэш холодный / прогретый", "Вызовы", "Повторы", "Ошибки модели", "Токены вход / выход",
         "Списано, ₽", "Оценка, ₽", "Вызовов без цены"),
        ((label, f'{row["cold_cache_hits"]} / {row["warm_cache_hits"]}' if report["phase"] == "clean" else row["cache_hits"],
          row["calls"], row["retries"], row["model_errors"],
          None if row["calls"] is None else f'{row["prompt_tokens"]} / {row["completion_tokens"]}',
          _rubles(row["billed_cost_micros"]), _rubles(row["estimated_cost_micros"]), row["unpriced_calls"])
         for label, row in variants),
    )
    steps = ""
    if report["phase"] == "fault":
        steps = "\n\n" + _table(
            ("Проверка", "Режим", "Результат", "Проверку прошёл", "Повторов"),
            ((record["fault"], PROVIDER_LABELS.get(record["provider_mode"], "—"),
              record["kind"], "да" if record["quality_ok"] else "нет",
              (record["measurements"] or {}).get("retries")) for record in report["variants"][0]["records"]),
        )
    observations = "\n".join(
        f'- `{label}`. Режимы в ответах — '
        + (", ".join(PROVIDER_LABELS[mode] for mode in row["provider_modes"]) or "нет данных")
        + ". Модели — " + (", ".join(f"`{model}`" for model in row["models"]) or "нет вызовов") + "."
        for label, row in variants
    )
    mismatches = sum(row["provider_mismatches"] for _, row in variants)
    notice = (f"\n\nНесовпадений режима — {mismatches}. Эти запросы исключены из сравнительных метрик."
              if mismatches else "")
    return (
        f'# День 34. {phase}\n\n'
        f'Запрошен {source}. Одновременно до {report["parallel"]} запросов. '
        f'Прогон {report["run_id"]}.\n\n'
        f'{performance}\n\n{spend}\n\n{observations}{steps}{notice}\n\n'
        'Задержки и расходы рассчитаны по полученным измерениям. '
        'Если по вызову нет цены, его расход неизвестен.\n'
    )


def write_report(report, output_dir):
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.fromisoformat(report["started_at_utc"]).strftime("%Y-%m-%d_%H-%M-%S")
    base = output_dir / f'day34_{stamp}Z_{report["run_id"][:8]}'
    json_path, markdown_path = base.with_suffix(".json"), base.with_suffix(".md")
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    markdown_path.write_text(render_report(report), encoding="utf-8")
    return json_path, markdown_path


def main():
    parser = ArgumentParser(description=f"Замеры через закрытый {LOOPBACK}:{PORT}{ENDPOINT}.")
    parser.add_argument("--parallel", type=int, choices=range(1, MAX_PARALLEL + 1), default=2)
    parser.add_argument("--repetitions", type=int, choices=range(1, MAX_REPETITIONS + 1), default=1)
    parser.add_argument("--source", choices=SOURCES, required=True)
    parser.add_argument("--fault", choices=FAULTS, help="Отдельный последовательный сценарий отказа и восстановления")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        mode = read_provider_mode()
        if mode != args.source:
            parser.error(f"Запрошен режим {args.source}, закрытый endpoint сообщает {mode}.")
        args.output_dir.mkdir(parents=True, exist_ok=True)
    except (OSError, HTTPException, ValueError):
        parser.error("Проверьте закрытый endpoint и папку для записи отчёта.")
    report = run_benchmark(parallel=args.parallel, repetitions=args.repetitions, fault=args.fault, source=args.source)
    json_path, markdown_path = write_report(report, args.output_dir)
    print(render_report(report))
    print(json_path)
    print(markdown_path)
    return int(any(row["summary"]["unmeasured_requests"] for row in report["variants"]))


if __name__ == "__main__":
    raise SystemExit(main())
