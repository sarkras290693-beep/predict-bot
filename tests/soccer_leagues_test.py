#!/usr/bin/env python3
"""Проверка полного списка футбольных лиг и окна опроса (31.12).

Владелец попросил: «важно, чтобы все лиги, которые есть на ESPN, работали».
Список лиг теперь полный (206 рабочих слагов), но все сразу опрашивать нельзя:
ESPN отвечает 403 на такую частоту. Поэтому идём по кругу окнами.

Проверяем:
1. Лиг много и у каждой есть название и средний тотал.
2. За несколько сканов окно обходит ВСЕ лиги и не повторяется.
3. Лига, где прямо сейчас идёт матч, попадает в скан даже вне окна.
4. Порог углов — 55 % (вариант 3 владельца) и ожидание 12 углов.
"""
from __future__ import annotations

import pathlib
import sys
from types import SimpleNamespace

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

problems: list[str] = []


def check(name: str, ok: bool, extra: str = "") -> None:
    print(f"  {'ок  ' if ok else 'ПЛОХ'} {name}" + (f" · {extra}" if extra else ""))
    if not ok:
        problems.append(name)


import config  # noqa: E402
import bot  # noqa: E402

print("1) список лиг")
leagues = config.SOCCER_LEAGUES
check("лиг не меньше 200", len(leagues) >= 200, f"{len(leagues)}")
bad = [k for k, v in leagues.items() if not (v.get("name") and float(v.get("avg_total") or 0) > 0)]
check("у каждой лиги есть название и средний тотал", not bad, ", ".join(bad[:5]))
for slug in ("eng.1", "esp.2", "ita.2", "ger.2", "ksa.1", "jpn.1", "aus.1", "caf.champions",
             "afc.champions", "conmebol.libertadores", "uefa.champions"):
    check(f"лига {slug} на месте", slug in leagues)

print("2) окно опроса обходит все лиги по кругу")
state = SimpleNamespace(stats={}, last_games=[])
seen: set[str] = set()
scans = 0
while scans < 12:
    picked = [lg for lg, _ in bot._soccer_pick(state)]
    scans += 1
    check_once = len(picked) == int(config.SOCCER_SCAN_WINDOW)
    seen |= set(picked)
    if len(seen) >= len(leagues):
        break
check("за один скан — ровно окно лиг", check_once, f"{len(picked)}")
check("за несколько сканов покрыты все лиги", len(seen) == len(leagues),
      f"{len(seen)} из {len(leagues)} за {scans} сканов")
check("лиги не повторяются внутри одного скана", len(set(picked)) == len(picked))

print("3) живой матч вне окна всё равно проверяется")
state2 = SimpleNamespace(stats={"soccer_rr": 0}, last_games=[])
first = [lg for lg, _ in bot._soccer_pick(state2)]
out_of_window = next(k for k in leagues if k not in first)
live_game = SimpleNamespace(sport="soccer", state="live", ref={"league_key": out_of_window})
state2.last_games = [live_game]
picked2 = [lg for lg, _ in bot._soccer_pick(state2)]
check(f"лига с идущим матчем ({out_of_window}) попала в скан", out_of_window in picked2)

print("4) углы: порог владельца")
check("порог углов 55%", abs(float(config.CORNERS_MIN_P) - 0.55) < 1e-9, str(config.CORNERS_MIN_P))
check("ожидаем 12+ углов", abs(float(config.CORNERS_MIN_EXP) - 12.0) < 1e-9, str(config.CORNERS_MIN_EXP))
exc = (getattr(config, "LIVE_POLICY_EXCEPTIONS", {}) or {}).get(("soccer", "corners")) or {}
check("исключение в политике лайва тоже 55%",
      abs(float(exc.get("min_p") or 0) - 0.55) < 1e-9, str(exc.get("min_p")))

print()
if problems:
    print("=== ОШИБКИ ===")
    for p in problems:
        print(" ✘", p)
    sys.exit(1)
print("ПРОБЛЕМ НЕТ")
