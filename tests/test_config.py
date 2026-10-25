from __future__ import annotations

import pytest

from smsbridge.config import DEFAULT_SEND_URL, Settings


def test_from_env_parses(monkeypatch):
    monkeypatch.setenv("TELEGRAM_OPERATOR_IDS", "1, 2;3")
    monkeypatch.setenv("SMSGATE_SEND_URL", "http://192.168.1.5:8080/message")
    monkeypatch.setenv("MAX_OUT_PER_MINUTE", "5")
    monkeypatch.setenv("ALLOW_UNSIGNED_WEBHOOKS", "true")

    settings = Settings.from_env()

    assert settings.operators == (1, 2, 3)
    assert settings.send_url == "http://192.168.1.5:8080/message"
    assert settings.max_out_per_minute == 5
    assert settings.allow_unsigned is True


def test_defaults_when_env_empty(monkeypatch):
    for name in ("SMSGATE_SEND_URL", "TELEGRAM_OPERATOR_IDS", "WEBHOOK_PORT"):
        monkeypatch.delenv(name, raising=False)

    settings = Settings.from_env()

    assert settings.send_url == DEFAULT_SEND_URL
    assert settings.operators == ()
    assert settings.port == 8081


def test_validate_rejects_empty_config():
    with pytest.raises(SystemExit) as exc:
        Settings().validate()

    message = str(exc.value)
    assert "TELEGRAM_BOT_TOKEN" in message
    assert "TELEGRAM_OPERATOR_IDS" in message
    assert "SMSGATE_SIGNING_KEY" in message


def test_validate_allows_unsigned_for_debug():
    Settings(bot_token="t", operators=(1,), allow_unsigned=True).validate()


def test_validate_passes_on_complete_config():
    Settings(bot_token="t", operators=(1,), signing_key="k").validate()


def test_termux_mode_requires_agent_secret():
    with pytest.raises(SystemExit) as exc:
        Settings(bot_token="t", operators=(1,), mode="termux").validate()

    assert "AGENT_SECRET" in str(exc.value)


def test_termux_mode_does_not_require_signing_key():
    Settings(bot_token="t", operators=(1,), mode="termux", agent_secret="s").validate()


def test_unknown_mode_is_rejected():
    with pytest.raises(SystemExit) as exc:
        Settings(bot_token="t", operators=(1,), mode="странный", signing_key="k").validate()

    assert "BRIDGE_MODE" in str(exc.value)


def test_allowed_peers_are_normalized(monkeypatch):
    monkeypatch.setenv("ALLOWED_PEERS", "89161234567, +7 900 111-22-33")

    settings = Settings.from_env()

    assert settings.allowed_peers == ("+79161234567", "+79001112233")
