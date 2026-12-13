"""Prepare the common retrieval snapshot and record controlled RAG experiments."""
import argparse
from datetime import datetime
from decimal import Decimal
import json
import os
from pathlib import Path
from statistics import median
from time import perf_counter
from uuid import uuid4

from rag21.index import load_index
from rag22.benchmark import answer_correct, atomic_json, evidence_hit, fingerprint, read_cases
from rag22.rag import public_hit
from rag23.search import search

from .cloud import CLOUD_MODEL, CLOUD_PROVIDER, cloud_backend
from .context import select_context
from .engine import MODEL, Ollama, answer


WEEK5 = Path(__file__).resolve().parents[4] / "W5"
INDEX = WEEK5 / "D1/submission/structure.sqlite3"
QUESTIONS = WEEK5 / "D1/questions.json"
TRAPS = WEEK5 / "D4/traps.json"
MAX_TOKENS = 230
SMALL_CONTEXT = 1024
VARIANTS = {
    "local-plain": ("full", 4096, False, 0),
    "local-full": ("full", 4096, True, 1),
    "local-window": ("window", SMALL_CONTEXT, True, 1),
    "local-extract": ("extract", SMALL_CONTEXT, True, 1),
    "cloud-full": ("full", None, True, 1),
}


def prepare(index, questions, traps):
    ollama = Ollama()
    chunks = load_index(index)
    cases = [{**case, "kind": "known"} for case in read_cases(questions)]
    cases.extend({**case, "kind": "trap"} for case in json.loads(traps.read_text(encoding="utf-8")))
    items = []
    for case in cases:
        started = perf_counter()
        hits = search(case["question"], chunks, top_k=4, mode="hybrid", embedder=ollama.embed)
        elapsed = perf_counter() - started
        items.append({"case": case, "hits": [public_hit(chunk) for chunk in hits], "retrieval_seconds": elapsed})
    return {"index_sha256": fingerprint(index), "questions_sha256": fingerprint(questions),
            "traps_sha256": fingerprint(traps), "items": items}


def summarize(rows, *, context_limit=None, cap=MAX_TOKENS):
    known = [row for row in rows if row["kind"] == "known"]
    traps = [row for row in rows if row["kind"] == "trap"]
    attempts = [attempt for row in rows for attempt in row["attempts"]]
    prompt_counts = [row["attempts"][0]["prompt_tokens"] for row in rows
                     if row["attempts"] and isinstance(row["attempts"][0].get("prompt_tokens"), int)]
    first_attempts = [row["attempts"][0] for row in rows if row["attempts"]]
    return {
        "known_correct": sum(row["correct"] for row in known),
        "known_total": len(known),
        "known_cited": sum(bool(row["sources"]) for row in known),
        "known_evidence_in_context": sum(row.get("evidence_in_context", False) for row in known),
        "trap_abstained": sum(row["status"] == "abstained" for row in traps),
        "trap_total": len(traps),
        "trap_hallucinated": sum(row["status"] == "answered" for row in traps),
        "raw_trap_answers": sum(row.get("raw_trap_answer", False) for row in traps),
        "strict_shape_first": sum(item["format_valid"] for item in first_attempts),
        "first_attempts": len(first_attempts),
        "known_strict_shape_first": sum(bool(row["attempts"] and row["attempts"][0]["format_valid"]) for row in known),
        "known_retry_questions": sum(row["retries"] > 0 for row in known),
        "known_retries": sum(row["retries"] for row in known),
        "retries": sum(row["retries"] for row in rows),
        "fits_context": sum(a.get("fits_context", False) for a in first_attempts) if context_limit else None,
        "max_prompt_tokens": max(prompt_counts, default=None),
        "first_prompt_fits_1024_with_reserve": (
            sum(n + cap <= SMALL_CONTEXT for n in prompt_counts) if context_limit else None),
        "known_median_seconds": round(median(row["generation_seconds"] for row in known), 4) if known else None,
        "known_median_query_seconds": round(median(
            row["generation_seconds"] + row["retrieval_seconds"] for row in known), 4) if known else None,
        "model_calls": len(attempts),
        "rubles_confirmed": str(sum((Decimal(str(a["cost_rub"])) for a in attempts if a.get("cost_rub") is not None), Decimal(0))),
    }


def _draft_present(attempt):
    try:
        draft = json.loads(attempt["raw"])
    except (TypeError, ValueError):
        return False
    return isinstance(draft, dict) and isinstance(draft.get("answer"), str) and bool(draft["answer"].strip())


def evaluate(snapshot, backend, name, output, config, emit):
    if output.exists():
        data = json.loads(output.read_text(encoding="utf-8"))
        if data["configuration"] != config:
            raise ValueError("This checkpoint belongs to a different experiment.")
    else:
        data = {"configuration": config, "rows": {}}

    for item in snapshot["items"]:
        case = item["case"]
        if case["id"] in data["rows"]:
            continue
        selected = select_context(case["question"], item["hits"], config["policy"])
        assessed = answer(backend, case["question"], selected, retries=config["retries"], max_tokens=config["max_tokens"])
        row = {
            **case, **assessed, "context_characters": sum(len(hit["text"]) for hit in selected),
            "retrieval_seconds": item["retrieval_seconds"],
            "generation_seconds": sum(a["seconds"] for a in assessed["attempts"]),
        }
        if case["kind"] == "known":
            row["evidence_in_context"] = any(evidence_hit(case, chunk) for chunk in selected)
            row["correct"] = (assessed["status"] == "answered" and answer_correct(case, assessed["answer"])
                              and any(cite["source"] == case["source"] for cite in assessed["sources"]))
        else:
            row["raw_trap_answer"] = any(_draft_present(a) for a in assessed["attempts"])
        data["rows"][case["id"]] = row
        atomic_json(output, data)
        emit(f"{name} {case['id']} · {row['status']} · {row['generation_seconds']:.2f} с · повторы {row['retries']}")

    data["summary"] = summarize(list(data["rows"].values()), context_limit=config["num_ctx"], cap=config["max_tokens"])
    atomic_json(output, data)
    return data["summary"]


def _show_answer(label, question, row, emit):
    emit(f"\n{label} · {question}")
    emit(f"Ответ · {row['answer']}")
    for source in row["sources"]:
        emit(f"Источник · {source['source']} · {source['section']} · {source['chunk_id']}")
        emit(f"Цитата · {source['quote']}")
    reason = f" · причина {row['reason']}" if row["reason"] else ""
    emit(f"{row['generation_seconds']:.2f} с · повторы {row['retries']}{reason}")


def _show(folder, name, example, emit):
    if example:
        data = json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))
        for case_id in example:
            row = data["rows"][case_id]
            _show_answer(case_id, row["question"], row, emit)
        return
    emit("Вариант          верно/10 вход+резерв≤1024  ретраи  ответ на ловушку  медиана, с")
    for variant in VARIANTS:
        path = folder / f"{variant}.json"
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if "summary" not in data:
                emit(f"{variant:17} в процессе, есть {len(data['rows'])} ответов")
                continue
            row = data["summary"]
            fits = row["first_prompt_fits_1024_with_reserve"]
            counts = f"{fits}/{row['first_attempts']}" if fits is not None else "—"
            emit(f"{variant:17} {row['known_correct']:2}/{row['known_total']:<2}  {counts:>16} "
                 f"{row['known_retries']:5}  {row['trap_hallucinated']:>8}/{row['trap_total']}         "
                 f"{row['known_median_seconds']:.2f}")


def _log_output(action):
    directory = Path(os.environ.get("RAG28_LOG_DIR", ".lab/logs"))
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    path = directory / f"{stamp}_{action}_{uuid4().hex[:8]}.log"
    path.touch(mode=0o600, exist_ok=False)

    def emit(message):
        with path.open("a", encoding="utf-8") as log:
            log.write(message + "\n")
        print(message, flush=True)

    return emit


def main():
    parser = argparse.ArgumentParser(description="Сравнить локальный и облачный RAG на общем индексе")
    modes = parser.add_subparsers(dest="action", required=True)
    query = modes.add_parser("ask", help="Ответить на новый вопрос полностью локально")
    query.add_argument("question")
    query.add_argument("--index", type=Path, default=INDEX)
    query.add_argument("--model", default=MODEL)
    query.add_argument("--policy", choices=("full", "window", "extract"), default="full")
    red = modes.add_parser("prepare", help="Получить все фрагменты локально и сохранить общий снимок")
    red.add_argument("--index", type=Path, default=INDEX)
    red.add_argument("--questions", type=Path, default=QUESTIONS)
    red.add_argument("--traps", type=Path, default=TRAPS)
    red.add_argument("--output", type=Path, required=True)
    run = modes.add_parser("benchmark", help="Провести одну серию ответов на общем снимке")
    run.add_argument("--snapshot", type=Path, required=True)
    run.add_argument("--output", type=Path, required=True)
    run.add_argument("--variant", choices=tuple(VARIANTS), required=True)
    run.add_argument("--model", default=MODEL)
    run.add_argument("--cloud-model", default=CLOUD_MODEL)
    run.add_argument("--cloud-provider", default=CLOUD_PROVIDER)
    show = modes.add_parser("show", help="Вывести сводку из сохранённых фактических прогонов")
    show.add_argument("--directory", type=Path, default=Path("submission"))
    show.add_argument("--variant", choices=tuple(VARIANTS), default="local-full")
    show.add_argument("--case", action="append")

    args = parser.parse_args()
    emit = _log_output(args.action)
    try:
        _run(args, emit)
    except (OSError, RuntimeError, ValueError) as exc:
        emit(f"Ошибка · {exc}")
        parser.exit(1)


def _run(args, emit):
    if args.action == "prepare":
        result = prepare(args.index, args.questions, args.traps)
        atomic_json(args.output, result)
        emit(f"Готов снимок с локальной выдачей по {len(result['items'])} вопросам.")
        return
    if args.action == "show":
        _show(args.directory, args.variant, args.case, emit)
        return
    if args.action == "ask":
        if not args.question.strip():
            raise ValueError("Укажите вопрос для поиска в архиве.")
        chunks = load_index(args.index)
        context = 4096 if args.policy == "full" else SMALL_CONTEXT
        backend = Ollama(args.model, num_ctx=context, strict=True)
        hits = search(args.question, chunks, top_k=4, mode="hybrid", embedder=backend.embed)
        result = answer(backend, args.question, select_context(args.question, hits, args.policy),
                        retries=1, max_tokens=MAX_TOKENS)
        result["generation_seconds"] = sum(item["seconds"] for item in result["attempts"])
        _show_answer(args.policy, args.question, result, emit)
        return
    policy, context, strict, retries = VARIANTS[args.variant]
    if context is None:
        backend = cloud_backend(args.cloud_model, args.cloud_provider)
    else:
        backend = Ollama(args.model, num_ctx=context, strict=strict)
    spec = {
        "snapshot_sha256": fingerprint(args.snapshot),
        "model": backend.model, "provider": getattr(backend, "provider", "ollama"),
        "variant": args.variant, "policy": policy, "num_ctx": context,
        "strict_output": strict, "retries": retries, "max_tokens": MAX_TOKENS,
    }
    snapshot = json.loads(args.snapshot.read_text(encoding="utf-8"))
    data = evaluate(snapshot, backend, args.variant, args.output, spec, emit)
    emit(json.dumps(data, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
