from __future__ import annotations

import asyncio
import time

import pytest
from httpx import ASGITransport, AsyncClient

from smsbridge.api import create_app
from smsbridge.config import Settings
from smsbridge.db import Database
from smsbridge.gateway.termux import TermuxGateway
from smsbridge.notifier import FakeNotifier
from smsbridge.service import Service
from smsbridge.signature import expected_signature

TOKEN = {"X-Agent-Token": "sekret"}


@pytest.fixture
async def termux(tmp_path):
    settings = Settings(
        operators=(1,),
        db_path=str(tmp_path / "termux.db"),
        mode="termux",
        agent_secret="sekret",
        ack_timeout=5.0,
        allowed_peers=("+79161234567",),
    )
    db = Database(settings.db_path)
    await db.connect()
    gateway = TermuxGateway(db, timeout=settings.ack_timeout)
    service = Service(db, gateway, FakeNotifier(), settings)
    app = create_app(service, settings)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client, service, db
    await db.close()


def signed_incoming(sender: str = "+79161234567", text: str = "привет") -> tuple[bytes, dict]:
    import json

    raw = json.dumps({"sender": sender, "text": text, "messageId": "m1"}, ensure_ascii=False).encode()
    ts = str(int(time.time()))
    return raw, {
        "Content-Type": "application/json",
        "X-Timestamp": ts,
        "X-Signature": expected_signature(raw, ts, "sekret"),
    }


async def test_round_trip_through_outbox(termux):
    client, service, db = termux
    await service.open_thread(1, "+79161234567")

    task = asyncio.create_task(service.reply(chat_id=1, text="ответ оператора", author_id=1))
    await asyncio.sleep(0.2)  # даём заданию попасть в очередь

    resp = await client.get("/outbox/next", params={"wait": 1}, headers=TOKEN)
    assert resp.status_code == 200
    job = resp.json()
    assert job["phone"] == "+79161234567"
    assert job["text"] == "ответ оператора"

    ack = await client.post(f"/outbox/{job['id']}/ack", json={"status": "sent"}, headers=TOKEN)
    assert ack.status_code == 200

    result = await asyncio.wait_for(task, 2)
    assert result.ok
    row = await db.get_message(result.row_id)
    assert row["status"] == "sent"
    assert row["gateway_id"] == f"termux-{job['id']}"
    assert (await db.outbox_get(job["id"]))["status"] == "sent"


async def test_job_is_not_handed_out_twice(termux):
    client, service, db = termux

    out_id = await db.outbox_add("+79161234567", "раз")
    first = await client.get("/outbox/next", params={"wait": 0}, headers=TOKEN)
    second = await client.get("/outbox/next", params={"wait": 0}, headers=TOKEN)

    assert first.json()["id"] == out_id
    assert second.status_code == 204


async def test_phone_silence_ends_in_failure(tmp_path):
    settings = Settings(
        operators=(1,),
        db_path=str(tmp_path / "silent.db"),
        mode="termux",
        agent_secret="sekret",
        ack_timeout=0.3,
    )
    db = Database(settings.db_path)
    await db.connect()
    service = Service(db, TermuxGateway(db, timeout=0.3), FakeNotifier(), settings)
    await service.open_thread(1, "+79161234567")

    result = await service.reply(chat_id=1, text="никто не заберёт", author_id=1)

    assert not result.ok
    assert "не забрал" in result.detail
    row = await db.get_message(result.row_id)
    assert row["status"] == "failed"
    await db.close()


async def test_agent_token_is_required(termux):
    client, _, _ = termux

    assert (await client.get("/outbox/next", params={"wait": 0})).status_code == 401
    assert (
        await client.get("/outbox/next", params={"wait": 0}, headers={"X-Agent-Token": "wrong"})
    ).status_code == 401
    assert (
        await client.post("/outbox/1/ack", json={"status": "sent"})
    ).status_code == 401


async def test_agent_inbound_needs_signature(termux):
    client, service, _ = termux
    raw, headers = signed_incoming()

    assert (await client.post("/hook/termux", content=raw)).status_code == 401

    ok = await client.post("/hook/termux", content=raw, headers=headers)
    assert ok.status_code == 200
    stats = await service.db.stats()
    assert stats["inbound"] == 1


async def test_agent_inbound_from_stranger_is_dropped(termux):
    client, service, _ = termux
    raw, headers = signed_incoming(sender="+79001112233", text="реклама")

    resp = await client.post("/hook/termux", content=raw, headers=headers)

    assert resp.status_code == 200
    assert "белом списке" in resp.json()["detail"]
    assert service.notifier.sent == []
    assert (await service.db.stats())["inbound"] == 0
