from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
import logging
import math
import sqlite3
from uuid import uuid4

from .clients import Notification, ObserverError
from .reports import summarize


LOG = logging.getLogger(__name__)
SCHEMA = """
CREATE TABLE IF NOT EXISTS sent_mail (
    key TEXT PRIMARY KEY,
    sent_at INTEGER NOT NULL DEFAULT (unixepoch())
);
CREATE TABLE IF NOT EXISTS error_incidents (
    scope TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL
);
"""


class DeliveryState:
    def __init__(self, directory):
        directory.mkdir(parents=True, exist_ok=True)
        self.file = directory / "delivery.sqlite3"
        with closing(self.connect()) as db:
            db.executescript(SCHEMA)
            db.execute("DELETE FROM sent_mail WHERE sent_at < unixepoch('now', '-21 days')")
            db.commit()

    def connect(self):
        return sqlite3.connect(self.file, timeout=15)

    def was_sent(self, key):
        with closing(self.connect()) as db:
            return db.execute("SELECT 1 FROM sent_mail WHERE key = ?", (key,)).fetchone() is not None

    def incident(self, scope, unhealthy):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not unhealthy:
                db.execute("DELETE FROM error_incidents WHERE scope = ?", (scope,))
                return None
            row = db.execute("SELECT incident_id FROM error_incidents WHERE scope = ?", (scope,)).fetchone()
            if row:
                return row[0]
            incident_id = uuid4().hex
            db.execute("INSERT INTO error_incidents VALUES (?, ?)", (scope, incident_id))
            return incident_id

    def send_once(self, mail, send):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM sent_mail WHERE key = ?", (mail.key,)).fetchone():
                return False
            send(mail)
            db.execute("INSERT INTO sent_mail (key) VALUES (?)", (mail.key,))
            return True


class Worker:
    def __init__(self, settings, metrics, send):
        self.settings = settings
        self.metrics = metrics
        self.send = send
        self.state = DeliveryState(settings.state_dir)

    def poll(self, now=None, scope="production"):
        local = (now or datetime.now(timezone.utc)).astimezone(self.settings.timezone)
        midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
        since_midnight = max(1, math.ceil((local.timestamp() - midnight.timestamp()) / 60))
        observed = {}

        def read(minutes):
            if minutes not in observed:
                try:
                    observed[minutes] = self.metrics(minutes, scope)
                except ObserverError:
                    LOG.warning("observer.metrics_unavailable scope=%s minutes=%s", scope, minutes)
                    observed[minutes] = None
            return observed[minutes]

        day = local.date().isoformat()
        self.error_alert(scope, read(self.settings.error_window_minutes))
        budget_key = f"budget/{scope}/{day}"
        if self.settings.budget_rub is not None and not self.state.was_sent(budget_key):
            self.budget_alert(scope, budget_key, read(since_midnight))
        report_key = f"report/{scope}/{day}"
        scheduled = (self.settings.report_hour, self.settings.report_minute)
        if (local.hour, local.minute) >= scheduled and not self.state.was_sent(report_key):
            data = read(1440)
            if data is not None:
                self.deliver(report_key, f"Попробуй профессию · сводка за сутки · {scope}", summarize(data))

    def error_alert(self, scope, data):
        if data is None:
            return
        requests = data["requests"]
        unhealthy = (
            requests.get("monitored", requests["count"]) >= self.settings.error_min_requests
            and Decimal(str(requests["error_rate"])) >= self.settings.error_rate
        )
        incident_id = self.state.incident(scope, unhealthy)
        if incident_id:
            subject = f"Попробуй профессию · всплеск ошибок · {scope}"
            self.deliver(f"error/{scope}/{incident_id}", subject, summarize(data))

    def budget_alert(self, scope, key, data):
        if data is None:
            return
        amount = data["model"]["cost_rub"]
        if amount is not None and Decimal(str(amount)) >= self.settings.budget_rub:
            subject = f"Попробуй профессию · порог бюджета · {scope}"
            notice = f"Достигнут дневной порог {self.settings.budget_rub:f} ₽.\n\n"
            self.deliver(key, subject, notice + summarize(data))

    def deliver(self, key, subject, body):
        try:
            if self.state.send_once(Notification(key, subject, body), self.send):
                LOG.info("observer.mail_sent key=%s", key)
        except OSError:
            LOG.warning("observer.mail_failed key=%s", key)
