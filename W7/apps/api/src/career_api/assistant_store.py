from contextlib import closing, contextmanager
import json
from pathlib import Path
from secrets import token_urlsafe
import sqlite3
from threading import Lock
from time import time

from .assistant_contract import Decision, PlanItem, Proposal, TrialStatus
from .catalog import CATALOG


PROFESSIONS = {role.id: role for role in CATALOG.professions}
ACTION_TTL_SECONDS = 600
SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    focus TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS plan (
    session_id TEXT NOT NULL REFERENCES sessions(id),
    profession_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('want_to_try', 'done')),
    PRIMARY KEY (session_id, profession_id)
);
CREATE TABLE IF NOT EXISTS actions (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    operation TEXT NOT NULL,
    profession_id TEXT NOT NULL,
    target_status TEXT NOT NULL,
    expires_at INTEGER NOT NULL,
    decision TEXT
);
"""


class StateError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


class AssistantStore:
    def __init__(self, directory: Path):
        self.path = directory / "assistant.sqlite3"
        self._initialized = False
        self._initialization_lock = Lock()

    @contextmanager
    def connect(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with closing(sqlite3.connect(self.path, timeout=2)) as db:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA foreign_keys=ON")
                with self._initialization_lock:
                    if not self._initialized:
                        db.executescript(SCHEMA)
                        self._initialized = True
                with db:
                    yield db
        except (OSError, sqlite3.Error) as exc:
            raise StateError(503, "План сейчас недоступен. Попробуйте чуть позже.") from exc

    def session(self, session_id: str | None) -> tuple[str, list[str]]:
        with self.connect() as db:
            if session_id is None:
                new_id = token_urlsafe(24)
                db.execute("INSERT INTO sessions (id) VALUES (?)", (new_id,))
                return new_id, []
            row = db.execute("SELECT focus FROM sessions WHERE id=?", (session_id,)).fetchone()
            if row is None:
                raise StateError(404, "Сессия помощника не найдена. Начните новый разговор.")
            return session_id, [role_id for role_id in json.loads(row["focus"]) if role_id in PROFESSIONS]

    def set_focus(self, session_id: str, profession_ids: list[str]):
        with self.connect() as db:
            db.execute("UPDATE sessions SET focus=? WHERE id=?", (json.dumps(profession_ids), session_id))

    def plan(self, session_id: str) -> list[PlanItem]:
        with self.connect() as db:
            rows = db.execute("SELECT profession_id, status FROM plan WHERE session_id=? ORDER BY rowid", (session_id,))
            return [PlanItem(profession_id=row["profession_id"], status=row["status"],
                             title=PROFESSIONS[row["profession_id"]].name)
                    for row in rows if row["profession_id"] in PROFESSIONS]

    def propose(self, session_id: str, operation: str, role_id: str, target: TrialStatus) -> Proposal:
        action_id = token_urlsafe(24)
        with self.connect() as db:
            db.execute(
                "INSERT INTO actions (id, session_id, operation, profession_id, target_status, expires_at) "
                "VALUES (?, ?, ?, ?, ?, ?)", (action_id, session_id, operation, role_id, target,
                                              int(time()) + ACTION_TTL_SECONDS),
            )
        return Proposal(id=action_id, operation=operation, title=PROFESSIONS[role_id].name, profession_id=role_id)

    def decide(self, session_id: str, action_id: str, decision: Decision):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            action = db.execute("SELECT * FROM actions WHERE id=? AND session_id=?", (action_id, session_id)).fetchone()
            if action is None:
                raise StateError(404, "Предложение для этой сессии не найдено.")
            if action["decision"] == decision:
                return
            if action["decision"] is not None:
                raise StateError(409, "Решение по этому предложению уже принято.")
            if action["expires_at"] <= int(time()):
                raise StateError(410, "Время подтверждения истекло. Попросите помощника создать новое предложение.")
            role_id = action["profession_id"]
            if role_id not in PROFESSIONS:
                raise StateError(409, "Эта проба больше не доступна. Обновите предложение.")
            if decision == "confirm":
                if action["operation"] == "save":
                    db.execute("INSERT OR IGNORE INTO plan VALUES (?, ?, 'want_to_try')", (session_id, role_id))
                else:
                    changed = db.execute("UPDATE plan SET status=? WHERE session_id=? AND profession_id=?",
                                         (action["target_status"], session_id, role_id))
                    if changed.rowcount != 1:
                        raise StateError(409, "Эта проба больше не сохранена в вашем плане.")
            db.execute("UPDATE actions SET decision=? WHERE id=?", (decision, action_id))
