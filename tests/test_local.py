"""Режим «всё на телефоне»: один процесс, без HTTP, без второго устройства."""

from __future__ import annotations

import asyncio
import time

import pytest

from smsbridge import phone_io
from smsbridge.config import Settings
from smsbridge.db import Database
from smsbridge.gateway.android import TermuxDirectGateway
from smsbridge.gateway.base import GatewayError
from smsbridge.local import inbox_loop, polling_loop
from smsbridge.notifier import FakeNotifier
from smsbridge.service import Service
from smsbridge.testing import inbound


@pytest.fixture
async def local_env(tmp_path):
    settings = Settings(
        operators=(1,),
        db_path=str(tmp_path / "local.db"),
        mode="local",
        allow_unsigned=True,
        allowed_peers=("+79161234567",),
        inbox_every=0.01,
    )
    db = Database(settings.db_path)
    await db.connect()
    service = Service(db, TermuxDirectGateway(), FakeNotifier(), settings)
    yield service, settings
    await db.close()


def sms_item(sender: str = "+79161234567", body: str = "привет", date: int | None = None) -> dict:
    return {
        "type": "inbox",
        "read": True,
        "address": sender,
        "number": sender,
        "body": body,
        "date": int(time.time() * 1000) if date is None else date,
    }


async def test_inbox_loop_forwards_new_sms_once(local_env, monkeypatch):
    service, settings = local_env
    items = [sms_item(body="Есть свободные номера?")]

    async def fake_list(limit: int = 25, kind: str = "inbox") -> list[dict]:
        return items

    monkeypatch.setattr("smsbridge.local.list_sms", fake_list)

    task = asyncio.create_task(inbox_loop(service, settings, every=0.01))
    await asyncio.sleep(0.15)
    task.cancel()

    assert [text for _, text in service.notifier.sent] == [
        "📩 +79161234567\nЕсть свободные номера?"
    ]
    assert (await service.db.stats())["inbound"] == 1


async def test_inbox_loop_delivers_sms_missed_during_outage(local_env, monkeypatch):
    """После перезапуска читаем SMS, пришедшие за время простоя.

    Раньше первый проход отбрасывал всё старше двух минут — и сообщения,
    пришедшие пока процесс падал, терялись безвозвратно.
    """
    service, settings = local_env
    await service.handle_webhook(inbound())  # история уже есть
    missed = sms_item(body="пришло пока лежал", date=int(time.time() * 1000) - 900_000)

    async def fake_list(limit: int = 25, kind: str = "inbox") -> list[dict]:
        return [missed]

    monkeypatch.setattr("smsbridge.local.list_sms", fake_list)

    task = asyncio.create_task(inbox_loop(service, settings, every=0.01))
    await asyncio.sleep(0.2)
    task.cancel()

    assert any("пришло пока лежал" in text for _, text in service.notifier.sent)


async def test_inbox_loop_skips_old_backlog_on_start(local_env, monkeypatch):
    service, settings = local_env
    old = sms_item(body="старое сообщение", date=int(time.time() * 1000) - 3_600_000)

    async def fake_list(limit: int = 25, kind: str = "inbox") -> list[dict]:
        return [old]

    monkeypatch.setattr("smsbridge.local.list_sms", fake_list)

    task = asyncio.create_task(inbox_loop(service, settings, every=0.01))
    await asyncio.sleep(0.15)
    task.cancel()

    assert service.notifier.sent == []
    assert (await service.db.stats())["inbound"] == 0


async def test_inbox_loop_ignores_stranger(local_env, monkeypatch):
    service, settings = local_env

    async def fake_list(limit: int = 25, kind: str = "inbox") -> list[dict]:
        return [sms_item(sender="+79001112233", body="реклама")]

    monkeypatch.setattr("smsbridge.local.list_sms", fake_list)

    task = asyncio.create_task(inbox_loop(service, settings, every=0.01))
    await asyncio.sleep(0.15)
    task.cancel()

    assert service.notifier.sent == []


async def test_inbox_loop_survives_phone_api_failure(local_env, monkeypatch):
    service, settings = local_env
    calls = {"n": 0}

    async def broken(limit: int = 25, kind: str = "inbox") -> list[dict]:
        calls["n"] += 1
        if calls["n"] == 1:
            raise phone_io.PhoneIOError("termux-sms-list: нет разрешения")
        return [sms_item(body="после сбоя")]

    monkeypatch.setattr("smsbridge.local.list_sms", broken)

    task = asyncio.create_task(inbox_loop(service, settings, every=0.01, retry_delay=0.05))
    await asyncio.sleep(0.3)
    task.cancel()

    # Первый вызов упал, второй прошёл — цикл не умер
    assert any("после сбоя" in text for _, text in service.notifier.sent)


async def test_direct_gateway_sends_sms_from_phone(local_env, monkeypatch):
    service, _ = local_env
    sent: list[tuple[str, str, str]] = []

    async def fake_send(phone: str, text: str, sim_slot: str = "") -> None:
        sent.append((phone, text, sim_slot))

    monkeypatch.setattr(phone_io, "send_sms", fake_send)
    await service.open_thread(1, "+79161234567")

    result = await service.reply(chat_id=1, text="ответ оператора", author_id=1)

    assert result.ok
    assert sent == [("+79161234567", "ответ оператора", "")]
    row = await service.db.get_message(result.row_id)
    # отправка синхронная, поэтому статус сразу sent — ждать нечего
    assert row["status"] == "sent"


async def test_gateway_failure_keeps_operator_informed(local_env, monkeypatch):
    service, _ = local_env

    async def broken(phone: str, text: str, sim_slot: str = "") -> None:
        raise phone_io.PhoneIOError("termux-sms-send: нет сети")

    monkeypatch.setattr(phone_io, "send_sms", broken)
    await service.open_thread(1, "+79161234567")

    result = await service.reply(chat_id=1, text="не уйдёт", author_id=1)

    assert not result.ok
    assert "нет сети" in result.detail
    row = await service.db.get_message(result.row_id)
    assert row["status"] == "failed"


async def test_sim_slot_is_passed_to_command(monkeypatch):
    seen: list[list[str]] = []

    class FakeProc:
        returncode = 0

        async def communicate(self, data=None):  # noqa: ANN001
            seen.append([b"args-marker"])
            return b"", b""

    async def fake_exec(*args, **kwargs):
        seen.append(list(args))
        return FakeProc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)

    gateway = TermuxDirectGateway(sim_slot="1")
    await gateway.send("+79161234567", "привет")

    assert seen[0] == ["termux-sms-send", "-n", "+79161234567", "-s", "1"]


async def test_missing_termux_api_is_explained(monkeypatch):
    async def missing(*args, **kwargs):
        raise FileNotFoundError("termux-sms-send")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", missing)

    with pytest.raises(phone_io.PhoneIOError) as exc:
        await phone_io.send_sms("+79161234567", "текст")

    assert "termux-api" in str(exc.value)


async def test_hung_termux_api_gives_actionable_message(monkeypatch):
    """Таймаут Termux:API — это усыплённое приложение, а не сеть.

    Сообщение должно сразу говорить, что открыть и где снять ограничения,
    иначе в проде видно только «timeout» без подсказки.
    """

    class HangingProc:
        returncode = None

        async def communicate(self, data=None):  # noqa: ANN001
            await asyncio.sleep(3600)

        def kill(self) -> None:
            return None

    async def hang(*args, **kwargs):
        return HangingProc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", hang)
    monkeypatch.setattr(phone_io, "LIST_TIMEOUT", 0.05)

    with pytest.raises(phone_io.PhoneIOError) as exc:
        await phone_io.list_sms(1)

    message = str(exc.value)
    assert "Termux:API" in message
    assert "батаре" in message


def test_timeouts_are_short_enough_for_production():
    """Минута ожидания блокировала и опрос inbox, и ответ оператора."""
    assert phone_io.LIST_TIMEOUT <= 20
    assert phone_io.SEND_TIMEOUT <= 45


def test_extract_sms_accepts_both_address_keys():
    assert phone_io.extract_sms({"address": "+79161234567", "body": "a", "date": 5}) == (
        "+79161234567",
        "a",
        5,
    )
    assert phone_io.extract_sms({"number": "+79001112233", "body": "b", "date": 7}) == (
        "+79001112233",
        "b",
        7,
    )


class FakeTg:
    """Изображает Telegram: отдаёт заранее заданные апдейты и пишет ответы."""

    def __init__(self, batches: list[list[dict]]) -> None:
        self.batches = batches
        self.sent: list[tuple[int, str]] = []

    async def updates(self, offset: int | None = None, timeout: float = 25.0) -> list[dict]:
        if self.batches:
            return self.batches.pop(0)
        await asyncio.sleep(3600)
        return []

    async def send(self, chat_id: int, text: str) -> int:
        self.sent.append((chat_id, text))
        return 500 + len(self.sent)


def operator_message(text: str, user_id: int = 1, chat_id: int = 1, reply_to: int | None = None) -> dict:
    message = {
        "message_id": 900,
        "chat": {"id": chat_id},
        "from": {"id": user_id},
        "text": text,
    }
    if reply_to is not None:
        message["reply_to_message"] = {"message_id": reply_to}
    return {"update_id": 10, "message": message}


async def test_polling_loop_sends_reply_to_sms(local_env, monkeypatch):
    service, settings = local_env
    sent_sms: list[tuple[str, str]] = []

    async def fake_send(phone: str, text: str, sim_slot: str = "") -> None:
        sent_sms.append((phone, text))

    monkeypatch.setattr(phone_io, "send_sms", fake_send)
    await service.open_thread(1, "+79161234567")

    client = FakeTg([[operator_message("ответ клиенту")]])
    task = asyncio.create_task(polling_loop(service, settings, client))
    await asyncio.sleep(0.3)
    task.cancel()

    assert sent_sms == [("+79161234567", "ответ клиенту")]
    assert client.sent[0][0] == 1
    assert client.sent[0][1].startswith("→ +79161234567")


async def test_polling_loop_ignores_strangers(local_env, monkeypatch):
    service, settings = local_env
    sent_sms: list[tuple[str, str]] = []

    async def fake_send(phone: str, text: str, sim_slot: str = "") -> None:
        sent_sms.append((phone, text))

    monkeypatch.setattr(phone_io, "send_sms", fake_send)
    await service.open_thread(1, "+79161234567")

    client = FakeTg([[operator_message("чужой пишет", user_id=999)]])
    task = asyncio.create_task(polling_loop(service, settings, client))
    await asyncio.sleep(0.3)
    task.cancel()

    assert sent_sms == []
    assert client.sent == []


async def test_polling_loop_handles_commands(local_env):
    service, settings = local_env
    client = FakeTg([[operator_message("/stats")]])

    task = asyncio.create_task(polling_loop(service, settings, client))
    await asyncio.sleep(0.3)
    task.cancel()

    assert "входящих:" in client.sent[0][1]


def test_message_key_matches_agent_formula():
    key = phone_io.message_key(123, "+79161234567", "текст")
    assert len(key) == 40
    assert key == phone_io.message_key(123, "+79161234567", "текст")
    assert key != phone_io.message_key(124, "+79161234567", "текст")
