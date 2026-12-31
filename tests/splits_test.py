#!/usr/bin/env python3
"""Прематч по последним играм на своей стороне (просьба владельца 31.12).

Правило: считаем не по таблице сезона, а по последним 10 домашним играм хозяев и
последним 10 гостевым играм гостей.

Проверяем на выдуманном расписании:
1. Берутся только завершённые матчи и только на нужной стороне.
2. Незавершённые (будущие) матчи не попадают.
3. Средние считаются по последним 10, а не по всем.
4. Счёт серии (В-Н-П) — по тем же последним 10.
5. Подпись для карточки собирается с названиями команд и цифрами.
"""
from __future__ import annotations

import asyncio
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

problems: list[str] = []


def check(name: str, ok: bool, extra: str = "") -> None:
    print(f"  {'ок  ' if ok else 'ПЛОХ'} {name}" + (f" · {extra}" if extra else ""))
    if not ok:
        problems.append(name)


import sources_espn  # noqa: E402
import bot  # noqa: E402
import config  # noqa: E402
from sources_espn import Game  # noqa: E402


def event(date: str, home_id: str, home_score, away_id: str, away_score, completed=True) -> dict:
    return {
        "date": date,
        "competitions": [{
            "status": {"type": {"completed": completed, "state": "post" if completed else "pre"}},
            "competitors": [
                {"homeAway": "home", "team": {"id": home_id},
                 "score": ({"value": home_score} if home_score is not None else {})},
                {"homeAway": "away", "team": {"id": away_id},
                 "score": ({"value": away_score} if away_score is not None else {})},
            ],
        }],
    }


# 12 прошедших домашних игр (id 1 дома) + 2 гостевых + 1 будущая
games = []
for i in range(12):
    games.append(event(f"2026-11-{i + 1:02d}T18:00Z", "1", 3.0, "2", 1.0))
games.append(event("2026-11-20T18:00Z", "2", 5.0, "1", 0.0))          # наша в гостях — не считаем
games.append(event("2026-11-21T18:00Z", "3", 4.0, "1", 1.0))          # тоже гости
games.append(event("2026-12-05T18:00Z", "1", None, "4", None, completed=False))   # ещё не играли

fake = {"events": games}


async def fake_fetch(session, url, **kw):
    return fake


sources_espn.fetch_json = fake_fetch          # подменяем сеть на выдуманные данные


async def main() -> None:
    print("1) дома у хозяев")
    h = await sources_espn.fetch_team_split(None, "soccer", "eng.1", "1", "home", 10)
    check("данные есть", bool(h))
    check("взято ровно 10 последних домашних игр", h and h["n"] == 10, f"{h and h['n']}")
    check("гостевые матчи не попали (иначе средняя съехала бы)",
          h and abs(h["gf"] - 3.0) < 1e-9 and abs(h["ga"] - 1.0) < 1e-9,
          f"{h and (h['gf'], h['ga'])}")
    check("будущий матч не попал", h and h["n"] == 10)

    print("2) в гостях у гостей")
    a = await sources_espn.fetch_team_split(None, "soccer", "eng.1", "1", "away", 10)
    check("гостевые берутся отдельно", a and a["n"] == 2, f"{a and a['n']}")
    check("средние по гостевым верные", a and abs(a["gf"] - 0.5) < 1e-9 and abs(a["ga"] - 4.5) < 1e-9,
          f"{a and (a['gf'], a['ga'])}")
    check("серия считается по тем же играм", a and a["w"] == 0 and a["l"] == 2,
          f"{a and (a['w'], a['d'], a['l'])}")

    print("3) подпись для карточки")
    g = Game(id="x", league="АПЛ", league_ru="АПЛ", sport="soccer",
             home="Зенит", away="Спартак", home_score=0, away_score=0,
             state="pre", period=0, clock="", status_text="", source="espn")
    line = bot._split_line(g, h, a)
    check("в подписи есть обе команды", "Зенит" in line and "Спартак" in line, line[:80])
    check("в подписи есть цифры", "3.0" in line and "1.0" in line)
    check("пустые данные — пустая подпись", bot._split_line(g, None, a) == "")

    print("4) правило: мало игр — считаем по таблице")
    few = {"n": 2, "gf": 1.0, "ga": 1.0}
    need = int(getattr(config, "SPLIT_MIN_GAMES", 4))
    check("порог игр задан", need >= 3, str(need))

    print("5) сколько игр берём")
    check("по умолчанию 10 игр", int(config.SPLIT_GAMES) == 10, str(config.SPLIT_GAMES))

    print("6) срез реально попадает в расчёт (а не только в подпись)")
    import prematch
    hs, as_ = (h["gf"] * h["n"], h["ga"] * h["n"], h["n"]), (a["gf"] * a["n"], a["ga"] * a["n"], a["n"])
    eh, ea = prematch.expected_goals(2.7, hs, as_, 1.0)
    check("ожидаемые голы похожи на срез (хозяева)", 0.8 <= eh <= 3.2, f"{eh:.2f}")
    check("ожидаемые голы похожи на срез (гости)", 0.5 <= ea <= 2.6, f"{ea:.2f}")
    bh = bot._totals((110.6, 110.7, 82))
    check("баскетбольная таблица переводится в суммы", bh == (110.6 * 82, 110.7 * 82, 82), str(bh))
    ebh, eba = prematch.expected_goals(220.0, bh, bot._totals((117.0, 111.5, 82)), 1.0)
    check("баскетбол: ожидаем ~200+ очков, а не 15", 190 <= ebh + eba <= 250, f"{ebh + eba:.1f}")


asyncio.run(main())

print()
if problems:
    print("=== ОШИБКИ ===")
    for p in problems:
        print(" ✘", p)
    sys.exit(1)
print("ПРОБЛЕМ НЕТ")
