"""Точка входа: FastAPI-вебхук и телеграм-бот в одном процессе.

    python -m smsbridge.main            # боевой режим, нужен .env
    python -m smsbridge.main --demo     # без телефона и телеграма: шлюз и бот в консоль
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

import uvicorn
from dotenv import load_dotenv

from .api import create_app
from .config import Settings
from .db import Database
from .gateway.fake import FakeGateway
from .gateway.smsgate_app import SmsGateGateway
from .notifier import FakeNotifier, TelegramNotifier
from .service import Service

log = logging.getLogger("smsbridge")


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


async def _serve(service: Service, settings: Settings) -> None:
    app = create_app(service, settings)
    server = uvicorn.Server(
        uvicorn.Config(app, host=settings.host, port=settings.port, log_level="info")
    )
    await server.serve()


async def run_demo(settings: Settings) -> None:
    db = Database(settings.db_path)
    await db.connect()
    service = Service(db, FakeGateway(), FakeNotifier(), settings)
    log.info("ДЕМО: SMS и телеграм подменены консолью, телефон не нужен")
    log.info("вебхук слушает http://%s:%s/hook/smsgate", settings.host, settings.port)
    log.info("проверить вручную: python -m tools.simulate '+79161234567' 'привет'")
    try:
        await _serve(service, settings)
    finally:
        await db.close()


async def run_real(settings: Settings) -> None:
    from aiogram import Bot

    from .bot import build_dispatcher

    db = Database(settings.db_path)
    await db.connect()

    gateway = SmsGateGateway(
        send_url=settings.send_url,
        username=settings.gateway_user,
        password=settings.gateway_password,
    )
    bot = Bot(token=settings.bot_token)
    notifier = TelegramNotifier(bot)
    service = Service(db, gateway, notifier, settings)
    dp = build_dispatcher(service, settings)

    log.info("вебхук слушает http://%s:%s/hook/smsgate", settings.host, settings.port)
    log.info("операторы: %s", ", ".join(str(x) for x in settings.operators))
    try:
        await asyncio.gather(_serve(service, settings), dp.start_polling(bot))
    finally:
        await bot.session.close()
        await gateway.aclose()
        await db.close()


def main() -> int:
    _setup_logging()
    load_dotenv()

    parser = argparse.ArgumentParser(description="SMS <-> Telegram мост")
    parser.add_argument("--demo", action="store_true", help="без телефона и телеграма")
    args = parser.parse_args()

    settings = Settings.from_env()
    if args.demo:
        settings.demo = True
        settings.allow_unsigned = True
        settings.db_path = settings.db_path.replace(".db", "-demo.db") if settings.db_path else "data/demo.db"
        settings.operators = settings.operators or (1,)
    else:
        settings.validate()

    try:
        asyncio.run(run_demo(settings) if args.demo else run_real(settings))
    except KeyboardInterrupt:
        log.info("остановлено")
    return 0


if __name__ == "__main__":
    sys.exit(main())
