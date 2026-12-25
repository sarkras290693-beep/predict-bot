"""Подключение мессенджера MAX к боту прогнозов.

Команды:
    python3 max_setup.py me            # проверить токен (GET /me)
    python3 max_setup.py wait [сек]    # ждать события от MAX и показать chat_id канала
    python3 max_setup.py send "текст"  # отправить тестовое сообщение в канал
    python3 max_setup.py check         # токен + отправка теста в MAX_CHAT_ID

Токен берётся из .env: MAX_BOT_TOKEN, chat_id — из MAX_CHAT_ID (несколько через запятую).
"""
from __future__ import annotations

import asyncio
import sys

import aiohttp

import config
from sources_max import MAX_API, MaxPublisher, _ssl_context, wait_for_chat_id


def _token() -> str:
    if not config.MAX_TOKEN:
        print("Нет MAX_BOT_TOKEN в .env.\n"
              "1. business.max.ru → Чат-боты → Создать (нужен верифицированный профиль).\n"
              "2. После модерации: Чат-боты → ⋮ → Настройки → скопировать токен.\n"
              "3. Впишите в .env: MAX_BOT_TOKEN=<токен>")
        sys.exit(2)
    return config.MAX_TOKEN


async def cmd_me() -> None:
    token = _token()
    ssl_ctx = _ssl_context()
    async with aiohttp.ClientSession() as s:
        async with s.get(f"{MAX_API}/me", headers={"Authorization": token}, ssl=ssl_ctx,
                         timeout=aiohttp.ClientTimeout(total=20)) as r:
            data = await r.json(content_type=None)
            if r.status != 200:
                print(f"Ошибка {r.status}: {data}")
                return
            print("Токен рабочий. Бот:")
            print(f"  user_id: {data.get('user_id')}")
            print(f"  имя:     {data.get('name')}")
            print(f"  ник:     {data.get('username')}")
            print(f"  ссылка:  https://max.ru/{data.get('username')}")


async def cmd_wait(seconds: int) -> None:
    token = _token()
    print(f"Жду до {seconds} сек события от MAX.\n"
          "Действие: добавьте бота в канал MAX как администратора "
          "(право публиковать) — либо запустите бота в личке кнопкой «Начать».")
    events = await wait_for_chat_id(token, timeout=seconds)
    if not events:
        print("Событий не было. Проверьте: бот добавлен в канал? Права выданы?")
        return
    print("\nПолучено:")
    for e in events:
        print(f"  chat_id={e['chat_id']}  тип={e['type']}  название={e['title']}  событие={e['update_type']}")
    print("\nВпишите в .env (для канала):")
    print(f"  MAX_CHAT_ID={events[0]['chat_id']}")
    print("и перезапустите бота.")


async def cmd_send(text: str) -> None:
    token = _token()
    if not config.MAX_CHAT_IDS:
        print("Нет MAX_CHAT_ID в .env — сначала: python3 max_setup.py wait")
        sys.exit(2)
    pub = MaxPublisher(token, config.MAX_CHAT_IDS)
    try:
        for chat_id in config.MAX_CHAT_IDS:
            ok = await pub.send(text, chat_id)
            print(f"  {chat_id}: {'отправлено' if ok else 'не отправлено'}")
    except Exception as e:
        print("Ошибка:", e)
    finally:
        await pub.close()


async def cmd_check() -> None:
    await cmd_me()
    print()
    await cmd_send("✅ Тест: прогнозы будут приходить и сюда. "
                   "Пример: 🎯 ТБ 47.5 · 76% · кф ~1.32")


def main() -> None:
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return
    cmd = args[0]
    if cmd == "me":
        asyncio.run(cmd_me())
    elif cmd == "wait":
        secs = int(args[1]) if len(args) > 1 else 180
        asyncio.run(cmd_wait(secs))
    elif cmd == "send":
        text = args[1] if len(args) > 1 else "Тестовое сообщение от бота прогнозов"
        asyncio.run(cmd_send(text))
    elif cmd == "check":
        asyncio.run(cmd_check())
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
