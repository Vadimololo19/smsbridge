from __future__ import annotations

from httpx import ASGITransport, AsyncClient

from smsbridge.api import create_app
from smsbridge.config import Settings
from smsbridge.db import Database
from smsbridge.gateway.fake import FakeGateway
from smsbridge.notifier import FakeNotifier
from smsbridge.service import Service
from smsbridge.testing import inbound


async def _client(tmp_path, *, demo: bool):
    settings = Settings(
        operators=(1,),
        db_path=str(tmp_path / "demo.db"),
        demo=demo,
        allow_unsigned=True,
    )
    db = Database(settings.db_path)
    await db.connect()
    service = Service(db, FakeGateway(), FakeNotifier(), settings)
    app = create_app(service, settings)
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    return client, service, db


async def test_demo_reply_route_exists_only_in_demo(tmp_path):
    client, service, db = await _client(tmp_path, demo=True)
    async with client:
        await service.handle_webhook(inbound())
        resp = await client.post("/demo/reply", json={"chat_id": 1, "text": "ответ из демо"})
        assert resp.status_code == 200
        assert resp.json()["ok"] is True
        assert service.gateway.sent == [("+79161234567", "ответ из демо")]

        after = await client.post(
            "/hook/smsgate",
            json={"event": "sms:delivered", "payload": {"messageId": "fake-1", "partsCount": 1}},
        )
        assert after.status_code == 200
    await db.close()

    client, service, db = await _client(tmp_path, demo=False)
    async with client:
        resp = await client.post("/demo/reply", json={"chat_id": 1, "text": "нет"})
        assert resp.status_code == 404
    await db.close()
