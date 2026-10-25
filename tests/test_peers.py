from __future__ import annotations

import pytest

from smsbridge.config import Settings
from smsbridge.db import Database
from smsbridge.gateway.fake import FakeGateway
from smsbridge.notifier import FakeNotifier
from smsbridge.service import Service
from smsbridge.testing import inbound


@pytest.fixture
async def strict(tmp_path):
    settings = Settings(
        operators=(1,),
        db_path=str(tmp_path / "strict.db"),
        allow_unsigned=True,
        allowed_peers=("+79161234567",),
    )
    db = Database(settings.db_path)
    await db.connect()
    service = Service(db, FakeGateway(), FakeNotifier(), settings)
    yield service
    await db.close()


async def test_sms_from_stranger_never_reaches_telegram(strict):
    result = await strict.handle_webhook(inbound(sender="+79001112233", text="спам"))

    assert result.ok
    assert "белом списке" in result.detail
    assert strict.notifier.sent == []
    assert (await strict.db.stats())["inbound"] == 0


async def test_sms_from_allowed_number_is_forwarded(strict):
    result = await strict.handle_webhook(inbound(sender="89161234567"))

    assert result.ok
    assert len(strict.notifier.sent) == 1


async def test_reply_can_only_go_to_allowed_number(strict):
    await strict.handle_webhook(inbound())
    await strict.open_thread(1, "+79001112233")  # оператор переключился на чужой диалог

    result = await strict.reply(chat_id=1, text="привет", author_id=1)

    assert not result.ok
    assert "белом списке" in result.detail
    assert strict.gateway.sent == []


async def test_reply_to_allowed_number_works(strict):
    await strict.handle_webhook(inbound())

    result = await strict.reply(chat_id=1, text="ответ", author_id=1)

    assert result.ok
    assert strict.gateway.sent == [("+79161234567", "ответ")]


async def test_empty_whitelist_allows_everyone(tmp_path):
    settings = Settings(
        operators=(1,),
        db_path=str(tmp_path / "open.db"),
        allow_unsigned=True,
    )
    db = Database(settings.db_path)
    await db.connect()
    service = Service(db, FakeGateway(), FakeNotifier(), settings)

    assert service.peer_allowed("+79001112233")
    await service.handle_webhook(inbound(sender="+79001112233"))
    assert len(service.notifier.sent) == 1
    await db.close()
