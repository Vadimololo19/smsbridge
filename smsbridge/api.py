"""HTTP-приём вебхуков sms-gate.app."""

from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from .config import Settings
from .service import Service
from .signature import verify

log = logging.getLogger(__name__)


def create_app(service: Service, settings: Settings) -> FastAPI:
    app = FastAPI(title="SmsBridge", docs_url=None, redoc_url=None)

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {"ok": True, "stats": await service.db.stats()}

    @app.post("/hook/smsgate")
    async def smsgate_hook(request: Request) -> JSONResponse:
        raw = await request.body()

        if settings.signing_key:
            ok, why = verify(
                raw,
                request.headers.get("x-timestamp"),
                request.headers.get("x-signature"),
                settings.signing_key,
            )
            if not ok:
                log.warning("вебхук отвергнут: %s", why)
                raise HTTPException(status_code=401, detail=f"bad signature: {why}")
        elif not settings.allow_unsigned:
            raise HTTPException(status_code=401, detail="подпись обязательна")

        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            raise HTTPException(status_code=400, detail="не JSON") from None
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="ожидался объект")

        result = await service.handle_webhook(body)
        return JSONResponse({"ok": result.ok, "detail": result.detail})

    if settings.demo:
        # Только для демо: изображает ответ оператора из телеграма.
        # В боевом режиме этого маршрута нет вообще.
        @app.post("/demo/reply")
        async def demo_reply(payload: dict[str, Any]) -> dict[str, Any]:
            result = await service.reply(
                chat_id=int(payload.get("chat_id", 1)),
                text=payload.get("text", ""),
                author_id=int(payload.get("author_id", 1)),
                tg_message_id=payload.get("tg_message_id"),
            )
            return {"ok": result.ok, "detail": result.detail, "row_id": result.row_id}

    return app
