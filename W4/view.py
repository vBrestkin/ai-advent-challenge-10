"""Экран терминальной демонстрации, построенный из журналов прогона."""
import argparse
import json
import subprocess
from pathlib import Path
import time
from uuid import uuid4

from publish import EVENT


WEEK = Path(__file__).resolve().parent


def evidence(day, case):
    root = WEEK / f"D{day - 15}" / "submission" / "runs" / case
    data = json.loads((root / "result.json").read_text(encoding="utf-8"))
    events = [json.loads(line) for line in (root / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
    return root, data, events


def compact(data):
    return json.dumps(data, ensure_ascii=False)


def trace(data, events):
    for entry in events:
        print_event(entry)
    if "answer" in data:
        print(f"\nОтвет: {data.get('model_answer', data['answer'])}")
    if "reason" in data:
        print(f"\nОстановка: {data['step']} · {data['reason']}")
    if "saved" in data:
        print(f"Файл создан: {'да' if data['saved'] else 'нет'}")


def print_event(entry):
    event, details = entry["event"], entry["data"]
    if event == "MCP_OPEN":
        print(f"MCP OPEN  {details['alias']}  ·  {', '.join(details['discovered'])}")
    elif event == "MCP_UNAVAILABLE":
        print(f"MCP DOWN  {details['alias']}  ·  {details['error']}")
    elif event == "TRACKER_RESPONSE":
        print(f"HTTP      {details}")
    elif event == "TOOL_RESULT":
        print(f"→ {details['tool']} {compact(details['arguments'])}")
        result = details["result"]
        if "target" in result:
            result = {"target": result["target"]["datetime"]}
        print(f"← {compact(result)}")
    elif event == "MCP_CLOSE":
        print(f"MCP CLOSE {details['alias']}")
    elif event == "JOB_START":
        print(f"+{details['started_seconds']:6.3f} с  запуск {details['job']} (план: +{details['scheduled_seconds']:.1f} с)")
    elif event == "JOB_END":
        print(f"          {details['job']}: {details['status']}")


def schemas(data):
    request = data["first_request"]
    print(f"POST /chat/completions   {request['model']}")
    print(f"tool_choice: {request.get('tool_choice')}\n")
    for tool in request["tools"]:
        info = tool["function"]
        fields = info["parameters"].get("properties", {})
        print(f"function.name: {info['name']}")
        print(f"parameters: {', '.join(f'{name} ({schema.get('type', '?')})' for name, schema in fields.items())}")
    print("\nПолное тело доступно в runs/mixed/result.json → first_request")


def jobs(data):
    print(f"Период: {data['period']} · воспроизведение журнала по времени запуска")
    start = time.monotonic()
    for job in data["jobs"]:
        time.sleep(max(0, start + job["started_seconds"] - time.monotonic()))
        print(f"+{job['started_seconds']:6.3f} с  {job['job']:<7}  {job['status']}  "
              f"(план: +{job['scheduled_seconds']:.1f} с)")


def summary(root, data):
    print("Из SQLite\n" + (root / "samples.csv").read_text(encoding="utf-8"))
    answer = data["summary"]["answer"]
    print("Сводка модели\n" + answer.replace("**", "").replace("`", ""))


def live(day, case):
    parent = WEEK / ".lab" / "video-takes"
    parent.mkdir(parents=True, exist_ok=True)
    output = parent / f"{day}-{case}-{uuid4().hex[:8]}"
    log = None
    cursor = 0
    command = [str(WEEK / "run"), str(day), case, "--out", str(output)]
    print(f"Запускаю {day} {case} через Polza.ai. События идут по мере выполнения.")
    with subprocess.Popen(command, cwd=WEEK, stdout=subprocess.DEVNULL) as child:
        while True:
            if log is None:
                log = next(output.glob("*.log"), None)
            if log is not None:
                with log.open(encoding="utf-8") as stream:
                    stream.seek(cursor)
                    while line := stream.readline():
                        if not line.endswith("\n"):
                            break
                        cursor = stream.tell()
                        match = EVENT.fullmatch(line.rstrip("\n"))
                        if match:
                            event = match["event"]
                            details = json.loads(match["data"])
                            if event == "TOOL_RESULT" and day == 18:
                                if details["tool"].endswith("__save"):
                                    print(f"SQLite ← {details['arguments']['run_id']}: {details['arguments']['minutes']} мин")
                                if details["tool"].endswith("__read_period"):
                                    print(f"SQLite → {details['result']['count']} строки, среднее {details['result']['average_minutes']} мин")
                            else:
                                print_event({"event": event, "data": details})
            if child.poll() is not None and (output / "result.json").exists():
                break
            if child.poll() is not None:
                raise RuntimeError(f"Демонстрация оборвалась: {child.returncode}")
            time.sleep(0.1)
    result = json.loads((output / "result.json").read_text(encoding="utf-8"))
    expected = "partial" if day == 20 and case == "outage" else "ok"
    if result["status"] != expected:
        raise RuntimeError(f"Демонстрация {output.name}: {result['status']}")
    if day == 18:
        values = [row["minutes"] for row in result["summary"]["rows"]]
        if values != [12, 18, 15]:
            raise RuntimeError("Сводка получила неверный набор измерений.")
        print("Модель сформировала сводку по всем трём строкам.")
    else:
        answer = result.get("model_answer", result.get("answer"))
        if answer:
            print(f"Ответ: {answer}")
    print(f"Статус: {result['status']} · запись {output.name}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("day", type=int)
    parser.add_argument("case")
    parser.add_argument("page", choices=("trace", "schemas", "jobs", "summary", "file", "live"))
    args = parser.parse_args()
    if args.page == "live":
        live(args.day, args.case)
        return
    root, data, events = evidence(args.day, args.case)
    if args.page == "trace":
        trace(data, events)
    elif args.page == "schemas":
        schemas(data)
    elif args.page == "jobs":
        jobs(data)
    elif args.page == "summary":
        summary(root, data)
    else:
        print((root / "mayak-report.txt").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
