"""Command line entry points for the client and the isolated gateway."""
import argparse
from datetime import datetime
import json
import logging
from pathlib import Path
from uuid import uuid4

from .experiment import run
from .router import Request, route
from .transport import Local, Provider, Proxy, gateway


MODE = {
    "local": "ЛОКАЛЬНО", "cloud": "ОБЛАКО", "offline": "ОФЛАЙН",
    "private": "ПРИВАТНО", "review": "НУЖНА ПРОВЕРКА",
}


def main():
    parser = argparse.ArgumentParser(description="Архив с локальной моделью и облачным шлюзом.")
    parser.add_argument("--logs", type=Path, default=Path("logs"))
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve")
    serve.add_argument("--port", type=int, default=11565)
    ask = sub.add_parser("ask")
    ask.add_argument("prompt")
    ask.add_argument("--context", type=Path)
    ask.add_argument("--public", action="store_true", help="Разрешить облако для открытых данных.")
    ask.add_argument("--integer", action="store_true")
    ask.add_argument("--verified", action="store_true")
    experiment = sub.add_parser("experiment")
    experiment.add_argument("--output", type=Path, required=True)
    for cli in (ask, experiment):
        cli.add_argument("--local", default="http://127.0.0.1:11434")
        cli.add_argument("--model", default="qwen3.5:2b-q4_K_M")
        cli.add_argument("--proxy", default="http://127.0.0.1:11565")
        cli.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    args.logs.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    logging.basicConfig(filename=args.logs / f"{stamp}_{args.command}_{uuid4().hex[:6]}.log",
                        format="%(asctime)s %(message)s", level=logging.INFO, encoding="utf-8")
    log = logging.getLogger("hybrid30")
    if args.command == "serve":
        try:
            gateway(args.port, Provider(), log)
        except KeyboardInterrupt:
            return
        return
    local, cloud = Local(args.local, args.model), Proxy(args.proxy)
    if args.offline:
        print("Режим ОФЛАЙН", flush=True)
    if args.command == "ask":
        context = args.context.read_text() if args.context else ""
        task = Request(args.prompt, context, args.public, args.integer, args.verified)
        result = route(task, local, cloud, offline=args.offline)
        print(f"[{MODE[result.mode]}] {result.reason}", flush=True)
        print(result.answer or "Ответа нет")
        log.info("ask mode=%s sent=%s", result.mode, result.sent)
    else:
        def report(case, result):
            print(f"{case.key} [{MODE[result.mode]}] {result.answer!r} | {result.reason}", flush=True)
            log.info("case=%s mode=%s sent=%s", case.key, result.mode, result.sent)

        data = run(local, cloud, offline=args.offline, report=report)
        data["local_model"] = args.model
        data["offline_flag"] = args.offline
        args.output.parent.mkdir(parents=True, exist_ok=True)
        temporary = args.output.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        temporary.replace(args.output)
        print(json.dumps(data["summary"], ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
