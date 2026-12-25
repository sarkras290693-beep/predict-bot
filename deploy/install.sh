#!/usr/bin/env bash
# Установка бота прогнозов на сервер Ubuntu/Debian: systemd, автозапуск, авто-перезапуск.
# Запускать от root на чистом сервере:  bash install.sh
set -euo pipefail

APP_DIR=/opt/predict_bot
USER_NAME=predict
SRC_DIR="$(cd "$(dirname "$0")/.." && pwd)"

apt-get update -y
apt-get install -y python3 python3-venv python3-pip ca-certificates tzdata

id -u "$USER_NAME" >/dev/null 2>&1 || useradd -r -m -s /bin/bash "$USER_NAME"

mkdir -p "$APP_DIR"
cp -r "$SRC_DIR"/. "$APP_DIR"/
mkdir -p "$APP_DIR/data"

python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --upgrade pip
"$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt"

if [ ! -f "$APP_DIR/.env" ]; then
  cp "$APP_DIR/.env.example" "$APP_DIR/.env"
  echo "!! Заполните $APP_DIR/.env (TELEGRAM_BOT_TOKEN, TELEGRAM_CHANNEL, при желании MAX_*)"
  echo "   затем: systemctl restart predictbot"
fi

chown -R "$USER_NAME":"$USER_NAME" "$APP_DIR"

cp "$APP_DIR/deploy/predictbot.service" /etc/systemd/system/predictbot.service
systemctl daemon-reload
systemctl enable --now predictbot

sleep 5
systemctl --no-pager --lines=15 status predictbot || true
echo
echo "Логи:    journalctl -u predictbot -f"
echo "Стоп:    systemctl stop predictbot"
echo "Рестарт: systemctl restart predictbot"
