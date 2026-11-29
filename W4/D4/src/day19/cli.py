from mcp_lab.router import Router
from mcp_lab.runtime import Journal, Sequence, StopFlow, ask, exact, run_cli

from .project import project_server


async def run(mode, output, model):
    router = Router(getattr(model, "journal", None) or Journal(output))
    project = "unknown" if mode == "empty" else "mayak"
    async with router.open([project_server(output, fail_summary=mode == "error")]):
        if router.servers["pipeline"]["state"] != "open":
            return {"status": "error", "reason": "MCP композиции не запустился.", "servers": router.servers}
        flow = Sequence(router, [
            ("pipeline__lookup", exact(project=project)),
            ("pipeline__summarize", lambda args, prev: args == {"notes": prev[-1]["notes"]}),
            ("pipeline__save_report", lambda args, prev: args == {"title": "Маяк", "summary": prev[-1]["summary"]}),
        ])
        prompt = (f"Найди задачи через lookup для project={project}. Передай notes из результата в summarize. "
                  "Далее передай полученную строку summary без изменений в save_report с title=Маяк. "
                  "После сохранения сообщи имя файла.")
        try:
            answer = await ask(router, model, prompt, dispatch=flow)
            flow.require_complete()
            result = {"status": "ok", "answer": answer["answer"], **flow.results[-1]}
        except StopFlow as exc:
            result = {"status": "stopped", "step": exc.step, "reason": str(exc), "saved": False}
    return {**result, "calls": router.calls, "servers": router.servers}


def main():
    run_cli(19, ("ok", "empty", "error"), run)


if __name__ == "__main__":
    main()
