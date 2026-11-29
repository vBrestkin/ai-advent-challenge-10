"""Три MCP-инструмента композиции. Отчёт сохраняется под фиксированным именем."""
import argparse
from pathlib import Path
from typing import Annotated

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import Field


def server(directory, fail_summary=False):
    mcp = FastMCP("mayak-pipeline")

    @mcp.tool()
    def lookup(project: str) -> dict:
        """Найди список задач по идентификатору проекта."""
        notes = ["Проверить звук", "Подготовить микрофон"] if project == "mayak" else []
        return {"project": project, "notes": notes}

    @mcp.tool()
    def summarize(notes: Annotated[list[str], Field(min_length=1, max_length=20)]) -> dict:
        """Преврати полученный список задач в краткую строку для отчёта."""
        if fail_summary:
            raise ToolError("Учебный сбой обработки.")
        return {"summary": f"Задачи ({len(notes)}): {'; '.join(notes)}."}

    @mcp.tool()
    def save_report(title: Annotated[str, Field(max_length=80)],
                    summary: Annotated[str, Field(min_length=1, max_length=1200)]) -> dict:
        """Сохрани проверенный текст отчёта «Маяк» в локальный файл."""
        path = directory / "mayak-report.txt"
        try:
            with path.open("x", encoding="utf-8") as stream:
                stream.write(f"{title}\n{summary}\n")
        except FileExistsError:
            return {"error": "Отчёт уже существует."}
        return {"saved": True, "file": path.name}

    return mcp


def project_server(directory, *, fail_summary=False, expose=None):
    from mcp_lab.router import python_server

    flags = ("--fail-summary",) if fail_summary else ()
    return python_server("pipeline", "day19.project", directory, *flags, expose=expose)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--fail-summary", action="store_true")
    args = parser.parse_args()
    server(args.directory, args.fail_summary).run()
