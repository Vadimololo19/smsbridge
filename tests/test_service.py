from __future__ import annotations

import pytest
from smsbridge.service import _parts
from smsbridge.testing import inbound


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("+79161234567", "+79161234567"),
        ("89161234567", "+79161234567"),
        ("9161234567", "+79161234567"),
        ("7 916 123-45-67", "+79161234567"),
        ("+7 (916) 123-45-67", "+79161234567"),
        ("+14155552671", "+14155552671"),
        ("", None),
        (None, None),
        ("не номер", None),
    ],
)
def test_normalize_phone(raw, expected):
    from smsbridge.phone import normalize_phone

    assert normalize_phone(raw) == expected


async def test_inbound_reaches_every_operator(svc):
    result = await svc.handle_webhook(inbound())
    assert result.ok

    sent = svc.notifier.sent
    assert [chat for chat, _ in sent] == [111, 222]
    assert sent[0][1] == "📩 +79161234567\nпривет"

    stats = await svc.db.stats()
    assert stats["inbound"] == 1


async def test_repeated_webhook_is_not_a_duplicate_message(svc):
    await svc.handle_webhook(inbound(message_id="same"))
    second = await svc.handle_webhook(inbound(message_id="same"))

    assert second.detail == "дубль вебхука"
    assert len(svc.notifier.sent) == 2  # по одному на оператора, не четыре
    assert (await svc.db.stats())["inbound"] == 1


async def test_reply_goes_to_sender_of_quoted_message(svc):
    await svc.handle_webhook(inbound())
    tg_id = 1001  # первое уведомление первого оператора

    result = await svc.reply(chat_id=111, text="ответ", author_id=111, tg_message_id=tg_id)

    assert result.ok
    assert svc.gateway.sent == [("+79161234567", "ответ")]
    assert result.phone == "+79161234567"


async def test_reply_without_quote_uses_active_thread(svc):
    await svc.handle_webhook(inbound(sender="89161234567"))

    result = await svc.reply(chat_id=111, text="без reply", author_id=111, tg_message_id=None)

    assert result.ok
    assert svc.gateway.sent == [("+79161234567", "без reply")]


async def test_reply_without_any_context_is_refused(svc):
    result = await svc.reply(chat_id=111, text="в пустоту", author_id=111)

    assert not result.ok
    assert "кому отвечать" in result.detail.lower()
    assert svc.gateway.sent == []


async def test_banned_number_is_muted_both_ways(svc):
    await svc.handle_webhook(inbound())
    await svc.ban("+79161234567")
    svc.notifier.sent.clear()

    incoming = await svc.handle_webhook(inbound(message_id="m2", text="ещё одно"))
    assert incoming.ok and "бан" in incoming.detail
    assert svc.notifier.sent == []

    reply = await svc.reply(chat_id=111, text="ответ", author_id=111)
    assert not reply.ok
    assert svc.gateway.sent == []


async def test_outbound_rate_limit(svc):
    svc.settings.max_out_per_minute = 1
    await svc.handle_webhook(inbound())

    first = await svc.reply(chat_id=111, text="раз", author_id=111)
    second = await svc.reply(chat_id=111, text="два", author_id=111)

    assert first.ok
    assert not second.ok
    assert "лимит" in second.detail
    assert len(svc.gateway.sent) == 1


async def test_long_reply_is_rejected(svc):
    svc.settings.max_reply_len = 10
    await svc.handle_webhook(inbound())

    result = await svc.reply(chat_id=111, text="x" * 11, author_id=111)

    assert not result.ok
    assert "длинно" in result.detail


async def test_gateway_failure_is_reported_and_stored(svc):
    svc.gateway.fail = True
    await svc.handle_webhook(inbound())

    result = await svc.reply(chat_id=111, text="не уйдёт", author_id=111)

    assert not result.ok
    assert "не отправлено" in result.detail
    row = await svc.db.get_message(result.row_id)
    assert row["status"] == "failed"
    assert (await svc.db.stats())["failed"] == 1


async def test_delivery_report_waits_for_all_parts(svc):
    await svc.handle_webhook(inbound())
    long_text = "я" * 100  # UCS-2: 70 в первом сегменте, значит 2 части
    assert _parts(long_text) == 2

    result = await svc.reply(chat_id=111, text=long_text, author_id=111)
    await svc.map_confirmation(chat_id=111, tg_message_id=2001, row_id=result.row_id)
    gateway_id = svc.gateway.sent and "fake-1"

    await svc.handle_webhook(
        {"event": "sms:delivered", "payload": {"messageId": gateway_id, "partsCount": 2}}
    )
    row = await svc.db.get_message(result.row_id)
    assert row["status"] == "partially_delivered"

    await svc.handle_webhook(
        {"event": "sms:delivered", "payload": {"messageId": gateway_id, "partsCount": 2}}
    )
    row = await svc.db.get_message(result.row_id)
    assert row["status"] == "delivered"
    assert row["delivered_parts"] == 2

    edits = [text for chat, msg, text in svc.notifier.edited if msg == 2001]
    assert edits and "✅" in edits[-1]


async def test_failed_report_marks_message(svc):
    await svc.handle_webhook(inbound())
    result = await svc.reply(chat_id=111, text="проверка", author_id=111)

    await svc.handle_webhook(
        {"event": "sms:failed", "payload": {"messageId": "fake-1", "reason": "no service"}}
    )

    row = await svc.db.get_message(result.row_id)
    assert row["status"] == "failed"


async def test_batch_event_processes_all_messages(svc):
    body = inbound()
    body["event"] = "sms:batch:received"
    body["payload"] = {
        "messages": [
            {"messageId": "b1", "message": "первое", "sender": "+79160000001"},
            {"messageId": "b2", "message": "второе", "sender": "+79160000002"},
        ]
    }

    result = await svc.handle_webhook(body)

    assert "2" in result.detail
    assert (await svc.db.stats())["inbound"] == 2


async def test_unknown_events_are_acknowledged(svc):
    assert (await svc.handle_webhook({"event": "app:started", "payload": {}})).ok
    assert (await svc.handle_webhook({"event": "system:ping", "payload": {}})).ok
