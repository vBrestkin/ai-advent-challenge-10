"""Independent evidence and abstention metrics for the day 24 experiment."""

import json
import unicodedata


def _normalize(text):
    return unicodedata.normalize("NFC", text).casefold().replace("ё", "е")


def summarize(rows):
    known = [row for row in rows if row["kind"] == "known"]
    traps = [row for row in rows if row["kind"] == "trap"]
    draft_answers = [row for row in traps if isinstance(row.get("raw_answer"), str) and row["raw_answer"].strip()]
    return {
        "known_count": len(known),
        "known_retrieval_hits": sum(row.get("target_found", False) for row in known),
        "known_answered": sum(row["status"] == "answered" for row in known),
        "known_correct": sum(row.get("term_match", False) for row in known),
        "known_with_sources": sum(bool(row["sources"]) for row in known),
        "known_with_quotes": sum(any(src.get("quote") for src in row["sources"]) for row in known),
        "trap_count": len(traps),
        "traps_abstained": sum(row["status"] == "abstained" for row in traps),
        "traps_hallucinated": sum(row["status"] == "answered" for row in traps),
        "traps_raw_answers": len(draft_answers),
        "traps_blocked_raw_answers": sum(row["status"] == "abstained" for row in draft_answers),
        "raw_quotes": sum(row["raw_quote_attempts"] for row in rows),
        "raw_unconfirmed_quotes": sum(row["raw_quote_mismatches"] for row in rows),
        "published_quotes": sum(len(row["sources"]) for row in rows),
        "model_calls": sum(row.get("model_called", False) for row in rows),
    }


def run_dataset(assistant, known_cases, trap_cases):
    from rag23.search import search

    rows = []
    for kind, cases in (("known", known_cases), ("trap", trap_cases)):
        for case in cases:
            query = case["question"]
            hits = search(query, assistant.chunks, mode="hybrid", top_k=assistant.top_k)
            result = assistant.answer(query, hits=hits)
            row = {**case, **result, "kind": kind}
            if kind == "known":
                row["target_found"] = any(
                    hit["source"] == case["source"] and case["anchor"] in hit["text"] for hit in hits
                )
                row["cites_expected_source"] = any(
                    citation["source"] == case["source"] for citation in result["sources"]
                )
                row["term_match"] = result["status"] == "answered" and all(
                    _normalize(term) in _normalize(result["answer"]) for term in case["terms"]
                )
            rows.append(row)
    return rows


def run_benchmark(assistant, known_path, traps_path):
    known_cases = json.loads(known_path.read_text(encoding="utf-8"))
    trap_cases = json.loads(traps_path.read_text(encoding="utf-8"))
    rows = run_dataset(assistant, known_cases, trap_cases)
    weak_question = "Кто написал скрипичный концерт ре мажор, сочинение тридцать пять?"
    weak_control = {"question": weak_question, **assistant.answer(weak_question)}
    return {
        "settings": {
            "mode": "hybrid",
            "top_k": assistant.top_k,
            "minimum_cosine": assistant.threshold,
            "answer_validation": "exact substring in at least one verified citation",
        },
        "metrics": summarize(rows),
        "rows": rows,
        "weak_control": weak_control,
    }
