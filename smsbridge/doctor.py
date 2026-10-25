"""Проверка всех звеньев моста одной командой: python -m smsbridge --doctor."""

from __future__ import annotations

import asyncio
import shutil
import socket
from pathlib import Path
from urllib.parse import urlparse

from . import phone_io
from .config import Settings
from .db import Database
from .tg import TelegramError, TgClient

OK = "✓"
WARN = "!"
FAIL = "✗"


def _report(mark: str, text: str) -> None:
    print(f" {mark} {text}")


async def _check_telegram(settings: Settings) -> tuple[bool, str]:
    client = TgClient(settings.bot_token)
    try:
        me = await client.me()
    except TelegramError as exc:
        return False, f"Telegram не принял токен: {exc}"
    username = me.get("username")
    if not settings.operators:
        return False, f"бот @{username} есть, но TELEGRAM_OPERATOR_IDS пуст"
    for operator in settings.operators:
        try:
            await client.call(
                "sendMessage",
                {"chat_id": operator, "text": "🔍 Проверка связи SmsBridge: всё доходит."},
                timeout=20,
            )
        except TelegramError as exc:
            return False, (
                f"бот @{username}: не смог написать {operator} ({exc}). "
                "Открой бота и нажми /start"
            )
    return True, f"бот @{username}, тестовое сообщение ушло {len(settings.operators)} оператору(ам)"


async def _check_phone_api() -> tuple[bool, str]:
    if not (shutil.which("termux-sms-list") and shutil.which("termux-sms-send")):
        return False, "нет termux-sms-list/termux-sms-send: pkg install termux-api + приложение Termux:API"
    try:
        items = await phone_io.list_sms(5)
    except phone_io.PhoneIOError as exc:
        return False, f"termux-api не отвечает: {exc}"
    return True, f"Termux:API работает, последних SMS прочитано: {len(items)}"


async def _check_gateway(settings: Settings) -> tuple[bool, str]:
    parsed = urlparse(settings.send_url)
    host, port = parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80)
    if not host:
        return False, f"SMSGATE_SEND_URL не разобрать: {settings.send_url!r}"
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=5)
    except (OSError, asyncio.TimeoutError) as exc:
        return False, f"шлюз {host}:{port} недоступен: {exc}"
    writer.close()
    try:
        await writer.wait_closed()
    except OSError:
        pass
    return True, f"шлюз {host}:{port} отвечает по TCP"


async def run_doctor() -> int:
    print("Проверка SmsBridge\n")
    env_path = Path(__file__).resolve().parent.parent / ".env"
    _report(OK if env_path.exists() else WARN, f"конфиг: {env_path}")

    settings = Settings.from_env()
    try:
        settings.validate()
    except SystemExit as exc:
        _report(FAIL, str(exc).replace("\n", " "))
        return 1
    _report(OK, f"режим: {settings.mode}")

    problems = 0

    ok, detail = await _check_telegram(settings)
    _report(OK if ok else FAIL, detail)
    problems += 0 if ok else 1

    if not settings.allowed_peers:
        _report(WARN, "ALLOWED_PEERS пуст: принимаются SMS с любых номеров")
    else:
        _report(OK, f"белый список: {', '.join(settings.allowed_peers)}")

    if settings.mode == "local":
        ok, detail = await _check_phone_api()
        _report(OK if ok else FAIL, detail)
        problems += 0 if ok else 1

    if settings.mode == "smsgate":
        ok, detail = await _check_gateway(settings)
        _report(OK if ok else WARN, detail)
        if settings.signing_key:
            _report(OK, "ключ подписи вебхука задан")
        else:
            _report(WARN, "SMSGATE_SIGNING_KEY пуст — вебхуки будут отвергаться")
    if settings.mode == "termux":
        _report(OK if settings.agent_secret else FAIL, "AGENT_SECRET задан" if settings.agent_secret else "AGENT_SECRET пуст")

    try:
        db = Database(settings.db_path)
        await db.connect()
        stats = await db.stats()
        await db.close()
        _report(OK, f"база {settings.db_path}: входящих {stats['inbound']}, исходящих {stats['outbound']}")
    except Exception as exc:  # noqa: BLE001
        _report(FAIL, f"база {settings.db_path} недоступна: {exc}")
        problems += 1

    print()
    if problems:
        print(f"Проблем: {problems}. Смотри ✗ выше.")
    else:
        print("Всё на месте. Запускай: python -m smsbridge" + (" --local" if settings.mode == "local" else ""))
    return 0 if problems == 0 else 1
