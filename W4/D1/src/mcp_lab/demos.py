"""Подключение готового MCP Time к агенту дня 6."""
from .router import Router, clock_server
from .runtime import Journal, ask, run_cli


async def day16(mode, output, model):
    router = Router(getattr(model, "journal", None) or Journal(output),
                    local=("calculate",) if mode == "mixed" else ())
    async with router.open([clock_server(expose=("convert_time",))]):
        if router.servers["clock"]["state"] != "open":
            return {"status": "error", "reason": "MCP Time не запустился.", "servers": router.servers}
        tools = list(router.schemas)
        prompt = ("Переведи 15:30 из Europe/Moscow в Asia/Tokyo через инструмент конвертации. "
                  "Сообщи время в Токио.")
        if mode == "mixed":
            prompt += (" Затем вызови calculate, чтобы прибавить два часа именно к числу часов из результата "
                       "конвертации (аргументы чисел строками); минуты оставь как есть. Сообщи оба времени.")
        result = await ask(router, model, prompt)
    return {"status": "ok", "answer": result["answer"], "steps": result["steps"],
            "discovered": router.discovered, "tools": tools, "servers": router.servers}


def main():
    run_cli(16, ("mcp", "mixed"), day16)


if __name__ == "__main__":
    main()
