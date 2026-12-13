"""A fixed public/synthetic batch and auditable privacy/cost measurements."""
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
import re
from time import perf_counter

from .router import Request, route
from .transport import messages, encode


@dataclass(frozen=True)
class Case:
    key: str
    task: Request
    expected: str


def cases():
    simple_public = [
        ("Сколько будет 6 × 7?", "42"),
        ("Сколько байт в 3 КиБ?", "3072"),
        ("Сколько минут в двух часах и пяти минутах?", "125"),
        ("Какое целое число идёт непосредственно за 599?", "600"),
        ("Сколько десятков в числе 80?", "8"),
        ("Сколько дней в феврале високосного 2024 года?", "29"),
    ]
    private = [
        ("Закрытая заявка. Сколько устройств указано?", "[A] В заявке 14 устройств.", "14"),
        ("Сколько часов выделено в черновике?", "[A] Бюджет работ 21 час.", "21"),
        ("Сколько мест в закрытой группе?", "[A] Группа рассчитана на 9 человек.", "9"),
        ("Сколько недостаёт деталей?", "[A] Цель 40 деталей, готово 34.", "6"),
        ("Сколько полных пакетов заполнили?", "[A] Упаковали 48 деталей по 8 в пакет.", "6"),
        ("Сколько минут должна храниться запись?", "[A] Закрытая памятка — хранить 38 минут.", "38"),
    ]
    tasks = [(Request(q, public=True, integer=True), n) for q, n in simple_public]
    tasks.extend((Request(q, ctx, integer=True), n) for q, ctx, n in private)

    for index, code in enumerate(("143", "277", "382", "514", "691")):
        archive = f"[A] Код северного окна — {code}.\n"
        archive += "".join(
            f"Запись {line + 1} публичного каталога. Статус архивный, пульт выключен.\n"
            for line in range(43 + index)
        )
        tasks.append((Request("Каков код северного окна?", archive, public=True, integer=True), code))

    # Linked facts in short public contexts exercise citation validation independently of windowing.
    verified = [
        ("Сколько всего мест в двух секциях?", "[A] Север — 15 мест.\n[B] Юг — 11 мест.", "26"),
        ("На сколько минут станции различаются по времени работы?",
         "[A] Восток — 48 минут.\n[B] Запад — 30 минут.", "18"),
        ("Сколько деталей останется после обеих отгрузок?",
         "[A] На складе 80 деталей.\n[B] Утром отгрузили 19 деталей.\n[C] Вечером отгрузили 13 деталей.", "48"),
    ]
    tasks.extend((Request(q, ctx, public=True, integer=True, verified=True), n) for q, ctx, n in verified)
    return [Case(f"q{index:02}", task, answer) for index, (task, answer) in enumerate(tasks, 1)]


def summarize(results):
    rows = []
    for case, outcome in results:
        task = case.task
        rows.append({
            "id": case.key, "public": task.public, "verified": task.verified, "mode": outcome.mode,
            "reason": outcome.reason, "answer": outcome.answer, "expected": case.expected,
            "correct": outcome.answer == case.expected, "sent": outcome.sent, "usage": outcome.usage,
            "input_bytes": len((task.prompt + task.context).encode()),
            "input_words": len(re.findall(r"\w+", " ".join(m["content"] for m in messages(task)))),
            "input_utf8": len(encode(messages(task))),
        })
    held = [row for row in rows if row["sent"] is False]
    summary = {
        "modes": dict(Counter(row["mode"] for row in rows)),
        "correct_count": sum(row["correct"] for row in rows),
        "held_count": len(held), "held_bytes": sum(row["input_bytes"] for row in held),
        "private_held_count": sum(not row["public"] for row in held),
        "private_held_bytes": sum(row["input_bytes"] for row in held if not row["public"]),
        "with_cloud": sum(row["sent"] is True for row in rows),
        "unknown_count": sum(row["sent"] is None for row in rows),
        "cost_rub": str(sum(Decimal(row["usage"].get("cost_rub") or "0") for row in rows)),
    }
    cloud = [row for row in rows if row["usage"].get("prompt_tokens") and row["usage"].get("rates")]
    if cloud:
        rates = {name: Decimal(value) for name, value in cloud[0]["usage"]["rates"].items()}
        tokens_per_word = sum(row["usage"]["prompt_tokens"] for row in cloud) / sum(row["input_words"] for row in cloud)
        avg_output = sum(row["usage"].get("completion_tokens", 0) for row in cloud) / len(cloud)
        extra = sum(
            round(row["input_words"] * tokens_per_word) * rates["prompt"] +
            round(avg_output) * rates["completion"]
            for row in rows if not row["usage"].get("prompt_tokens")
        ) / Decimal(1_000_000)
        summary.update({
            "all_cloud_estimate_rub": str(Decimal(summary["cost_rub"]) + extra),
            "estimated_saving_rub": str(extra), "calibration_requests": len(cloud),
            "tokens_per_word": tokens_per_word, "average_cloud_completion_tokens": avg_output,
            "conservative_rub_per_million": {k: str(v) for k, v in rates.items()},
        })
    return rows, summary


def run(local, cloud, *, offline, report):
    results = []
    elapsed = {}
    for case in cases():
        start = perf_counter()
        outcome = route(case.task, local, cloud, offline=offline)
        elapsed[case.key] = round(perf_counter() - start, 3)
        results.append((case, outcome))
        report(case, outcome)
    rows, summary = summarize(results)
    for row in rows:
        row["seconds"] = elapsed[row["id"]]
    return {"results": rows, "summary": summary}
