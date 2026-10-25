"""Мастер настройки: то, что можно проверить без телефона и без сети."""

from __future__ import annotations

import stat
import subprocess
import sys
from pathlib import Path

import pytest

from smsbridge import setup_wizard
from smsbridge.config import Settings, load_env_file

PROJECT = Path(__file__).resolve().parent.parent


def test_env_writer_roundtrip(tmp_path):
    env_path = tmp_path / ".env"
    setup_wizard._write_env(
        env_path,
        {
            "token": "123456789:" + "A" * 35,
            "operators": "111",
            "mode": "local",
            "peers": "+79161234567",
            "secret": "s3cret",
            "send_url": "http://127.0.0.1:8080/message",
            "db_path": "data/bridge.db",
        },
    )

    text = env_path.read_text(encoding="utf-8")
    assert "BRIDGE_MODE=local" in text
    assert "ALLOWED_PEERS=+79161234567" in text
    assert "AGENT_SECRET=s3cret" in text
    # файл с секретом не должен быть читаем всем
    assert env_path.stat().st_mode & stat.S_IRGRP == 0
    assert env_path.stat().st_mode & stat.S_IWOTH == 0


def test_env_writer_backs_up_old_file(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text("TELEGRAM_BOT_TOKEN=old\n", encoding="utf-8")

    backup = setup_wizard._write_env(
        env_path,
        {
            "token": "123456789:" + "A" * 35,
            "operators": "111",
            "mode": "local",
            "peers": "+79161234567",
            "secret": "new",
            "send_url": "",
            "db_path": "data/bridge.db",
        },
    )

    assert backup is not None and backup.exists()
    assert "old" in backup.read_text(encoding="utf-8")


def test_written_env_is_readable_by_settings(tmp_path, monkeypatch):
    env_path = tmp_path / ".env"
    setup_wizard._write_env(
        env_path,
        {
            "token": "123456789:" + "A" * 35,
            "operators": "111,222",
            "mode": "local",
            "peers": "89161234567",
            "secret": "s3cret",
            "send_url": "http://127.0.0.1:8080/message",
            "db_path": "data/x.db",
        },
    )
    for name in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_OPERATOR_IDS", "BRIDGE_MODE", "ALLOWED_PEERS", "AGENT_SECRET"):
        monkeypatch.delenv(name, raising=False)

    assert load_env_file(env_path) is True
    settings = Settings.from_env()

    assert settings.mode == "local"
    assert settings.operators == (111, 222)
    assert settings.allowed_peers == ("+79161234567",)
    settings.validate()  # local не требует ключа подписи вебхука


def test_operator_input_validation(monkeypatch):
    answers = iter(["не число", "  42 "])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))

    assert setup_wizard._ask_operator() == 42


def test_peers_input_validation(monkeypatch):
    answers = iter(["мусор", "8 916 123-45-67"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))

    assert setup_wizard._ask_peers(7) == ("+79161234567",)


def test_token_validation(monkeypatch):
    answers = iter(["короткий", "123456789:" + "A" * 35])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))

    assert setup_wizard._ask_token().startswith("123456789:")


def test_mode_is_local_on_termux_with_api(monkeypatch):
    assert setup_wizard._ask_mode(termux=True, api=True) == "local"


def test_mode_defaults_to_smsgate_on_computer(monkeypatch):
    monkeypatch.setattr("builtins.input", lambda prompt="": "")
    assert setup_wizard._ask_mode(termux=False, api=False) == "smsgate"


def test_boot_script_is_written_and_executable(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))

    script = setup_wizard._write_boot_script()

    assert script.exists()
    assert script.stat().st_mode & stat.S_IXUSR
    body = script.read_text(encoding="utf-8")
    assert "termux-wake-lock" in body
    assert "-m smsbridge --local" in body
    assert "while true" in body


def test_local_mode_needs_no_pip_packages():
    """Режим «всё на телефоне» не должен тянуть uvicorn/httpx/aiogram.

    Это не стилистика: на Android aiogram тянет aiohttp, который pip пытается
    собрать через clang, и установка превращается в мучение.
    """
    code = (
        "import smsbridge.main, smsbridge.local, smsbridge.phone_io, smsbridge.tg, sys;"
        "print(','.join(m for m in ('uvicorn','fastapi','httpx','aiogram','aiosqlite')"
        " if m in sys.modules))"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=str(PROJECT), capture_output=True, text=True, timeout=60
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "", f"лишние зависимости: {result.stdout.strip()}"
