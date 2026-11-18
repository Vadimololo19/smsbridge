"""Клиент Telegram на stdlib: проверяем запросы без сети."""

from __future__ import annotations

import http.client
import json
import ssl
import urllib.error

import pytest

from smsbridge.tg import TelegramError, TgClient

TOKEN = "123456789:" + "A" * 35


class FakeResponse:
    def __init__(self, payload: dict) -> None:
        self._body = json.dumps(payload).encode()

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args) -> bool:
        return False


async def test_send_returns_message_id(monkeypatch):
    seen: dict = {}

    def fake_urlopen(request, timeout=None):  # noqa: ANN001
        seen["url"] = request.full_url
        seen["body"] = json.loads(request.data)
        return FakeResponse({"ok": True, "result": {"message_id": 77}})

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    message_id = await TgClient(TOKEN).send(111, "привет")

    assert message_id == 77
    assert seen["url"] == f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    assert seen["body"] == {"chat_id": 111, "text": "привет"}


async def test_get_updates_passes_offset(monkeypatch):
    seen: dict = {}

    def fake_urlopen(request, timeout=None):  # noqa: ANN001
        seen["body"] = json.loads(request.data)
        seen["timeout"] = timeout
        return FakeResponse({"ok": True, "result": [{"update_id": 5, "message": {}}]})

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    updates = await TgClient(TOKEN).updates(offset=4, timeout=25)

    assert updates == [{"update_id": 5, "message": {}}]
    assert seen["body"]["offset"] == 4
    assert seen["body"]["timeout"] == 25
    assert seen["timeout"] >= 25  # читаем дольше, чем ждёт сервер


async def test_api_error_becomes_exception(monkeypatch):
    def fake_urlopen(request, timeout=None):  # noqa: ANN001
        return FakeResponse({"ok": False, "error_code": 403, "description": "bot was blocked"})

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    with pytest.raises(TelegramError) as exc:
        await TgClient(TOKEN).send(111, "текст")

    assert "403" in str(exc.value)


async def test_http_error_becomes_exception(monkeypatch):
    def fake_urlopen(request, timeout=None):  # noqa: ANN001
        raise urllib.error.HTTPError(
            request.full_url, 401, "Unauthorized", {}, __import__("io").BytesIO(b'{"ok":false}')
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    with pytest.raises(TelegramError):
        await TgClient(TOKEN).me()


async def test_empty_token_is_rejected():
    with pytest.raises(TelegramError):
        TgClient("")


async def test_edit_swallows_errors(monkeypatch):
    def fake_urlopen(request, timeout=None):  # noqa: ANN001
        raise urllib.error.URLError("нет сети")

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    # правка статуса не должна ронять обработку
    await TgClient(TOKEN).edit(111, 5, "текст")


@pytest.mark.parametrize(
    "error",
    [
        ssl.SSLError(1, "[SSL: RECORD_LAYER_FAILURE] record layer failure"),
        ssl.SSLError(1, "[SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred"),
        http.client.RemoteDisconnected("Remote end closed connection without response"),
        ConnectionResetError(104, "Connection reset by peer"),
        TimeoutError("timed out"),
    ],
)
async def test_transient_network_errors_become_telegram_error(monkeypatch, error):
    """Обрыв TLS на чтении ответа не должен убивать процесс.

    На проде это выглядело так: ssl.SSLError вылетал из getresponse() мимо
    URLError, polling_loop его не ловил, процесс падал с трейсбеком и
    перезапускался только через boot-скрипт, теряя входящие SMS.
    """

    def fake_urlopen(request, timeout=None):  # noqa: ANN001
        raise error

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    with pytest.raises(TelegramError):
        await TgClient(TOKEN).updates()
