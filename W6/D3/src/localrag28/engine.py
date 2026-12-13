"""Run Ollama only on loopback; validate model output before publication."""
import json
import os
from time import perf_counter
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from rag21.index import MODEL as EMBEDDING_MODEL, validated_vectors
from rag24.ground import Grounded, REFUSAL


MODEL = "qwen3.5:4b-q4_K_M"
SOURCE_KEYS = ("source", "section", "chunk_id", "quote")
RESPONSE_SCHEMA = {
    "type": "object",
    "required": ["answer", "sources"],
    "additionalProperties": False,
    "properties": {
        "answer": {"type": ["string", "null"]},
        "sources": {
            "type": "array", "maxItems": 3,
            "items": {
                "type": "object",
                "properties": {key: {"type": "string"} for key in SOURCE_KEYS},
                "required": list(SOURCE_KEYS),
                "additionalProperties": False,
            },
        },
    },
}
CORRECTABLE = {"invalid_json", "invalid_schema", "invalid_sources", "ungrounded_answer", "wrong_identifier"}


def local_endpoint(value=None):
    value = value or os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434"
    address = urlsplit(value if "://" in value else "http://" + value)
    if (address.scheme != "http" or address.hostname not in {"127.0.0.1", "::1", "localhost"}
            or address.username or address.password or address.path not in {"", "/"}
            or address.query or address.fragment):
        raise ValueError("Ollama must be an HTTP loopback endpoint.")
    return address._replace(path="").geturl()


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        return None


class Ollama:
    def __init__(self, model=MODEL, *, endpoint=None, num_ctx=4096, strict=True):
        self.model = model
        self.endpoint = local_endpoint(endpoint)
        self.num_ctx = num_ctx
        self.strict = strict
        self.opener = build_opener(ProxyHandler({}), _NoRedirect())
        self.last_usage = {}

    def _post_json(self, path, payload):
        encoded = json.dumps(payload, ensure_ascii=False).encode()
        request = Request(self.endpoint + path, data=encoded,
                          headers={"Content-Type": "application/json"})
        try:
            with self.opener.open(request, timeout=100) as response:
                result = json.load(response)
        except (URLError, TimeoutError, ValueError, OSError) as exc:
            raise RuntimeError(f"Ollama {path} failed: {exc}") from exc
        if not isinstance(result, dict):
            raise RuntimeError(f"Ollama {path} did not return a JSON object.")
        return result

    def embed(self, query):
        result = self._post_json("/api/embed", {"model": EMBEDDING_MODEL, "input": [query], "truncate": False})
        return validated_vectors(result.get("embeddings"), 1)[0]

    def ask(self, messages, *, max_tokens, json_mode):
        payload = {
            "model": self.model, "messages": messages, "stream": False, "think": False,
            "keep_alive": "5m", "options": {"num_ctx": self.num_ctx, "num_predict": max_tokens, "temperature": 0},
        }
        if self.strict and json_mode:
            payload["format"] = RESPONSE_SCHEMA
        result = self._post_json("/api/chat", payload)
        if not result.get("done") or not isinstance(result.get("message", {}).get("content"), str):
            raise RuntimeError("Ollama returned an incomplete chat protocol response.")
        self.last_usage = {
            "prompt_tokens": result.get("prompt_eval_count"),
            "completion_tokens": result.get("eval_count"),
            "done_reason": result.get("done_reason"),
            "load_seconds": (result.get("load_duration") or 0) / 1e9,
            "server_seconds": (result.get("total_duration") or 0) / 1e9,
        }
        return result["message"]["content"]


def _format_error(raw):
    try:
        body = json.loads(raw)
    except (TypeError, ValueError):
        return "invalid_json"
    if (
        not isinstance(body, dict) or set(body) != {"answer", "sources"}
        or (body["answer"] is not None and not isinstance(body["answer"], str))
        or not isinstance(body["sources"], list) or len(body["sources"]) > 3
        or any(not isinstance(item, dict) or set(item) != set(SOURCE_KEYS)
               or any(not isinstance(value, str) for value in item.values()) for item in body["sources"])
    ):
        return "invalid_schema"
    return None


class _Attempt:
    def __init__(self, backend, max_tokens, correction):
        self.backend = backend
        self.max_tokens = max_tokens
        self.correction = correction
        self.trace = {}
        self.error = None

    def ask(self, messages, *, max_tokens, json_mode):
        cap = min(max_tokens, self.max_tokens)
        hint = " Для ответа достаточно одной короткой точной цитаты."
        if self.correction:
            hint += (" Предыдущая попытка не прошла проверку. Проверь все поля и скопируй точную цитату. "
                     "При отсутствии доказательства верни null и пустой список.")
        messages = [{**messages[0], "content": messages[0]["content"] + hint}, *messages[1:]]
        started = perf_counter()
        raw = self.backend.ask(messages, max_tokens=cap, json_mode=json_mode)
        seconds = perf_counter() - started
        history = getattr(self.backend, "usage", ())
        usage = getattr(self.backend, "last_usage", None) or (history[-1] if history else {})
        self.trace = {
            "seconds": seconds, "raw": raw, "prompt_chars": sum(len(row["content"]) for row in messages),
            "max_tokens": cap, **usage,
        }
        local_budget = getattr(self.backend, "num_ctx", None)
        prompt_tokens = usage.get("prompt_tokens")
        self.error = _format_error(raw)
        self.trace["format_valid"] = self.error is None
        if local_budget is not None:
            self.trace["fits_context"] = isinstance(prompt_tokens, int) and prompt_tokens + cap <= local_budget
            if not self.trace["fits_context"]:
                self.error = "context_budget"
        if usage.get("done_reason") == "length" and self.error != "context_budget":
            self.error = "invalid_schema"
        return raw if self.error is None else ""


def answer(backend, question, hits, *, retries, max_tokens, threshold=0.40):
    attempts = []
    for turn in range(retries + 1):
        client = _Attempt(backend, max_tokens, correction=bool(turn))
        decision = Grounded(client, [], threshold=threshold).answer(question, hits=hits)
        if client.error:
            decision.update(status="abstained", reason=client.error, answer=REFUSAL, sources=[])
        if client.trace:
            attempts.append({**client.trace, "reason": decision["reason"]})
        if decision["reason"] not in CORRECTABLE:
            break
    return {**decision, "attempts": attempts, "retries": max(0, len(attempts) - 1)}
