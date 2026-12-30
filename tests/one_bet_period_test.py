"""Одна ставка на отрезок — и никакой смены стороны внутри него.

Жалоба владельца 30.12: бот дал на 1-ю четверть «больше 50.5», через три
минуты темп упал, и он же дал «меньше 50.5». Подписчики успели поставить на
первое, увидели противоположный прогноз и ушли.

Проверяем:
1) после первой карточки отрезок закрыт — вторая ставка по нему не выходит;
2) соседний отрезок (2-я четверть) при этом свободен;
3) «перевёртыш» (та же четверть, другая сторона и другая линия) не публикуется;
4) правило отключается флагом ONE_BET_PER_PERIOD (на случай отката).
"""
from __future__ import annotations

import asyncio
import os
import pathlib
import sys
import tempfile
import types

sys.path.insert(0, "/home/user/predict_bot")
os.environ.setdefault("STATE_LOCAL_ONLY", "1")

import config                                             # noqa: E402

config.DATA_DIR = pathlib.Path(tempfile.mkdtemp())
config.CHANNEL = "-100"
import bot                                                # noqa: E402

fails: list[str] = []


def ok(cond: bool, text: str) -> None:
    print(("  ✔ " if cond else "  ✘ ") + text)
    if not cond:
        fails.append(text)


posted: list[dict] = []


async def fake_broadcast(app, text, meta):
    posted.append(dict(meta or {}))
    return [[-100, len(posted), text, False]]


async def no_price(app, meta):
    return None


def make_app() -> types.SimpleNamespace:
    state = bot.BotState()
    state.stats = {}
    state.cards = {}
    state.sent = {}
    state.bans = set()
    state.bans_ts = 0.0
    return types.SimpleNamespace(bot_data={"state": state, "http": None, "max": None,
                                           "khl": None},
                                 bot=types.SimpleNamespace())


def card(period: int, market: str, line: float, side_bet: str) -> dict:
    return {"sport": "basketball", "game_id": "777", "period": period,
            "period_label": f"{period}-й четверти", "market": market, "line": line,
            "bet_text": side_bet, "p": 0.61, "grade": "A", "stake": 1500,
            "home": "A", "away": "B", "league_ru": "NBL Австралии"}


async def main() -> None:
    bot.broadcast = fake_broadcast             # вместо сети
    bot._apply_market = no_price
    bot._bump_published = lambda st: None
    bot._need_sync = lambda: None

    app = make_app()
    state = app.bot_data["state"]

    print("первая ставка на четверть")
    first = card(1, "total_over", 50.5, "тотал 1-й четверти больше 50.5")
    ok(await bot._post_or_skip(app, "777:q1", "карточка первая", first, "баскетбола"),
       "карточка на 1-ю четверть вышла")
    ok(len(posted) == 1, "пост один")
    ok(bot._segment_closed(state, "777", 1), "1-я четверть закрыта")
    ok(not bot._segment_closed(state, "777", 2), "2-я четверть свободна")

    print("вторая ставка на ту же четверть — другая сторона и другая линия")
    flip = card(1, "total_under", 47.5, "тотал 1-й четверти меньше 47.5")
    ok(await bot._post_or_skip(app, "777:q1:mid", "карточка перевёртыш", flip,
                               "баскетбола") is False,
       "перевёртыш не публикуется")
    ok(len(posted) == 1, "второго поста нет")
    ok(posted[0]["market"] == "total_over", "ставка осталась прежней (больше 50.5)")

    print("индивидуальный тотал на ту же четверть тоже не идёт")
    team = card(1, "team_total_home_over", 27.5, "ИТБ хозяев в 1-й четверти больше 27.5")
    ok(await bot._post_or_skip(app, "777:q1:it", "карточка ИТБ", team,
                               "баскетбола") is False,
       "индивидуальный тотал в закрытую четверть не публикуется")

    print("следующая четверть работает как обычно")
    second = card(2, "total_over", 48.5, "тотал 2-й четверти больше 48.5")
    ok(await bot._post_or_skip(app, "777:q2", "карточка вторая", second, "баскетбола"),
       "карточка на 2-ю четверть вышла")
    ok(len(posted) == 2, "постов стало два")
    ok(bot._segment_closed(state, "777", 2), "2-я четверть закрылась")

    print("флаг отключает правило (на случай отката)")
    config.ONE_BET_PER_PERIOD = False
    third = card(3, "total_over", 49.5, "тотал 3-й четверти больше 49.5")
    ok(await bot._post_or_skip(app, "777:q3", "карточка третья", third, "баскетбола"),
       "при выключенном флаге публикуем как раньше")
    config.ONE_BET_PER_PERIOD = True

    print("настройки на месте")
    ok(config.ONE_BET_PER_PERIOD is True, "одна ставка на отрезок включена")
    ok(config.LIVE_POLICY.get("basketball", {}).get("grades") == ("A",),
       "по баскетболу публикуем только оценку A (поэтому в тесте A)")
    ok("soccer" not in config.LIVE_POLICY, "футбол в лайве выключен — по факту минус")


asyncio.run(main())

print()
if fails:
    print("ПРОБЛЕМЫ:")
    for f in fails:
        print("  -", f)
    sys.exit(1)
print("ПРОБЛЕМ НЕТ")
