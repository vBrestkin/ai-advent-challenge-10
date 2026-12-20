from dataclasses import dataclass, field
import os
from pathlib import Path
from urllib.parse import urlsplit

from .monitoring_events import Pricing, parse_money


POLZA_BASE_URL = "https://polza.ai/api/v1"
DEFAULT_POLZA_MODEL = "mistralai/mistral-small-2603"
DEFAULT_LOCAL_MODEL = "qwen3.5:4b-q4_K_M"


def _pricing(model: str) -> Pricing | None:
    input_value = os.environ.get("POLZA_PRICE_INPUT_RUB_PER_MILLION", "").strip()
    output_value = os.environ.get("POLZA_PRICE_OUTPUT_RUB_PER_MILLION", "").strip()
    if not input_value and not output_value:
        return None
    input_rate, output_rate = parse_money(input_value), parse_money(output_value)
    if input_rate is None or output_rate is None:
        raise ValueError("Для оценки стоимости нужны два неотрицательных тарифа Polza за миллион токенов.")
    return Pricing(model, input_rate, output_rate)


@dataclass(frozen=True)
class Settings:
    base_url: str
    model: str
    api_key: str = field(repr=False)
    timeout_seconds: float
    version: str
    log_dir: Path
    state_dir: Path
    assistant_model: str
    monitoring_state_dir: Path
    monitoring_pricing: Pricing | None

    @property
    def local_ai(self):
        return self.base_url != POLZA_BASE_URL

    @property
    def ai_enabled(self):
        return self.local_ai or bool(self.api_key)

    @classmethod
    def from_env(cls):
        base_url = os.environ.get("AI_BASE_URL", "").strip().rstrip("/") or POLZA_BASE_URL
        if base_url != POLZA_BASE_URL:
            address = urlsplit(base_url)
            if (address.scheme != "http" or address.hostname not in {"localhost", "127.0.0.1", "::1"}
                    or address.username is not None or address.password is not None or address.path != "/v1"
                    or address.query or address.fragment):
                raise ValueError("AI_BASE_URL должен быть адресом Polza.ai или локальным HTTP URL с путём /v1.")

        timeout = float(os.environ.get("AI_TIMEOUT_SECONDS", "12"))
        if not 0.1 <= timeout <= 60:
            raise ValueError("AI_TIMEOUT_SECONDS должен быть в пределах от 0.1 до 60.")
        default_model = DEFAULT_POLZA_MODEL if base_url == POLZA_BASE_URL else DEFAULT_LOCAL_MODEL
        model = os.environ.get("POLZA_MODEL", "").strip() or default_model
        explicit_log_dir = os.environ.get("APP_LOG_DIR")
        log_dir = Path(explicit_log_dir or ".lab/logs")
        default_state_dir = log_dir / "assistant-state" if explicit_log_dir else Path(".lab/state")
        state_dir = Path(os.environ.get("APP_STATE_DIR") or default_state_dir)
        return cls(
            base_url=base_url,
            model=model,
            api_key=os.environ.get("POLZA_API_KEY", "").strip(),
            timeout_seconds=timeout,
            version=os.environ.get("APP_VERSION", "").strip() or "dev",
            log_dir=log_dir,
            state_dir=state_dir,
            assistant_model=os.environ.get("ASSISTANT_MODEL", "").strip() or model,
            monitoring_state_dir=Path(os.environ.get("MONITORING_STATE_DIR") or state_dir),
            monitoring_pricing=_pricing(model),
        )
