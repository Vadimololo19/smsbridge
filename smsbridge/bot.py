"""Телеграм-бот оператора: reply-на-сообщение = ответная SMS."""

from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware, Dispatcher, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import Message

from .config import Settings
from .service import Service

log = logging.getLogger(__name__)

HELP = (
    "Как пользоваться:\n"
    "• Пришла SMS — она падает сюда с номером отправителя.\n"
    "• Ответить: свайп/Reply на это сообщение и напиши текст.\n"
    "• /open +7XXXXXXXXXX — сделать диалог активным (можно писать без reply)\n"
    "• /threads — последние диалоги\n"
    "• /ban +7XXXXXXXXXX, /unban +7XXXXXXXXXX — стоп-лист\n"
    "• /stats — счётчики"
)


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

    @router.message(CommandStart())
    async def cmd_start(message: Message) -> None:
        await message.answer(HELP)

    @router.message(Command("help"))
    async def cmd_help(message: Message) -> None:
        await message.answer(HELP)

    @router.message(Command("stats"))
    async def cmd_stats(message: Message) -> None:
        stats = await service.db.stats()
        await message.answer(
            f"входящих: {stats['inbound']}\nисходящих: {stats['outbound']}\n"
            f"недоставленных: {stats['failed']}"
        )

    @router.message(Command("threads"))
    async def cmd_threads(message: Message) -> None:
        await message.answer(await service.list_threads())

    @router.message(Command("open"))
    async def cmd_open(message: Message, command: CommandObject) -> None:
        if not command.args:
            await message.answer("Формат: /open +7XXXXXXXXXX")
            return
        result = await service.open_thread(message.chat.id, command.args)
        await message.answer(result.detail)

    @router.message(Command("ban"))
    async def cmd_ban(message: Message, command: CommandObject) -> None:
        if not command.args:
            await message.answer("Формат: /ban +7XXXXXXXXXX")
            return
        result = await service.ban(command.args)
        await message.answer(result.detail)

    @router.message(Command("unban"))
    async def cmd_unban(message: Message, command: CommandObject) -> None:
        if not command.args:
            await message.answer("Формат: /unban +7XXXXXXXXXX")
            return
        result = await service.unban(command.args)
        await message.answer(result.detail)

    @router.message(F.text)
    async def on_text(message: Message) -> None:
        reply_to = message.reply_to_message.message_id if message.reply_to_message else None
        result = await service.reply(
            chat_id=message.chat.id,
            text=message.text,
            author_id=message.from_user.id if message.from_user else None,
            tg_message_id=reply_to,
        )
        confirmation = await message.reply(result.detail)
        if result.ok and result.row_id is not None:
            # Привязываем квитанцию к строке БД, чтобы потом править её статусом доставки
            await service.map_confirmation(message.chat.id, confirmation.message_id, result.row_id)

    return dp
