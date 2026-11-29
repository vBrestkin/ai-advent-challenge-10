"""MCP-обёртка учебного HTTP API заказов."""
import argparse
from typing import Annotated

import httpx
from mcp.server.fastmcp import FastMCP
from pydantic import Field


def server(base_url):
    mcp = FastMCP("mayak-tracker")

    @mcp.tool()
    def lookup(order_id: Annotated[str, Field(pattern=r"^[A-Z]-[0-9]{3}$")]) -> dict:
        """Найди заказ по ID. Возвращает номер, сумму в рублях и статус."""
        try:
            with httpx.Client(timeout=0.5, follow_redirects=False, trust_env=False) as client:
                response = client.get(f"{base_url}/orders/{order_id}")
                response.raise_for_status()
                order = response.json()
            if order["order_id"] != order_id or type(order["amount"]) is not int or order["currency"] != "RUB":
                raise ValueError
            return order
        except httpx.TimeoutException:
            return {"error": "Tracker API timeout."}
        except httpx.HTTPStatusError as exc:
            return {"error": f"Tracker API HTTP {exc.response.status_code}."}
        except httpx.TransportError:
            return {"error": "Tracker API connection lost."}
        except (ValueError, TypeError, KeyError):
            return {"error": "Tracker API вернул некорректные данные."}

    return mcp


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    server(parser.parse_args().url).run()
