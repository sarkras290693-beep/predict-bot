#!/usr/bin/env python3
"""Проверка отдельного канала для футбольных угловых (31.12).

Что проверяем:
1. Карточка на углы адресуется в свой канал, а не в общий лайв.
2. Пока канал угловых не привязан — карточка не уходит в общий канал
   (владелец просил угловые отдельно), и причина видна в посте.
3. Итоги по угловым пишутся в отдельную статистику (свой банк, своя
   проходимость) и не разбавляют статистику лайва.
4. Сводка угловых считает день и «за всё время» по своим строкам.
"""
from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

problems: list[str] = []


def check(name: str, ok: bool, extra: str = "") -> None:
    print(f"  {'ок  ' if ok else 'ПЛОХ'} {name}" + (f" · {extra}" if extra else ""))
    if not ok:
        problems.append(name)


import config  # noqa: E402
import settler  # noqa: E402

TMP = pathlib.Path(tempfile.mkdtemp(prefix="corners-"))
config.DATA_DIR = TMP

import bot  # noqa: E402

print("1) куда идёт карточка")
corners_meta = {"sport": "soccer", "unit": "corners", "market": "total_over", "line": 9.5}
live_meta = {"sport": "soccer", "market": "total_over", "line": 2.5}
config.CHANNEL = "-1001111111111"
config.CORNERS_CHANNEL = ""
check("без привязки угловые никуда не идут", bot._channel_for(corners_meta) == "")
bot._bind_corners_chat(-1002222222222)
check("после привязки угловые идут в свой канал",
      bot._channel_for(corners_meta) == "-1002222222222",
      bot._channel_for(corners_meta))
check("обычная карточка остаётся в общем канале",
      bot._channel_for(live_meta) == config.CHANNEL)

print("2) проверка «пост уже есть в канале»")
card = {"meta": corners_meta, "refs": [[-1001111111111, 5]]}
check("пост в общем канале не считается постом в канале угловых",
      bot._has_channel_ref(card) is False)
card2 = {"meta": corners_meta, "refs": [[-1002222222222, 7]]}
check("пост в канале угловых считается", bot._has_channel_ref(card2) is True)

print("3) отдельная статистика")
now = time.time()
state = bot.BotState.__new__(bot.BotState)
state.stats = {"epoch": 0.0, "results": [], "days": {}, "corners_results": [],
               "corners_days": {}}
state.cards = {}
meta_c = dict(corners_meta, game_id="1", period=1, bet_text="угловые больше 9.5",
              p=0.6, grade="B", odds=1.66, card_key="1:corners")
bot._register_card_result(state, meta_c, True, 12, now, "1:corners", False)
check("итог по угловым не попал в лайв-историю", len(state.stats["results"]) == 0)
check("итог по угловым лёг в свою историю", len(state.stats["corners_results"]) == 1)
check("дневная статистика лайва не тронута", not state.stats["days"])

meta_l = dict(live_meta, game_id="2", period=1, bet_text="тотал больше 2.5",
              p=0.6, grade="B", card_key="2:p1:total_over:2.5")
bot._register_card_result(state, meta_l, False, 1, now, "2:p1:total_over:2.5", False)
check("обычная ставка по-прежнему идёт в лайв-историю", len(state.stats["results"]) == 1)

print("4) сводка угловых")
text = settler.corners_summary(state.stats["corners_results"], epoch=0.0,
                               bank=100000, stake=1000)
check("в сводке есть заголовок угловых", "УГЛОВЫЕ" in text)
check("в сводке есть банк угловых", "Банк угловых" in text)
check("в сводке нет ставок лайва (1 зашло, 0 мимо)", "Зашло: *1*" in text, text.splitlines()[4])
check("сводка не пустая без данных",
      "нет закрытых прогнозов" in settler.corners_summary([], epoch=0.0))

print("5) лиги с угловыми добавлены в конфиг")
for slug in ("ksa.1", "rsa.1", "eng.1", "aus.1", "ind.1"):
    check(f"лига {slug} есть", slug in config.SOCCER_LEAGUES)

print()
if problems:
    print("=== ОШИБКИ ===")
    for p in problems:
        print(" ✘", p)
    sys.exit(1)
print("ПРОБЛЕМ НЕТ")
