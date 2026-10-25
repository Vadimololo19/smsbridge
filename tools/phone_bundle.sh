#!/usr/bin/env bash
# Собирает минимальный архив для телефона: только то, что нужно режиму local.
#   ./tools/phone_bundle.sh            -> smsbridge-phone.tar.gz
#   python -m http.server 8000         -> отдать телефону
set -euo pipefail
cd "$(dirname "$0")/.."

out="${1:-smsbridge-phone.tar.gz}"
name="$(basename "$out")"
rm -f "$out"

tar czf "$out" \
    --exclude='__pycache__' \
    smsbridge/*.py \
    smsbridge/gateway/*.py \
    docs/TERMUX.md \
    README.md

echo "готово: $(pwd)/$name ($(du -h "$out" | cut -f1))"
echo
echo "На телефоне (Termux):"
echo "  pkg install -y python termux-api curl"
echo "  mkdir -p ~/smsbridge && cd ~/smsbridge"
echo "  curl -O http://SERVER_IP:8000/$name"
echo "  tar xzf $name"
echo "  python -m smsbridge --setup"
echo "  python -m smsbridge --local"
