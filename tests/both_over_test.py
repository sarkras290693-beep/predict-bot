"""Владелец 31.12: в хоккее «обе больше 1.5» (по одной шайбе мало) и кф не ниже 1.60.

Проверяем:
1. ставка «обе больше линии» появляется, когда цифры ждут больше линии у обеих;
2. не появляется, когда хотя бы у одной команды по цифрам меньше;
3. учёт итогов считает её правильно (у каждой больше линии);
4. коэффициент ниже 1.60 в прематч не берём.
"""
import asyncio, sys
sys.path.insert(0, "/home/user/predict_bot")

import pathlib
import config, prematch, settler

FAIL = []


def ok(cond, msg):
    print(("  ок   " if cond else "  ✘   ") + msg)
    if not cond:
        FAIL.append(msg)


FAKE = []


async def fake_groups(session, sport, league_ru, home, away):
    return FAKE


prematch.market_groups = fake_groups


async def hockey(hs, as_, line=2.5, p_market=0.40):
    FAKE[:] = [{"kind": "both_over", "line": line, "p_market": p_market}]
    return await prematch.evaluate(None, None, "hockey", "NHL", "Хозяева", "Гости",
                                   0.0, "1", 6.15, hs, as_, home_boost=1.0)


async def main():
    print("1) цифры за «обе больше линии»")
    # 3.5 и 3.3 шайбы в среднем — обе команды должны пробивать 2.5
    picks = await hockey((45.0, 18.0, 10), (42.0, 20.0, 10), p_market=0.26)
    got = [p for p in picks if p.market == "both_over"]
    ok(bool(got), "ставка «обе больше» есть" + ("" if got else " — не появилась"))
    if got:
        print("   ", got[0].bet_text, "· кф", round(got[0].price, 2),
              "· наша", f"{got[0].p * 100:.0f}%", "· запас", f"{got[0].edge * 100:+.0f}%")

    print("2) цифры против — ставки нет")
    picks = await hockey((15.0, 30.0, 10), (14.0, 31.0, 10))
    ok(not [p for p in picks if p.market == "both_over"],
       "при слабых командах «обе больше» не выходит")

    print("3) учёт итогов")
    meta = {"market": "both_over", "line": 1.5}
    ok(settler.result_of(meta, 2, 2) is True, "2:2 — зашло (у каждой больше 1.5)")
    ok(settler.result_of(meta, 2, 1) is False, "2:1 — мимо (у гостей одна)")
    meta25 = {"market": "both_over", "line": 2.5}
    ok(settler.result_of(meta25, 3, 4) is True, "3:4 — зашло для линии 2.5")
    ok(settler.result_of(meta25, 3, 2) is False, "3:2 — мимо для линии 2.5")
    ok("both_over" in settler.SETTLEABLE, "рынок есть в списке расчётных")

    print("4) минимальный коэффициент")
    floor = float(getattr(config, "PREMARKET_MIN_ODDS", 0))
    ok(abs(floor - 1.60) < 1e-9, f"порог 1.60 ({floor})")
    src = pathlib.Path("/home/user/predict_bot/prematch.py").read_text()
    ok("PREMARKET_MIN_ODDS" in src, "в расчёте есть отсечка по минимальному кф")
    # цена 1.52 (p_market 0.66) — такой кф не берём
    picks = await hockey((45.0, 18.0, 10), (42.0, 20.0, 10), p_market=0.66)
    ok(not [p for p in picks if p.market == "both_over"],
       "кф 1.52 не берём")


asyncio.run(main())

print()
if FAIL:
    print("=== ОШИБКИ ===")
    for f in FAIL:
        print(" ✘", f)
    sys.exit(1)
print("ПРОБЛЕМ НЕТ")
