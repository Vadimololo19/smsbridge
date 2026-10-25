# Вариант с сервером: Termux-агент + отдельная машина

Нужен, когда телефон нельзя держать единственным местом: сервер в локальной
сети хранит базу и историю, бот крутится на нём, а телефон только читает
входящие и отправляет ответы.

Если сервер не нужен — не читай дальше, есть режим «всё на телефоне»:
[docs/TERMUX.md](TERMUX.md). Он проще и требует только телефон.

---

## 1. Сервер

```bash
cd ~/Documents/SmsBridge
uv venv .venv --python 3.11 && . .venv/bin/activate
uv pip install -r requirements.txt
```

`.env` на сервере:

```ini
TELEGRAM_BOT_TOKEN=...
TELEGRAM_OPERATOR_IDS=111111111
BRIDGE_MODE=termux
AGENT_SECRET=<python -c "import secrets;print(secrets.token_hex(32))">
ALLOWED_PEERS=+79161234567
DB_PATH=data/bridge.db
WEBHOOK_HOST=0.0.0.0
WEBHOOK_PORT=8081
OUTBOX_ACK_TIMEOUT=20
```

Открыть порт (Fedora):

```bash
sudo firewall-cmd --add-port=8081/tcp --permanent && sudo firewall-cmd --reload
```

Узнать адрес в локальной сети — он понадобится телефону:

```bash
ip -4 addr show scope global | grep inet
```

Запуск и проверка:

```bash
python -m smsbridge --doctor
python -m smsbridge
curl http://АДРЕС_СЕРВЕРА:8081/health
```

Автозапуск: `cp deploy/smsbridge.service ~/.config/systemd/user/ &&
systemctl --user enable --now smsbridge && loginctl enable-linger $USER`.

---

## 2. Агент на телефоне

Termux, Termux:API и разрешения — как в [docs/TERMUX.md](TERMUX.md), шаги 1.1–1.3.
Дополнительно нужен пакет `python`:

```bash
pkg install -y python termux-api curl
```

Забрать скрипт агента с сервера:

```bash
# на сервере
python3 -m http.server 8000 --bind 0.0.0.0
# на телефоне
mkdir -p ~/smsbridge && cd ~/smsbridge
curl -O http://АДРЕС_СЕРВЕРА:8000/scripts/termux_agent.py
```

Настройки в `~/.smsbridge.env`:

```bash
cat > ~/.smsbridge.env <<'EOF'
export SMSBRIDGE_SERVER=http://АДРЕС_СЕРВЕРА:8081
export SMSBRIDGE_SECRET='тот же AGENT_SECRET, что на сервере'
export SMSBRIDGE_ALLOWED='+79161234567'
export SMSBRIDGE_INBOX_EVERY=3
# export SMSBRIDGE_SIM_SLOT=0    # если в телефоне две SIM
EOF
. ~/.smsbridge.env
```

Сначала проверить сеть, потом запускать:

```bash
curl -s http://АДРЕС_СЕРВЕРА:8081/health
cd ~/smsbridge && termux-wake-lock && python termux_agent.py
```

Автозапуск — `~/.termux/boot/start-smsbridge.sh` (Termux:Boot, один раз открыть
приложение):

```sh
#!/data/data/com.termux/files/usr/bin/sh
termux-wake-lock
. $HOME/.smsbridge.env
cd $HOME/smsbridge || exit 1
while true; do
    python termux_agent.py >> $HOME/smsbridge.log 2>&1
    echo "$(date) агент завершился, перезапуск через 10 с" >> $HOME/smsbridge.log
    sleep 10
done
```

---

## 3. Протокол

Телефон за NAT, поэтому сервер до него не дотянется — тянет телефон:

| Направление | Запрос | Зачем |
|---|---|---|
| телефон → сервер | `POST /hook/termux` + HMAC(`AGENT_SECRET`) | входящая SMS |
| телефон → сервер | `GET /outbox/next?wait=20` + `X-Agent-Token` | долгий опрос очереди |
| телефон → сервер | `POST /outbox/{id}/ack` | результат `termux-sms-send` |

Сервер держит HTTP-ответ на `send()` до подтверждения, поэтому оператор видит
«отправлено» или «не отправлено», а не «может быть». Незабранные задания
(`taken` дольше 2 минут) возвращаются в очередь автоматически.

Проверка протокола без телефона:

```bash
BRIDGE_MODE=termux AGENT_SECRET=demo-secret OUTBOX_ACK_TIMEOUT=20 \
  python -m smsbridge --demo
python -m tools.fake_phone --secret demo-secret              # изображает телефон
python -m tools.fake_phone --secret demo-secret --incoming "+79161234567" "привет"
curl -s -X POST localhost:8081/demo/reply -H 'Content-Type: application/json' \
     -d '{"text":"ответ"}'
```

---

## 4. Диагностика этого варианта

| Симптом | Причина | Что делать |
|---|---|---|
| `curl /health` с телефона не отвечает | сервер на `127.0.0.1`, фаервол, разные сети | `WEBHOOK_HOST=0.0.0.0`, открыть порт, одна Wi-Fi |
| `401 bad signature` на `/hook/termux` | `SMSBRIDGE_SECRET` ≠ `AGENT_SECRET` | сверить строки целиком |
| `401 неверный X-Agent-Token` | то же | то же |
| Бот: «не забрал сообщение за 20 с» | агент не запущен или телефон спит | запустить агент, «Без ограничений», поднять `OUTBOX_ACK_TIMEOUT` |
| Входящие идут, ответы нет | агент читает, но опрос очереди падает | `tail -f ~/smsbridge.log` |
| Дубли входящих | потерян `~/.smsbridge_state.json` | сервер отсекает по `messageId` |

Общие вещи (разрешения, батарея, слот SIM, отсутствие DLR) — в
[docs/TERMUX.md](TERMUX.md), они одинаковые в обоих вариантах.
