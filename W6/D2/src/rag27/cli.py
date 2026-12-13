"""Interactive offline assistant with cancellable Ollama streaming."""

import argparse
from dataclasses import dataclass, field
from datetime import datetime
import http.client
import ipaddress
import json
from pathlib import Path
import socket
import sys
from threading import Event, Lock, Thread
from time import perf_counter
from urllib.parse import urlsplit

DEFAULT_ENDPOINT = "http://127.0.0.1:11556"
DEFAULT_MODEL = "qwen3.5:2b-q4_K_M"
MAX_LINE = 1024 * 1024


class EndpointError(ValueError):
    """The endpoint does not identify a local Ollama HTTP service."""


class BackendError(RuntimeError):
    """Ollama couldn't finish streaming the requested answer."""


class Cancelled(RuntimeError):
    """The user stopped the local generation."""


class Busy(RuntimeError):
    """One generation already occupies the only slot."""


class StopToken:
    def __init__(self):
        self.stopped = Event()
        self.lock = Lock()
        self._socket = None

    def attach(self, connection_socket):
        with self.lock:
            self._socket = connection_socket
            self.check()

    def detach(self):
        with self.lock:
            self._socket = None

    def cancel(self):
        with self.lock:
            self.stopped.set()
            if self._socket is not None:
                try:
                    self._socket.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def check(self):
        if self.stopped.is_set():
            raise Cancelled("Генерация остановлена пользователем.")


class Client:
    def __init__(self, base, model, timeout=40, context=4096, prediction=256):
        try:
            url = urlsplit(base)
            host, port = url.hostname, url.port or 80
            local = host == "localhost" or ipaddress.ip_address(host).is_loopback
        except (TypeError, ValueError):
            local = False
        if not local or url.scheme != "http" or url.path not in ("", "/") or url.username or url.password or url.query or url.fragment:
            raise EndpointError("Укажите loopback-адрес Ollama без параметров.")
        if not 0 < timeout <= 120 or not 1024 <= context <= 32768 or not 1 <= prediction <= 2048:
            raise ValueError("Недопустимый таймаут, контекст или лимит ответа.")
        self.host, self.port, self.model = host, port, model
        self.timeout, self.context, self.prediction = timeout, context, prediction

    def stream(self, prompt, on_chunk, stop):
        connection = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        response = None
        try:
            stop.check()
            connection.connect()
            stop.attach(connection.sock)
            payload = self.payload(prompt)
            connection.request("POST", "/api/generate", body=payload,
                               headers={"Content-Type": "application/json", "Accept": "application/x-ndjson"})
            response = connection.getresponse()
            if response.status != 200:
                raise BackendError(f"Ollama HTTP {response.status}. {error_message(response.read(4096))}")
            self.read_stream(response, on_chunk, stop)
        except TimeoutError as error:
            stop.check()
            raise BackendError("Таймаут ожидания ответа от Ollama.") from error
        except (OSError, http.client.HTTPException) as error:
            stop.check()
            raise BackendError(f"Связь с Ollama прервалась. {error}") from error
        finally:
            stop.detach()
            if response is not None:
                response.close()
            connection.close()

    def payload(self, prompt):
        return json.dumps({
            "model": self.model,
            "system": "Ты локальный помощник смены архива Маяк. Отвечай кратко и явно указывай допущения.",
            "prompt": prompt,
            "stream": True,
            "think": False,
            "keep_alive": "5m",
            "options": {"num_ctx": self.context, "num_predict": self.prediction, "temperature": 0},
        }, ensure_ascii=False).encode()

    def read_stream(self, response, on_chunk, stop):
        while True:
            stop.check()
            line = response.readline(MAX_LINE + 1)
            stop.check()
            if not line:
                raise BackendError("Поток оборвался до финального сообщения Ollama.")
            if len(line) > MAX_LINE:
                raise BackendError("Фрагмент Ollama превысил допустимый размер.")
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except ValueError as error:
                raise BackendError("Ollama вернул повреждённый NDJSON.") from error
            if not isinstance(event, dict):
                raise BackendError("Сообщение Ollama должно быть объектом.")
            if event.get("error"):
                raise BackendError(f"Ошибка модели. {event['error']}")
            fragment = event.get("response", "")
            if not isinstance(fragment, str):
                raise BackendError("Фрагмент ответа имеет неожиданный тип.")
            if fragment:
                on_chunk(fragment)
            if event.get("done") is True:
                return


def error_message(body):
    try:
        data = json.loads(body)
        if isinstance(data, dict) and isinstance(data.get("error"), str):
            return data["error"]
    except ValueError:
        pass
    return body.decode(errors="replace").strip()


@dataclass(frozen=True)
class Notice:
    kind: str
    text: str


@dataclass
class Ticket:
    stop: StopToken = field(default_factory=StopToken)
    done: Event = field(default_factory=Event)
    text: str = ""
    outcome: str = "running"
    error: str = ""


class Assistant:
    def __init__(self, client, emit):
        self.client = client
        self.emit = emit
        self.lock = Lock()
        self._active = None
        self._closed = False

    @property
    def busy(self):
        with self.lock:
            return self._active is not None

    def submit(self, prompt):
        if not prompt.strip() or len(prompt) > 16000:
            raise ValueError("Вопрос должен содержать от 1 до 16000 символов.")
        with self.lock:
            if self._closed:
                raise RuntimeError("Сеанс уже закрыт.")
            if self._active is not None:
                raise Busy("Модель занята. Дождитесь ответа или введите /cancel.")
            ticket = Ticket()
            worker = Thread(target=self._generate, args=(prompt, ticket), daemon=True)
            self._active = ticket
            worker.start()
            return ticket

    def _generate(self, prompt, ticket):
        parts = []
        start = perf_counter()

        def chunk(fragment):
            if not parts:
                first = perf_counter() - start
                self.emit(Notice("streaming", f"Первый фрагмент через {first:.2f} с."))
            parts.append(fragment)
            self.emit(Notice("chunk", fragment))

        try:
            self.emit(Notice("loading", "Ожидаю Ollama. При холодном старте модель загружается в память."))
            self.client.stream(prompt, chunk, ticket.stop)
            if not "".join(parts).strip():
                raise BackendError("Модель завершила запрос с пустым ответом.")
            ticket.outcome = "complete"
            self.emit(Notice("complete", f"Ответ завершён за {perf_counter() - start:.2f} с."))
        except Cancelled as error:
            ticket.outcome = "cancelled"
            self.emit(Notice("cancelled", str(error)))
        except BackendError as error:
            ticket.outcome, ticket.error = "failed", str(error)
            self.emit(Notice("error", ticket.error))
        finally:
            ticket.text = "".join(parts)
            with self.lock:
                self._active = None
                ticket.done.set()

    def cancel(self):
        with self.lock:
            ticket = self._active
        if ticket is not None:
            ticket.stop.cancel()
        return ticket

    def close(self):
        with self.lock:
            self._closed = True
        ticket = self.cancel()
        if ticket is not None:
            ticket.done.wait(self.client.timeout + 1)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class Terminal:
    def __init__(self, log):
        self.log = log
        self.lock = Lock()
        self.in_line = False

    def emit(self, event):
        with self.lock:
            stamp = datetime.now().astimezone().isoformat()
            self.log.write(json.dumps({"at": stamp, "kind": event.kind, "text": event.text},
                                      ensure_ascii=False) + "\n")
            self.log.flush()
            if event.kind == "chunk":
                print(event.text, end="", flush=True)
                self.in_line = True
            else:
                if self.in_line:
                    print(flush=True)
                    self.in_line = False
                print(f"[{event.text}]", flush=True)


def interactive(assistant, terminal):
    print("Помощник смены «Маяк». Введите вопрос, /cancel или /quit.", flush=True)
    while True:
        try:
            command = input()
        except EOFError:
            return 0
        if command == "/quit":
            return 0
        if command == "/cancel":
            if assistant.cancel() is None:
                terminal.emit(Notice("idle", "Активного запроса нет."))
            continue
        if not command.strip():
            continue
        try:
            assistant.submit(command)
        except (ValueError, Busy) as error:
            terminal.emit(Notice("busy", str(error)))


def main(argv=None):
    parser = argparse.ArgumentParser(description="День 27 · Локальный помощник смены «Маяк»")
    parser.add_argument("--endpoint", default=DEFAULT_ENDPOINT)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--timeout", type=float, default=40, help="Допустимая пауза в секундах до следующего фрагмента")
    parser.add_argument("--context", type=int, default=4096)
    parser.add_argument("--prediction", type=int, default=256)
    parser.add_argument("--prompt", help="Один вопрос. Без этого аргумента CLI читает команды.")
    parser.add_argument("--log-dir", type=Path, default=Path("logs"))
    args = parser.parse_args(argv)
    try:
        client = Client(args.endpoint, args.model, args.timeout, args.context, args.prediction)
    except ValueError as error:
        parser.error(str(error))
    args.log_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S_%f")
    with (args.log_dir / (stamp + "-assistant.log")).open("w", encoding="utf-8") as log:
        terminal = Terminal(log)
        with Assistant(client, terminal.emit) as assistant:
            try:
                if args.prompt is None:
                    return interactive(assistant, terminal)
                ticket = assistant.submit(args.prompt)
                ticket.done.wait()
                return 0 if ticket.outcome == "complete" else 1
            except KeyboardInterrupt:
                assistant.cancel()
                return 130
            except ValueError as error:
                terminal.emit(Notice("error", str(error)))
                return 1


if __name__ == "__main__":
    raise SystemExit(main())
