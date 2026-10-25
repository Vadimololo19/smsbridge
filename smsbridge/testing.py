"""Хелперы для тестов и ручных проверок: правдоподобные вебхуки sms-gate.app."""

from __future__ import annotations

from typing import Any


def inbound(
    sender: str = "+79161234567",
    text: str = "привет",
    message_id: str = "m1",
) -> dict[str, Any]:
    """Ровно та форма, что описана в документации для события sms:received."""
    return {
        "deviceId": "dev1",
        "event": "sms:received",
        "id": "env-1",
        "webhookId": "wh-1",
        "payload": {
            "messageId": message_id,
            "message": text,
            "sender": sender,
            "recipient": "+70000000000",
            "simNumber": 1,
            "receivedAt": "2026-01-01T00:00:00+03:00",
        },
    }
