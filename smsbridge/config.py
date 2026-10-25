"""Конфигурация из переменных окружения / .env"""

from __future__ import annotations

import os
from dataclasses import dataclass

from .phone import normalize_phone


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


def _parse_peers(raw: str, country_code: int) -> tuple[str, ...]:
    peers: list[str] = []
    for part in raw.replace(";", ",").split(","):
        phone = normalize_phone(part.strip(), country_code)
        if phone and phone not in peers:
            peers.append(phone)
    return tuple(peers)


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

    # Режим работы: smsgate (Android-приложение) или termux (скрипт на телефоне)
    mode: str = "smsgate"
    agent_secret: str = ""
    ack_timeout: float = 15.0
    outbox_wait: float = 25.0

    # Строгий белый список: если задан, SMS принимаются только от этих номеров
    # и ответы уходят только на них. Пусто = разрешены любые (не рекомендуется).
    allowed_peers: tuple[str, ...] = ()

    @classmethod
    def from_env(cls) -> "Settings":
        country_code = _parse_int("DEFAULT_COUNTRY_CODE", 7)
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
            country_code=country_code,
            demo=_parse_bool(os.getenv("DEMO", "false")),
            mode=os.getenv("BRIDGE_MODE", "smsgate").strip().lower(),
            agent_secret=os.getenv("AGENT_SECRET", "").strip(),
            ack_timeout=float(os.getenv("OUTBOX_ACK_TIMEOUT", "15") or 15),
            outbox_wait=float(os.getenv("OUTBOX_WAIT", "25") or 25),
            allowed_peers=_parse_peers(os.getenv("ALLOWED_PEERS", ""), country_code),
        )

    def validate(self) -> None:
        problems: list[str] = []
        if self.mode not in {"smsgate", "termux"}:
            problems.append(f"BRIDGE_MODE={self.mode!r}: допустимо smsgate или termux")
        if not self.demo:
            if not self.bot_token:
                problems.append("TELEGRAM_BOT_TOKEN пуст")
            if not self.operators:
                problems.append("TELEGRAM_OPERATOR_IDS пуст — бот будет молчать и никто не сможет ответить")
            if self.mode == "termux":
                if not self.agent_secret:
                    problems.append(
                        "AGENT_SECRET пуст: скрипт на телефоне не сможет ни прислать SMS, ни забрать ответ"
                    )
            elif not self.signing_key and not self.allow_unsigned:
                problems.append(
                    "SMSGATE_SIGNING_KEY пуст: вебхуки будут отвергаться. "
                    "Задайте ключ (Settings → Webhooks → Signing Key) "
                    "или ALLOW_UNSIGNED_WEBHOOKS=true для отладки"
                )
        if problems:
            raise SystemExit("Конфигурация не готова:\n  - " + "\n  - ".join(problems))
