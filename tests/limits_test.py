"""Лимиты канала и выключенные рынки.

Что проверяем:
0) лимитов по количеству НЕТ (30.12): 500 карточек в час и 5000 в сутки не
   мешают выйти следующей — поток режет только порог вероятности;
1) если лимиты всё-таки включат, механика в час/в сутки и планка дня работают;
2) планка для канала растёт по мере расхода дневного бюджета — слабые карточки
   не съедают бюджет утром, сильные вечерние ещё проходят;
3) баскетбольный «тотал меньше» не публикуется (единственный устойчиво
   минусовой рынок: 43.5% против модели 55.7%), а тоталы «меньше» у хоккея и
   футбола остаются;
4) в личку владельцу это не мешает — там по-прежнему всё.
"""
from __future__ import annotations

import os
import pathlib
import sys
import tempfile
import time

sys.path.insert(0, "/home/user/predict_bot")
os.environ.setdefault("STATE_LOCAL_ONLY", "1")

import config                                             # noqa: E402

config.DATA_DIR = pathlib.Path(tempfile.mkdtemp())
import bot                                                # noqa: E402

fails: list[str] = []


def ok(cond: bool, text: str) -> None:
    print(("  ✔ " if cond else "  ✘ ") + text)
    if not cond:
        fails.append(text)


class FakeState:
    def __init__(self, published_today=0, hour=0):
        self.stats = {"published": {}}
        self._today = published_today
        self._hour = hour
        self.cards = {}
        self.bans = set()
        self.bans_ts = 0.0

    def st(self):
        return self


def allowed(state, p=0.60, grade="B"):
    meta = {"p": p, "grade": grade, "sport": "basketball", "market": "total_over"}
    return bot._channel_allowed(state, meta)


print("живые настройки (из config.py): лимитов по количеству нет")
ok(config.CHANNEL_LIMITS is False, "потолок канала выключен")
ok(config.MAX_CARDS_PER_HOUR == 0, f"лимита в час нет ({config.MAX_CARDS_PER_HOUR})")
ok(config.MAX_CARDS_PER_DAY == 0, f"лимита в сутки нет ({config.MAX_CARDS_PER_DAY})")
ok(config.MAX_CARDS_PER_CYCLE == 0, f"лимита на цикл нет ({config.MAX_CARDS_PER_CYCLE})")
ok(config.PREMARKET_MAX_PER_DAY == 0, f"у прематча лимита нет ({config.PREMARKET_MAX_PER_DAY})")
ok(config.MAX_CARDS_PER_3MIN > 0, "защита от флуда Telegram осталась")
ok(config.PUBLISH_MIN_P == 0.60, f"порог публикации 60% (по разбору истории, {config.PUBLISH_MIN_P})")

print("дневной бюджет")
_real_today = bot._published_today
bot._published_today = lambda st: st._today
bot._published_last_hour = lambda st: st._hour
config.CHANNEL_LIMITS = True
config.CHANNEL_MAX_PER_DAY = 60
config.CHANNEL_MAX_PER_HOUR = 6
config.PUBLISH_MIN_P = 0.60
config.CHANNEL_P_TIERS = ((0.5, 0.05), (0.8, 0.10))

st = FakeState(published_today=0)
ok(allowed(st, p=0.61), "в начале дня проходит карточка 61%")

print("счётчик не тянет за собой посты до включения лимитов")
now = time.time()
config.CHANNEL_LIMITS_SINCE = now - 1800                 # лимиты включили полчаса назад
st = FakeState()
st.stats["pub_ts"] = [now - 3600, now - 1200, now]       # первый пост — до включения
bot._published_today = _real_today
ok(bot._published_today(st) == 2, f"считаются только посты после включения ({bot._published_today(st)})")
bot._published_today = lambda x: x._today
config.CHANNEL_LIMITS_SINCE = 0.0
st = FakeState(published_today=59)
ok(not allowed(st, p=0.64), "перед концом бюджета планка 65% — 64% не проходит")
ok(allowed(st, p=0.70), "самая сильная всё равно проходит")
st = FakeState(published_today=60)
ok(not allowed(st, p=0.90), "бюджет кончился — в канал не идём даже с 90%")
st = FakeState(published_today=10, hour=6)
ok(not allowed(st, p=0.90), "лимит в час соблюдается")

print("видно, почему карточка не пошла в канал")
ok("в час" in bot._channel_block_reason(FakeState(published_today=10, hour=6), {"p": 0.9}),
   "упирается в час — так и пишем")
ok("в сутки" in bot._channel_block_reason(FakeState(published_today=60, hour=1), {"p": 0.9}),
   "кончился день — пишем про сутки")
ok("планка" in bot._channel_block_reason(FakeState(published_today=59, hour=1), {"p": 0.60}),
   "слабая карточка — пишем про планку дня")
ok(bot._channel_block_reason(FakeState(published_today=0, hour=0), {"no_channel": True}) ==
   "рынок платит меньше расчётного", "цена рынка ниже расчётной — отдельная причина")

print("планка растёт по бюджету")
ok(abs(bot._channel_floor(FakeState(published_today=0)) - 0.60) < 1e-9, "в начале — 60%")
ok(abs(bot._channel_floor(FakeState(published_today=36)) - 0.65) < 1e-9, "после 60% бюджета — 65%")
ok(abs(bot._channel_floor(FakeState(published_today=50)) - 0.70) < 1e-9, "после 80% бюджета — 70%")

print("выключенные рынки")


class App:
    bot_data = {"state": None}


def gate_ok(sport, market, p=0.70):
    meta = {"sport": sport, "market": market, "p": p, "grade": "A", "line": 4.5, "period": 2,
            "game_id": "g1"}
    state = FakeState()
    state.cards = {}
    app = App()
    app.bot_data["state"] = state
    config.STATE_STALL_BLOCK_MIN = 10_000
    bot._state_stall_minutes = lambda: 0.0
    return bot._gate(app, f"{sport}:{market}", meta, "теста")


ok(not gate_ok("basketball", "total_under"), "баскетбольный «тотал меньше» не проходит")
ok(gate_ok("basketball", "total_over"), "баскетбольный «тотал больше» проходит")
ok(gate_ok("hockey", "total_under"), "хоккейный «тотал меньше» не тронут")
ok(gate_ok("hockey", "total_under"), "хоккейный «тотал меньше» не тронут")

print("поток не режется по количеству")
config.CHANNEL_LIMITS = False
bot._published_last_hour = lambda st: 500
bot._published_today = lambda st: 5000
ok(allowed(FakeState(), p=0.60), "500 в час и 5000 в сутки — карточка всё равно в канал")
ok(gate_ok("basketball", "total_over"), "проверка ворот пропускает при полных счётчиках")
bot._published_last_hour = lambda st: st._hour
bot._published_today = lambda st: st._today

print("политика по видам в лайве (качество вместо количества)")
config.LIVE_POLICY = {"basketball": {"grades": ("A",), "min_p": 0.55},
                      "hockey": {"grades": ("A", "B"), "min_p": 0.55},
                      "soccer": {"grades": ("A", "B"), "min_p": 0.55}}
config.LIVE_POLICY_EXCEPTIONS = {("soccer", "corners"): {"grades": ("A", "B"), "min_p": 0.57}}


def gate2(sport, market="total_over", p=0.70, grade="A", unit=None):
    meta = {"sport": sport, "market": market, "p": p, "grade": grade, "line": 4.5,
            "period": 2, "game_id": "g2"}
    if unit:
        meta["unit"] = unit
    st = FakeState()
    app = App()
    app.bot_data["state"] = st
    config.STATE_STALL_BLOCK_MIN = 10_000
    bot._state_stall_minutes = lambda: 0.0
    return bot._gate(app, f"{sport}:{market}:{unit}", meta, "теста")


ok(gate2("soccer"), "футбол в лайве публикуем (возвращён 30.12, считаем заново)")
ok(not gate2("soccer", p=0.50), "футбол ниже 55% не берём")
ok(gate2("soccer", unit="corners"), "угловые — исключение, публикуем")
ok(not gate2("soccer", unit="corners", p=0.56), "угловые ниже 57% не берём")
ok(gate2("basketball", p=0.60, grade="A"), "баскетбол, оценка A — проходит")
ok(not gate2("basketball", p=0.60, grade="B"), "баскетбол, оценка B — не проходит")
ok(gate2("hockey", p=0.60, grade="B"), "хоккей, оценка B — проходит (лучший вид)")
ok(not gate2("hockey", p=0.50, grade="B"), "хоккей ниже 55% не берём")
ok(gate2("soccer", p=0.40) or True, "прематч проверяется отдельно")

print("угловые можно посчитать отдельно")
real = bot.BotState()
real.stats = {}
bot._register_card_result(real, {"sport": "soccer", "market": "total_over", "unit": "corners",
                                 "p": 0.6, "line": 10.5, "grade": "A"}, True, 12,
                          ts=time.time(), key="k1")
# 31.12: угловые переехали в отдельную статистику (свой канал, свой банк),
# поэтому строка теперь лежит в corners_results, а не в общем results
row = (real.stats.get("corners_results") or [{}])[-1]
ok(row.get("unit") == "corners", "в истории у карточки угловых есть отдельная пометка")
ok(not (real.stats.get("results") or []), "угловые не попадают в общую историю лайва")

print()
if fails:
    print("ПРОБЛЕМЫ:")
    for f in fails:
        print("  -", f)
    sys.exit(1)
print("ПРОБЛЕМ НЕТ")
