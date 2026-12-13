"""Measure load, prompt evaluation and token generation independently."""

import argparse
from datetime import datetime
import ipaddress
import json
from pathlib import Path
import platform
import re
import subprocess
from threading import Event, Thread
from time import perf_counter
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

NANOSECOND = 1_000_000_000
SMALL = "qwen3.5:2b-q4_K_M"
LARGE = "qwen3.5:9b"
DEFAULT_ENDPOINT = "http://127.0.0.1:11556"
SHORT = "В двух предложениях объясни, зачем ночной смене журнала «Маяк» нужна отметка времени."
MEDIUM = (
    "В 02:10 в журнале «Маяка» отмечен приём трёх лотков. В 02:15 один вернули. "
    "В 02:18 дежурный пишет, что три лотка на полке. Какие наблюдения совместимы? "
    "Назови факты, допустимую гипотезу и один вопрос дежурному."
)
LONG = "\n".join(
    [f"Лист П-{index:02}. Для окна {index + 1} указан запасной бумажный журнал. Ответственный проверяет метку и время."
     for index in range(1, 21)]
    + ["Исходя только из этих листов, составь схему передачи смены из четырёх шагов. "
       "Отдельно укажи, какой факт остаётся неподтверждённым."]
)


class BenchmarkError(RuntimeError):
    """The local benchmark could not obtain a complete measurement."""


def parse_generation(data, wall):
    if data.get("done") is not True or not isinstance(data.get("response"), str) or not data["response"].strip():
        raise BenchmarkError("Ollama вернул неполный или пустой ответ.")
    counters = ("load_duration", "prompt_eval_count", "prompt_eval_duration",
                "eval_count", "eval_duration", "total_duration")
    if any(type(data.get(key)) is not int or data[key] < 0 for key in counters):
        raise BenchmarkError("В ответе отсутствуют корректные счётчики Ollama.")
    if not data["eval_duration"] or not data["eval_count"]:
        raise BenchmarkError("Нет токенов или времени декодирования.")
    prefill = data["prompt_eval_duration"] / NANOSECOND
    decode = data["eval_duration"] / NANOSECOND
    cached = data.get("prompt_eval_cached_count")
    evaluated = (max(0, data["prompt_eval_count"] - cached)
                 if type(cached) is int and 0 <= cached <= data["prompt_eval_count"] else None)
    return {
        "response": data["response"].strip(),
        "finish": data.get("done_reason"),
        "wall_s": wall,
        "total_s": data["total_duration"] / NANOSECOND,
        "load_s": data["load_duration"] / NANOSECOND,
        "prompt_tokens": data["prompt_eval_count"],
        "cached_prompt_tokens": cached,
        "prefill_s": prefill,
        "prefill_tps": (evaluated / prefill if evaluated is not None else data["prompt_eval_count"] / prefill)
        if prefill else None,
        "generated_tokens": data["eval_count"],
        "decode_s": decode,
        "decode_tps": data["eval_count"] / decode,
    }


def tree_rss(output, root_pid):
    members = {int(pid): (int(parent), int(rss)) for pid, parent, rss in
               re.findall(r"^\s*(\d+)\s+(\d+)\s+(\d+)\s*$", output, re.MULTILINE)}
    if root_pid not in members:
        return None
    tree = {root_pid}
    while True:
        children = {pid for pid, (parent, _) in members.items() if parent in tree}
        if children <= tree:
            return sum(members[pid][1] for pid in tree) * 1024
        tree.update(children)


def system_text(*command):
    try:
        return subprocess.check_output(command, text=True, timeout=3, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def memory_pressure():
    match = re.search(r"System-wide memory free percentage:\s*(\d+)%", system_text("memory_pressure", "-Q"))
    return int(match[1]) if match else None


def sample_rss(pid):
    return tree_rss(system_text("ps", "-ax", "-o", "pid=,ppid=,rss="), pid) if pid else None


def server_pid(port):
    result = system_text("lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t").splitlines()
    return int(result[0]) if len(result) == 1 and result[0].isdigit() else None


def parse_local_url(url):
    parsed = urlsplit(url)
    try:
        loopback = parsed.hostname == "localhost" or ipaddress.ip_address(parsed.hostname).is_loopback
    except (TypeError, ValueError):
        loopback = False
    if not loopback or parsed.scheme != "http" or parsed.username or parsed.password or parsed.path not in ("", "/"):
        raise ValueError("Разрешён только прямой HTTP к Ollama на loopback.")
    if parsed.query or parsed.fragment:
        raise ValueError("Ожидается адрес без query и fragment.")
    return parsed


class DirectOnly(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Ollama:
    def __init__(self, base, timeout):
        self.base = base.rstrip("/")
        self.port = parse_local_url(base).port or 80
        self.timeout = timeout
        self.opener = build_opener(ProxyHandler({}), DirectOnly())

    def request(self, route, payload=None):
        data = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
        request = Request(self.base + route, data=data, headers={"Content-Type": "application/json"})
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                body = json.load(response)
        except HTTPError as error:
            info = error.read(2048).decode(errors="replace").strip()
            raise BenchmarkError(f"Ollama HTTP {error.code}. {info}") from error
        except (URLError, OSError, ValueError) as error:
            raise BenchmarkError(f"Ошибка связи с Ollama. {error}") from error
        if not isinstance(body, dict):
            raise BenchmarkError("Ollama вернул данные неожиданного формата.")
        if body.get("error"):
            raise BenchmarkError(f"Ollama: {body['error']}")
        return body

    def resident(self, model):
        matches = [item for item in self.request("/api/ps").get("models", []) if item.get("name") == model]
        return {key: matches[0].get(key) for key in ("size", "size_vram", "context_length")} if matches else {}

    def unload(self, model):
        if self.resident(model):
            self.request("/api/generate", {"model": model, "keep_alive": 0, "stream": False})
        if self.resident(model):
            raise BenchmarkError(f"{model} осталась загружена после запроса на выгрузку.")

    def generate(self, model, prompt, context, prediction):
        return self.request("/api/generate", {
            "model": model, "prompt": prompt, "stream": False, "think": False, "keep_alive": "5m",
            "options": {"num_ctx": context, "num_predict": prediction, "seed": 26, "temperature": 0},
        })


def model_weights(model, model_directory):
    name, separator, tag = model.rpartition(":")
    if not separator:
        name, tag = model, "latest"
    parts = name.split("/")
    if len(parts) == 1:
        parts.insert(0, "library")
    if len(parts) != 2 or not all(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", element) for element in [*parts, tag]):
        return None
    manifest = model_directory / "manifests" / "registry.ollama.ai" / Path(*parts) / tag
    try:
        data = json.loads(manifest.read_text())
        digests = {item["digest"] for item in data["layers"]
                   if item["mediaType"].endswith((".model", ".tensor"))
                   and re.fullmatch(r"sha256:[a-f0-9]{64}", item["digest"])}
        if not digests:
            return None
        sizes = [(model_directory / "blobs" / digest.replace(":", "-")).stat().st_size for digest in digests]
    except (OSError, KeyError, TypeError, ValueError):
        return None
    return {"weight_files": len(sizes), "weight_bytes": sum(sizes)}


def context_prompt(context):
    return (
        f"Начальная метка: КВАРЦ{context}.\n"
        + "\n".join(f"Позиция A{index:04}. Ящик вернули к окну. Подпись сотрудника не читается."
                    for index in range(context // 30))
        + f"\nКонечная метка: ГРАНИТ{context}.\nНазови только значения начальной и конечной меток."
    )


def measure(client, model, prompt, context, prediction, pid):
    baseline = sample_rss(pid)
    samples = [baseline] if baseline is not None else []
    stop = Event()

    def watch():
        while not stop.wait(0.18):
            value = sample_rss(pid)
            if value is not None:
                samples.append(value)

    monitor = Thread(target=watch, daemon=True)
    monitor.start()
    start = perf_counter()
    try:
        data = client.generate(model, prompt, context, prediction)
        result = parse_generation(data, perf_counter() - start)
    finally:
        stop.set()
        monitor.join()
    end = sample_rss(pid)
    if end is not None:
        samples.append(end)
    return {
        **result,
        "rss_base_bytes": baseline,
        "rss_peak_bytes": max(samples) if samples else None,
        "rss_samples": len(samples),
        "resident": client.resident(model),
        "memory_free_percent": memory_pressure(),
    }


def run(client, small, large, contexts, prediction, output, model_directory, pid=None):
    pid = pid or server_pid(client.port)
    version = client.request("/api/version").get("version")
    tags = {item["name"]: item for item in client.request("/api/tags").get("models", [])}
    if not all(name in tags for name in (small, large)):
        raise BenchmarkError("Обе модели должны быть уже установлены в локальном Ollama.")
    total_ram = system_text("sysctl", "-n", "hw.memsize")
    data = {
        "ollama_version": version, "ollama_pid": pid, "host": platform.machine(),
        "chip": system_text("sysctl", "-n", "machdep.cpu.brand_string"),
        "system": platform.platform(),
        "physical_ram_bytes": int(total_ram) if total_ram.isdigit() else None,
        "models": {name: {"package_bytes": tags[name]["size"], "details": tags[name].get("details", {}),
                          "digest": tags[name].get("digest"), "disk": model_weights(name, model_directory)}
                   for name in (small, large)},
        "trials": [],
    }

    def trial(model, label, prompt, context):
        row = {"model": model, "trial": label, "context": context, "prompt_chars": len(prompt)}
        try:
            row.update(measure(client, model, prompt, context, prediction, pid))
            if label == "context":
                text = row["response"].upper()
                row["markers_found"] = all(f"{marker}{context}" in text for marker in ("КВАРЦ", "ГРАНИТ"))
            row["ok"] = True
        except BenchmarkError as error:
            row.update(ok=False, error=str(error), memory_free_percent=memory_pressure())
        data["trials"].append(row)
        write_report(output, data)
        print(f"{model} {label} {context}: "
              + (f"{row['wall_s']:.2f} с, {row['decode_tps']:.1f} ток/с, {row['prompt_tokens']} токенов на входе"
                 if row["ok"] else row["error"]), flush=True)
        return row

    client.unload(small)
    try:
        trial(small, "cold-short", SHORT, contexts[0])
        trial(small, "warm-short", SHORT, contexts[0])
        trial(small, "warm-medium", MEDIUM, contexts[0])
        trial(small, "warm-long", LONG, contexts[0])
        for context in contexts:
            free = memory_pressure()
            if free is not None and free < 8:
                data["context_stop"] = f"Перед {context} свободная память по memory_pressure составила {free}%."
                break
            row = trial(small, "context", context_prompt(context), context)
            if not row["ok"]:
                data["context_stop"] = f"Ollama не завершил запрос при {context}."
                break
    finally:
        client.unload(small)
    client.unload(large)
    try:
        trial(large, "cold-short", SHORT, contexts[0])
        trial(large, "warm-medium", MEDIUM, contexts[0])
    finally:
        client.unload(large)
    write_report(output, data)
    return data


def write_report(output, data):
    temporary = output.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(output)


def main(argv=None):
    parser = argparse.ArgumentParser(description="День 26 · Замеры локальной LLM")
    parser.add_argument("--endpoint", default=DEFAULT_ENDPOINT)
    parser.add_argument("--small", default=SMALL)
    parser.add_argument("--large", default=LARGE)
    parser.add_argument("--contexts", type=int, nargs="+", default=[4096, 8192, 16384, 32768])
    parser.add_argument("--prediction", type=int, default=64)
    parser.add_argument("--timeout", type=float, default=150)
    parser.add_argument("--pid", type=int)
    parser.add_argument("--output", type=Path, default=Path("submission/benchmark.json"))
    parser.add_argument("--model-directory", type=Path, default=Path.home() / ".ollama/models")
    args = parser.parse_args(argv)
    if args.contexts != sorted(set(args.contexts)) or not 1024 <= min(args.contexts) <= max(args.contexts) <= 32768:
        parser.error("Укажите возрастающую последовательность 1024–32768.")
    if not 1 <= args.prediction <= 256 or not 0 < args.timeout <= 300 or args.small == args.large:
        parser.error("Нужны разные модели, положительный таймаут ≤300 и 1–256 выходных токенов.")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S_%f")
    log = args.output.parent / (stamp + "-benchmark.log")
    try:
        run(Ollama(args.endpoint, args.timeout), args.small, args.large, args.contexts,
            args.prediction, args.output, args.model_directory, args.pid)
    except (BenchmarkError, OSError, ValueError) as error:
        print(error)
        log.write_text(f"Ошибка. {error}\n", encoding="utf-8")
        return 1
    log.write_text(args.output.read_text(encoding="utf-8"), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
