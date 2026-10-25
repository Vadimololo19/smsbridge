"""Интерфейс SMS-шлюза. Реализации: sms-gate.app (Android), заглушка для тестов.

Смысл интерфейса: backend не знает, откуда берутся SMS. Замена Android на
GSM-модем или на виртуальный номер провайдера = новый файл в этом пакете,
без правок бизнес-логики.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable


class GatewayError(RuntimeError):
    """Шлюз не смог отправить сообщение."""


@runtime_checkable
class Gateway(Protocol):
    async def send(self, phone: str, text: str) -> str | None:
        """Отправить SMS. Возвращает id сообщения в шлюзе (если он его дал)."""
        ...

    async def aclose(self) -> None:
        ...
