from mcp_lab.router import Router, python_server
from mcp_lab.runtime import Journal, ask, run_cli

from .mock_api import tracker_api


def tracker_server(url):
    return python_server("tracker", "day17.tracker", "--url", url)


async def run(order_id, output, model):
    journal = getattr(model, "journal", None) or Journal(output)
    router = Router(journal)
    with tracker_api(journal) as url:
        async with router.open([tracker_server(url)]):
            if router.servers["tracker"]["state"] != "open":
                return {"status": "error", "reason": "MCP трекера не запустился.", "servers": router.servers}
            result = await ask(router, model, f"Узнай сумму и статус заказа {order_id} через lookup. "
                                            "Если API вернул ошибку, назови её без выдуманных данных.")
    return {"status": "ok", "answer": result["answer"], "steps": result["steps"],
            "servers": router.servers, "discovered": router.discovered}


def main():
    run_cli(17, ("A-104", "Z-000", "T-408", "X-503", "X-502"), run)


if __name__ == "__main__":
    main()
