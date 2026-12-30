"""Ставка встаёт на линию, которая есть в конторе — и получает её цену.

Проблема, которую это лечит (30.12): модель называла линию 50.5 очков на
четверть, а у Pinnacle на этот отрезок стоят 47.5/49.5. Цену найти было нельзя,
карточка уходила с расчётным кэфом «по модели от 1.55» — цифрой, которой в
конторе нет. Из 1850 итогов реальная цена была всего у 53 (3%).

Теперь бот сначала спрашивает у конторы, какие линии есть на этот отрезок, и
считает вероятности ровно для них.

Проверяем:
1) лестница строится точно по линиям конторы (ничего своего не добавляется);
2) при выборе ставки линия берётся из линий конторы, а не из расчётной;
3) если линии конторы далеко от нашей — ставим на её линию;
4) без линий конторы всё работает как раньше (расчётная линия).
"""
from __future__ import annotations

import os
import pathlib
import sys
import tempfile
import types

sys.path.insert(0, "/home/user/predict_bot")
os.environ.setdefault("STATE_LOCAL_ONLY", "1")

import config                                             # noqa: E402

config.DATA_DIR = pathlib.Path(tempfile.mkdtemp())
import bot                                                # noqa: E402
import signals                                            # noqa: E402

fails: list[str] = []


def ok(cond: bool, text: str) -> None:
    print(("  ✔ " if cond else "  ✘ ") + text)
    if not cond:
        fails.append(text)


class F:                                   # прогноз отрезка для баскетбола
    exp_points = 49.5
    home_exp = 25.0
    away_exp = 24.5
    exp_remaining = 12.0
    sd_total = 9.0
    note = ""
    remaining_min = 6.0


f = F()
mean = bot._seg_mean(f, "basketball")
sd = bot._total_sd(f, "basketball")

print("лестница ровно по линиям конторы")
lines = [47.5, 49.5, 51.5]
legs = bot._ladder_from_lines(lines, mean, sd, 1500)
got = [l["line"] for l in legs]
ok(got, f"лестница не пустая: {got}")
ok(all(l in lines for l in got), "в лестнице только линии конторы")
ok(abs(bot._prob_over(47.5, mean, sd) - legs[0]["p"]) < 1e-9,
   "вероятность посчитана для линии конторы, а не для нашей")
ok(all(l["odds"] >= config.MIN_ODDS - 1e-9 for l in legs), "кэфы не ниже 1.50")

print("ставка выбирается из линий конторы")
meta_factory = lambda line, p, market="total_over": {       # noqa: E731
    "line": float(line), "p": float(p), "market": market,
    "bet_text": f"тотал больше {line:.1f}"}
base_legs = bot._ladder(mean, sd, 1.0, 1500)
pick_meta = {"line": 50.5, "p": 0.66, "market": "total_over",
             "bet_text": "тотал больше 50.5"}
legs2, pick2, grade = bot._apply_selection(
    f, "basketball", base_legs, pick_meta, signals.Tilt(), 0.0,
    meta_factory=meta_factory, step=1.0, market_lines=lines)
ok(legs2 and all(l["line"] in lines for l in legs2), "лестница — линии конторы")
ok(pick2 and float(pick2["line"]) in lines,
   f"ставка встала на линию конторы: {pick2.get('line')}")
ok(pick2 and abs(float(pick2["line"]) - 50.5) > 1e-6,
   "нашей линии 50.5 в конторе нет — ставка сдвинулась на её линию")

print("далёкая линия конторы тоже используется")
far = [44.5, 46.5]
legs3, pick3, _ = bot._apply_selection(
    f, "basketball", base_legs, pick_meta, signals.Tilt(), 0.0,
    meta_factory=meta_factory, step=1.0, market_lines=far)
ok(pick3 and float(pick3["line"]) in far,
   f"ставка на линии конторы даже когда она далеко: {pick3.get('line')}")

print("если по линиям конторы кэф ниже 1.50 — остаёмся на расчётной")
cheap = [42.5, 43.5]
legs5, pick5, _ = bot._apply_selection(
    f, "basketball", base_legs, pick_meta, signals.Tilt(), 0.0,
    meta_factory=meta_factory, step=1.0, market_lines=cheap)
ok(pick5 and float(pick5["line"]) not in cheap,
   f"дешёвые линии конторы не берём, ставим по модели: {pick5.get('line')}")

print("без линий конторы — как раньше")
legs4, pick4, _ = bot._apply_selection(
    f, "basketball", base_legs, pick_meta, signals.Tilt(), 0.0,
    meta_factory=meta_factory, step=1.0, market_lines=[])
ok(any(abs(l["line"] - 50.5) < 1e-6 for l in legs4),
   "расчётная линия 50.5 осталась в лестнице")

print("флаг и настройка")
ok(config.SNAP_TO_MARKET_LINES is True, "SNAP_TO_MARKET_LINES включён")
ok(config.ONE_BET_PER_PERIOD is True, "правило «одна ставка на отрезок» на месте")

print()
if fails:
    print("ПРОБЛЕМЫ:")
    for x in fails:
        print("  -", x)
    sys.exit(1)
print("ПРОБЛЕМ НЕТ")
