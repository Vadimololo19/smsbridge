"""Команды оператора, не зависящие от транспорта.

Одна и та же логика работает и с aiogram (сервер), и с лёгким stdlib-клиентом
на телефоне: обработчик возвращает список ответов, отправляет их вызывающий.
"""

from __future__ import annotations

from dataclasses import dataclass

from .service import Service

HELP = (
    "Как пользоваться:\n"
    "• Пришла SMS — она падает сюда с номером отправителя.\n"
    "• Ответить: свайп/Reply на это сообщение и напиши текст.\n"
    "• /open +7XXXXXXXXXX — сделать диалог активным (можно писать без reply)\n"
    "• /threads — последние диалоги\n"
    "• /ban +7XXXXXXXXXX, /unban +7XXXXXXXXXX — стоп-лист\n"
    "• /stats — счётчики"
)


@dataclass(slots=True)
class Reply:
    """Сообщение оператору. map_row — привязать его к строке БД для статусов."""

    text: str
    map_row: int | None = None


def split_command(text: str) -> tuple[str, str]:
    """'/open@my_bot +79...' -> ('open', '+79...'). Обычный текст -> ('', текст)."""
    stripped = (text or "").strip()
    if not stripped.startswith("/"):
        return "", stripped
    head, _, rest = stripped.partition(" ")
    name = head[1:].split("@", 1)[0].lower()
    return name, rest.strip()


async def handle(
    service: Service,
    chat_id: int,
    text: str | None,
    author_id: int | None,
    reply_to_tg_id: int | None = None,
) -> list[Reply]:
    name, args = split_command(text or "")

    if name in {"start", "help"}:
        return [Reply(HELP)]

    if name == "stats":
        stats = await service.db.stats()
        return [
            Reply(
                f"входящих: {stats['inbound']}\nисходящих: {stats['outbound']}\n"
                f"недоставленных: {stats['failed']}"
            )
        ]

    if name == "threads":
        return [Reply(await service.list_threads())]

    if name == "open":
        if not args:
            return [Reply("Формат: /open +7XXXXXXXXXX")]
        return [Reply((await service.open_thread(chat_id, args)).detail)]

    if name == "ban":
        if not args:
            return [Reply("Формат: /ban +7XXXXXXXXXX")]
        return [Reply((await service.ban(args)).detail)]

    if name == "unban":
        if not args:
            return [Reply("Формат: /unban +7XXXXXXXXXX")]
        return [Reply((await service.unban(args)).detail)]

    if name:
        return [Reply(f"Не знаю команду /{name}. /help")]

    result = await service.reply(
        chat_id=chat_id,
        text=text,
        author_id=author_id,
        tg_message_id=reply_to_tg_id,
    )
    return [Reply(result.detail, result.row_id if result.ok else None)]
