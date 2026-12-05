"""Command-line entry points for grounded QA and its benchmark."""

import argparse
import json
from pathlib import Path

from rag24.evaluate import run_benchmark
from rag24.ground import DEFAULT_THRESHOLD, Grounded


def main():
    day = Path(__file__).resolve().parents[2]
    corpus = day.parent / "D1"
    parser = argparse.ArgumentParser(description="RAG с дословными цитатами и проверкой источника")
    parser.add_argument("--index", type=Path, default=corpus / "submission" / "structure.sqlite3")
    parser.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("ask", help="Проверка одного вопроса")
    one.add_argument("question")
    bench = sub.add_parser("benchmark", help="Проверка десяти вопросов и пяти ловушек")
    bench.add_argument("--known", type=Path, default=corpus / "questions.json")
    bench.add_argument("--traps", type=Path, default=day / "traps.json")
    bench.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    from rag21.index import load_index
    from rag22.llm import GPT

    llm = GPT.from_env()
    assistant = Grounded(llm, load_index(args.index), threshold=args.threshold)
    if args.command == "ask":
        result = assistant.answer(args.question)
        public = {key: result[key] for key in ("status", "answer", "sources", "reason")}
        print(json.dumps(public, ensure_ascii=False, indent=2))
        return

    result = run_benchmark(assistant, args.known, args.traps)
    result["settings"].update(index_file=args.index.name, model=llm.model, provider=llm.provider)
    result["usage"] = llm.usage
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result["metrics"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
