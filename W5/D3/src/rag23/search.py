"""Dense retrieval, relevance filtering, BM25, and reciprocal rank fusion."""
from collections import Counter
from math import isfinite, log1p
import re

from rag22.rag import embed_query, vector_search


CANDIDATE_K = 12
TOP_K = 4
MINIMUM_SCORE = 0.45
TOKEN = re.compile(r"\w+(?:[.-]\w+)*")
IDENTIFIER = re.compile(r"\b(?:\d+(?:\.\d+)+|[a-z]{1,12}-\d+[a-z0-9-]*|[a-z][a-z0-9]*(?:_[a-z0-9]+)+)\b", re.I)


def tokens(text):
    return TOKEN.findall(text.casefold().replace("ё", "е"))


def identifiers(query):
    return list(dict.fromkeys(IDENTIFIER.findall(query)))


def bm25_rank(query, chunks, *, limit):
    query_terms = set(tokens(query))
    total = len(chunks)
    if not query_terms or not total:
        return []
    counters = [Counter(tokens(chunk["text"])) for chunk in chunks]
    lengths = [sum(counter.values()) for counter in counters]
    average_length = sum(lengths) / total or 1
    frequencies = Counter(term for counter in counters for term in query_terms.intersection(counter))
    weights = {term: log1p((total - count + 0.5) / (count + 0.5)) for term, count in frequencies.items()}

    ranked = []
    for chunk, counter, length in zip(chunks, counters, lengths):
        length_norm = 1.2 * (0.25 + 0.75 * length / average_length)
        score = sum(weight * (counter[term] * 2.2) / (counter[term] + length_norm)
                    for term, weight in weights.items() if term in counter)
        if score > 0:
            ranked.append({**chunk, "bm25_score": score})
    return sorted(ranked, key=lambda item: (-item["bm25_score"], item["chunk_id"]))[:limit]


def fusion(dense, lexical, query, *, limit):
    rows = {}
    query_ids = {item.casefold() for item in identifiers(query)}
    for name, hits in (("vector_rank", dense), ("lexical_rank", lexical)):
        for rank, chunk in enumerate(hits, 1):
            row = rows.setdefault(chunk["chunk_id"], {**chunk, "fusion_score": 0.0})
            row[name] = rank
            row["fusion_score"] += 1 / (30 + rank)
            if "bm25_score" in chunk:
                row["bm25_score"] = chunk["bm25_score"]
    for row in rows.values():
        row["exact_identifiers"] = sorted(query_ids.intersection(tokens(row["text"])))
    return sorted(rows.values(), key=lambda row: (
        -len(row["exact_identifiers"]), -row["fusion_score"], -row["score"], row["chunk_id"]
    ))[:limit]


def search(query, chunks, *, mode="hybrid", top_k=TOP_K, candidate_k=CANDIDATE_K,
           minimum_score=MINIMUM_SCORE, embedder=embed_query):
    if mode not in {"vector", "filtered", "hybrid"}:
        raise ValueError(f"Неизвестный режим поиска: {mode}")
    if type(top_k) is not int or type(candidate_k) is not int or not 1 <= top_k <= candidate_k:
        raise ValueError("Требуется 1 <= top_k <= candidate_k.")
    if not isfinite(minimum_score) or not -1 <= minimum_score <= 1:
        raise ValueError("Порог cosine должен лежать между -1 и 1.")
    dense = vector_search(query, chunks, top_k=max(1, len(chunks)), embedder=embedder)
    candidates = dense[:candidate_k]
    if mode == "vector":
        return candidates[:top_k]
    if mode == "filtered":
        return [hit for hit in candidates if hit["score"] >= minimum_score][:top_k]
    lexical = bm25_rank(query, dense, limit=candidate_k)
    return fusion(candidates, lexical, query, limit=top_k)


REWRITE_SYSTEM = (
    "Перепиши вопрос в один короткий поисковый запрос для документации вымышленного "
    "полярного ботанического архива «Маяк». Сохрани тему и точные коды, версии и имена функций. "
    "Не отвечай на вопрос, не добавляй предполагаемые факты и не добавляй внешние названия. "
    "Верни только строку запроса."
)


def rewrite(query, llm):
    if not query.strip():
        raise ValueError("Вопрос для переформулировки пуст.")
    response = llm.ask([{"role": "system", "content": REWRITE_SYSTEM},
                        {"role": "user", "content": query}], max_tokens=120)
    result = " ".join(response.split())
    if not 2 <= len(result) <= 320:
        raise ValueError("Модель вернула некорректную длину поискового запроса.")
    original = identifiers(query)
    allowed = {term.casefold() for term in original}
    if any(term.casefold() not in allowed for term in identifiers(result)):
        return query.strip()
    present = set(tokens(result))
    omitted = [term for term in original if term.casefold() not in present]
    return " ".join([result, *omitted])
