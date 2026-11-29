"""Независимый MCP-сервер сбора и SQLite-хранилища."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from typing import Literal

from mcp.server.fastmcp import FastMCP


MINUTES = {"t1": 12, "t2": 18, "t3": 15}


def server(path):
    mcp = FastMCP("mayak-samples")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS samples (
            period TEXT NOT NULL, run_id TEXT NOT NULL, minutes INTEGER NOT NULL,
            recorded_at TEXT NOT NULL, PRIMARY KEY(period, run_id))""")

    @mcp.tool()
    def collect(run_id: Literal["t1", "t2", "t3"]) -> dict:
        """Получить учебное измерение подготовки записи для одного запуска."""
        return {"run_id": run_id, "minutes": MINUTES[run_id]}

    @mcp.tool()
    def save(period: str, run_id: Literal["t1", "t2", "t3"], minutes: int) -> dict:
        """Сохранить измерение в указанном периоде. Повтор сохраняет исходную запись."""
        if MINUTES[run_id] != minutes:
            return {"error": "Измерение не соответствует источнику."}
        timestamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        with closing(sqlite3.connect(path)) as db, db:
            cursor = db.execute("INSERT OR IGNORE INTO samples VALUES (?, ?, ?, ?)",
                                (period, run_id, minutes, timestamp))
        return {"run_id": run_id, "saved": True, "inserted": cursor.rowcount == 1}

    @mcp.tool()
    def read_period(period: str) -> dict:
        """Прочитать все накопленные измерения за указанный период из SQLite."""
        with closing(sqlite3.connect(path)) as db:
            db.row_factory = sqlite3.Row
            cursor = db.execute("SELECT run_id, minutes, recorded_at FROM samples WHERE period=? ORDER BY run_id",
                                (period,))
            rows = [dict(row) for row in cursor]
        return {"period": period, "rows": rows, "count": len(rows),
                "average_minutes": sum(row["minutes"] for row in rows) / len(rows) if rows else None}

    return mcp


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("database", type=Path)
    server(parser.parse_args().database).run()
