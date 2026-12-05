"""CLI and reproducible evaluation of two persistent conversations."""
from argparse import ArgumentParser
from datetime import datetime
import json
from pathlib import Path
from uuid import uuid4

from rag21.index import load_index
from rag22.llm import GPT
from rag23.search import search
from rag24.ground import Grounded

from .chat import Chat

DAY = Path(__file__).resolve().parents[2]
INDEX = DAY.parent / "D1/submission/structure.sqlite3"


def display(data):
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _contains(chunks, hits, source, anchor):
    return any(chunks[hit["chunk_id"]]["source"] == source and
               anchor in chunks[hit["chunk_id"]]["text"] for hit in hits)


def evaluate(app_factory, index, cases):
    by_id = {chunk["chunk_id"]: chunk for chunk in index}
    rows = []
    final_tasks = {}
    for case in cases:
        with app_factory() as app:
            sid = app.create(case["goal"], case["constraints"])
        for step, gold in enumerate(case["turns"], 1):
            # Reopen the same SQLite on every turn, as separate CLI invocations do.
            with app_factory() as app:
                turn = app.ask(sid, gold["question"])
                state = app.state(sid)
            turn.update(step=step, elliptical=step >= 3, expected_source=case["source"],
                        expected_anchor=gold["anchor"], expected_terms=gold["terms"],
                        raw_hit=_contains(by_id, turn["raw_hits"], case["source"], gold["anchor"]),
                        rewritten_hit=_contains(by_id, turn["rewritten_hits"], case["source"], gold["anchor"]),
                        correct=all(term.casefold() in turn["answer"].casefold() for term in gold["terms"])
                        and any(source["source"] == case["source"] for source in turn["sources"]),
                        goal_retained=state["task"]["goal"] == case["goal"],
                        constraints_retained=state["task"]["constraints"] == case["constraints"])
            rows.append({"scenario": case["id"], "chat_messages": len(state["history"]),
                         "timeline_messages": 1 + len(state["history"]), **turn})
            print(f"{case['id']} {step}/7 · raw={turn['raw_hit']} restored={turn['rewritten_hit']}"
                  f" cited={bool(turn['sources'])} · {turn['answer']}", flush=True)
        final_tasks[case["id"]] = state["task"]
    followups = [row for row in rows if row["elliptical"]]
    return {"rows": rows, "final_tasks": final_tasks, "summary": {
        "followups": len(followups), "raw_hits": sum(r["raw_hit"] for r in followups),
        "rewritten_hits": sum(r["rewritten_hit"] for r in followups),
        "cited": sum(bool(r["sources"]) for r in rows), "correct": sum(r["correct"] for r in rows),
        "final_goal": sum(r["goal_retained"] and r["constraints_retained"] for r in rows
                          if r["timeline_messages"] == 15),
    }}


def main():
    parser = ArgumentParser(description="Маяк · чат по документации")
    parser.add_argument("--db", type=Path, default=DAY / ".lab/chat.sqlite3")
    parser.add_argument("--index", type=Path, default=INDEX)
    commands = parser.add_subparsers(dest="action", required=True)
    new = commands.add_parser("new")
    new.add_argument("goal")
    new.add_argument("constraints")
    for name in ("ask", "state"):
        command = commands.add_parser(name)
        command.add_argument("session")
        if name == "ask":
            command.add_argument("question")
    bench = commands.add_parser("bench")
    bench.add_argument("--cases", type=Path, default=DAY / "scenarios.json")
    bench.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    model = GPT.from_env() if args.action in ("ask", "bench") else None
    chunks = load_index(args.index) if model is not None else []
    if model is None:
        grounder, retrieve = None, None
    else:
        grounder = Grounded(model, chunks)
        def retrieve(query):
            return search(query, chunks, mode="hybrid")
    def app():
        return Chat(args.db, model, grounder, retrieve)
    if args.action == "bench":
        result = evaluate(app, chunks, json.loads(args.cases.read_text(encoding="utf-8")))
        result.update(model=model.model, provider=model.provider, usage=model.usage)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        display(result["summary"])
    else:
        with app() as chat:
            if args.action == "new":
                result = {"session": chat.create(args.goal, args.constraints)}
            elif args.action == "state":
                result = chat.state(args.session)
            else:
                result = chat.ask(args.session, args.question)
        display(result)
    args.db.parent.mkdir(parents=True, exist_ok=True)
    log = args.db.parent / (datetime.now().strftime("%Y-%m-%d_%H-%M-%S") + "_" + uuid4().hex[:8] + ".log")
    log.touch(mode=0o600, exist_ok=False)
    log.write_text(json.dumps({"action": args.action, "result": result}, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
