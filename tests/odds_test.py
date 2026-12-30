"""Проверка поиска цены на рынке (Pinnacle): лига, матч, живой фид.

Главная ловушка, из-за которой лайв полгода шёл «по модели»: название лиги
«England - Premier League» совпадает и с «England - Premier League Corners»
(рынки угловых, матчей нет). Тест закрепляет, что берётся настоящая лига.
"""
import asyncio, os, sys

sys.path.insert(0, "/home/user/predict_bot")
import sources_odds as so

FAIL = []
def ok(cond, msg):
    print(("  ✔ " if cond else "  ✘ ") + msg)
    if not cond:
        FAIL.append(msg)

print("перевод американских коэффициентов")
ok(abs(so.american_to_decimal(-101) - 1.99) < 0.001, "-101 → 1.99")
ok(abs(so.american_to_decimal(150) - 2.5) < 0.001, "+150 → 2.50")
ok(so.american_to_decimal(0) is None, "0 — это отсутствие цены")

print("выбор лиги: производные отбрасываются")
leagues = [
    {"id": 5487, "name": "England - Premier League Corners", "matchupCount": 0},
    {"id": 1980, "name": "England - Premier League", "matchupCount": 76},
    {"id": 5488, "name": "England - Premier League Props", "matchupCount": 0},
    {"id": 5489, "name": "England - Premier League Team Props", "matchupCount": 0},
]
pick = so._pick_league(leagues, so.LEAGUE_HINTS["АПЛ"])
ok(pick and pick["name"] == "England - Premier League", f"АПЛ → {pick['name'] if pick else None}")

order = [{"id": 7, "name": "NBA Corners", "matchupCount": 0},
         {"id": 8, "name": "NBA Player Props", "matchupCount": 0},
         {"id": 4, "name": "NBA", "matchupCount": 120}]
pick = so._pick_league(order, ["NBA"])
ok(pick and pick["name"] == "NBA", f"NBA → {pick['name'] if pick else None}")

hockey = [{"id": 1, "name": "NHL Corners", "matchupCount": 0},
          {"id": 2, "name": "NHL", "matchupCount": 55}]
ok(so._pick_league(hockey, ["NHL"])["name"] == "NHL", "NHL → NHL")

ok(so._pick_league([], ["NBA"]) is None, "пустой список → None")
ok(so._pick_league([{"id": 1, "name": "Kontinental Hockey League", "matchupCount": 8}],
                   so.LEAGUE_HINTS["КХЛ"]) is not None, "КХЛ находится")

print("живой фид и предматчевый различаются")
ok(callable(getattr(so, "_markets_live", None)), "есть отдельный живой фид")
import inspect
sig = inspect.signature(so.find_price)
ok("live" in sig.parameters and sig.parameters["live"].default is False,
   "find_price(..., live=False) — по умолчанию прематч, как раньше")

print("живая цена на реальном матче (если есть сеть)")
async def net_check():
    import aiohttp
    async with aiohttp.ClientSession() as s:
        try:
            leagues = await so._leagues(s, "soccer")
            pick = so._pick_league(leagues, so.LEAGUE_HINTS["АПЛ"])
            if not pick:
                print("  · сети нет или лиги не отдаются — пропускаю")
                return
            ok(pick["name"] == "England - Premier League",
               f"боевой список лиг: выбрана {pick['name']}")
        except Exception as e:
            print(f"  · сети нет ({type(e).__name__}) — пропускаю")
asyncio.run(net_check())

print()
if FAIL:
    print("ПРОБЛЕМЫ:")
    for f in FAIL:
        print("  -", f)
    sys.exit(1)
print("ПРОБЛЕМ НЕТ")
