import argparse
import json
import logging
import re
import sqlite3
import statistics
import subprocess
import time
import unicodedata
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from http.client import HTTPException
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


SYSTEM = {
    "plain": "Ответь по приведённому фрагменту документа. Отвечай кратко на русском языке.",
    "extract": (
        "Извлеки из фрагмента ровно то значение, о котором спросили. "
        "Если рядом есть похожие коды, версии, названия или числа, сначала сопоставь объект "
        "из вопроса с его строкой в документе. Выведи только запрошенное значение. "
        "Если во фрагменте ответа нет, напиши «Нет данных»."
    ),
}
ALTERNATIVES = {
    "q02": ("лунную скобу",),
    "q03": ("синем маячке",),
    "q05": ("карту стеллажа",),
    "q09": ("5 минуте", "5 й минуте", "5 я минута", "пятая минута"),
}
EXACT_ALTERNATIVES = {"q09": ("5",)}
OPTIONS = {"temperature": 0, "seed": 42, "num_predict": 96}
MIB = 1024**2


class BenchmarkError(Exception):
    """A missing or invalid measurement."""


@dataclass(frozen=True)
class Variant:
    name: str
    tag: str
    parameters: str
    quant: str
    context: int
    template: str


def variants():
    base = Variant("baseline", "qwen3.5:2b-q4_K_M", "2B", "Q4_K_M", 2048, "plain")
    return [
        base,
        replace(base, name="quant", tag="qwen3.5:2b-q8_0", quant="Q8_0"),
        replace(base, name="size", tag="qwen3.5:4b-q4_K_M", parameters="4B"),
        replace(base, name="context", context=4096),
        replace(base, name="template", template="extract"),
    ]


def load_cases(questions_path, index_path):
    questions = json.loads(questions_path.read_text(encoding="utf-8"))
    cases = []
    with sqlite3.connect(index_path.resolve().as_uri() + "?mode=ro", uri=True) as db:
        for case in questions:
            row = db.execute(
                "SELECT chunk_id, text FROM chunks "
                "WHERE source = ? AND instr(text, ?) > 0 ORDER BY chunk_id LIMIT 1",
                (case["source"], case["anchor"]),
            ).fetchone()
            if row is None:
                raise BenchmarkError(f"{case['id']}: точная опора отсутствует в индексе")
            cases.append({**case, "chunk_id": row[0], "evidence": row[1]})
    return cases


def normalize(text):
    canonical = unicodedata.normalize("NFKC", text).casefold().replace("ё", "е")
    return " ".join(re.findall(r"[^\W_]+", canonical))


def matches(case, answer):
    words = f" {normalize(answer)} "
    expected = all(f" {normalize(term)} " in words for term in case["terms"])
    return (
        expected
        or answer.strip() in EXACT_ALTERNATIVES.get(case["id"], ())
        or any(f" {normalize(term)} " in words for term in ALTERNATIVES.get(case["id"], ()))
    )


def measure_stream(events, started_ns, clock=time.perf_counter_ns):
    fragments = []
    first_ns = None
    final = None
    for event in events:
        if not isinstance(event, dict) or event.get("error"):
            raise BenchmarkError(f"Ошибка потока Ollama: {event}")
        message = event.get("message") or {}
        content = message.get("content", "") if isinstance(message, dict) else None
        if not isinstance(content, str):
            raise BenchmarkError("В потоке Ollama ожидался текст ответа")
        if content:
            fragments.append(content)
            if first_ns is None and content.strip():
                first_ns = clock()
        if event.get("done") is True:
            final = event
    if final is None:
        raise BenchmarkError("Поток оборвался без финальной статистики")
    if first_ns is None:
        raise BenchmarkError("Модель не вернула видимый текст")
    if any(not isinstance(final.get(key), int) or final[key] <= 0 for key in
           ("prompt_eval_count", "eval_count", "eval_duration", "total_duration")):
        raise BenchmarkError("В финальном кадре нет статистики генерации")
    return {
        "answer": "".join(fragments).strip(),
        "ttft_ms": (first_ns - started_ns) / 1e6,
        "wall_ms": (clock() - started_ns) / 1e6,
        "decode_tps": final["eval_count"] * 1e9 / final["eval_duration"],
        "prompt_tokens": final["prompt_eval_count"],
        "output_tokens": final["eval_count"],
        "prompt_eval_ms": final.get("prompt_eval_duration", 0) / 1e6,
        "load_ms": final.get("load_duration", 0) / 1e6,
        "done_reason": final.get("done_reason"),
    }


def tree_rss(processes, root_pid):
    rows = [tuple(map(int, row.split())) for row in processes.splitlines() if row.strip()]
    if not any(pid == root_pid for pid, _, _ in rows):
        raise BenchmarkError(f"Нет процесса Ollama с PID {root_pid}")
    descendants = {root_pid}
    while True:
        expanded = descendants | {pid for pid, parent, _ in rows if parent in descendants}
        if expanded == descendants:
            return sum(rss for pid, _, rss in rows if pid in expanded) * 1024
        descendants = expanded


def model_memory(response, variant):
    models = response.get("models") or []
    if len(models) != 1 or models[0].get("name", "").casefold() != variant.tag.casefold():
        raise BenchmarkError(f"Ожидалась ровно одна активная модель {variant.tag}, список моделей {models}")
    model = models[0]
    if model.get("context_length") != variant.context:
        raise BenchmarkError(
            f"Запрошено окно {variant.context}, Ollama сообщает {model.get('context_length')}"
        )
    return {
        "allocated_bytes": model["size"],
        "accelerator_bytes": model["size_vram"],
        "context_length": model["context_length"],
        "model_digest": model.get("digest"),
    }


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Ollama:
    def __init__(self, base_url, timeout):
        try:
            url = urlparse(base_url)
            valid = (url.scheme == "http" and url.hostname in ("127.0.0.1", "localhost", "::1")
                     and url.port and url.username is None and url.path in ("", "/")
                     and not (url.query or url.fragment))
        except ValueError:
            valid = False
        if not valid:
            raise BenchmarkError("Для локального замера укажите loopback Ollama с HTTP и портом")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def request(self, route, payload=None):
        body = json.dumps(payload).encode() if payload is not None else None
        request = Request(self.base_url + "/api/" + route, data=body)
        if body is not None:
            request.add_header("Content-Type", "application/json")
        return self.opener.open(request, timeout=self.timeout)

    def fetch(self, route, payload=None):
        with self.request(route, payload) as response:
            return json.load(response)

    def generate(self, variant, case):
        payload = {
            "model": variant.tag,
            "think": False,
            "stream": True,
            "keep_alive": "5m",
            "options": {**OPTIONS, "num_ctx": variant.context},
            "messages": [
                {"role": "system", "content": SYSTEM[variant.template]},
                {"role": "user", "content": f"Фрагмент документа\n{case['evidence']}\n\n"
                                            f"Вопрос\n{case['question']}"},
            ],
        }
        started = time.perf_counter_ns()
        with self.request("chat", payload) as response:
            return measure_stream((json.loads(line) for line in response if line.strip()), started)

    def unload(self, variant):
        self.fetch("generate", {"model": variant.tag, "keep_alive": 0})


def process_rss(pid):
    table = subprocess.check_output(["ps", "-ax", "-o", "pid=,ppid=,rss="], text=True)
    return tree_rss(table, pid)


def summarize(rows, idle_rss):
    return {
        "correct": sum(row["correct"] for row in rows),
        "total": len(rows),
        "median_rss_mib": statistics.median(row["rss_bytes"] for row in rows) / MIB,
        "median_added_rss_mib": (statistics.median(row["rss_bytes"] for row in rows) - idle_rss) / MIB,
        "max_rss_mib": max(row["rss_bytes"] for row in rows) / MIB,
        "allocated_mib": statistics.median(row["allocated_bytes"] for row in rows) / MIB,
        "median_decode_tps": statistics.median(row["decode_tps"] for row in rows),
        "median_ttft_ms": statistics.median(row["ttft_ms"] for row in rows),
        "median_wall_ms": statistics.median(row["wall_ms"] for row in rows),
        "median_load_ms": statistics.median(row["load_ms"] for row in rows),
        "median_output_tokens": statistics.median(row["output_tokens"] for row in rows),
        "max_prompt_tokens": max(row["prompt_tokens"] for row in rows),
        "length_stops": sum(row["done_reason"] == "length" for row in rows),
    }


def run_series(ollama, variant, cases, pid, idle_rss):
    details = ollama.fetch("show", {"model": variant.tag})["details"]
    if details.get("quantization_level") != variant.quant:
        raise BenchmarkError(f"{variant.tag}: Ollama сообщает другое квантование ({details})")
    logging.info("Вариант %s, %s, окно %d, шаблон %s",
                 variant.name, variant.tag, variant.context, variant.template)
    warmup = {"question": "Как называется пробный образец?", "evidence": "Пробный образец называется Старт."}
    rows = []
    try:
        warmup_metrics = ollama.generate(variant, warmup)
        logging.info("Прогрев %s завершён за %.0f мс", variant.name, warmup_metrics["wall_ms"])
        for case in cases:
            measured = ollama.generate(variant, case)
            rss = process_rss(pid)
            memory = model_memory(ollama.fetch("ps"), variant)
            if measured["prompt_tokens"] + measured["output_tokens"] >= variant.context:
                raise BenchmarkError(f"{case['id']}: возможна обрезка контекста")
            row = {
                "id": case["id"], **measured, **memory, "rss_bytes": rss,
                "correct": matches(case, measured["answer"]),
            }
            rows.append(row)
            logging.info("%s %s | %s | %s | %.1f МиБ RSS | %.1f ток/с | %.0f мс TTFT",
                         variant.name, case["id"], case["question"], row["answer"],
                         rss / MIB, row["decode_tps"], row["ttft_ms"])
    finally:
        ollama.unload(variant)
        logging.info("Ollama выгрузил %s", variant.tag)
    return {
        **asdict(variant),
        "ollama_details": details,
        "warmup": warmup_metrics,
        "summary": summarize(rows, idle_rss),
        "rows": rows,
    }


def display(result, case_id=None, variant_name=None):
    if case_id is not None:
        case = next((item for item in result["cases"] if item["id"] == case_id), None)
        if case is None:
            raise BenchmarkError(f"В результате нет вопроса {case_id}")
        print(f"{case_id}  {case['question']}\nЭталон: {case['expected']}\nОпора: {case['anchor']}\n")
    print(f"{'Вариант':<10} {'Модель':<22} {'Окно':>4} {'Шаблон':<8} "
          f"{'Верно':>6} {'RSS, МиБ':>10} {'ток/с':>8} {'TTFT, мс':>10}")
    for variant in result["variants"]:
        if variant_name and variant["name"] != variant_name:
            continue
        summary = variant["summary"]
        print(
            f"{variant['name']:<10} {variant['tag']:<22} {variant['context']:>4} "
            f"{variant['template']:<8} {summary['correct']:>2}/{summary['total']:<3} "
            f"{summary['median_rss_mib']:>10.1f} {summary['median_decode_tps']:>8.1f} "
            f"{summary['median_ttft_ms']:>10.1f}"
        )
        if case_id:
            row = next((item for item in variant["rows"] if item["id"] == case_id), None)
            if row is not None:
                print(f"  Ответ: {row['answer']}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Сравнить варианты локальной LLM в Ollama")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="выполнить серию HTTP-запросов")
    run.add_argument("--ollama", default="http://127.0.0.1:11556")
    run.add_argument("--ollama-pid", type=int, required=True)
    run.add_argument("--timeout", type=float, default=120)
    run.add_argument("--questions", type=Path, default=Path("../../W5/D1/questions.json"))
    run.add_argument("--index", type=Path, default=Path("../../W5/D1/submission/structure.sqlite3"))
    run.add_argument("--variant", choices=[variant.name for variant in variants()])
    run.add_argument("--question")
    run.add_argument("--output", type=Path)
    show = commands.add_parser("show", help="прочитать результат без запросов к модели")
    show.add_argument("result", type=Path)
    show.add_argument("--question")
    show.add_argument("--variant", choices=[variant.name for variant in variants()])
    args = parser.parse_args(argv)
    try:
        if args.command == "show":
            display(json.loads(args.result.read_text(encoding="utf-8")), args.question, args.variant)
            return 0
        stamp = datetime.now().astimezone()
        suffix = stamp.strftime("%Y-%m-%d_%H-%M-%S")
        output = args.output or Path(f"runs/experiment_{suffix}.json")
        output.parent.mkdir(parents=True, exist_ok=True)
        log_path = output.parent / f"experiment_{suffix}.log"
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s %(message)s",
            handlers=[logging.FileHandler(log_path, encoding="utf-8"), logging.StreamHandler()],
        )
        ollama = Ollama(args.ollama, args.timeout)
        if ollama.fetch("ps").get("models"):
            raise BenchmarkError("В начале прогона Ollama должен быть свободен")
        cases = load_cases(args.questions, args.index)
        cases = [case for case in cases if not args.question or case["id"] == args.question]
        if not cases:
            raise BenchmarkError("Не найден контрольный вопрос для прогона")
        selected = [variant for variant in variants() if not args.variant or variant.name == args.variant]
        idle = process_rss(args.ollama_pid)
        result = {
            "recorded_at": stamp.isoformat(timespec="seconds"),
            "ollama_version": ollama.fetch("version")["version"],
            "idle_rss_bytes": idle,
            "complete": len(selected) == 5 and len(cases) == 10,
            "options": {**OPTIONS, "think": False},
            "templates": SYSTEM,
            "answer_grading": {"alternatives": ALTERNATIVES, "exact_alternatives": EXACT_ALTERNATIVES},
            "cases": cases,
            "variants": [run_series(ollama, variant, cases, args.ollama_pid, idle) for variant in selected],
        }
        output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        display(result)
        logging.info("Измерения сохранены в %s", output)
        print(f"Лог: {log_path}")
    except (BenchmarkError, HTTPException, URLError, OSError, ValueError,
            sqlite3.Error, subprocess.CalledProcessError) as exc:
        logging.error("Ошибка: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
