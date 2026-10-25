"""Шлюз, который шлёт SMS прямо с этого телефона через termux-sms-send."""

from __future__ import annotations

import logging

from .. import phone_io
from .base import GatewayError

log = logging.getLogger(__name__)


class TermuxDirectGateway:
    """Работает только на самом Android-устройстве (в Termux)."""

    # Отправка синхронная: к моменту возврата SMS уже отдана системе,
    # поэтому Service сразу пишет статус 'sent'.
    acks_synchronously = True

    def __init__(self, sim_slot: str = "") -> None:
        self.sim_slot = sim_slot

    async def send(self, phone: str, text: str) -> str | None:
        try:
            await phone_io.send_sms(phone, text, self.sim_slot)
        except phone_io.PhoneIOError as exc:
            raise GatewayError(str(exc)) from exc
        return None

    async def aclose(self) -> None:
        return None
