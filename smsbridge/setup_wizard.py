"""Интерактивная настройка: спрашиваем только то, что нельзя придумать.

Три вопроса — токен бота, чей телеграм-id принимает сообщения, номер для
переписки. Остальное (режим, секреты, пути, автозапуск) решается само.
"""

from __future__ import annotations

import asyncio
import os
import re
import secrets
import shutil
import stat
import sys
from pathlib import Path

from .config import Settings
from .phone import normalize_phone
from .tg import TelegramError, TgClient

TOKEN_RE = re.compile(r"^\d{6,}:[A-Za-z0-9_-]{30,}$")
PROJECT_DIR = Path(__file__).resolve().parent.parent


def detect_termux() -> bool:
    return "com.termux" in os.environ.get("PREFIX", "") or Path("/data/data/com.termux/files/usr").exists()


def phone_api_ready() -> bool:
    return bool(shutil.which("termux-sms-list") and shutil.which("termux-sms-send"))


def _ask(prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    answer = input(f"{prompt}{suffix}: ").strip()
    return answer or default


def _ask_token() -> str:
    while True:
        token = input("Токен бота от @BotFather: ").strip()
        if TOKEN_RE.match(token):
            return token
        print("  не похоже на токен: ожидается вида 123456789:AA... (не короче 30 символов)")


def _ask_operator() -> int:
    while True:
        raw = input("Твой telegram id (узнать у @userinfobot): ").strip()
        if raw.lstrip("-").isdigit():
            return int(raw)
        print("  нужен числовой id, например 111111111")


def _ask_peers(country_code: int) -> tuple[str, ...]:
    while True:
        raw = input("Номер для переписки (с которого принимаем и на который отвечаем): ").strip()
        phones = [
            phone
            for phone in (normalize_phone(part, country_code) for part in raw.replace(";", ",").split(","))
            if phone
        ]
        if phones:
            return tuple(dict.fromkeys(phones))
        print("  не разобрал номер, попробуй в виде +79161234567")


def _ask_mode(termux: bool, api: bool) -> str:
    if termux and api:
        print("\nТелефон определён: Termux с termux-api на месте — всё будет работать здесь.")
        return "local"
    print("\nГде будут SMS?")
    print("  1) телефон с приложением sms-gate.app (эта машина — сервер)")
    print("  2) Termux-агент на телефоне (эта машина — сервер)")
    print("  3) всё на телефоне (запусти этот же мастер в Termux)")
    choice = _ask("Выбор", "1")
    return {"1": "smsgate", "2": "termux", "3": "local"}.get(choice.strip()[:1], "smsgate")


async def _send_test(token: str, operator_id: int) -> str:
    client = TgClient(token)
    me = await client.me()
    await client.send(
        operator_id,
        "✅ Мост настроен.\n"
        f"Бот: @{me.get('username')}\n"
        "Дальше: пришли SMS на свой номер — она появится здесь.",
    )
    return str(me.get("username") or "")


def _write_env(path: Path, values: dict[str, str]) -> Path | None:
    backup = None
    if path.exists():
        backup = path.with_suffix(".env.bak")
        backup.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    lines = [
        "# Сгенерировано мастером настройки SmsBridge",
        f"TELEGRAM_BOT_TOKEN={values['token']}",
        f"TELEGRAM_OPERATOR_IDS={values['operators']}",
        "",
        f"BRIDGE_MODE={values['mode']}",
        f"ALLOWED_PEERS={values['peers']}",
        "",
        f"AGENT_SECRET={values['secret']}",
        f"SMSGATE_SIGNING_KEY={values['secret']}",
        f"SMSGATE_SEND_URL={values['send_url']}",
        "SMSGATE_USERNAME=",
        "SMSGATE_PASSWORD=",
        "",
        f"DB_PATH={values['db_path']}",
        "WEBHOOK_HOST=0.0.0.0",
        "WEBHOOK_PORT=8081",
        "OUTBOX_ACK_TIMEOUT=20",
        "OUTBOX_WAIT=25",
        "MAX_OUT_PER_MINUTE=10",
        "MAX_OUT_PER_DAY=300",
        "MAX_REPLY_LEN=1000",
        "DEFAULT_COUNTRY_CODE=7",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
    path.chmod(stat.S_IRUSR | stat.S_IWUSR)
    return backup


def _write_boot_script() -> Path:
    boot_dir = Path.home() / ".termux" / "boot"
    boot_dir.mkdir(parents=True, exist_ok=True)
    script = boot_dir / "start-smsbridge.sh"
    log_path = Path.home() / "smsbridge.log"
    script.write_text(
        "#!/data/data/com.termux/files/usr/bin/sh\n"
        "termux-wake-lock\n"
        f"cd {PROJECT_DIR} || exit 1\n"
        "while true; do\n"
        f"    {sys.executable} -m smsbridge --local >> {log_path} 2>&1\n"
        f'    echo "$(date) агент завершился, перезапуск через 10 с" >> {log_path}\n'
        "    sleep 10\n"
        "done\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


async def run_setup() -> int:
    print("Настройка SmsBridge. Нужны три вещи: токен бота, твой telegram id и номер.")
    print("Остальное сделаю сам.\n")

    termux = detect_termux()
    api = phone_api_ready()
    print(f"Среда: {'Termux на телефоне' if termux else 'компьютер'}, "
          f"termux-api: {'есть' if api else 'нет'}")

    token = _ask_token()
    operator_id = _ask_operator()
    mode = _ask_mode(termux, api)
    country_code = 7
    peers = _ask_peers(country_code)

    print("\nПроверяю бота и отправляю тестовое сообщение...")
    try:
        username = await _send_test(token, operator_id)
    except TelegramError as exc:
        print(f"\nНе вышло: {exc}")
        print("Частые причины: опечатка в токене; бот ещё не открыт — зайди в него")
        print("и нажми /start; id оператора не тот.")
        return 1
    print(f"  ок, бот @{username}, сообщение у тебя в телеграме")

    secret = secrets.token_hex(32)
    env_path = PROJECT_DIR / ".env"
    backup = _write_env(
        env_path,
        {
            "token": token,
            "operators": str(operator_id),
            "mode": mode,
            "peers": ",".join(peers),
            "secret": secret,
            "send_url": "http://127.0.0.1:8080/message",
            "db_path": "data/bridge.db",
        },
    )
    print(f"\nЗаписал {env_path}" + (f" (старый сохранён в {backup})" if backup else ""))

    if mode == "local":
        script = _write_boot_script()
        print(f"Автозапуск после перезагрузки: {script}")
        print("Один раз открой приложение Termux:Boot, иначе Android его не зарегистрирует.")
        print("\nЗапуск:  python -m smsbridge --local")
    else:
        print("\nЗапуск:  python -m smsbridge")

    print("\nДальше:")
    print("  1) python -m smsbridge --doctor   — проверка всех звеньев")
    if mode == "smsgate":
        print("  2) в приложении sms-gate.app: логин/пароль → в .env,")
        print("     Settings → Webhooks → Signing Key = AGENT_SECRET из .env,")
        print("     затем tools/register_webhooks.sh с публичным HTTPS-адресом")
    if mode == "termux":
        print("  2) на телефоне: python termux_agent.py, секрет = AGENT_SECRET из .env")
    if mode == "local":
        print("  2) проверь, что Termux:API имеет разрешения SMS и Телефон")
    return 0
