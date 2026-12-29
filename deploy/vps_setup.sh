#!/usr/bin/env bash
# Установка бота на VPS (Ubuntu 24.04 / Debian 12). Запуск от root:
#
#   TG_TOKEN=123:ABC TG_CHANNEL=@Sportivnayinsyid PM_CHANNEL=-1003782287106 \
#   GH_TOKEN=github_pat_xxx bash deploy/vps_setup.sh
#
# Скрипт ничего не публикует в каналы — он только поднимает службу.
# Старый запуск на GitHub Actions при этом НЕ трогается: его надо остановить
# отдельно, иначе два процесса будут спорить за один токен бота.
set -euo pipefail

APP_DIR=/opt/predict_bot
REPO="https://github.com/sarkras290693-beep/predict-bot.git"
USER_NAME=predict
SERVICE=predictbot

: "${TG_TOKEN:?нужен TG_TOKEN (токен бота из BotFather)}"
TG_CHANNEL="${TG_CHANNEL:-@Sportivnayinsyid}"
PM_CHANNEL="${PM_CHANNEL:-}"
GH_TOKEN="${GH_TOKEN:-}"

echo "== 1/7 пакеты =="
apt-get update -y
apt-get install -y python3 python3-venv python3-pip git ca-certificates tzdata curl

echo "== 2/7 пользователь =="
id -u "$USER_NAME" >/dev/null 2>&1 || useradd -r -m -s /bin/bash "$USER_NAME"

echo "== 3/7 код =="
if [ -d "$APP_DIR/.git" ]; then
  git -C "$APP_DIR" fetch -q origin main
  git -C "$APP_DIR" reset -q --hard origin/main
else
  mkdir -p "$APP_DIR"
  git clone -q "$REPO" "$APP_DIR"
fi
mkdir -p "$APP_DIR/data"

echo "== 4/7 окружение python =="
python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install -q --upgrade pip
"$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"

echo "== 5/7 .env =="
{
  echo "TELEGRAM_BOT_TOKEN=${TG_TOKEN}"
  echo "TELEGRAM_CHANNEL=${TG_CHANNEL}"
  echo "TELEGRAM_CHANNEL_ONLY=1"
  if [ -n "$PM_CHANNEL" ]; then echo "PREMARKET_CHANNEL=${PM_CHANNEL}"; fi
  if [ -n "${MAX_TOKEN:-}" ]; then echo "MAX_BOT_TOKEN=${MAX_TOKEN}"; fi
  if [ -n "${MAX_CHAT:-}" ]; then echo "MAX_CHAT_ID=${MAX_CHAT}"; fi
  echo "TZ=Europe/Moscow"
} > "$APP_DIR/.env"
chmod 600 "$APP_DIR/.env"

# доступ к git, чтобы состояние (data/) уезжало в репозиторий — это и страховка
# для отката: если VPS сломается, GitHub Actions подхватит свежее состояние
if [ -n "$GH_TOKEN" ]; then
  git -C "$APP_DIR" remote set-url origin "https://x:${GH_TOKEN}@github.com/sarkras290693-beep/predict-bot.git"
  git -C "$APP_DIR" config user.name "predict-bot-vps"
  git -C "$APP_DIR" config user.email "bot@local"
  echo "[ok] состояние будет сохраняться в репозиторий"
else
  echo "[внимание] GH_TOKEN не передан: состояние останется только на сервере."
  echo "           Для отката на GitHub Actions это не критично, но лучше передать."
fi

chown -R "$USER_NAME":"$USER_NAME" "$APP_DIR"

echo "== 6/7 служба systemd =="
cat > /etc/systemd/system/${SERVICE}.service <<UNIT
[Unit]
Description=Predict Bot (live + prematch)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${USER_NAME}
WorkingDirectory=${APP_DIR}
Environment=PYTHONUNBUFFERED=1
Environment=TZ=Europe/Moscow
Environment=STATE_PUSH_SECONDS=120
ExecStart=${APP_DIR}/.venv/bin/python ${APP_DIR}/keepalive.py
Restart=always
RestartSec=15
TimeoutStopSec=25

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now ${SERVICE}

echo "== 7/7 проверка =="
sleep 20
systemctl --no-pager --lines=20 status ${SERVICE} || true
echo
echo "Логи:      journalctl -u ${SERVICE} -f"
echo "Остановка: systemctl stop ${SERVICE}"
echo "Рестарт:   systemctl restart ${SERVICE}"
