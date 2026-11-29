"""Детерминированный HTTP API с обычными и ошибочными ответами."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
from threading import Thread
import time


@contextmanager
def tracker_api(journal):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            journal.record("TRACKER_HTTP", {"path": self.path})
            if self.path == "/orders/X-502":
                self.connection.shutdown(socket.SHUT_RDWR)
                self.close_connection = True
                return
            if self.path == "/orders/T-408":
                time.sleep(0.8)
            orders = {
                "/orders/A-104": {"order_id": "A-104", "amount": 2390,
                                  "currency": "RUB", "status": "ready"},
            }
            status = 200 if self.path in orders else 404
            if self.path == "/orders/X-503":
                status = 503
            body = json.dumps(orders.get(self.path, {"error": "not available"})).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, format, *args):
            journal.record("TRACKER_RESPONSE", format % args)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http:
        worker = Thread(target=http.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{http.server_port}"
        finally:
            http.shutdown()
            worker.join()
