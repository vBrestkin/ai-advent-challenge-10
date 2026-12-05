"""Review correctness independently from evidence retrieval."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import unicodedata


def normalized(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().replace("ё", "е")
                    .translate(str.maketrans("–—‑−", "----")).split())


def answer_correct(case, answer):
    value = normalized(answer)
    # The fixtures use evidence phrases with exact numbers and names.
    return bool(case["terms"]) and all(normalized(term) in value for term in case["terms"])


def evidence_hit(case, chunk):
    return chunk["source"] == case["source"] and normalized(case["anchor"]) in normalized(chunk["text"])


def assess(case, answer, hits):
    found = any(evidence_hit(case, chunk) for chunk in hits)
    correct = answer_correct(case, answer)
    classification = ("supported_correct" if found else "unsupported_correct") if correct else (
        "generation_miss" if found else "retrieval_miss"
    )
    return {"correct": correct, "retrieved": found, "classification": classification}


def atomic_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temp.replace(path)


def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_cases(path):
    cases = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(cases, list) or not cases:
        raise ValueError("Нужен список контрольных вопросов.")
    ids = set()
    for case in cases:
        if not isinstance(case, dict) or any(not isinstance(case.get(key), str) or not case[key].strip()
               for key in ("id", "question", "source", "anchor", "expected")):
            raise ValueError("У контрольного вопроса отсутствует обязательное поле.")
        terms = case.get("terms")
        if case["id"] in ids or not isinstance(terms, list) or not terms or not all(isinstance(x, str) and x.strip() for x in terms):
            raise ValueError(f"Повтор идентификатора или некорректное ожидание: {case['id']}")
        ids.add(case["id"])
    return cases


def model_id(llm):
    return getattr(llm, "model", type(llm).__name__)


def evaluate(assistant, cases, output: Path, spec):
    data = {"configuration": spec, "cases": {}}
    if output.exists():
        data = json.loads(output.read_text(encoding="utf-8"))
        if data["configuration"] != spec:
            raise ValueError("Существующий результат относится к другим данным. Выберите новый файл.")

    for case in cases:
        row = data["cases"].setdefault(case["id"], {"case": case})
        if "bare" not in row:
            row["bare"] = assistant.ask(case["question"], use_rag=False)
            row["bare"]["correct"] = answer_correct(case, row["bare"]["answer"])
            atomic_json(output, data)
        if "rag" not in row:
            result = assistant.ask(case["question"], use_rag=True)
            row["rag"] = result | assess(case, result["answer"], result["hits"])
            atomic_json(output, data)

    rows = list(data["cases"].values())
    data["summary"] = {
        "questions": len(rows),
        "bare_correct": sum(row["bare"]["correct"] for row in rows),
        "rag_correct": sum(row["rag"]["correct"] for row in rows),
        "hits": sum(row["rag"]["retrieved"] for row in rows),
        "misses": sum(not row["rag"]["retrieved"] for row in rows),
        "classifications": dict(Counter(row["rag"]["classification"] for row in rows)),
    }
    atomic_json(output, data)
    return data
