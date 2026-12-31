"""Правило владельца 31.12: в прематче идём ТОЛЬКО по цифрам.

Проверяем главное: ни одна опубликованная ставка не идёт против того, что
показывают последние игры на своей стороне. Цифры за хозяев — «победа гостей» и
фора на гостей не появляются, даже если коэффициент на гостей большой.
"""
import asyncio, sys
sys.path.insert(0, "/home/user/predict_bot")

import prematch
from prematch import expected_goals, _p_over, _p_1x2

FAIL = []


def ok(cond, msg):
    print(("  ок   " if cond else "  ✘   ") + msg)
    if not cond:
        FAIL.append(msg)


FAKE = []


async def fake_groups(session, sport, league_ru, home, away):
    return FAKE


prematch.market_groups = fake_groups


def grid():
    """Много вариантов цен: так точно найдётся, что публиковать."""
    out = []
    for price in (1.55, 1.7, 1.9, 2.2, 2.8, 3.5, 5.0):
        out.append({"kind": "total", "line": 2.5, "over": price, "under": price})
        out.append({"kind": "total", "line": 3.5, "over": price, "under": price})
        out.append({"kind": "team_total", "line": 1.5, "side": "home", "over": price, "under": price})
        out.append({"kind": "team_total", "line": 1.5, "side": "away", "over": price, "under": price})
        out.append({"kind": "spread", "line": -0.5, "home": price, "away": price})
        out.append({"kind": "ml", "home": price, "away": price, "draw": price})
        out.append({"kind": "btts", "p_market": 1.0 / price})
    return out


async def run(home_stats, away_stats, avg):
    return await prematch.evaluate(None, None, "soccer", "АПЛ", "Хозяева", "Гости",
                                   0.0, "1", avg, home_stats, away_stats, home_boost=1.0)


def against(pick, exp_h, exp_a, mean):
    """Ставка идёт против цифр?"""
    k = pick.market
    if k == "win_home":
        return exp_a > exp_h
    if k == "win_away":
        return exp_h > exp_a
    if k == "total_over":
        return mean < float(pick.line)
    if k == "total_under":
        return mean > float(pick.line)
    if k == "it_home_over":
        return exp_h < float(pick.line)
    if k == "it_away_over":
        return exp_a < float(pick.line)
    if k == "hand_home":
        return exp_h < exp_a - 0.5
    if k == "hand_away":
        return exp_a < exp_h - 0.5
    if k == "btts":
        return exp_h < 0.5 or exp_a < 0.5
    return False


async def main():
    cases = [
        ("хозяева сильно сильнее", (30.0, 10.0, 10), (10.0, 30.0, 10), 3.0),
        ("гости сильнее", (10.0, 25.0, 10), (28.0, 12.0, 10), 3.0),
        ("обе команды результативные", (35.0, 15.0, 10), (33.0, 17.0, 10), 3.0),
        ("обе сухие, мало голов", (12.0, 6.0, 10), (10.0, 8.0, 10), 1.5),
        ("ровные команды", (20.0, 20.0, 10), (20.0, 20.0, 10), 2.7),
    ]
    total_picks = 0
    for name, hs, as_, avg in cases:
        FAKE[:] = grid()
        picks = await run(hs, as_, avg)
        exp_h, exp_a = expected_goals(avg, hs, as_, 1.0)
        mean = exp_h + exp_a
        bad = [p for p in picks if against(p, exp_h, exp_a, mean)]
        total_picks += len(picks)
        print(f"{name}: ждём {exp_h:.2f}+{exp_a:.2f}={mean:.2f}, ставок {len(picks)}")
        ok(not bad,
           f"{name}: нет ставок против цифр"
           + ("" if not bad else f" — плохие: {[(p.market, p.line) for p in bad][:4]}"))

    print("проверка объёма")
    ok(total_picks > 0, f"ставки вообще появляются ({total_picks})")

    print("отдельно: цифры за хозяев — на гостей ничего")
    FAKE[:] = grid()
    hs, as_ = (30.0, 10.0, 10), (8.0, 32.0, 10)
    picks = await run(hs, as_, 3.0)
    kinds = [p.market for p in picks]
    ok("win_away" not in kinds, "«победа гостей» нет")
    ok("hand_away" not in kinds, "форы на гостей нет")

    print("отдельно: цифры за гостей — на хозяев ничего")
    picks = await run(as_, hs, 3.0)
    kinds = [p.market for p in picks]
    ok("win_home" not in kinds, "«победа хозяев» нет")
    ok("hand_home" not in kinds, "форы на хозяев нет")


asyncio.run(main())

print()
if FAIL:
    print("=== ОШИБКИ ===")
    for f in FAIL:
        print(" ✘", f)
    sys.exit(1)
print("ПРОБЛЕМ НЕТ")
