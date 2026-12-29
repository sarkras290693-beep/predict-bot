#!/usr/bin/env bash
# Проверки ДО запуска бота: токен, доступ к каналу, сайты источников.
# Ничего не публикует. Запуск:  TG_TOKEN=... bash deploy/vps_preflight.sh
set -uo pipefail
TG_TOKEN="${TG_TOKEN:?нужен TG_TOKEN}"
CHANNEL="${CHANNEL:-@Sportivnayinsyid}"
PM="${PM:-}"

ok() { echo "  ✅ $1"; }
bad() { echo "  ❌ $1"; FAIL=1; }
FAIL=0

echo "1) Связь с Telegram"
R=$(curl -s --max-time 15 "https://api.telegram.org/bot${TG_TOKEN}/getMe")
if echo "$R" | grep -q '"ok":true'; then
  ok "бот $(echo "$R" | sed -n 's/.*"username":"\([^"]*\)".*/\1/p')"
else
  bad "токен не принят: $(echo "$R" | head -c 120)"
fi

echo "2) Доступ к основному каналу"
R=$(curl -s --max-time 15 "https://api.telegram.org/bot${TG_TOKEN}/getChat?chat_id=${CHANNEL}")
echo "$R" | grep -q '"ok":true' && ok "канал виден боту" || bad "канал не виден: $(echo "$R" | head -c 120)"

if [ -n "$PM" ]; then
  echo "3) Доступ к каналу прематча"
  R=$(curl -s --max-time 15 "https://api.telegram.org/bot${TG_TOKEN}/getChat?chat_id=${PM}")
  echo "$R" | grep -q '"ok":true' && ok "канал прематча виден" || bad "канал прематча не виден"
fi

echo "4) Источники данных"
for U in "https://site.api.espn.com/apis/site/v2/sports/soccer/eng.1/scoreboard" \
         "https://guest.api.arcadia.pinnacle.com/0.1/sports"; do
  C=$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 "$U" || echo 000)
  case "$C" in
    200) ok "отвечает $U" ;;
    403|404) bad "код $C — возможно гео-блок: $U" ;;
    *) bad "код $C: $U" ;;
  esac
done

echo "5) Российские сайты (для будущих цен конторы)"
for U in "https://www.fonbet.ru" "https://www.winline.ru"; do
  C=$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 "$U" || echo 000)
  [ "$C" = "200" ] && ok "доступен $U" || echo "  ℹ️ код $C: $U (не критично, бот работает на Pinnacle)"
done

echo
if [ "$FAIL" = "0" ]; then
  echo "ИТОГ: всё готово, можно запускать бота."
else
  echo "ИТОГ: есть проблемы — пока не запускаем, разберёмся сначала."
  exit 1
fi
