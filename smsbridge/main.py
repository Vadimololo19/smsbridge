"""Точка входа.

    python -m smsbridge --setup      мастер настройки (3 вопроса, остальное само)
    python -m smsbridge --doctor     проверка всех звеньев
    python -m smsbridge --local      всё на телефоне: бот + SMS в одном процессе
    python -m smsbridge              сервер: sms-gate.app или Termux-агент
    python -m smsbridge --demo       без телефона и телеграма, в консоль
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

from .config import Settings, load_env_file
from .db import Database
from .gateway.fake import FakeGateway
from .notifier import FakeNotifier
from .service import Service

log = logging.getLogger("smsbridge")

PROJECT_DIR = Path(__file__).resolve().parent.parent


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


async def _serve(service: Service, settings: Settings) -> None:
    """HTTP-часть: нужна только серверным режимам, на телефоне не ставится."""
    import uvicorn

    from .api import create_app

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
    gateway = (
        TermuxGateway(db, timeout=settings.ack_timeout)
        if settings.mode == "termux"
        else FakeGateway()
    )
    service = Service(db, gateway, FakeNotifier(), settings)
    log.info("ДЕМО: SMS и телеграм подменены консолью (режим %s)", settings.mode)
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
    from .notifier import TelegramNotifier

    db = Database(settings.db_path)
    await db.connect()

    if settings.mode == "termux":
        from .gateway.termux import TermuxGateway

        gateway = TermuxGateway(db, timeout=settings.ack_timeout)
    else:
        from .gateway.smsgate_app import SmsGateGateway

        gateway = SmsGateGateway(
            send_url=settings.send_url,
            username=settings.gateway_user,
            password=settings.gateway_password,
        )

    bot = Bot(token=settings.bot_token)
    service = Service(db, gateway, TelegramNotifier(bot), settings)
    dp = build_dispatcher(service, settings)

    log.info("режим: %s, вебхук слушает http://%s:%s", settings.mode, settings.host, settings.port)
    log.info("операторы: %s", ", ".join(str(x) for x in settings.operators))
    if settings.allowed_peers:
        log.info("белый список номеров: %s", ", ".join(settings.allowed_peers))
    else:
        log.warning("ALLOWED_PEERS пуст: принимаются SMS с любых номеров")

    sweeper = asyncio.create_task(_sweep_stale_outbox(db)) if settings.mode == "termux" else None
    try:
        await asyncio.gather(_serve(service, settings), dp.start_polling(bot))
    finally:
        if sweeper is not None:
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
    load_env_file(PROJECT_DIR / ".env")

    parser = argparse.ArgumentParser(description="SMS <-> Telegram мост")
    parser.add_argument("--setup", action="store_true", help="мастер настройки")
    parser.add_argument("--doctor", action="store_true", help="проверка всех звеньев")
    parser.add_argument("--demo", action="store_true", help="без телефона и телеграма")
    parser.add_argument(
        "--local",
        action="store_true",
        help="всё на телефоне: бот + чтение и отправка SMS в одном процессе",
    )
    args = parser.parse_args()

    if args.setup:
        from .setup_wizard import run_setup

        return asyncio.run(run_setup())
    if args.doctor:
        from .doctor import run_doctor

        return asyncio.run(run_doctor())

    settings = Settings.from_env()
    if args.local:
        settings.mode = "local"
    if args.demo:
        settings.demo = True
        settings.allow_unsigned = True
        settings.db_path = (
            settings.db_path.replace(".db", "-demo.db") if settings.db_path else "data/demo.db"
        )
        settings.operators = settings.operators or (1,)
        settings.agent_secret = settings.agent_secret or "demo-secret"
    elif not settings.bot_token and not (PROJECT_DIR / ".env").exists():
        print("Конфига нет. Запусти мастер:  python -m smsbridge --setup")
        return 1
    else:
        settings.validate()

    if settings.mode == "local" and not args.demo:
        from .local import run_local

        runner = run_local(settings)
    else:
        runner = run_demo(settings) if args.demo else run_real(settings)

    try:
        asyncio.run(runner)
    except KeyboardInterrupt:
        log.info("остановлено")
    return 0


if __name__ == "__main__":
    sys.exit(main())
