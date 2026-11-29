"""Копирует проверенные результаты в представление для сдачи."""
from decimal import Decimal
import json
from pathlib import Path
import re
import sqlite3


WEEK = Path(__file__).resolve().parent
CASES = {
    16: ("mcp", "mixed"),
    17: ("A-104", "Z-000"),
    18: ("schedule",),
    19: ("ok", "empty", "error"),
    20: ("ok", "outage"),
}
EVENT = re.compile(r"(?P<time>\S+) (?P<event>[A-Z_]+) (?P<data>.*)")


def main():
    for day, cases in CASES.items():
        day_dir = WEEK / f"D{day - 15}" / "submission"
        manifest = []
        for case in cases:
            source = WEEK / ".lab" / f"{day}-{case}"
            result = json.loads((source / "result.json").read_text(encoding="utf-8"))
            expected = ("stopped" if day == 19 and case != "ok" else
                        "partial" if day == 20 and case == "outage" else "ok")
            if result["status"] != expected:
                raise ValueError(f"{day}-{case}: ожидался статус {expected}")
            log = next(source.glob("*.log"))
            events = []
            for line in log.read_text(encoding="utf-8").splitlines():
                if match := EVENT.fullmatch(line):
                    events.append({"time": match["time"], "event": match["event"],
                                   "data": json.loads(match["data"])})
            archive = day_dir / "runs" / case
            archive.mkdir(parents=True, exist_ok=True)
            result.pop("budget", None)
            (archive / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            with (archive / "trace.jsonl").open("w", encoding="utf-8") as stream:
                for event in events:
                    if event["event"] != "RESULT":
                        stream.write(json.dumps(event, ensure_ascii=False) + "\n")
            for name in ("mayak-report.txt",):
                if (source / name).exists():
                    (archive / name).write_bytes((source / name).read_bytes())
            if day == 18:
                db = sqlite3.connect((source / "samples.sqlite3").as_uri() + "?mode=ro", uri=True)
                try:
                    records = db.execute("SELECT run_id, minutes, recorded_at FROM samples ORDER BY run_id").fetchall()
                finally:
                    db.close()
                assert records == [(row["run_id"], row["minutes"], row["recorded_at"]) for row in result["summary"]["rows"]]
                with (archive / "samples.csv").open("w", encoding="utf-8") as stream:
                    stream.write("run_id,minutes,recorded_at\n")
                    stream.writelines(",".join(map(str, row)) + "\n" for row in records)
            api = result["api"]
            manifest.append({"case": case, "status": result["status"], "requests": len(api),
                             "tokens": sum(row["total_tokens"] or 0 for row in api),
                             "cost_rub": str(sum(Decimal(row["cost_rub"] or 0) for row in api)),
                             "model_seconds": round(sum(row["seconds"] for row in api), 3)})
        (day_dir / "metrics.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
