"""Заглушка шлюза: печатает SMS в лог и запоминает их для проверок."""

from __future__ import annotations

import logging

from .base import GatewayError

log = logging.getLogger(__name__)


class FakeGateway:
    def __init__(self, fail: bool = False) -> None:
        self.sent: list[tuple[str, str]] = []
        self.fail = fail
        self._counter = 0

    async def send(self, phone: str, text: str) -> str | None:
        if self.fail:
            raise GatewayError("fake gateway: отправка запрещена")
        self._counter += 1
        self.sent.append((phone, text))
        log.info("[FAKE SMS] -> %s: %s", phone, text)
        return f"fake-{self._counter}"

    async def aclose(self) -> None:
        return None
