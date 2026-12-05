"""Command line for a paired trial or a single archive question."""
import argparse
import json
from pathlib import Path

from .benchmark import evaluate, fingerprint, model_id, read_cases
from .rag import Rag


DAY21 = Path(__file__).resolve().parents[3] / "D1"


def main():
    parser = argparse.ArgumentParser(description="Первый RAG-запрос к архиву «Маяк»")
    parser.add_argument("--index", type=Path, default=DAY21 / "submission/structure.sqlite3")
    parser.add_argument("--top-k", type=int, default=4)
    actions = parser.add_subparsers(dest="action", required=True)
    ask = actions.add_parser("ask")
    ask.add_argument("question")
    ask.add_argument("--without-rag", action="store_true")
    benchmark = actions.add_parser("benchmark")
    benchmark.add_argument("--cases", type=Path, default=DAY21 / "questions.json")
    benchmark.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    from rag21.index import load_index
    from .llm import GPT

    llm = GPT.from_env()
    chunks = [] if args.action == "ask" and args.without_rag else load_index(args.index)
    assistant = Rag(llm, chunks, top_k=args.top_k)
    if args.action == "ask":
        result = assistant.ask(args.question, use_rag=not args.without_rag)
    else:
        cases = read_cases(args.cases)
        spec = {"index": args.index.name, "index_sha256": fingerprint(args.index),
                "cases_sha256": fingerprint(args.cases), "top_k": args.top_k, "model": model_id(llm)}
        result = evaluate(assistant, cases, args.output, spec)["summary"]
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
