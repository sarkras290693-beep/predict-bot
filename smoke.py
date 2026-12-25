"""Быстрая проверка окружения: токены, канал, доступ к источникам.

Запускается вручную из GitHub Actions (workflow «smoke») или локально:
    python smoke.py
Ничего не публикует в канал — только читает данные.
"""
from __future__ import annotations

import asyncio
import sys

import aiohttp

import config


def mask(v: str) -> str:
    return f"{v[:6]}…{v[-4:]} (длина {len(v)})" if v else "НЕТ"


async def main() -> int:
    print(f"python: {sys.version.split()[0]}")
    print(f"токен Telegram: {mask(config.TOKEN)}")
    print(f"канал: {config.CHANNEL or 'НЕ ЗАДАН'}")
    print(f"токен MAX: {mask(config.MAX_TOKEN)}")

    ok = True
    async with aiohttp.ClientSession() as s:
        # 1) Telegram: бот и доступ к каналу
        try:
            async with s.get(f"https://api.telegram.org/bot{config.TOKEN}/getMe",
                             timeout=aiohttp.ClientTimeout(total=20)) as r:
                d = await r.json()
                print(f"[1] getMe: {r.status} @{d['result']['username']}")
        except Exception as e:
            ok = False
            print(f"[1] getMe: ОШИБКА {e}")
        try:
            async with s.get(f"https://api.telegram.org/bot{config.TOKEN}/getChat",
                             params={"chat_id": config.CHANNEL},
                             timeout=aiohttp.ClientTimeout(total=20)) as r:
                d = await r.json()
                res = d.get("result", {})
                print(f"[2] getChat: {r.status} «{res.get('title')}» тип={res.get('type')} id={res.get('id')}")
        except Exception as e:
            ok = False
            print(f"[2] getChat: ОШИБКА {e}")

        # 2) Источники данных
        try:
            async with s.get("https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard",
                             timeout=aiohttp.ClientTimeout(total=20)) as r:
                d = await r.json(content_type=None)
                live = sum(1 for e in d.get("events", [])
                           if e["competitions"][0]["status"]["type"]["state"] == "live")
                print(f"[3] ESPN NBA: {r.status}, матчей {len(d.get('events', []))}, живых {live}")
        except Exception as e:
            ok = False
            print(f"[3] ESPN: ОШИБКА {e}")

        # 3) MAX: если токена нет — проверяем хотя бы связь и TLS-сертификат
        if not config.MAX_TOKEN:
            from sources_max import MAX_API, _ssl_context
            try:
                async with s.get(f"{MAX_API}/me", headers={"Authorization": "dummy"},
                                 ssl=_ssl_context(), timeout=aiohttp.ClientTimeout(total=25)) as r:
                    body = await r.text()
                    ok_tls = r.status in (200, 401)
                    print(f"[4] MAX без токена: HTTP {r.status} ({body[:60]}) — "
                          f"{'связь и сертификат в порядке' if ok_tls else 'проблема'}")
            except Exception as e:
                ok = False
                print(f"[4] MAX: ОШИБКА {e}")
        if config.MAX_TOKEN:
            from sources_max import MAX_API, _ssl_context
            try:
                async with s.get(f"{MAX_API}/me", headers={"Authorization": config.MAX_TOKEN},
                                 ssl=_ssl_context(), timeout=aiohttp.ClientTimeout(total=20)) as r:
                    print(f"[4] MAX /me: {r.status}")
            except Exception as e:
                print(f"[4] MAX: {e}")

    print("ИТОГ:", "SMOKE OK" if ok else "ЕСТЬ ОШИБКИ")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
