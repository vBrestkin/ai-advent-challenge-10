"""Run a four-way search comparison or examine one query."""
import argparse
import json
from pathlib import Path

from rag22.benchmark import fingerprint, model_id, read_cases
from rag22.rag import public_hit

from .benchmark import evaluate
from .search import CANDIDATE_K, MINIMUM_SCORE, TOP_K, rewrite, search


DAY21 = Path(__file__).resolve().parents[3] / "D1"


def main():
    parser = argparse.ArgumentParser(description="Фильтрация, BM25 и переформулировка для архива «Маяк»")
    parser.add_argument("--candidate-k", type=int, default=CANDIDATE_K)
    parser.add_argument("--top-k", type=int, default=TOP_K)
    parser.add_argument("--minimum-score", type=float, default=MINIMUM_SCORE)
    actions = parser.add_subparsers(dest="action", required=True)
    ask = actions.add_parser("search")
    ask.add_argument("question")
    ask.add_argument("--index", type=Path, default=DAY21 / "submission/structure.sqlite3")
    ask.add_argument("--mode", choices=("vector", "filtered", "hybrid", "rewrite"), default="hybrid")
    benchmark = actions.add_parser("benchmark")
    benchmark.add_argument("--fixed", type=Path, default=DAY21 / "submission/fixed.sqlite3")
    benchmark.add_argument("--structure", type=Path, default=DAY21 / "submission/structure.sqlite3")
    benchmark.add_argument("--cases", type=Path, default=DAY21 / "questions.json")
    benchmark.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    from rag21.index import load_index

    settings = {"candidate_k": args.candidate_k, "top_k": args.top_k, "minimum_score": args.minimum_score}
    if args.action == "search":
        question = args.question
        mode = args.mode
        if mode == "rewrite":
            from rag22.llm import GPT
            question = rewrite(question, GPT.from_env())
            mode = "hybrid"
        hits = search(question, load_index(args.index), mode=mode, **settings)
        result = {"question": args.question, "search_query": question, "hits": [public_hit(hit) for hit in hits]}
    else:
        from rag22.llm import GPT
        llm = GPT.from_env()
        paths = {"fixed": args.fixed, "structure": args.structure}
        spec = {**settings, "indexes_sha256": {name: fingerprint(path) for name, path in paths.items()},
                "cases_sha256": fingerprint(args.cases), "rewrite_model": model_id(llm)}
        data = evaluate(llm, read_cases(args.cases), {name: load_index(path) for name, path in paths.items()},
                        args.output, spec)
        result = {name: row["metrics"] for name, row in data["results"].items()}
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
