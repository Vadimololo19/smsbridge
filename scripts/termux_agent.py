#!/data/data/com.termux/files/usr/bin/env python3
"""Агент для Termux: забирает входящие SMS с телефона и отправляет ответы.

Запуск на телефоне (Termux):
    pkg install python termux-api
    # плюс отдельное приложение Termux:API из F-Droid, иначе команд ниже не будет
    export SMSBRIDGE_SERVER=http://192.168.1.10:8081
    export SMSBRIDGE_SECRET='тот же AGENT_SECRET, что на сервере'
    export SMSBRIDGE_ALLOWED='+79161234567'   # локальный фильтр, можно несколько
    termux-wake-lock
    python termux_agent.py

Что делает:
  • раз в SMSBRIDGE_INBOX_EVERY секунд читает входящие (termux-sms-list)
    и отправляет новые на сервер, подписывая тело HMAC-SHA256;
  • параллельно держит долгий опрос /outbox/next: сервер отдаёт задание
    «отправь SMS», агент шлёт его через termux-sms-send и подтверждает.

Переменные:
  SMSBRIDGE_SERVER       адрес сервера, например http://192.168.1.10:8081
  SMSBRIDGE_SECRET       он же AGENT_SECRET на сервере
  SMSBRIDGE_ALLOWED      локальный белый список номеров через запятую
  SMSBRIDGE_INBOX_EVERY  период опроса входящих, секунды (по умолчанию 3)
  SMSBRIDGE_SIM_SLOT     индекс SIM для отправки, с 0 (по умолчанию — карта
                         по умолчанию; на двухкарточном телефоне лучше указать)

Ограничения, которые надо принять:
  • опрос, а не push: задержка до нескольких секунд, батарея расходуется;
  • без termux-wake-lock и с включённой оптимизацией батареи Android усыпит
    процесс — ответы будут уходить с задержкой в минуты;
  • отчёта о доставке нет: termux-sms-send возвращает только код выхода,
    поэтому статус «отправлено», но не «доставлено».
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

SERVER = os.environ.get("SMSBRIDGE_SERVER", "http://127.0.0.1:8081").rstrip("/")
SECRET = os.environ.get("SMSBRIDGE_SECRET", "")
ALLOWED = {s.strip() for s in os.environ.get("SMSBRIDGE_ALLOWED", "").split(",") if s.strip()}
INBOX_EVERY = float(os.environ.get("SMSBRIDGE_INBOX_EVERY", "3"))
SIM_SLOT = os.environ.get("SMSBRIDGE_SIM_SLOT", "").strip()
STATE_PATH = os.path.expanduser("~/.smsbridge_state.json")
SEEN_LIMIT = 300


# ------------------------------------------------------------------ утилиты


def log(*parts: object) -> None:
    print(time.strftime("%H:%M:%S"), *parts, flush=True)


def normalize(raw: str) -> str:
    digits = "".join(ch for ch in (raw or "") if ch.isdigit())
    if not digits:
        return ""
    if len(digits) == 11 and digits[0] in "78":
        return "+7" + digits[1:]
    if len(digits) == 10:
        return "+7" + digits
    return "+" + digits


def load_state() -> dict:
    try:
        with open(STATE_PATH, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {"seen": []}


def save_state(state: dict) -> None:
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh)
    os.replace(tmp, STATE_PATH)


def http(method: str, path: str, body: bytes | None = None, headers: dict | None = None, timeout: float = 40.0):
    request = urllib.request.Request(SERVER + path, data=body, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


# ------------------------------------------------------------ телефон -> сервер


def list_sms() -> list[dict]:
    try:
        out = subprocess.run(
            ["termux-sms-list", "-l", "25", "-t", "inbox"],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log("termux-sms-list не сработал:", exc)
        return []
    if out.returncode != 0:
        log("termux-sms-list вернул", out.returncode, out.stderr.strip())
        return []
    try:
        data = json.loads(out.stdout or "[]")
    except ValueError:
        log("termux-sms-list выдал не JSON:", out.stdout[:120])
        return []
    return [item for item in data if isinstance(item, dict)]


def post_incoming(item: dict) -> bool:
    sender_raw = item.get("address") or item.get("number") or ""
    sender = normalize(str(sender_raw))
    body = str(item.get("body") or "")
    date = int(item.get("date") or 0)
    if not sender or not body:
        return False

    if ALLOWED and sender not in ALLOWED:
        log("пропущено: SMS от", sender, "не в локальном списке")
        return False

    payload = {
        "sender": sender,
        "text": body,
        "messageId": hashlib.sha1(f"{date}|{sender}|{body}".encode()).hexdigest(),
        "receivedAt": date,
    }
    raw = json.dumps(payload, ensure_ascii=False).encode()
    timestamp = str(int(time.time()))
    signature = hmac.new(SECRET.encode(), raw + timestamp.encode(), hashlib.sha256).hexdigest()
    status, answer = http(
        "POST",
        "/hook/termux",
        raw,
        {
            "Content-Type": "application/json",
            "X-Timestamp": timestamp,
            "X-Signature": signature,
        },
        timeout=20,
    )
    log("SMS от", sender, "->", status, answer.decode(errors="replace")[:200])
    return status == 200


async def inbox_loop(state: dict, started_ms: int) -> None:
    while True:
        items = await asyncio.to_thread(list_sms)
        seen = set(state.get("seen") or [])
        changed = False
        for item in sorted(items, key=lambda x: int(x.get("date") or 0)):
            date = int(item.get("date") or 0)
            sender = normalize(str(item.get("address") or item.get("number") or ""))
            body = str(item.get("body") or "")
            key = hashlib.sha1(f"{date}|{sender}|{body}".encode()).hexdigest()
            if key in seen:
                continue
            # Первый запуск: не вываливаем всю историю переписки на сервер
            if date < started_ms and not state.get("seen"):
                seen.add(key)
                changed = True
                continue
            if await asyncio.to_thread(post_incoming, item):
                seen.add(key)
                changed = True
        if changed:
            state["seen"] = list(seen)[-SEEN_LIMIT:]
            save_state(state)
        await asyncio.sleep(INBOX_EVERY)


# ------------------------------------------------------------ сервер -> телефон


def send_sms(phone: str, text: str) -> tuple[bool, str]:
    args = ["termux-sms-send", "-n", phone]
    if SIM_SLOT:
        # Индекс слота SIM, начиная с 0. Без -s уходит с карты по умолчанию,
        # а на двухкарточном телефоне это может быть не та, куда пришла SMS.
        args += ["-s", SIM_SLOT]
    try:
        out = subprocess.run(
            args,
            input=text,
            capture_output=True,
            text=True,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"termux-sms-send не сработал: {exc}"
    if out.returncode != 0:
        return False, (out.stderr or out.stdout or f"код {out.returncode}").strip()[:300]
    return True, ""


def ack(out_id: int, status: str, error: str | None = None) -> None:
    body = json.dumps({"status": status, "error": error}).encode()
    code, answer = http(
        "POST",
        f"/outbox/{out_id}/ack",
        body,
        {"Content-Type": "application/json", "X-Agent-Token": SECRET},
        timeout=15,
    )
    if code != 200:
        log("ack", out_id, "не принят:", code, answer[:150])


async def outbox_loop() -> None:
    while True:
        try:
            code, answer = await asyncio.to_thread(
                http,
                "GET",
                "/outbox/next?wait=20",
                None,
                {"X-Agent-Token": SECRET},
                45.0,
            )
        except (urllib.error.URLError, TimeoutError) as exc:
            log("сервер недоступен:", exc)
            await asyncio.sleep(5)
            continue

        if code == 204:
            continue
        if code != 200:
            log("опрос очереди:", code, answer[:200])
            await asyncio.sleep(5)
            continue

        try:
            job = json.loads(answer)
        except ValueError:
            continue

        out_id = int(job["id"])
        phone = str(job["phone"])
        text = str(job["text"])
        ok, error = await asyncio.to_thread(send_sms, phone, text)
        log("задание", out_id, "->", phone, ":", "отправлено" if ok else f"ошибка: {error}")
        await asyncio.to_thread(ack, out_id, "sent" if ok else "failed", error or None)
        await asyncio.sleep(0.5)


# ------------------------------------------------------------------- запуск


def main() -> int:
    if not SECRET:
        print("SMSBRIDGE_SECRET не задан — сервер отвергнет и SMS, и опрос очереди")
        return 2
    missing = [cmd for cmd in ("termux-sms-list", "termux-sms-send") if not shutil.which(cmd)]
    if missing:
        print("нет команд:", ", ".join(missing))
        print("нужно: pkg install termux-api И приложение Termux:API из F-Droid")
        return 2

    subprocess.run(["termux-wake-lock"], capture_output=True, check=False)
    state = load_state()
    started_ms = int(time.time() * 1000) - 120_000
    log("агент запущен, сервер:", SERVER, "| локальный фильтр:", ALLOWED or "нет")

    async def runner() -> None:
        await asyncio.gather(inbox_loop(state, started_ms), outbox_loop())

    try:
        asyncio.run(runner())
    except KeyboardInterrupt:
        log("остановлено")
    finally:
        subprocess.run(["termux-wake-unlock"], capture_output=True, check=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
