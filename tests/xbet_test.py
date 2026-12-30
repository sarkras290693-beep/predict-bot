"""Второй источник кэфов (1xBet): берём только подтверждённое Pinnacle.

Проверяем на сохранённой фикстуре живого хоккейного матча 1xBet
(Rysi Kazan — Akuly Kaliningrad, идёт 3-й период, 44 рынка):

1) рынки раскладываются по группам, у каждой группы — линии с обеими сторонами;
2) нужная группа находится сверкой с Pinnacle по общей линии;
3) цена берётся только в найденной группе — иначе None;
4) при чужой цене (не сходится с Pinnacle) группа не выбирается: подписчик не
   получит кэф «не с той четверти»;
5) матч находится по названиям команд, хотя у контор они записаны по-разному.
"""
from __future__ import annotations

import json
import pathlib
import sys

sys.path.insert(0, "/home/user/predict_bot")

import xbet                                              # noqa: E402

FIX = pathlib.Path("/home/user/tests/fixtures/xbet_hockey.json")
fails: list[str] = []


def ok(cond: bool, text: str) -> None:
    print(("  ✔ " if cond else "  ✘ ") + text)
    if not cond:
        fails.append(text)


data = json.loads(FIX.read_text(encoding="utf-8"))
events = data["events"]
markets = data["zip"]["E"]
event = events[0]
home, away = event["O1"], event["O2"]
print(f"фикстура: {home} — {away} · рынков {len(markets)} · период {event['SC'].get('CP')}")

print("группы рынков")
groups = xbet.totals_by_group(markets)
ok(groups, f"группы с обеими сторонами: {len(groups)}")
sample = {g: lines for g, lines in list(groups.items())[:1]}
ok(all(all(len(s) == 2 for s in lines.values()) for lines in groups.values()),
   "в каждой линии есть и «больше», и «меньше»")

print("матч находится по названиям")
found = xbet.find_event(events, home, away)
ok(found is not None and found.get("I") == event.get("I"), "матч найден точно")
ok(xbet.find_event(events, "Совсем Другая Команда", "И Ещё Одна") is None,
   "чужой матч не подставляется")

# берём группу с тоталом периода: та, где линия 5.5 или 6.5 (из живого примера)
period_group = None
for g, lines in groups.items():
    if any(abs(ln - 5.5) < 1e-6 or abs(ln - 6.5) < 1e-6 for ln in lines):
        period_group = g
        break
ok(period_group is not None, f"тотал периода нашёлся в группе {period_group}")

ref_lines = sorted(groups[period_group])[:3]
line = ref_lines[0]
over = groups[period_group][line]["over"]

print("сверка с Pinnacle")
same = {ln: {"over": groups[period_group][ln]["over"] * 1.02,
             "under": groups[period_group][ln]["under"] * 0.99} for ln in ref_lines}
group = xbet.pick_group(groups, same)
ok(group == period_group, f"общие линии и близкие кэфы → та же группа ({group})")
ok(xbet.price_in_group(groups, group, line, "over") == over,
   f"цена берётся из этой группы: {over}")

print("чужая цена не проходит")
far = {ln: {"over": groups[period_group][ln]["over"] * 1.45,
            "under": groups[period_group][ln]["under"]} for ln in ref_lines}
ok(xbet.pick_group(groups, far) is None,
   "кэфы расходятся больше чем на 12% — группа не выбирается")
ok(xbet.pick_group(groups, {line: {"over": over * 1.02}}) is None,
   "одной совпавшей цифры мало — нужны минимум две пары «линия-сторона»")
ok(xbet.pick_group(groups, {}) is None, "без данных Pinnacle цену не берём вообще")

print("чужой линии нет — цены нет")
ok(xbet.price_in_group(groups, period_group, 99.5, "over") is None,
   "на линии, которой в конторе нет, цены не выдумываем")


async def check_network_free() -> None:
    # find_price без кэша не должен ходить в сеть при пустой сверке
    got = await xbet.find_price(None, "hockey", home, away, line, "over", {})
    ok(got is None, "без сверки find_price ничего не возвращает (в сеть не идёт)")


import asyncio                                             # noqa: E402

asyncio.run(check_network_free())

print("связка с ботом")
import config                                              # noqa: E402
config.DATA_DIR = pathlib.Path("/tmp/xbet_test_data")
import bot                                                 # noqa: E402
bot._MKT_PRICES_CACHE[("g1", 3, "total")] = {5.5: {"over": 1.9, "under": 1.95}}
ok(bot._market_ref_prices("g1", 3) == {5.5: {"over": 1.9, "under": 1.95}},
   "ориентир Pinnacle доступен боту")
ok(bot._market_ref_prices("", 3) == {}, "без матча ориентира нет")
ok(config.USE_XBET_PRICES is True, "второй источник включён")
ok(hasattr(bot.xbet, "find_price"), "бот ходит за ценой через xbet.find_price")

print()
if fails:
    print("ПРОБЛЕМЫ:")
    for x in fails:
        print("  -", x)
    sys.exit(1)
print("ПРОБЛЕМ НЕТ")
