from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from queue import Queue
from threading import Event, Thread

import pytest
from pytest_bdd import given, scenarios, then, when

from rag27.cli import Assistant, Client, Busy, EndpointError

scenarios("lifecycle.feature")


@pytest.fixture
def local_server():
    release, disconnected = Event(), Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            assert self.path == "/api/generate"
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            prompt = payload["prompt"]
            if prompt in {"missing", "memory"}:
                self.send_response(404 if prompt == "missing" else 500)
                self.end_headers()
                self.wfile.write(json.dumps({"error": "model not found" if prompt == "missing"
                                             else "not enough memory"}).encode())
                return

            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.end_headers()
            if prompt == "silent":
                release.wait(2)
                return
            self.send_event({"response": "Первая ", "done": False})
            if prompt == "broken":
                return
            if prompt == "backend error":
                self.send_event({"error": "runner crashed"})
                return
            if prompt == "disconnect":
                self.connection.settimeout(2)
                if self.connection.recv(1) == b"":
                    disconnected.set()
                return
            release.wait(2)
            self.send_event({"response": "строка", "done": True, "done_reason": "stop"})

        def send_event(self, message):
            self.wfile.write(json.dumps(message, ensure_ascii=False).encode() + b"\n")
            self.wfile.flush()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = Thread(target=server.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
    worker.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", release, disconnected
    finally:
        release.set()
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)


@given("a controllable local Ollama server", target_fixture="harness")
def harness(local_server):
    endpoint, release, disconnected = local_server
    events = Queue()
    with Assistant(Client(endpoint, "fixture", timeout=1), events.put) as assistant:
        yield assistant, events, release, disconnected


@when("I submit the first question", target_fixture="ticket")
def submit(harness):
    assistant, _, _, _ = harness
    return assistant.submit("disconnect")


def first_fragment(events):
    assert events.get(timeout=2).kind == "loading"
    assert events.get(timeout=2).kind == "streaming"
    event = events.get(timeout=2)
    assert (event.kind, event.text) == ("chunk", "Первая ")


@then("it shows loading and a partial answer before the last fragment")
def stream(harness, ticket):
    assistant, events, release, _ = harness
    first_fragment(events)
    assert not ticket.done.is_set()
    assistant.cancel()
    assert ticket.done.wait(2)
    complete = assistant.submit("complete")
    release.set()
    assert complete.done.wait(2)
    assert complete.outcome == "complete"
    assert complete.text == "Первая строка"


@then("a concurrent question is rejected while the first continues")
def busy(harness, ticket):
    assistant, events, _, _ = harness
    first_fragment(events)
    with pytest.raises(Busy):
        assistant.submit("second")
    assert not ticket.done.is_set()


@then("stopping the assistant closes the connection and frees the generation slot")
def cancel(harness, ticket):
    assistant, events, _, disconnected = harness
    first_fragment(events)
    assistant.close()
    assert ticket.done.wait(2)
    assert ticket.outcome == "cancelled"
    assert disconnected.wait(2)
    assert not assistant.busy


@pytest.mark.parametrize(("prompt", "message", "partial"), [
    ("missing", "model not found", ""),
    ("memory", "not enough memory", ""),
    ("broken", "оборв", "Первая "),
    ("backend error", "runner crashed", "Первая "),
    ("silent", "Таймаут", ""),
])
def test_given_backend_failure_when_streaming_then_it_becomes_visible(local_server, prompt, message, partial):
    endpoint, _, _ = local_server
    events = Queue()
    with Assistant(Client(endpoint, "fixture", timeout=.2), events.put) as assistant:
        ticket = assistant.submit(prompt)
        assert ticket.done.wait(2)
        assert ticket.outcome == "failed"
        assert message in ticket.error
        assert ticket.text == partial
        assert any(event.kind == "error" for event in list(events.queue))
        assert not assistant.busy


def test_given_cloud_url_when_configuring_client_then_reject_it():
    with pytest.raises(EndpointError):
        Client("https://example.com", "fixture", timeout=1)
