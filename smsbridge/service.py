"""Бизнес-логика моста SMS <-> Telegram. Не знает ни про HTTP, ни про aiogram."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any

from .config import Settings
from .db import Database
from .gateway.base import Gateway, GatewayError
from .notifier import Notifier
from .phone import normalize_phone

log = logging.getLogger(__name__)

TG_TEXT_LIMIT = 3500


@dataclass(slots=True)
class Result:
    ok: bool
    detail: str = ""
    row_id: int | None = None
    phone: str | None = None


class Service:
    def __init__(
        self,
        db: Database,
        gateway: Gateway,
        notifier: Notifier,
        settings: Settings,
    ) -> None:
        self.db = db
        self.gateway = gateway
        self.notifier = notifier
        self.settings = settings

    # --------------------------------------------------------------- вход

    def peer_allowed(self, phone: str) -> bool:
        """Строгий белый список: пусто = разрешены все."""
        return not self.settings.allowed_peers or phone in self.settings.allowed_peers

    async def handle_incoming_sms(
        self,
        sender: str | None,
        text: str | None,
        message_id: str | None = None,
    ) -> Result:
        """Вход для шлюза Termux, который шлёт не вебхук, а свой JSON."""
        return await self._inbound(
            {"sender": sender, "message": text, "messageId": message_id}, None
        )

    async def handle_webhook(self, body: dict[str, Any]) -> Result:
        event = str(body.get("event") or "")
        payload = body.get("payload") or {}
        device_id = body.get("deviceId")

        if event == "sms:received":
            return await self._inbound(payload, device_id)

        if event == "sms:batch:received":
            handled = 0
            for item in payload.get("messages") or []:
                if isinstance(item, dict):
                    await self._inbound(item, device_id)
                    handled += 1
            return Result(True, f"batch: обработано {handled}")

        if event in {"sms:sent", "sms:delivered", "sms:failed", "sms:cancelled"}:
            return await self._status(event, payload)

        # app:started, system:ping, mms:* — подтверждаем приём и живём дальше
        return Result(True, f"событие {event or 'без имени'} проигнорировано")

    async def _inbound(self, payload: dict[str, Any], device_id: str | None) -> Result:
        phone = normalize_phone(payload.get("sender"), self.settings.country_code)
        text = payload.get("message")
        if phone is None:
            return Result(False, "нет номера отправителя")
        if text is None:
            return Result(False, "не текстовая SMS (data/mms)")
        text = str(text)

        if not self.peer_allowed(phone):
            log.info("входящее от %s отброшено: номер не в белом списке", phone)
            return Result(True, f"{phone} не в белом списке ALLOWED_PEERS, пропущено", phone=phone)

        if await self.db.is_banned(phone):
            log.info("входящее от %s отброшено: номер в бане", phone)
            return Result(True, f"{phone} в бане, пропущено")

        row_id, created = await self.db.add_inbound(
            phone, text, payload.get("messageId"), device_id
        )
        if not created:
            # Шлюз повторяет доставку вебхука при таймауте — это норма, не дубль
            log.info("повторный вебхук для %s, пропущено", phone)
            return Result(True, "дубль вебхука", row_id=row_id, phone=phone)

        body = text if len(text) <= TG_TEXT_LIMIT else text[:TG_TEXT_LIMIT] + "\n… обрезано"
        message_for_tg = f"📩 {phone}\n{body}"

        for chat_id in self.settings.operators:
            try:
                tg_id = await self.notifier.send(chat_id, message_for_tg)
            except Exception as exc:  # noqa: BLE001
                log.error("не отправил уведомление в чат %s: %s", chat_id, exc)
                continue
            await self.db.map_tg(chat_id, tg_id, row_id)
            await self.db.set_active_thread(chat_id, phone)

        return Result(True, f"принято от {phone}", row_id=row_id, phone=phone)

    # -------------------------------------------------------------- ответ

    async def reply(
        self,
        chat_id: int,
        text: str | None,
        author_id: int | None,
        tg_message_id: int | None = None,
    ) -> Result:
        text = (text or "").strip()
        if not text:
            return Result(False, "пустой ответ")

        phone: str | None = None
        source_row: int | None = None
        if tg_message_id is not None:
            origin = await self.db.resolve_tg(chat_id, tg_message_id)
            if origin is not None:
                phone = str(origin["phone"])
                source_row = int(origin["id"])

        if phone is None:
            phone = await self.db.get_active_thread(chat_id)
            if phone is None:
                return Result(
                    False,
                    "Не понял, кому отвечать. Ответьте свайпом на сообщение с SMS "
                    "или выберите диалог командой /open +7XXXXXXXXXX",
                )

        if await self.db.is_banned(phone):
            return Result(False, f"{phone} в бане — отправка запрещена", phone=phone)

        if not self.peer_allowed(phone):
            return Result(
                False,
                f"{phone} не в белом списке ALLOWED_PEERS — отправка запрещена",
                phone=phone,
            )

        if len(text) > self.settings.max_reply_len:
            return Result(
                False,
                f"слишком длинно: {len(text)} символов, лимит {self.settings.max_reply_len}",
                phone=phone,
            )

        limited = await self._rate_limit()
        if limited:
            return Result(False, limited, phone=phone)

        try:
            gateway_id = await self.gateway.send(phone, text)
        except GatewayError as exc:
            log.error("шлюз не отправил на %s: %s", phone, exc)
            row_id = await self.db.add_outbound(
                phone, text, author_id, status="failed", parts=_parts(text)
            )
            return Result(False, f"❌ не отправлено на {phone}: {exc}", row_id=row_id, phone=phone)

        row_id = await self.db.add_outbound(
            phone,
            text,
            author_id,
            gateway_id=gateway_id,
            status="sent" if getattr(self.gateway, "acks_synchronously", False) else "pending",
            parts=_parts(text),
        )
        origin = f"строка #{source_row}" if source_row else "активный диалог (без Reply)"
        if gateway_id:
            log.info("отправлено на %s, id в шлюзе %s, источник: %s", phone, gateway_id, origin)
        else:
            # TermuxDirectGateway id не возвращает: termux-sms-send его не даёт,
            # и это нормально — отчётов о доставке в этом режиме всё равно нет.
            log.info("отправлено на %s, записано строкой #%s, источник: %s", phone, row_id, origin)
        return Result(True, f"→ {phone}\n{text}", row_id=row_id, phone=phone)

    async def _rate_limit(self) -> str | None:
        minute = await self.db.count_outbound(60)
        if minute >= self.settings.max_out_per_minute:
            return f"лимит исходящих: {minute}/{self.settings.max_out_per_minute} в минуту"
        day = await self.db.count_outbound(86_400)
        if day >= self.settings.max_out_per_day:
            return f"лимит исходящих: {day}/{self.settings.max_out_per_day} в сутки"
        return None

    async def map_confirmation(self, chat_id: int, tg_message_id: int, row_id: int) -> None:
        await self.db.map_tg(chat_id, tg_message_id, row_id)

    # ------------------------------------------------------ очередь Termux

    async def outbox_next(self, wait: float = 20.0) -> dict[str, Any] | None:
        """Долгий опрос: телефон ждёт задание, мы отдаём сразу как появилось."""
        deadline = time.monotonic() + max(wait, 0.0)
        while True:
            job = await self.db.outbox_take()
            if job is not None:
                return job
            if time.monotonic() >= deadline:
                return None
            await asyncio.sleep(0.3)

    async def ack_outbox(self, out_id: int, status: str, error: str | None = None) -> None:
        await self.db.outbox_ack(out_id, status, error)
        notify = getattr(self.gateway, "notify", None)
        if notify is not None:
            await notify(out_id)
        if status == "failed":
            await self.db.apply_status(f"termux-{out_id}", "failed")

    # ------------------------------------------------------------ статусы

    async def _status(self, event: str, payload: dict[str, Any]) -> Result:
        gateway_id = payload.get("messageId")
        if not gateway_id:
            return Result(False, "статус без messageId")

        status = {
            "sms:sent": "sent",
            "sms:delivered": "delivered",
            "sms:failed": "failed",
            "sms:cancelled": "cancelled",
        }[event]

        touched = await self.db.apply_status(
            str(gateway_id), status, parts=payload.get("partsCount")
        )
        if not touched:
            return Result(True, f"статус {status} для неизвестного сообщения")

        if status in {"delivered", "failed", "cancelled"}:
            await self._refresh_tg(touched)

        reason = payload.get("reason")
        return Result(True, f"{status}{f': {reason}' if reason else ''}")

    async def _refresh_tg(self, row_ids: list[int]) -> None:
        for row_id in row_ids:
            row = await self.db.get_message(row_id)
            if row is None:
                continue
            text = format_outbound(row)
            for chat_id, tg_message_id in await self.db.tg_targets(row_id):
                await self.notifier.edit(chat_id, tg_message_id, text)

    # ------------------------------------------------------------ команды

    async def open_thread(self, chat_id: int, raw_phone: str) -> Result:
        phone = normalize_phone(raw_phone, self.settings.country_code)
        if phone is None:
            return Result(False, "не разобрал номер")
        await self.db.set_active_thread(chat_id, phone)
        return Result(True, f"активный диалог: {phone}", phone=phone)

    async def list_threads(self, limit: int = 10) -> str:
        rows = await self.db.recent_threads(limit)
        if not rows:
            return "Пока ни одного сообщения."
        lines = [f"{r['phone']} — сообщений {r['total']}" for r in rows]
        return "Последние диалоги:\n" + "\n".join(lines)

    async def ban(self, raw_phone: str) -> Result:
        phone = normalize_phone(raw_phone, self.settings.country_code)
        if phone is None:
            return Result(False, "не разобрал номер")
        await self.db.ban(phone, "команда оператора")
        return Result(True, f"{phone} забанен: входящие пропускаются, ответы запрещены", phone=phone)

    async def unban(self, raw_phone: str) -> Result:
        phone = normalize_phone(raw_phone, self.settings.country_code)
        if phone is None:
            return Result(False, "не разобрал номер")
        await self.db.unban(phone)
        return Result(True, f"{phone} разбанен", phone=phone)


def _parts(text: str) -> int:
    """Оценка числа сегментов: UCS-2 70 символов, GSM-7 160."""
    if not text:
        return 1
    gsm7 = all(ord(ch) < 128 for ch in text)
    if gsm7:
        return 1 if len(text) <= 160 else -(-len(text) // 153)
    return 1 if len(text) <= 70 else -(-len(text) // 67)


def format_outbound(row: dict[str, Any]) -> str:
    marks = {
        "pending": "🕓 в очереди",
        "sent": "📤 отправлено",
        "delivered": "✅ доставлено",
        "partially_delivered": "🕓 доставлено частями",
        "failed": "❌ не доставлено",
        "cancelled": "🚫 отменено",
    }
    mark = marks.get(str(row["status"]), str(row["status"]))
    return f"→ {row['phone']}\n{row['text']}\n{mark}"
