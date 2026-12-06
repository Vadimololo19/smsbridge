"""Всё на телефоне: бот и SMS в одном процессе.

Ни HTTP-сервера, ни очереди, ни второго устройства, ни pip-зависимостей:
бот общается с Telegram по исходящему HTTPS (входящий порт не нужен),
SMS читаются и пишутся через Termux:API напрямую.
"""

from __future__ import annotations

import asyncio
import logging
import time

from . import commands
from .config import Settings
from .db import Database
from .gateway.android import TermuxDirectGateway
from .phone import normalize_phone
from .phone_io import PhoneIOError, extract_sms, list_sms, message_key
from .service import Service
from .tg import TelegramError, TgClient

log = logging.getLogger(__name__)

INBOX_LIMIT = 25
SEEN_LIMIT = 300
FIRST_PASS_BACKLOG_MS = 120_000


async def inbox_loop(
    service: Service,
    settings: Settings,
    every: float | None = None,
    retry_delay: float | None = None,
) -> None:
    """Опрос входящих SMS и отправка новых в телеграм.

    Дедупликация двойная: множество в памяти (чтобы не гонять одно и то же по
    кругу) и уникальный индекс в БД по messageId (переживает перезапуск).
    """
    interval = settings.inbox_every if every is None else every
    # Если Termux:API молчит, долбить его каждые 3 секунды бессмысленно
    pause = 10.0 if retry_delay is None else retry_delay
    seen: dict[str, None] = {}
    first_pass = True
    started_ms = int(time.time() * 1000) - FIRST_PASS_BACKLOG_MS
    # Чистая база (первый запуск) — не вываливаем в телеграм всю историю inbox.
    # Если история уже есть, после падения и перезапуска нужно дочитать SMS,
    # пришедшие за время простоя, иначе они теряются навсегда.
    cold_start = (await service.db.stats())["inbound"] == 0

    while True:
        try:
            items = await list_sms(INBOX_LIMIT)
        except PhoneIOError as exc:
            log.error("не смог прочитать входящие: %s", exc)
            await asyncio.sleep(max(pause, 0.01))
            continue

        for item in sorted(items, key=lambda raw: extract_sms(raw)[2]):
            raw_sender, body, date = extract_sms(item)
            sender = normalize_phone(raw_sender, settings.country_code)
            if not sender or not body:
                continue

            key = message_key(date, sender, body)
            if key in seen:
                continue
            seen[key] = None

            # Первый проход на чистой базе: не вываливаем историю переписки
            if first_pass and cold_start and date < started_ms:
                continue

            result = await service.handle_incoming_sms(sender, body, key)
            log.info("SMS от %s: %s", sender, result.detail)

        while len(seen) > SEEN_LIMIT:
            seen.pop(next(iter(seen)))

        first_pass = False
        await asyncio.sleep(interval)


async def polling_loop(service: Service, settings: Settings, client: TgClient) -> None:
    """Long polling Telegram: ответы оператора и команды."""
    offset: int | None = None
    while True:
        try:
            updates = await client.updates(offset)
        except TelegramError as exc:
            log.error("telegram: %s", exc)
            await asyncio.sleep(5)
            continue

        for update in updates:
            offset = int(update.get("update_id") or 0) + 1
            message = update.get("message") or {}
            chat_id = (message.get("chat") or {}).get("id")
            user_id = (message.get("from") or {}).get("id")
            text = message.get("text")
            if chat_id is None or not text:
                continue
            if settings.operators and user_id not in settings.operators:
                log.warning("посторонний %s написал боту, игнорирую", user_id)
                continue

            reply_to = (message.get("reply_to_message") or {}).get("message_id")
            for reply in await commands.handle(service, chat_id, text, user_id, reply_to):
                sent_id = await client.send(chat_id, reply.text)
                if reply.map_row is not None:
                    await service.map_confirmation(chat_id, sent_id, reply.map_row)


async def run_local(settings: Settings) -> None:
    db = Database(settings.db_path)
    await db.connect()

    client = TgClient(settings.bot_token)
    try:
        me = await client.me()
    except TelegramError as exc:
        raise SystemExit(f"Telegram не принял токен: {exc}") from exc

    service = Service(db, TermuxDirectGateway(settings.sim_slot), client, settings)

    log.info("локальный режим: бот @%s, SMS читаются на этом же устройстве", me.get("username"))
    log.info("операторы: %s", ", ".join(str(x) for x in settings.operators))
    if settings.allowed_peers:
        log.info("белый список номеров: %s", ", ".join(settings.allowed_peers))
    else:
        log.warning("ALLOWED_PEERS пуст: принимаются SMS с любых номеров")

    tasks = [
        asyncio.create_task(inbox_loop(service, settings)),
        asyncio.create_task(polling_loop(service, settings, client)),
    ]
    try:
        await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        await db.close()
