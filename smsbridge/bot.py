"""Телеграм-бот оператора на aiogram (серверный режим).

Вся логика команд и ответов живёт в `commands.py`, здесь только транспорт:
белый список пользователей и отправка ответов.
"""

from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware, Dispatcher, F, Router
from aiogram.types import Message

from . import commands
from .config import Settings
from .service import Service

log = logging.getLogger(__name__)


class OperatorOnly(BaseMiddleware):
    """Белый список: без него любой нашедший бота отправит SMS за твой счёт."""

    def __init__(self, allowed: tuple[int, ...]) -> None:
        self.allowed = set(allowed)

    async def __call__(
        self,
        handler: Callable[[Message, dict[str, Any]], Awaitable[Any]],
        event: Message,
        data: dict[str, Any],
    ) -> Any:
        user = data.get("event_from_user")
        user_id = getattr(user, "id", None)
        if self.allowed and user_id not in self.allowed:
            log.warning("посторонний %s пытался обратиться к боту", user_id)
            return None
        return await handler(event, data)


def build_dispatcher(service: Service, settings: Settings) -> Dispatcher:
    dp = Dispatcher()
    dp.message.middleware(OperatorOnly(settings.operators))
    router = Router()
    dp.include_router(router)

    async def dispatch(message: Message) -> None:
        reply_to = message.reply_to_message.message_id if message.reply_to_message else None
        replies = await commands.handle(
            service,
            chat_id=message.chat.id,
            text=message.text,
            author_id=message.from_user.id if message.from_user else None,
            reply_to_tg_id=reply_to,
        )
        for reply in replies:
            sent = await message.answer(reply.text)
            if reply.map_row is not None:
                # Привязка квитанции к строке БД — чтобы статус доставки правил её
                await service.map_confirmation(message.chat.id, sent.message_id, reply.map_row)

    router.message.register(dispatch, F.text)

    return dp
