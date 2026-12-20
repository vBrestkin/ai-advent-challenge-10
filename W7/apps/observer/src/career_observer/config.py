from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from email.headerregistry import Address
import os
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def integer(env, name, default, low, high):
    try:
        value = int(env.get(name) or default)
    except ValueError:
        raise ValueError(f"{name} должен быть целым числом.") from None
    if not low <= value <= high:
        raise ValueError(f"{name} должен быть от {low} до {high}.")
    return value


def decimal_number(value, name):
    try:
        result = Decimal(value)
    except InvalidOperation:
        raise ValueError(f"{name} должен быть числом.") from None
    if not result.is_finite() or result < 0:
        raise ValueError(f"{name} должен быть конечным неотрицательным числом.")
    return result


def address(value, name):
    try:
        return Address(addr_spec=value).addr_spec
    except (ValueError, IndexError):
        raise ValueError(f"{name} должен содержать один адрес email.") from None


@dataclass(frozen=True)
class MailSettings:
    host: str
    port: int
    mode: str
    sender: str
    recipient: str
    user: str = ""
    password: str = field(default="", repr=False)

    @classmethod
    def from_env(cls, env):
        host = env.get("SMTP_HOST", "").strip()
        sender = env.get("SMTP_FROM", "").strip()
        recipient = env.get("SMTP_TO", "").strip()
        user = env.get("SMTP_USER", "").strip()
        password = env.get("SMTP_PASSWORD", "")
        if not any((host, sender, recipient, user, password)):
            return None
        if not all((host, sender, recipient)):
            raise ValueError("Для SMTP задайте SMTP_HOST, SMTP_FROM и SMTP_TO.")
        if any(character.isspace() for character in host) or any(character in host for character in "/@"):
            raise ValueError("SMTP_HOST должен содержать имя SMTP-сервера.")
        mode = env.get("SMTP_MODE") or "starttls"
        if mode not in {"starttls", "ssl", "plain"}:
            raise ValueError("SMTP_MODE должен быть starttls, ssl или plain.")
        if bool(user) != bool(password):
            raise ValueError("SMTP_USER и SMTP_PASSWORD задаются вместе.")
        if user and mode == "plain":
            raise ValueError("Для SMTP с учётными данными нужен TLS.")
        port = integer(env, "SMTP_PORT", {"starttls": 587, "ssl": 465, "plain": 25}[mode], 1, 65535)
        return cls(host, port, mode, address(sender, "SMTP_FROM"), address(recipient, "SMTP_TO"), user, password)


@dataclass(frozen=True)
class Settings:
    monitoring_url: str
    state_dir: Path
    model: str
    api_key: str = field(repr=False)
    mail: MailSettings | None
    timezone: ZoneInfo
    report_hour: int
    report_minute: int
    poll_seconds: int
    budget_rub: Decimal | None
    error_rate: Decimal
    error_min_requests: int
    error_window_minutes: int

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None):
        if env is None:
            env = os.environ
        monitoring_url = env.get("MONITORING_API_URL") or "http://api:8000"
        parsed_url = urlsplit(monitoring_url)
        if (parsed_url.scheme not in {"http", "https"} or not parsed_url.hostname
                or parsed_url.username or parsed_url.password or parsed_url.path not in {"", "/"}
                or parsed_url.query or parsed_url.fragment):
            raise ValueError("MONITORING_API_URL должен содержать только HTTP(S) адрес сервиса.")
        try:
            zone = ZoneInfo(env.get("OBSERVER_TIMEZONE") or "Europe/Moscow")
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("OBSERVER_TIMEZONE должен быть названием часового пояса IANA.") from None
        budget_config = env.get("OBSERVER_BUDGET_RUB", "").strip()
        budget = decimal_number(budget_config, "OBSERVER_BUDGET_RUB") if budget_config else None
        error_rate = decimal_number(env.get("OBSERVER_ERROR_RATE") or "0.3", "OBSERVER_ERROR_RATE")
        if not 0 < error_rate <= 1:
            raise ValueError("OBSERVER_ERROR_RATE должен быть больше нуля и не больше единицы.")
        if budget == 0:
            raise ValueError("OBSERVER_BUDGET_RUB должен быть больше нуля.")
        return cls(
            monitoring_url.rstrip("/"), Path(env.get("OBSERVER_STATE_DIR") or "/data/observer"),
            env.get("OBSERVER_MODEL") or env.get("POLZA_MODEL") or "deepseek/deepseek-v4-flash",
            env.get("POLZA_API_KEY", "").strip(), MailSettings.from_env(env), zone,
            integer(env, "OBSERVER_REPORT_HOUR", 9, 0, 23),
            integer(env, "OBSERVER_REPORT_MINUTE", 0, 0, 59),
            integer(env, "OBSERVER_POLL_SECONDS", 60, 5, 3600), budget, error_rate,
            integer(env, "OBSERVER_ERROR_MIN_REQUESTS", 3, 1, 10000),
            integer(env, "OBSERVER_ERROR_WINDOW_MINUTES", 5, 1, 10080),
        )
