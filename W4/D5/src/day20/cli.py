from contextlib import nullcontext

from day17.cli import tracker_server
from day17.mock_api import tracker_api
from day19.project import project_server
from mcp_lab.router import Router, Server, clock_server
from mcp_lab.runtime import Journal, Sequence, StopFlow, ask, exact, run_cli


TIME = {"source_timezone": "Europe/Moscow", "time": "15:30", "target_timezone": "Asia/Tokyo"}


def validated_fields(results, include_order):
    index = 1 if include_order else 0
    converted = results[index]["target"]["datetime"]
    time = converted.split("T")[1][:5]
    notes = "; ".join(results[index + 1]["notes"])
    return {"time": time, "notes": notes, "amount": results[0]["amount"] if include_order else None}


def report_text(fields):
    return f"Заказ A-104: {fields['amount']} RUB. Токио: {fields['time']}. {fields['notes']}."


async def run(mode, output, model):
    journal = getattr(model, "journal", None) or Journal(output)
    router = Router(journal)
    api = tracker_api(journal) if mode == "ok" else nullcontext(None)
    with api as url:
        tracker = tracker_server(url) if url else Server("tracker", str(output / "missing-server"), ())
        async with router.open([tracker, clock_server(expose=("convert_time",)),
                                project_server(output, expose=("lookup", "save_report"))]):
            tools = list(router.schemas)
            available = router.servers["tracker"]["state"] == "open"
            stages = [("clock__convert_time", exact(**TIME)), ("pipeline__lookup", exact(project="mayak"))]
            prompt = ("Преобразуй 15:30 из Europe/Moscow в Asia/Tokyo через clock__convert_time. "
                      "Затем запроси задачи проекта mayak через pipeline__lookup. ")
            if available:
                stages.insert(0, ("tracker__lookup", exact(order_id="A-104")))
                stages.append(("pipeline__save_report", lambda args, prev: args == {
                    "title": "Маяк", "summary": report_text(validated_fields(prev, True))}))
                prompt = ("Сначала получи заказ A-104 через tracker__lookup. " + prompt +
                          "После этого через pipeline__save_report сохрани title=Маяк и строку summary строго по шаблону "
                          "«Заказ A-104: {сумма} RUB. Токио: {HH:MM}. {задачи через точку с запятой и пробел}.». "
                          "Замени фигурные скобки и их содержимое значениями из инструментов. Сообщи результат.")
            else:
                tools = [name for name in tools if name != "pipeline__save_report"]
                prompt = ("Трекер заказов недоступен. Явно сообщи это, сумма неизвестна. "
                          + prompt + "Сообщи время и список задач.")
            flow = Sequence(router, stages)
            try:
                response = await ask(router, model, prompt, dispatch=flow, allowed=tools)
                flow.require_complete()
                fields = validated_fields(flow.results, available)
                if available:
                    answer = f"{report_text(fields)} Файл: {flow.results[-1]['file']}."
                else:
                    answer = (f"Трекер недоступен. Сумма заказа неизвестна. "
                              f"Токио: {fields['time']}. Задачи: {fields['notes']}.")
                result = {"status": "ok" if available else "partial", "answer": answer,
                          "model_answer": response["answer"], "order_amount": fields["amount"],
                          "time_tokyo": fields["time"], "saved": available}
            except StopFlow as exc:
                result = {"status": "stopped", "step": exc.step, "reason": str(exc), "saved": False,
                          "order_amount": None}
    return {**result, "calls": router.calls, "tools": tools, "servers": router.servers,
            "discovered": router.discovered}


def main():
    run_cli(20, ("ok", "outage"), run)


if __name__ == "__main__":
    main()
