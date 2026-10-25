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
    from .gateway.termux import TermuxGateway

    db = Database(settings.db_path)
    await db.connect()
    # В демо шлюз либо заглушка, либо настоящая очередь Termux — чтобы можно было
    # проверить протокол агента, не имея телефона под рукой.
    gateway = TermuxGateway(db, timeout=settings.ack_timeout) if settings.mode == "termux" else FakeGateway()
    service = Service(db, gateway, FakeNotifier(), settings)
    log.info("ДЕМО: SMS и телеграм подменены консолью, телефон не нужен (режим %s)", settings.mode)
    log.info("вебхук слушает http://%s:%s/hook/smsgate", settings.host, settings.port)
    if settings.mode == "termux":
        log.info("агент: X-Agent-Token=%s, POST /hook/termux, GET /outbox/next", settings.agent_secret)
    else:
        log.info("проверить вручную: python -m tools.simulate '+79161234567' 'привет'")
    try:
        await _serve(service, settings)
    finally:
        await db.close()


async def run_real(settings: Settings) -> None:
    from aiogram import Bot

    from .bot import build_dispatcher
    from .gateway.termux import TermuxGateway

    db = Database(settings.db_path)
    await db.connect()

    if settings.mode == "termux":
        gateway = TermuxGateway(db, timeout=settings.ack_timeout)
    else:
        gateway = SmsGateGateway(
            send_url=settings.send_url,
            username=settings.gateway_user,
            password=settings.gateway_password,
        )
    bot = Bot(token=settings.bot_token)
    notifier = TelegramNotifier(bot)
    service = Service(db, gateway, notifier, settings)
    dp = build_dispatcher(service, settings)

    log.info("режим: %s, вебхук слушает http://%s:%s", settings.mode, settings.host, settings.port)
    log.info("операторы: %s", ", ".join(str(x) for x in settings.operators))
    if settings.allowed_peers:
        log.info("белый список номеров: %s", ", ".join(settings.allowed_peers))
    else:
        log.warning("ALLOWED_PEERS пуст: принимаются SMS с любых номеров")

    sweeper = asyncio.create_task(_sweep_stale_outbox(db))
    try:
        await asyncio.gather(_serve(service, settings), dp.start_polling(bot))
    finally:
        sweeper.cancel()
        await bot.session.close()
        await gateway.aclose()
        await db.close()


async def _sweep_stale_outbox(db: Database) -> None:
    """Задания, которые телефон взял и пропал, возвращаем в очередь."""
    while True:
        await asyncio.sleep(60)
        try:
            returned = await db.outbox_return_stale(120)
            if returned:
                log.warning("вернул в очередь %s зависших заданий Termux", returned)
        except Exception as exc:  # noqa: BLE001
            log.error("ошибка чистки очереди: %s", exc)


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
        settings.agent_secret = settings.agent_secret or "demo-secret"
    else:
        settings.validate()

    try:
        asyncio.run(run_demo(settings) if args.demo else run_real(settings))
    except KeyboardInterrupt:
        log.info("остановлено")
    return 0


if __name__ == "__main__":
    sys.exit(main())
