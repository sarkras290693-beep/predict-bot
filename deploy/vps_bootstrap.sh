#!/usr/bin/env bash
# Одна команда для установки бота на VPS. Запуск от root:
#   curl -fsSL https://raw.githubusercontent.com/sarkras290693-beep/predict-bot/main/deploy/vps_bootstrap.sh -o /root/setup.sh
#   bash /root/setup.sh
# Скрипт сначала проверяет всё, и только если проверки зелёные — ставит бота.
# Бота НЕ запускает: запуск отдельной командой, чтобы Actions работали до последнего.
set -uo pipefail

APP_DIR=/opt/predict_bot
REPO_HTTPS="https://github.com/sarkras290693-beep/predict-bot.git"
USER_NAME=predict
SERVICE=predictbot
PM_CHANNEL_DEFAULT=-1003782287106
LIVE_CHANNEL_DEFAULT=@Sportivnayinsyid

say() { echo; echo "=== $1 ==="; }

say "Установка бота на этот сервер"

# ---------- ввод данных ----------
# токен можно передать переменной TG_TOKEN, или положить в /root/.tgt — тогда вопросов нет вовсе
if [ -z "${TG_TOKEN:-}" ] && [ -s /root/.tgt ]; then
  TG_TOKEN="$(tr -d ' \r\n' < /root/.tgt)"
fi
if [ -z "${TG_TOKEN:-}" ]; then
  read -rsp "1) Вставь TELEGRAM_BOT_TOKEN (ввод не отображается): " TG_TOKEN; echo
fi
[ -z "${TG_TOKEN:-}" ] && { echo "Токен не задан — выходим."; exit 1; }
TG_TOKEN="$(printf '%s' "$TG_TOKEN" | tr -d ' \r\n')"

if [ -z "${GH_TOKEN:-}" ] && [ -s /root/.ght ]; then
  GH_TOKEN="$(tr -d ' \r\n' < /root/.ght)"
fi
GH_TOKEN="$(printf '%s' "${GH_TOKEN:-}" | tr -d ' \r\n')"

# каналы фиксированы: лайв и прематч — спрашивать нечего
LIVE_CHANNEL="$LIVE_CHANNEL_DEFAULT"
PM_CHANNEL="$PM_CHANNEL_DEFAULT"

# ---------- проверки ----------
say "Проверки (ничего не публикуется)"
FAIL=0
ok()  { echo "  [OK]   $1"; }
bad() { echo "  [ОШИБКА] $1"; FAIL=1; }

for pkg in curl git python3; do
  command -v "$pkg" >/dev/null 2>&1 && ok "$pkg есть" || bad "$pkg отсутствует"
done

R=$(curl -s --max-time 20 "https://api.telegram.org/bot${TG_TOKEN}/getMe")
if echo "$R" | grep -q '"ok":true'; then
  ok "Telegram: бот $(echo "$R" | sed -n 's/.*"username":"\([^"]*\)".*/\1/p')"
else
  bad "Telegram не принял токен: $(echo "$R" | head -c 120)"
fi

R=$(curl -s --max-time 20 "https://api.telegram.org/bot${TG_TOKEN}/getChat?chat_id=${LIVE_CHANNEL}")
echo "$R" | grep -q '"ok":true' && ok "канал лайва виден боту" || bad "канал лайва не виден: $(echo "$R" | head -c 100)"

R=$(curl -s --max-time 20 "https://api.telegram.org/bot${TG_TOKEN}/getChat?chat_id=${PM_CHANNEL}")
echo "$R" | grep -q '"ok":true' && ok "канал прематча виден боту" || bad "канал прематча не виден: $(echo "$R" | head -c 100)"

for U in "https://site.api.espn.com/apis/site/v2/sports/soccer/eng.1/scoreboard" \
         "https://guest.api.arcadia.pinnacle.com/0.1/sports"; do
  C=$(curl -s -o /dev/null -w '%{http_code}' --max-time 25 "$U" || echo 000)
  [ "$C" = "200" ] && ok "отвечает $(echo "$U" | cut -d/ -f3)" || bad "код $C у $(echo "$U" | cut -d/ -f3)"
done

for U in "https://www.fonbet.ru" "https://www.winline.ru"; do
  C=$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 "$U" || echo 000)
  if [ "$C" = "200" ]; then ok "контора доступна: $(echo "$U" | cut -d/ -f3)"; else echo "  [инфо] код $C у $(echo "$U" | cut -d/ -f3) (не критично)"; fi
done

if [ "$FAIL" != "0" ]; then
  echo
  echo "Есть ошибки — установку не начинаю. Ничего не изменено."
  echo "Пришли этот вывод, разберёмся."
  exit 1
fi

# ---------- установка ----------
say "Установка пакетов"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 python3-venv python3-pip git ca-certificates tzdata curl >/dev/null

say "Код"
id -u "$USER_NAME" >/dev/null 2>&1 || useradd -r -m -s /bin/bash "$USER_NAME"
if [ -d "$APP_DIR/.git" ]; then
  git -C "$APP_DIR" fetch -q origin main && git -C "$APP_DIR" reset -q --hard origin/main
else
  mkdir -p "$APP_DIR"
  git clone -q "$REPO_HTTPS" "$APP_DIR"
fi
mkdir -p "$APP_DIR/data"

say "Окружение Python"
python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install -q --upgrade pip >/dev/null
"$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements.txt" && ok "зависимости установлены"

say "Настройки"
{
  echo "TELEGRAM_BOT_TOKEN=${TG_TOKEN}"
  echo "TELEGRAM_CHANNEL=${LIVE_CHANNEL}"
  echo "TELEGRAM_CHANNEL_ONLY=1"
  echo "PREMARKET_CHANNEL=${PM_CHANNEL}"
  echo "TZ=Europe/Moscow"
} > "$APP_DIR/.env"
chmod 600 "$APP_DIR/.env"
ok ".env создан (права 600)"

if [ -n "$GH_TOKEN" ]; then
  git -C "$APP_DIR" remote set-url origin "https://x:${GH_TOKEN}@github.com/sarkras290693-beep/predict-bot.git"
  git -C "$APP_DIR" config user.name "predict-bot-vps"
  git -C "$APP_DIR" config user.email "bot@local"
  ok "состояние будет сохраняться в репозиторий"
else
  echo "  [инфо] без GitHub-токена состояние останется только на сервере"
fi
chown -R "$USER_NAME":"$USER_NAME" "$APP_DIR"

say "Служба автозапуска"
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
systemctl enable ${SERVICE} >/dev/null 2>&1
ok "служба ${SERVICE} установлена (пока НЕ запущена)"

echo
echo "================================================================"
echo "ГОТОВО. Бот установлен, но не запущен — каналы пока ведёт GitHub Actions."
echo
echo "Чтобы запустить на сервере:"
echo "  1) в GitHub: Actions -> workflow бота -> Cancel run, затем Disable workflow"
echo "  2) здесь выполни:  systemctl start ${SERVICE}"
echo "  3) смотри лог:     journalctl -u ${SERVICE} -f"
echo
echo "Если что-то не так — вернуться назад:"
echo "  systemctl stop ${SERVICE} && systemctl disable ${SERVICE}"
echo "  и в GitHub: Actions -> Enable workflow -> Run workflow"
echo "================================================================"
