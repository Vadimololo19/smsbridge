"""Минимальный клиент Telegram Bot API на стандартной библиотеке.

Зачем свой: aiogram тянет aiohttp с C-расширениями, а на Android (Termux)
pip пытается собрать его из исходников через clang. Для long polling хватает
urllib, зато режим «всё на телефоне» не требует ни одной установки из pip.
"""

from __future__ import annotations

import asyncio
import json
import logging
import urllib.error
import urllib.request

log = logging.getLogger(__name__)


class TelegramError(RuntimeError):
    pass


class TgClient:
    """send/edit совпадают с интерфейсом Notifier, поэтому годится и туда."""

    def __init__(self, token: str, read_timeout: float = 70.0) -> None:
        if not token:
            raise TelegramError("TELEGRAM_BOT_TOKEN пуст")
        self.base = f"https://api.telegram.org/bot{token}"
        self.read_timeout = read_timeout

    async def call(self, method: str, params: dict | None = None, timeout: float | None = None):
        return await asyncio.to_thread(
            self._call_sync, method, params or {}, timeout or self.read_timeout
        )

    def _call_sync(self, method: str, params: dict, timeout: float):
        data = json.dumps(params, ensure_ascii=False).encode()
        request = urllib.request.Request(
            f"{self.base}/{method}",
            data=data,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as resp:
                payload = json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode(errors="replace")
            raise TelegramError(f"{method}: HTTP {exc.code} {body[:300]}") from None
        except (urllib.error.URLError, OSError) as exc:
            # OSError покрывает ssl.SSLError, ConnectionResetError и
            # http.client.RemoteDisconnected: они приходят из getresponse()
            # мимо URLError и раньше роняли весь процесс вместо повтора.
            raise TelegramError(f"{method}: сеть недоступна ({exc})") from None
        except ValueError:
            raise TelegramError(f"{method}: ответ не JSON") from None

        if not payload.get("ok"):
            raise TelegramError(
                f"{method}: {payload.get('error_code')} {payload.get('description')}"
            )
        return payload.get("result")

    # ------------------------------------------------------------ методы

    async def me(self) -> dict:
        return await self.call("getMe", timeout=20)

    async def send(self, chat_id: int, text: str) -> int:
        message = await self.call("sendMessage", {"chat_id": chat_id, "text": text})
        return int(message["message_id"])

    async def edit(self, chat_id: int, message_id: int, text: str) -> None:
        try:
            await self.call(
                "editMessageText",
                {"chat_id": chat_id, "message_id": message_id, "text": text},
                timeout=20,
            )
        except TelegramError as exc:
            log.warning("не обновил сообщение %s: %s", message_id, exc)

    async def updates(self, offset: int | None = None, timeout: float = 25.0) -> list[dict]:
        params: dict = {"timeout": int(timeout), "allowed_updates": ["message"]}
        if offset is not None:
            params["offset"] = offset
        result = await self.call("getUpdates", params, timeout=timeout + 15)
        return [item for item in (result or []) if isinstance(item, dict)]
