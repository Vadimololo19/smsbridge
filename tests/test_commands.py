from __future__ import annotations

import pytest

from smsbridge import commands
from smsbridge.config import Settings
from smsbridge.db import Database
from smsbridge.gateway.fake import FakeGateway
from smsbridge.notifier import FakeNotifier
from smsbridge.service import Service
from smsbridge.testing import inbound


@pytest.fixture
async def svc(tmp_path):
    settings = Settings(
        operators=(1,),
        db_path=str(tmp_path / "cmd.db"),
        allow_unsigned=True,
        allowed_peers=("+79161234567",),
    )
    db = Database(settings.db_path)
    await db.connect()
    service = Service(db, FakeGateway(), FakeNotifier(), settings)
    await service.handle_webhook(inbound())
    yield service
    await db.close()


def test_split_command():
    assert commands.split_command("/open +79161234567") == ("open", "+79161234567")
    assert commands.split_command("/open@my_bot +7") == ("open", "+7")
    assert commands.split_command("просто текст") == ("", "просто текст")
    assert commands.split_command("") == ("", "")


async def test_start_and_help(svc):
    for command in ("/start", "/help"):
        replies = await commands.handle(svc, chat_id=1, text=command, author_id=1)
        assert replies[0].text.startswith("Как пользоваться")


async def test_stats_counts(svc):
    replies = await commands.handle(svc, chat_id=1, text="/stats", author_id=1)
    assert "входящих: 1" in replies[0].text


async def test_threads_lists_dialog(svc):
    replies = await commands.handle(svc, chat_id=1, text="/threads", author_id=1)
    assert "+79161234567" in replies[0].text


async def test_open_switches_thread(svc):
    replies = await commands.handle(svc, chat_id=1, text="/open +79001112233", author_id=1)
    assert "активный диалог" in replies[0].text


async def test_ban_blocks_number(svc):
    replies = await commands.handle(svc, chat_id=1, text="/ban +79161234567", author_id=1)
    assert "забанен" in replies[0].text
    assert await svc.db.is_banned("+79161234567")


async def test_unknown_command_is_explained(svc):
    replies = await commands.handle(svc, chat_id=1, text="/foobar", author_id=1)
    assert "Не знаю команду" in replies[0].text


async def test_plain_text_sends_sms_and_maps_row(svc):
    replies = await commands.handle(svc, chat_id=1, text="ответ клиенту", author_id=1)

    assert replies[0].map_row is not None
    assert svc.gateway.sent == [("+79161234567", "ответ клиенту")]


async def test_text_without_context_is_refused(svc):
    empty = Service(svc.db, svc.gateway, svc.notifier, svc.settings)
    replies = await commands.handle(empty, chat_id=99, text="в пустоту", author_id=99)

    assert replies[0].map_row is None
    assert "кому отвечать" in replies[0].text.lower()
