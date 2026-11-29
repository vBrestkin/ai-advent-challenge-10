"""Планировщик запускает четыре задания без действий пользователя."""
from datetime import datetime, timezone
from uuid import uuid4

import anyio

from agent6.agent import AgentError
from mcp_lab.router import Router, python_server
from mcp_lab.runtime import Journal, Sequence, StopFlow, ask, exact, run_cli


def collect(period, tick, router):
    flow = Sequence(router, [
        ("samples__collect", exact(run_id=tick)),
        ("samples__save", lambda args, prev: args == {"period": period, **prev[-1]}),
    ])
    prompt = (f"Фоновый сбор для периода {period}. Вызови collect с run_id={tick}. "
              "Затем вызывай save для этого периода, используя run_id и minutes из collect. "
              "Подтверди сохранение.")
    return flow, prompt


def summary(period, router):
    flow = Sequence(router, [("samples__read_period", exact(period=period))])
    prompt = (f"Подготовь сводку для периода {period}. Сначала вызови read_period с этим period. "
              "В сводке перечисли значения всех строк, число измерений и среднее время в минутах. "
              "Используй только результат инструмента.")
    return flow, prompt


async def run(output, model_factory, interval):
    journal = getattr(model_factory, "journal", None) or Journal(output)
    router = Router(journal)
    jobs = []
    report = {}
    period = uuid4().hex[:12]

    async def background():
        start = anyio.current_time()
        for index, tick in enumerate(("t1", "t2", "t3", "summary"), 1):
            deadline = start + index * interval
            await anyio.sleep_until(deadline)
            is_summary = tick == "summary"
            flow, prompt = summary(period, router) if is_summary else collect(period, tick, router)
            entry = {"job": tick, "scheduled_seconds": round(index * interval, 3),
                     "started_seconds": round(anyio.current_time() - start, 3),
                     "started_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds")}
            journal.record("JOB_START", entry)
            try:
                result = await ask(router, model_factory("summary" if is_summary else "collect", tick, period),
                                   prompt, dispatch=flow)
                flow.require_complete()
                if is_summary:
                    report.update(flow.results[-1], answer=result["answer"])
                entry.update(status="ok", answer=result["answer"])
            except AgentError as exc:
                entry.update(status="error", reason=str(exc), step=getattr(exc, "step", None))
            jobs.append(entry)
            journal.record("JOB_END", entry)

    async with router.open([python_server("samples", "day18.samples", output / "samples.sqlite3")]):
        if router.servers["samples"]["state"] != "open":
            return {"status": "error", "reason": "MCP измерений не запустился.", "servers": router.servers}
        async with anyio.create_task_group() as group:
            group.start_soon(background)
    ok = all(job["status"] == "ok" for job in jobs) and report.get("count") == 3
    return {"status": "ok" if ok else "partial", "period": period, "jobs": jobs, "summary": report,
            "calls": router.calls, "servers": router.servers}


def same_model(model):
    def factory(_task, _tick, _period):
        return model

    factory.journal = model.journal
    return factory


def main():
    run_cli(18, ("schedule",), run, live_factory=same_model)


if __name__ == "__main__":
    main()
