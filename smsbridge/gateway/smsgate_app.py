"""Отправка SMS через sms-gate.app (SMS Gateway for Android).

Два режима, различается только URL:
  Local  : POST http://<ip-телефона>:8080/message          (только basic auth)
  Cloud  : POST https://api.sms-gate.app/3rdparty/v1/messages
  Private: POST https://<свой-сервер>/3rdparty/v1/messages
Тело одинаковое: {"textMessage": {"text": "..."}, "phoneNumbers": ["+7..."]}
"""

from __future__ import annotations

import logging

import httpx

from .base import GatewayError

log = logging.getLogger(__name__)


class SmsGateGateway:
    def __init__(
        self,
        send_url: str,
        username: str = "",
        password: str = "",
        timeout: float = 30.0,
    ) -> None:
        self.send_url = send_url
        self._auth = (username, password) if username else None
        self._client = httpx.AsyncClient(timeout=timeout)

    async def send(self, phone: str, text: str) -> str | None:
        payload = {"textMessage": {"text": text}, "phoneNumbers": [phone]}
        try:
            resp = await self._client.post(self.send_url, json=payload, auth=self._auth)
        except httpx.HTTPError as exc:
            raise GatewayError(f"сеть до шлюза: {exc}") from exc

        if resp.status_code >= 400:
            raise GatewayError(f"шлюз ответил HTTP {resp.status_code}: {resp.text[:300]}")

        try:
            data = resp.json()
        except ValueError:
            return None

        return _extract_id(data)

    async def aclose(self) -> None:
        await self._client.aclose()


def _extract_id(data: object) -> str | None:
    """Шлюз в разных режимах отвечает объектом или списком объектов."""
    if isinstance(data, list):
        if not data:
            return None
        data = data[0]
    if isinstance(data, dict):
        for key in ("id", "messageId", "message_id"):
            value = data.get(key)
            if value:
                return str(value)
    return None
