"""Прямая работа с SMS через Termux:API — без HTTP и без очередей.

Всё выполняется на самом телефоне: `termux-sms-list` читает входящие,
`termux-sms-send` отправляет ответ. Никакого сервера рядом не нужно.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging

log = logging.getLogger(__name__)

# Termux:API отвечает за секунды. Минута ожидания означает, что приложение
# усыплено или убито, и ждать дальше бессмысленно — только блокировать цикл.
LIST_TIMEOUT = 20.0
SEND_TIMEOUT = 45.0
_API_HINT = (
    "приложение Termux:API не ответило: открой его на телефоне, проверь разрешения "
    "SMS и Телефон, сними ограничения батареи (Настройки → Приложения → Termux:API)"
)


class PhoneIOError(RuntimeError):
    """Команда termux-api не сработала."""


async def _run(args: list[str], stdin_text: str | None = None, timeout: float = SEND_TIMEOUT) -> tuple[int, str, str]:
    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.PIPE if stdin_text is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError as exc:
        raise PhoneIOError(
            f"команда {args[0]} не найдена: нужен `pkg install termux-api` "
            "и приложение Termux:API"
        ) from exc

    try:
        out, err = await asyncio.wait_for(
            proc.communicate(stdin_text.encode() if stdin_text is not None else None),
            timeout=timeout,
        )
    except asyncio.TimeoutError:
        proc.kill()
        raise PhoneIOError(
            f"{args[0]}: не ответил за {timeout:g} с — {_API_HINT}"
        ) from None

    return proc.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace")


async def list_sms(limit: int = 25, kind: str = "inbox") -> list[dict]:
    code, out, err = await _run(["termux-sms-list", "-l", str(limit), "-t", kind], timeout=LIST_TIMEOUT)
    if code != 0:
        raise PhoneIOError(f"termux-sms-list: код {code} {err.strip()[:200]}")
    try:
        data = json.loads(out or "[]")
    except ValueError as exc:
        raise PhoneIOError(f"termux-sms-list выдал не JSON: {out[:120]!r}") from exc
    if not isinstance(data, list):
        raise PhoneIOError("termux-sms-list вернул не список")
    return [item for item in data if isinstance(item, dict)]


async def send_sms(phone: str, text: str, sim_slot: str = "") -> None:
    args = ["termux-sms-send", "-n", phone]
    if sim_slot:
        # Индекс слота SIM с нуля. Без него уходит с карты по умолчанию,
        # а на двухкарточном телефоне это может быть не та.
        args += ["-s", sim_slot]
    code, out, err = await _run(args, stdin_text=text, timeout=SEND_TIMEOUT)
    if code != 0:
        reason = (err or out or f"код {code}").strip()[:300]
        raise PhoneIOError(f"termux-sms-send: {reason}")


def message_key(date: int, sender: str, body: str) -> str:
    """Тот же ключ дедупликации, что у агента: переживает перезапуски."""
    return hashlib.sha1(f"{date}|{sender}|{body}".encode()).hexdigest()


def extract_sms(item: dict) -> tuple[str, str, int]:
    """Достать (номер, текст, дата_ms) из записи termux-sms-list.

    Ключи адреса: `SmsInboxAPI` пишет и `address`, и `number` с одним значением.
    """
    sender = str(item.get("address") or item.get("number") or "")
    body = str(item.get("body") or "")
    try:
        date = int(item.get("date") or 0)
    except (TypeError, ValueError):
        date = 0
    return sender, body, date
