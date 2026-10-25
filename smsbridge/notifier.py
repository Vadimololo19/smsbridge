"""Уведомления оператору. Отделено от Telegram, чтобы сервис тестировался без сети."""

from __future__ import annotations

import logging
from typing import Protocol, runtime_checkable

log = logging.getLogger(__name__)


@runtime_checkable
class Notifier(Protocol):
    async def send(self, chat_id: int, text: str) -> int:
        """Отправить сообщение, вернуть telegram message_id."""
        ...

    async def edit(self, chat_id: int, message_id: int, text: str) -> None:
        ...


class FakeNotifier:
    def __init__(self) -> None:
        self.sent: list[tuple[int, str]] = []
        self.edited: list[tuple[int, int, str]] = []
        self._counter = 0

    async def send(self, chat_id: int, text: str) -> int:
        self._counter += 1
        self.sent.append((chat_id, text))
        log.info("[FAKE TG] chat=%s: %s", chat_id, text.replace("\n", " | "))
        return 1000 + self._counter

    async def edit(self, chat_id: int, message_id: int, text: str) -> None:
        self.edited.append((chat_id, message_id, text))
        log.info("[FAKE TG EDIT] chat=%s msg=%s: %s", chat_id, message_id, text.replace("\n", " | "))


class TelegramNotifier:
    """Реальная отправка через aiogram Bot. Импорт внутри, чтобы aiogram не был
    обязательным для тестов сервиса."""

    def __init__(self, bot) -> None:  # noqa: ANN001 - aiogram.Bot
        self._bot = bot

    async def send(self, chat_id: int, text: str) -> int:
        msg = await self._bot.send_message(chat_id=chat_id, text=text)
        return int(msg.message_id)

    async def edit(self, chat_id: int, message_id: int, text: str) -> None:
        try:
            await self._bot.edit_message_text(chat_id=chat_id, message_id=message_id, text=text)
        except Exception as exc:  # noqa: BLE001 - правка статуса не критична
            log.warning("не смог обновить сообщение %s: %s", message_id, exc)
