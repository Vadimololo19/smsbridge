"""Тесты агента Termux: аргументы команд и разбор номеров.

Сам Android не нужен — проверяется то, что агент передаёт в termux-api.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import termux_agent  # noqa: E402


class _Completed:
    def __init__(self, returncode: int = 0, stderr: str = "", stdout: str = "") -> None:
        self.returncode = returncode
        self.stderr = stderr
        self.stdout = stdout


def test_send_without_slot(monkeypatch):
    termux_agent.SIM_SLOT = ""
    seen: list[list[str]] = []

    def fake_run(args, **kwargs):  # noqa: ANN001
        seen.append(args)
        return _Completed()

    monkeypatch.setattr(termux_agent.subprocess, "run", fake_run)

    ok, error = termux_agent.send_sms("+79161234567", "привет")

    assert ok and error == ""
    assert seen == [["termux-sms-send", "-n", "+79161234567"]]


def test_send_with_sim_slot(monkeypatch):
    termux_agent.SIM_SLOT = "1"
    seen: list[list[str]] = []

    def fake_run(args, **kwargs):  # noqa: ANN001
        seen.append(args)
        return _Completed()

    monkeypatch.setattr(termux_agent.subprocess, "run", fake_run)

    termux_agent.send_sms("+79161234567", "привет")

    assert seen == [["termux-sms-send", "-n", "+79161234567", "-s", "1"]]
    termux_agent.SIM_SLOT = ""


def test_send_failure_is_reported(monkeypatch):
    monkeypatch.setattr(
        termux_agent.subprocess,
        "run",
        lambda *a, **kw: _Completed(returncode=1, stderr="SmsManager: no service"),
    )

    ok, error = termux_agent.send_sms("+79161234567", "привет")

    assert not ok
    assert "no service" in error


def test_missing_binary_is_reported(monkeypatch):
    def boom(*args, **kwargs):  # noqa: ANN001
        raise FileNotFoundError("termux-sms-send")

    monkeypatch.setattr(termux_agent.subprocess, "run", boom)

    ok, error = termux_agent.send_sms("+79161234567", "привет")

    assert not ok
    assert "termux-sms-send" in error


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("+79161234567", "+79161234567"),
        ("89161234567", "+79161234567"),
        ("9161234567", "+79161234567"),
        ("+1 (415) 555-26-71", "+14155552671"),
        ("", ""),
    ],
)
def test_normalize_matches_server_rules(raw, expected):
    assert termux_agent.normalize(raw) == expected
