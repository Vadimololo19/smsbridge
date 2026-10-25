"""HTTP-приём: вебхуки sms-gate.app либо обмен с Termux-агентом."""

from __future__ import annotations

import hmac
import json
import logging
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response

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

        body = _parse_json(raw)
        result = await service.handle_webhook(body)
        return JSONResponse({"ok": result.ok, "detail": result.detail})

    # ------------------------------------------------------- режим Termux

    if settings.mode == "termux":

        def check_agent(request: Request) -> None:
            token = request.headers.get("x-agent-token", "")
            if not settings.agent_secret or not hmac.compare_digest(token, settings.agent_secret):
                raise HTTPException(status_code=401, detail="неверный X-Agent-Token")

        @app.post("/hook/termux")
        async def termux_hook(request: Request) -> JSONResponse:
            """Входящая SMS от агента на телефоне. Подпись та же HMAC-схема."""
            raw = await request.body()
            ok, why = verify(
                raw,
                request.headers.get("x-timestamp"),
                request.headers.get("x-signature"),
                settings.agent_secret,
            )
            if not ok:
                log.warning("SMS от агента отвергнута: %s", why)
                raise HTTPException(status_code=401, detail=f"bad signature: {why}")

            body = _parse_json(raw)
            result = await service.handle_incoming_sms(
                body.get("sender"), body.get("text"), body.get("messageId")
            )
            return JSONResponse({"ok": result.ok, "detail": result.detail})

        @app.get("/outbox/next")
        async def outbox_next(request: Request, wait: float = 20.0) -> Response:
            """Долгий опрос: держим соединение, пока не появится ответ для отправки."""
            check_agent(request)
            job = await service.outbox_next(min(max(wait, 0.0), settings.outbox_wait))
            if job is None:
                return Response(status_code=204)
            return JSONResponse({"id": job["id"], "phone": job["phone"], "text": job["text"]})

        @app.post("/outbox/{out_id}/ack")
        async def outbox_ack(out_id: int, request: Request) -> dict[str, Any]:
            check_agent(request)
            body = _parse_json(await request.body())
            status = str(body.get("status", ""))
            if status not in {"sent", "failed"}:
                raise HTTPException(status_code=400, detail="status: sent или failed")
            await service.ack_outbox(out_id, status, body.get("error"))
            return {"ok": True}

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


def _parse_json(raw: bytes) -> dict[str, Any]:
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        raise HTTPException(status_code=400, detail="не JSON") from None
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="ожидался объект")
    return body
