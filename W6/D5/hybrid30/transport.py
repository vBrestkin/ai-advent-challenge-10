"""Loopback HTTP clients and the server-side cloud gateway."""
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request as HTTPRequest, build_opener

from .router import CloudUnavailable, Request, allowed, schema_for


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def loopback(url):
    address = urlsplit(url)
    if (address.scheme != "http" or address.hostname != "127.0.0.1" or not address.port
            or address.username is not None or address.path not in ("", "/")
            or address.query or address.fragment):
        raise ValueError("Укажите HTTP-адрес 127.0.0.1 с портом")
    return url.rstrip("/")


def encode(value):
    return json.dumps(value, ensure_ascii=False).encode()


def request(url, payload, timeout):
    message = HTTPRequest(url, encode(payload), {"Content-Type": "application/json"})
    with build_opener(ProxyHandler({}), NoRedirect()).open(message, timeout=timeout) as response:
        return json.load(response)


def messages(task):
    instruction = (
        'Ответь одним объектом JSON с двумя полями: answer и sources. '
        'В sources запиши массив строк с ID источников или пустой массив. '
        'Если дан контекст, опирайся на него.'
    )
    if task.integer:
        instruction += ' В answer запиши целое число JSON без кавычек, например {"answer":42,"sources":[]}. '
        instruction += ' Если из контекста ответ неизвестен, запиши null.'
    else:
        instruction += ' В answer запиши короткую строку. Если данных нет, сообщи об этом.'
    if task.verified:
        instruction += " Включи идентификаторы всех использованных строк вида [A]."
    content = task.prompt
    if task.context:
        content += "\n\nКонтекст\n" + task.context
    return [{"role": "system", "content": instruction}, {"role": "user", "content": content}]


LOCAL_MODEL = "qwen3.5:2b-q4_K_M"
CLOUD_MODEL = "mistralai/mistral-small-2603"
CLOUD_ROUTE = "mistral/zdr"


class Local:
    def __init__(self, url, model):
        self.url = loopback(url)
        if model != LOCAL_MODEL:
            raise ValueError(f"Модель должна быть локальным вариантом {LOCAL_MODEL}")
        self.model = model

    def __call__(self, task):
        try:
            body = request(self.url + "/api/chat", {
                "model": self.model, "messages": messages(task), "stream": False, "think": False,
                "format": schema_for(task), "options": {"temperature": 0, "num_ctx": 4096, "num_predict": 192},
            }, 45)
            if not isinstance(body, dict) or body.get("done") is not True or body.get("done_reason") == "length":
                raise ValueError("Оборванный ответ модели")
            content = body["message"]["content"]
            if not isinstance(content, str):
                raise ValueError("Некорректное содержимое ответа модели")
            return content
        except (URLError, KeyError, TypeError, ValueError, TimeoutError, OSError) as exc:
            raise RuntimeError(f"Ошибка Ollama ({type(exc).__name__})") from None


class Proxy:
    def __init__(self, url):
        self.url = loopback(url)

    def __call__(self, task):
        try:
            body = request(self.url + "/answer", asdict(task), 60)
            return body["text"], body["usage"]
        except HTTPError as exc:
            if exc.code == 403:
                exc.close()
                raise CloudUnavailable("шлюз отклонил запрос", False) from None
            try:
                status = json.load(exc)
                maybe_sent = status.get("sent")
                usage = status.get("usage")
            except (OSError, ValueError, AttributeError):
                maybe_sent = None
                usage = None
            finally:
                exc.close()
            raise CloudUnavailable("облако недоступно", maybe_sent, usage) from None
        except URLError as exc:
            refused = isinstance(exc.reason, ConnectionRefusedError)
            raise CloudUnavailable("шлюз недоступен", False if refused else None) from None
        except (KeyError, TimeoutError, ValueError, OSError):
            raise CloudUnavailable("ответ шлюза потерян", None) from None


def authorize_gateway(task):
    return allowed(task)


def parse_gateway_body(data):
    value = json.loads(data)
    if type(value) is not dict:
        raise ValueError("Ожидался JSON-объект")
    try:
        return Request(**value)
    except TypeError as exc:
        raise ValueError("Недопустимые поля") from exc


class Provider:
    """Load the existing challenge adapter only in the gateway process."""
    def __init__(self):
        self.gpt = None

    def __call__(self, task):
        if self.gpt is None:
            repo = Path(__file__).resolve().parents[3]
            sys.path.insert(0, str(repo / "W5/D2/src"))
            from rag22 import llm
            llm.MODEL, llm.PROVIDER = CLOUD_MODEL, CLOUD_ROUTE
            try:
                self.gpt = llm.GPT.from_env()
            except (RuntimeError, OSError):
                raise CloudUnavailable("каталог провайдера недоступен", False) from None
        used_before = len(self.gpt.usage)
        try:
            text = self.gpt.ask(messages(task), max_tokens=192, json_mode=True)
        except (RuntimeError, ValueError, OSError):
            charged = len(self.gpt.usage) > used_before
            usage = self.gpt.usage[-1] if charged else None
            raise CloudUnavailable("запрос провайдеру не завершён", True if charged else None, usage) from None
        usage = self.gpt.usage[-1]
        return text, {**usage, "model": CLOUD_MODEL, "route": CLOUD_ROUTE,
                      "rates": {k: str(v) for k, v in self.gpt.rates.items()}}


def gateway(port, provider, log):
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(8)

        def log_message(self, fmt, *values):
            log.info(fmt, *values)

        def reply(self, status, value):
            data = encode(value)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            if self.path != "/answer":
                return self.reply(404, {"sent": False})
            if self.headers.get_content_type() != "application/json":
                return self.reply(415, {"sent": False})
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 60000:
                    raise ValueError("Недопустимая длина")
                task = parse_gateway_body(self.rfile.read(size))
            except (ValueError, UnicodeError, OSError):
                return self.reply(400, {"sent": False})
            if not authorize_gateway(task):
                return self.reply(403, {"sent": False})
            try:
                text, usage = provider(task)
            except CloudUnavailable as exc:
                log.info("Provider unavailable (%s)", exc)
                return self.reply(503, {"sent": exc.attempted, "usage": exc.usage})
            return self.reply(200, {"text": text, "usage": usage})

    with HTTPServer(("127.0.0.1", port), Handler) as server:
        server.timeout = 3
        log.info("Шлюз слушает 127.0.0.1:%s", server.server_port)
        print(f"Шлюз слушает 127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()
