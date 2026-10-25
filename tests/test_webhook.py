from __future__ import annotations

import json
import time

from smsbridge.signature import expected_signature
from smsbridge.testing import inbound


def sign(body: dict, key: str, ts: int | None = None) -> tuple[bytes, dict[str, str]]:
    raw = json.dumps(body, ensure_ascii=False).encode()
    timestamp = str(ts if ts is not None else int(time.time()))
    return raw, {
        "X-Timestamp": timestamp,
        "X-Signature": expected_signature(raw, timestamp, key),
        "Content-Type": "application/json",
    }


async def test_signed_webhook_is_accepted(signed_client):
    client, service, _ = signed_client
    raw, headers = sign(inbound(), "sekret")

    resp = await client.post("/hook/smsgate", content=raw, headers=headers)

    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    assert (await service.db.stats())["inbound"] == 1
    assert len(service.notifier.sent) == 1


async def test_missing_signature_is_rejected(signed_client):
    client, service, _ = signed_client
    raw, _ = sign(inbound(), "sekret")

    resp = await client.post("/hook/smsgate", content=raw)

    assert resp.status_code == 401
    assert (await service.db.stats())["inbound"] == 0


async def test_wrong_key_is_rejected(signed_client):
    client, _, _ = signed_client
    raw, headers = sign(inbound(), "другой-ключ")

    resp = await client.post("/hook/smsgate", content=raw, headers=headers)

    assert resp.status_code == 401
    assert "подпись" in resp.json()["detail"]


async def test_old_timestamp_is_rejected(signed_client):
    client, _, _ = signed_client
    raw, headers = sign(inbound(), "sekret", ts=int(time.time()) - 3600)

    resp = await client.post("/hook/smsgate", content=raw, headers=headers)

    assert resp.status_code == 401
    assert "Timestamp" in resp.json()["detail"]


async def test_tampered_body_is_rejected(signed_client):
    client, _, _ = signed_client
    raw, headers = sign(inbound(), "sekret")
    tampered = raw.replace("привет".encode(), "подмена".encode())

    resp = await client.post("/hook/smsgate", content=tampered, headers=headers)

    assert resp.status_code == 401


async def test_health(signed_client):
    client, _, _ = signed_client

    resp = await client.get("/health")

    assert resp.status_code == 200
    assert resp.json()["stats"]["inbound"] == 0
