"""Шлюз через Termux: ответная SMS уезжает в очередь, телефон её забирает.

Схема (телефон за NAT, поэтому тянет сервер сам):
    server: outbox_add(pending) -> ждём ack
    phone : GET /outbox/next (долгий опрос) -> termux-sms-send -> POST ack

send() не возвращается, пока телефон не подтвердит результат, поэтому оператор
сразу видит «отправлено» или «не отправлено», а не «может быть когда-нибудь».
"""

from __future__ import annotations

import asyncio
import logging

from ..db import Database
from .base import GatewayError

log = logging.getLogger(__name__)


class TermuxGateway:
    # send() возвращает только после подтверждения телефоном — значит статус
    # уже финальный, и Service может писать 'sent' сразу.
    acks_synchronously = True

    def __init__(self, db: Database, timeout: float = 15.0) -> None:
        self.db = db
        self.timeout = timeout
        self._waiters: dict[int, asyncio.Event] = {}

    async def send(self, phone: str, text: str) -> str | None:
        out_id = await self.db.outbox_add(phone, text)
        event = asyncio.Event()
        self._waiters[out_id] = event
        log.info("задание %s в очереди для телефона: -> %s", out_id, phone)

        try:
            await asyncio.wait_for(event.wait(), timeout=self.timeout)
        except asyncio.TimeoutError:
            await self.db.outbox_ack(
                out_id, "failed", f"телефон не забрал задание за {self.timeout:g} с"
            )
            raise GatewayError(
                f"телефон не забрал сообщение за {self.timeout:g} с — Termux жив? "
                "смотри termux-wake-lock и настройки батареи"
            ) from None
        finally:
            self._waiters.pop(out_id, None)

        row = await self.db.outbox_get(out_id)
        if row is None or row["status"] != "sent":
            reason = (row or {}).get("error") or "телефон сообщил об ошибке"
            raise GatewayError(str(reason))
        return f"termux-{out_id}"

    async def notify(self, out_id: int) -> None:
        """Разбудить send(), когда пришёл ack. Вызывается из HTTP-обработчика."""
        event = self._waiters.get(out_id)
        if event is not None:
            event.set()

    async def aclose(self) -> None:
        return None
