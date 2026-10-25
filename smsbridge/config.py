"""Конфигурация из переменных окружения / .env"""

from __future__ import annotations

import os
from dataclasses import dataclass


def _parse_ids(raw: str) -> tuple[int, ...]:
    out: list[int] = []
    for part in raw.replace(";", ",").split(","):
        part = part.strip()
        if part and part.lstrip("-").isdigit():
            out.append(int(part))
    return tuple(out)


def _parse_bool(raw: str) -> bool:
    return raw.strip().lower() in {"1", "true", "yes", "on", "да"}


def _parse_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise SystemExit(f"{name} must be an integer, got {raw!r}") from exc


DEFAULT_SEND_URL = "http://127.0.0.1:8080/message"


@dataclass(slots=True)
class Settings:
    bot_token: str = ""
    operators: tuple[int, ...] = ()
    db_path: str = "data/bridge.db"
    host: str = "0.0.0.0"
    port: int = 8081

    # SMS Gateway for Android (sms-gate.app)
    send_url: str = DEFAULT_SEND_URL
    gateway_user: str = ""
    gateway_password: str = ""
    signing_key: str = ""

    # Защита от абьюза
    allow_unsigned: bool = False
    max_out_per_minute: int = 10
    max_out_per_day: int = 300
    max_reply_len: int = 1000

    country_code: int = 7
    demo: bool = False

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
            operators=_parse_ids(os.getenv("TELEGRAM_OPERATOR_IDS", "")),
            db_path=os.getenv("DB_PATH", "data/bridge.db").strip(),
            host=os.getenv("WEBHOOK_HOST", "0.0.0.0").strip(),
            port=_parse_int("WEBHOOK_PORT", 8081),
            send_url=os.getenv("SMSGATE_SEND_URL", DEFAULT_SEND_URL).strip(),
            gateway_user=os.getenv("SMSGATE_USERNAME", "").strip(),
            gateway_password=os.getenv("SMSGATE_PASSWORD", "").strip(),
            signing_key=os.getenv("SMSGATE_SIGNING_KEY", "").strip(),
            allow_unsigned=_parse_bool(os.getenv("ALLOW_UNSIGNED_WEBHOOKS", "false")),
            max_out_per_minute=_parse_int("MAX_OUT_PER_MINUTE", 10),
            max_out_per_day=_parse_int("MAX_OUT_PER_DAY", 300),
            max_reply_len=_parse_int("MAX_REPLY_LEN", 1000),
            country_code=_parse_int("DEFAULT_COUNTRY_CODE", 7),
            demo=_parse_bool(os.getenv("DEMO", "false")),
        )

    def validate(self) -> None:
        problems: list[str] = []
        if not self.demo:
            if not self.bot_token:
                problems.append("TELEGRAM_BOT_TOKEN пуст")
            if not self.operators:
                problems.append("TELEGRAM_OPERATOR_IDS пуст — бот будет молчать и никто не сможет ответить")
            if not self.signing_key and not self.allow_unsigned:
                problems.append(
                    "SMSGATE_SIGNING_KEY пуст: вебхуки будут отвергаться. "
                    "Задайте ключ (Settings → Webhooks → Signing Key) "
                    "или ALLOW_UNSIGNED_WEBHOOKS=true для отладки"
                )
        if problems:
            raise SystemExit("Конфигурация не готова:\n  - " + "\n  - ".join(problems))
