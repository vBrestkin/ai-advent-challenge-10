"""Реестр схем и маршрутов. У каждого subprocess своя задача и область закрытия."""
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass
from datetime import timedelta
import json
import os
import re
import sys

import anyio
from jsonschema import Draft202012Validator
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from agent6.tools import TOOLS, execute


@dataclass(frozen=True)
class Server:
    alias: str
    command: str
    args: tuple[str, ...]
    expose: tuple[str, ...] | None = None


def python_server(alias, module, *args, expose=None):
    return Server(alias, sys.executable, ("-m", module, *(str(arg) for arg in args)), expose)


def clock_server(*, expose=None):
    return Server("clock", sys.executable,
                  (os.path.join(os.path.dirname(sys.executable), "mcp-server-time"),), expose)


class Router:
    def __init__(self, journal, local=(), *, timeout=5):
        self.journal = journal
        self.timeout = timeout
        self.servers = {}
        self.discovered = {}
        self.routes = {}
        self.schemas = {}
        self.calls = []
        for item in TOOLS:
            name = item["function"]["name"]
            if name in local:
                self.add(name, item["function"]["description"], item["function"]["parameters"], None, name)

    def add(self, name, description, schema, session, original):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name) or name in self.routes:
            raise ValueError(f"Недопустимое или повторное имя инструмента: {name}")
        Draft202012Validator.check_schema(schema)
        self.routes[name] = (session, original, Draft202012Validator(schema))
        self.schemas[name] = {"type": "function", "function": {
            "name": name, "description": description or name, "parameters": schema}}

    async def connect(self, spec, stop, *, task_status=anyio.TASK_STATUS_IGNORED):
        registered = []
        signalled = False
        failure = None
        env = {"PYTHONPATH": os.pathsep.join(path for path in sys.path if path)}
        params = StdioServerParameters(command=spec.command, args=list(spec.args), env=env)
        try:
            with open(self.journal.path, "a", encoding="utf-8") as errors:
                async with stdio_client(params, errlog=errors) as (reader, writer):
                    async with ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=self.timeout)) as session:
                        info = await session.initialize()
                        listed = await session.list_tools()
                        tools = list(listed.tools)
                        while listed.nextCursor:
                            listed = await session.list_tools(cursor=listed.nextCursor)
                            tools.extend(listed.tools)
                        self.discovered[spec.alias] = [tool.name for tool in tools]
                        for tool in tools:
                            if spec.expose is None or tool.name in spec.expose:
                                name = f"{spec.alias}__{tool.name}"
                                self.add(name, tool.description, tool.inputSchema, session, tool.name)
                                registered.append(name)
                        self.servers[spec.alias] = {"state": "open", "name": info.serverInfo.name,
                                                    "protocol": info.protocolVersion}
                        self.journal.record("MCP_OPEN", {"alias": spec.alias, **self.servers[spec.alias],
                                                         "discovered": self.discovered[spec.alias]})
                        task_status.started()
                        signalled = True
                        await stop.wait()
        except Exception as exc:
            failure = type(exc).__name__
            self.servers[spec.alias] = {"state": "unavailable", "error": failure}
            self.journal.record("MCP_UNAVAILABLE", {"alias": spec.alias, "error": failure})
        finally:
            for name in registered:
                self.routes.pop(name)
                self.schemas.pop(name)
            if failure is None and signalled:
                self.servers[spec.alias]["state"] = "closed"
                self.journal.record("MCP_CLOSE", {"alias": spec.alias})
            if not signalled:
                task_status.started()

    @asynccontextmanager
    async def open(self, servers):
        aliases = [server.alias for server in servers]
        if len(set(aliases)) != len(aliases) or any(not re.fullmatch("[a-z][a-z0-9_]*", alias) for alias in aliases):
            raise ValueError("Укажите уникальные псевдонимы MCP-серверов.")
        stop = anyio.Event()
        failure = None
        async with anyio.create_task_group() as group:
            try:
                for server in servers:
                    await group.start(self.connect, server, stop)
                yield self
            except Exception as exc:
                failure = exc
            finally:
                stop.set()
        if failure is not None:
            raise failure

    def dispatch(self, name, args):
        return anyio.from_thread.run(self.call, name, args)

    async def call(self, name, args):
        route = self.routes.get(name)
        if route is None:
            result = {"error": "Инструмент недоступен или не зарегистрирован."}
            source = "unavailable"
        else:
            session, original, validator = route
            source = name.split("__", 1)[0] if session else "local"
            if not validator.is_valid(args):
                result = {"error": "Аргументы не соответствуют схеме."}
            elif session is None:
                result = execute(original, args)
            else:
                try:
                    reply = await session.call_tool(original, args)
                    if reply.isError:
                        result = {"error": "; ".join(getattr(item, "text", "Ошибка MCP") for item in reply.content)}
                    elif reply.structuredContent is not None:
                        result = reply.structuredContent
                    else:
                        result = {}
                        values = [getattr(item, "text", "") for item in reply.content]
                        if len(values) == 1:
                            try:
                                decoded = json.loads(values[0])
                            except ValueError:
                                decoded = values[0]
                            result = decoded if isinstance(decoded, dict) else {"content": decoded}
                        elif values:
                            result = {"content": values}
                except Exception as exc:
                    result = {"error": f"MCP {source}: {type(exc).__name__}."}
        entry = {"tool": name, "source": source, "arguments": args, "result": result}
        self.calls.append(deepcopy(entry))
        self.journal.record("TOOL_RESULT", entry)
        return result
