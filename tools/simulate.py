"""Отправить поддельный входящий вебхук — проверить мост без телефона.

    python -m tools.simulate "+79161234567" "привет"
    python -m tools.simulate "+79161234567" "тест" --key sekret
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from smsbridge.signature import expected_signature  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("sender")
    parser.add_argument("text")
    parser.add_argument("--url", default=os.getenv("SIM_URL", "http://127.0.0.1:8081/hook/smsgate"))
    parser.add_argument("--key", default=os.getenv("SMSGATE_SIGNING_KEY", ""))
    args = parser.parse_args()

    body = {
        "deviceId": "simulated-device",
        "event": "sms:received",
        "id": f"sim-{int(time.time() * 1000)}",
        "webhookId": "simulated",
        "payload": {
            "messageId": f"sim-msg-{int(time.time() * 1000)}",
            "message": args.text,
            "sender": args.sender,
            "recipient": "+70000000000",
            "simNumber": 1,
            "receivedAt": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()),
        },
    }
    raw = json.dumps(body, ensure_ascii=False).encode()
    headers = {"Content-Type": "application/json"}
    if args.key:
        timestamp = str(int(time.time()))
        headers["X-Timestamp"] = timestamp
        headers["X-Signature"] = expected_signature(raw, timestamp, args.key)

    request = urllib.request.Request(args.url, data=raw, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=10) as resp:
            print(resp.status, resp.read().decode())
    except urllib.error.HTTPError as exc:
        print(exc.code, exc.read().decode())
        return 1
    except urllib.error.URLError as exc:
        print(f"не достучался до {args.url}: {exc.reason}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
