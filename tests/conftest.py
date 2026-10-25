from __future__ import annotations

import pytest

from smsbridge.config import Settings
from smsbridge.db import Database
from smsbridge.gateway.fake import FakeGateway
from smsbridge.notifier import FakeNotifier
from smsbridge.service import Service


@pytest.fixture
async def svc(tmp_path):
    settings = Settings(
        operators=(111, 222),
        db_path=str(tmp_path / "test.db"),
        allow_unsigned=True,
    )
    db = Database(settings.db_path)
    await db.connect()
    service = Service(db, FakeGateway(), FakeNotifier(), settings)
    try:
        yield service
    finally:
        await db.close()


@pytest.fixture
async def signed_client(tmp_path):
    """HTTP-клиент на приложение с включённой проверкой подписи."""
    from httpx import ASGITransport, AsyncClient

    from smsbridge.api import create_app

    settings = Settings(
        operators=(111,),
        db_path=str(tmp_path / "hook.db"),
        signing_key="sekret",
    )
    db = Database(settings.db_path)
    await db.connect()
    service = Service(db, FakeGateway(), FakeNotifier(), settings)
    app = create_app(service, settings)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client, service, settings
    await db.close()
