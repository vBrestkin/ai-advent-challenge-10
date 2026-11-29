"""Подмена только ответов LLM; MCP и сервисы работают по-настоящему."""
from copy import deepcopy
import json


def call(name, **arguments):
    return name, arguments


class ScriptedModel:
    def __init__(self, *replies):
        self.replies = iter(replies)
        self.requests = []
        self.tools = []

    def send(self, messages):
        self.requests.append(deepcopy({"messages": messages, "tools": self.tools}))
        answer = next(self.replies)
        if isinstance(answer, str):
            return {"role": "assistant", "content": answer}
        name, args = answer
        return {"role": "assistant", "content": None, "tool_calls": [{
            "id": f"call_{len(self.requests)}", "type": "function",
            "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}]}
