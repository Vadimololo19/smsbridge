"""Проверка подписи вебхука sms-gate.app.

По документации: X-Signature = hex(HMAC-SHA256(raw_body + X-Timestamp)),
X-Timestamp — unix-время в секундах. Сырое тело, до разбора JSON.
Проверка свежести отсекает повтор уже подсмотренного запроса.
"""

from __future__ import annotations

import hashlib
import hmac
import time

MAX_SKEW_SECONDS = 300


def expected_signature(raw_body: bytes, timestamp: str, key: str) -> str:
    message = raw_body + timestamp.encode()
    return hmac.new(key.encode(), message, hashlib.sha256).hexdigest()


def verify(
    raw_body: bytes,
    timestamp: str | None,
    signature: str | None,
    key: str,
    *,
    tolerance: int = MAX_SKEW_SECONDS,
    now: float | None = None,
) -> tuple[bool, str]:
    if not key:
        return False, "signing key не задан"
    if not timestamp or not signature:
        return False, "нет заголовков X-Signature / X-Timestamp"
    try:
        ts = int(timestamp)
    except ValueError:
        return False, "X-Timestamp не число"

    current = time.time() if now is None else now
    if abs(current - ts) > tolerance:
        return False, f"X-Timestamp вне окна ±{tolerance} с"

    if not hmac.compare_digest(expected_signature(raw_body, timestamp, key), signature.strip().lower()):
        return False, "подпись не совпала"
    return True, ""
