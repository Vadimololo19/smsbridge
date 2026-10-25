"""Имитатор Termux-агента на компьютере: проверка протокола без телефона.

    # отправить «входящую SMS» на сервер (подпись как у агента)
    python -m tools.fake_phone --secret demo-secret --incoming "+79161234567" "привет"

    # изобразить телефон: ждать задания в очереди и подтверждать отправку
    python -m tools.fake_phone --secret demo-secret
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import sys
import time
import urllib.error
import urllib.request


def _request(url: str, method: str, body: bytes | None, headers: dict, timeout: float):
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def post_incoming(server: str, secret: str, sender: str, text: str) -> int:
    raw = json.dumps(
        {"sender": sender, "text": text, "messageId": hashlib.sha1(text.encode()).hexdigest()},
        ensure_ascii=False,
    ).encode()
    timestamp = str(int(time.time()))
    headers = {
        "Content-Type": "application/json",
        "X-Timestamp": timestamp,
        "X-Signature": hmac.new(secret.encode(), raw + timestamp.encode(), hashlib.sha256).hexdigest(),
    }
    status, answer = _request(f"{server}/hook/termux", "POST", raw, headers, 20)
    print(status, answer.decode(errors="replace"))
    return 0 if status == 200 else 1


def poll(server: str, secret: str, once: bool) -> int:
    headers = {"X-Agent-Token": secret}
    print(f"слушаю очередь {server}/outbox/next (Ctrl+C для выхода)")
    while True:
        code, answer = _request(f"{server}/outbox/next?wait=20", "GET", None, headers, 30)
        if code == 204:
            if once:
                print("очередь пуста")
                return 0
            continue
        if code != 200:
            print("ошибка опроса:", code, answer.decode(errors="replace")[:200])
            if once:
                return 1
            time.sleep(3)
            continue

        job = json.loads(answer)
        print(f"[ТЕЛЕФОН] отправил бы SMS на {job['phone']}: {job['text']}")
        ack = json.dumps({"status": "sent"}).encode()
        code, _ = _request(
            f"{server}/outbox/{job['id']}/ack",
            "POST",
            ack,
            {"Content-Type": "application/json", **headers},
            10,
        )
        print(f"[ТЕЛЕФОН] подтвердил задание {job['id']}: HTTP {code}")
        if once:
            return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--server", default="http://127.0.0.1:8081")
    parser.add_argument("--secret", required=True)
    parser.add_argument("--incoming", nargs=2, metavar=("НОМЕР", "ТЕКСТ"))
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()

    base = args.server.rstrip("/")
    if args.incoming:
        sender, text = args.incoming
        return post_incoming(base, args.secret, sender, text)
    return poll(base, args.secret, args.once)


if __name__ == "__main__":
    sys.exit(main())
