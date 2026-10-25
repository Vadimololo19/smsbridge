#!/usr/bin/env bash
# Регистрирует вебхуки sms-gate.app на наш приёмник, по одному на событие.
#   SMSGATE_USERNAME=... SMSGATE_PASSWORD=... HOOK_URL=https://домен/hook/smsgate ./tools/register_webhooks.sh
# Local-режим: SMSGATE_API=http://192.168.1.50:8080
set -euo pipefail

: "${SMSGATE_USERNAME:?нужен SMSGATE_USERNAME}"
: "${SMSGATE_PASSWORD:?нужен SMSGATE_PASSWORD}"
: "${HOOK_URL:?нужен HOOK_URL}"
API="${SMSGATE_API:-https://api.sms-gate.app/3rdparty/v1}"

events=(sms:received sms:batch:received sms:sent sms:delivered sms:failed sms:cancelled app:started)

for event in "${events[@]}"; do
  printf '%-22s ' "$event"
  curl -sS -u "$SMSGATE_USERNAME:$SMSGATE_PASSWORD" \
    -H 'Content-Type: application/json' \
    -d "{\"url\":\"$HOOK_URL\",\"event\":\"$event\"}" \
    "$API/webhooks"
  echo
done

echo
echo "Проверить список:"
echo "  curl -sS -u \"\$SMSGATE_USERNAME:\$SMSGATE_PASSWORD\" $API/webhooks"
