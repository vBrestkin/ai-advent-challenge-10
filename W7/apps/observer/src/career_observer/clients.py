from dataclasses import dataclass
from email.message import EmailMessage
import hashlib
import json
import smtplib
import ssl
import urllib.error
import urllib.parse
import urllib.request

from .config import MailSettings


SCOPES = ("production", "canary", "all")
MAX_MINUTES = 10080


class ObserverError(RuntimeError):
    """An expected, operator-facing failure."""


def validate_period(minutes, scope):
    if type(minutes) is not int or not 1 <= minutes <= MAX_MINUTES or scope not in SCOPES:
        raise ObserverError("Инструмент получил неверные параметры периода или окружения.")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def request_json(url, complaint, *, payload=None, headers=None, timeout=12):
    body = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(url, data=body, headers=headers or {})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)
    try:
        with opener.open(request, timeout=timeout) as response:
            result = json.loads(response.read(1_000_001))
    except (OSError, ValueError, urllib.error.URLError) as error:
        raise ObserverError(complaint) from error
    if not isinstance(result, dict):
        raise ObserverError(complaint)
    return result


class MetricsClient:
    def __init__(self, url):
        self.url = url

    def summary(self, minutes, scope):
        validate_period(minutes, scope)
        query = urllib.parse.urlencode({"minutes": minutes, "scope": scope})
        result = request_json(f"{self.url}/internal/monitoring/summary?{query}", "API мониторинга недоступен.")
        if result.get("minutes") != minutes or result.get("scope") != scope:
            raise ObserverError("Мониторинг вернул данные за другой период или для другого окружения.")
        return result


class PolzaClient:
    def __init__(self, settings):
        self.key = settings.api_key
        self.model = settings.model

    def complete(self, messages, tools):
        if not self.key:
            raise ObserverError("Для вопросов агенту-наблюдателю задайте POLZA_API_KEY.")
        payload = {
            "model": self.model, "messages": messages, "tools": tools,
            "tool_choice": "auto", "max_tokens": 750, "temperature": 0,
        }
        if self.model.startswith("deepseek/"):
            payload["thinking"] = {"type": "disabled"}
        return request_json(
            "https://polza.ai/api/v1/chat/completions", "Модель наблюдателя недоступна.",
            payload=payload, timeout=30,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.key}"},
        )


@dataclass(frozen=True)
class Notification:
    key: str
    subject: str
    body: str


class Mailer:
    def __init__(self, settings: MailSettings):
        self.settings = settings

    def send(self, notification):
        config = self.settings
        message = EmailMessage()
        message["From"] = config.sender
        message["To"] = config.recipient
        message["Subject"] = notification.subject
        reference = hashlib.sha256(notification.key.encode()).hexdigest()
        message["Message-ID"] = f"<career-{reference}@{config.sender.rsplit('@', 1)[-1]}>"
        message.set_content(notification.body)

        if config.mode == "ssl":
            connection = smtplib.SMTP_SSL(config.host, config.port, timeout=10, context=ssl.create_default_context())
        else:
            connection = smtplib.SMTP(config.host, config.port, timeout=10)
        with connection as smtp:
            if config.mode == "starttls":
                smtp.ehlo()
                smtp.starttls(context=ssl.create_default_context())
                smtp.ehlo()
            if config.user:
                smtp.login(config.user, config.password)
            if smtp.send_message(message):
                raise smtplib.SMTPException("Электронное письмо отклонено.")
