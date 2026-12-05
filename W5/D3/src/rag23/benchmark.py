"""Reproducible paired evaluation across retrieval modes and both indexes."""
import json

from rag22.benchmark import atomic_json, evidence_hit
from rag22.rag import public_hit

from .search import rewrite, search


VARIANTS = ("vector", "filtered", "hybrid", "rewrite")


def hit_summary(case, hits):
    result = []
    for index, chunk in enumerate(hits, 1):
        evidence = evidence_hit(case, chunk)
        fields = public_hit(chunk)
        fields.pop("text")
        result.append({"rank": index, "evidence": evidence, **fields})
    rank = next((item["rank"] for item in result if item["evidence"]), None)
    return {"hits": result, "rank": rank, "extra": sum(not item["evidence"] for item in result)}


def evaluate(llm, cases, indexes, output, spec):
    data = {"configuration": spec, "queries": {}, "rewrite_usage": {}}
    if output.exists():
        data = json.loads(output.read_text(encoding="utf-8"))
        if data["configuration"] != spec:
            raise ValueError("Сохранённый прогон относится к другой конфигурации.")

    for case in cases:
        if case["id"] not in data["queries"]:
            data["queries"][case["id"]] = rewrite(case["question"], llm)
            if getattr(llm, "usage", None):
                data["rewrite_usage"][case["id"]] = llm.usage[-1]
            atomic_json(output, data)

    data["results"] = {}
    settings = {key: spec[key] for key in ("top_k", "candidate_k", "minimum_score")}
    for strategy, chunks in indexes.items():
        rows = []
        for case in cases:
            variants = {}
            query = case["question"]
            revised = data["queries"][case["id"]]
            for name in VARIANTS:
                actual = revised if name == "rewrite" else query
                mode = "hybrid" if name == "rewrite" else name
                variants[name] = hit_summary(case, search(actual, chunks, mode=mode, **settings))
            rows.append({
                "case": case,
                "rewritten": revised,
                "available_in_index": any(evidence_hit(case, chunk) for chunk in chunks),
                "variants": variants,
            })
        metrics = {}
        for name in VARIANTS:
            measurements = [row["variants"][name] for row in rows]
            metrics[name] = {
                "questions": len(rows),
                "found": sum(item["rank"] is not None for item in measurements),
                "found_at_1": sum(item["rank"] == 1 for item in measurements),
                "extra": sum(item["extra"] for item in measurements),
                "context_chunks": sum(len(item["hits"]) for item in measurements),
                "mrr": round(sum(1 / item["rank"] for item in measurements if item["rank"]) / len(rows), 4),
            }
        data["results"][strategy] = {"questions": rows, "metrics": metrics}
    atomic_json(output, data)
    return data
