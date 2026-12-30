"""Покрытие реальными кэфами: лиги и «периоды» рынков Pinnacle.

Проверяем без сети:
1) каждая лига в LEAGUE_HINTS существует в конфиге (опечатка = лига молча
   остаётся без цены, и по ней никогда не выходит прематч-карточка);
2) названия лиг у Pinnacle записаны в формате «Страна - Лига»;
3) у хоккея основным считается и период 0, и период 6 (в КХЛ полный матч
   лежит в 6 — из-за этого приходил только исход);
4) фильтр рынков действительно выбрасывает чужие периоды.
"""
from __future__ import annotations

import asyncio
import pathlib
import sys

ROOT = pathlib.Path("/home/user/predict_bot")
sys.path.insert(0, str(ROOT))

import config                                            # noqa: E402
import sources_odds as so                                # noqa: E402

fails: list[str] = []


def ok(cond: bool, text: str) -> None:
    print(("  ✔ " if cond else "  ✘ ") + text)
    if not cond:
        fails.append(text)


print("лиги в конфиге")
known = {v["name"] for v in config.SOCCER_LEAGUES.values()}
known |= {v["name"] for v in config.BASKETBALL_LEAGUES.values()}
known |= {"КХЛ", "NHL", "Евролига"}
for name in ("NBL Австралии", "A-Лига Австралии", "АПЛ", "КХЛ"):
    ok(name in known, f"«{name}» есть в конфиге")

print("LEAGUE_HINTS")
bad = [k for k in so.LEAGUE_HINTS if k not in known]
ok(not bad, f"все ключи LEAGUE_HINTS — настоящие лиги (лишние: {bad})")
# у части турниров у Pinnacle нет страны в названии — это нормальные сокращения
SHORT = {"NHL", "NBA", "WNBA", "EuroLeague", "Kontinental"}
odd = [v for vals in so.LEAGUE_HINTS.values() for v in vals
       if " - " not in v and v not in SHORT]
ok(not odd, f"названия записаны как у Pinnacle «Страна - Лига» (странные: {odd})")
for name in ("NBL Австралии", "A-Лига Австралии", "КХЛ", "АПЛ", "Ла Лига", "Суперлига Турции"):
    ok(bool(so.LEAGUE_HINTS.get(name)), f"у «{name}» есть сопоставление с Pinnacle")

print("периоды рынков")
ok(so._main_periods("hockey", 0) == (0, 6), "хоккей: полный матч — периоды 0 и 6")
ok(so._main_periods("soccer", 0) == (0,), "футбол: только период 0")
ok(so._main_periods("basketball", 0) == (0,), "баскетбол: только период 0")
ok(so._main_periods("hockey", 2) == (2,), "явно запрошенный 2-й период не расширяется")
ok(so._main_periods("basketball", 1) == (5,), "баскетбол: 1-я четверть у Pinnacle — период 5")
ok(so._main_periods("basketball", 4) == (8,), "баскетбол: 4-я четверть — период 8")
ok(so._main_periods("soccer", 2) == (2,), "футбол: 2-й тайм — период 2 (как у Pinnacle)")
ok(so._main_periods("hockey", 3) == (3,), "хоккей: 3-й период — период 3")

print("фильтр рынков")


class _Stop(Exception):
    pass


async def _fake_leagues(session, sport):
    return [{"id": 1, "name": "Russia - Kontinental Hockey League", "matchupCount": 6}]


async def _fake_matchups(session, league_id):
    return [{"id": 77, "type": "matchup",
             "participants": [{"name": "Amur Khabarovsk", "alignment": "home"},
                              {"name": "HC Sochi", "alignment": "away"}]}]


async def _fake_markets(session, matchup_id):
    def mk(period, kind, line, over, under):
        return {"period": period, "matchupId": 77, "type": kind,
                "prices": [{"designation": "over", "points": line, "price": over},
                           {"designation": "under", "points": line, "price": under}]}
    return [mk(0, "total", 4.5, -110, -110),
            mk(6, "total", 5.0, -120, +100),
            mk(1, "total", 1.5, -110, -110)]      # 1-й период — не наш рынок


async def main() -> None:
    real = (so._leagues, so._matchups, so._markets)
    so._leagues, so._matchups, so._markets = _fake_leagues, _fake_matchups, _fake_markets
    so._CACHE.clear()
    try:
        mk = await so.match_markets(None, "hockey", "КХЛ", "Амур", "Сочи")
    finally:
        so._leagues, so._matchups, so._markets = real
        so._CACHE.clear()
    lines = sorted(float(m["prices"][0]["points"]) for m in mk)
    ok(lines == [4.5, 5.0], f"у хоккея взяты тоталы 4.5 (основное) и 5.0 (период 6), без 1-го периода: {lines}")


asyncio.run(main())

print()
if fails:
    print("ПРОБЛЕМЫ:")
    for f in fails:
        print("  -", f)
    sys.exit(1)
print("ПРОБЛЕМ НЕТ")
