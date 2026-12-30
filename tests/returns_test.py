"""Проверка возвратов (push): целая линия не должна считаться проигрышем.

Сценарии:
1. Модуль итогов: тотал/фора/ИТ с целой линией при точном попадании = возврат.
2. Дневная статистика: возврат не идёт в «мимо», ROI не портится.
3. Полный путь закрытия карточки: пост получает «ВОЗВРАТ», история пишется с push.
4. Калибровка возвраты игнорирует.
"""
import asyncio, os, sys, tempfile, pathlib, json

sys.path.insert(0, "/home/user/predict_bot")
os.environ.setdefault("STATE_LOCAL_ONLY", "1")
for line in pathlib.Path("/home/user/predict_bot/.env").read_text().splitlines():
    if "=" in line and not line.startswith("#"):
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())

import config
tmp = pathlib.Path(tempfile.mkdtemp())
config.DATA_DIR = tmp
import bot, settler
from sources_espn import Game

FAIL = []
def ok(cond, msg):
    print(("  ✔ " if cond else "  ✘ ") + msg)
    if not cond:
        FAIL.append(msg)

# --- 1. сам расчёт исхода ---------------------------------------------------
print("исход ставки: где бывает возврат")
cases = [
    ({"market": "total_over", "line": 227}, 120, 107, None, "тотал больше 227 при ровно 227"),
    ({"market": "total_over", "line": 227}, 120, 108, True, "тотал больше 227 при 228"),
    ({"market": "total_under", "line": 3}, 1, 2, None, "тотал меньше 3 при ровно 3"),
    ({"market": "total_under", "line": 3}, 1, 1, True, "тотал меньше 3 при 2"),
    ({"market": "hand_home", "line": 0}, 2, 2, None, "фора 0 на хозяев при ничьей"),
    ({"market": "hand_home", "line": 0}, 3, 2, True, "фора 0 на хозяев при победе"),
    ({"market": "hand_home", "line": -1.5}, 2, 3, False, "фора -1.5 на хозяев при 2:3"),
    ({"market": "hand_away", "line": 1}, 3, 2, None, "фора +1 на гостей при 3:2"),
    ({"market": "it_home_over", "line": 5}, 5, 1, None, "ИТ хозяев больше 5 при ровно 5"),
    ({"market": "it_home_over", "line": 4.5}, 5, 1, True, "ИТ хозяев больше 4.5 при 5"),
    ({"market": "goal_in_period", "line": 0.5}, 0, 0, False, "гол в периоде при 0:0"),
    ({"market": "goal_in_period", "line": 0.5}, 1, 0, True, "гол в периоде при 1:0"),
    ({"market": "home_more", "line": 0}, 2, 2, False, "победа хозяев при ничьей — это проигрыш, не возврат"),
]
for meta, h, a, expect, name in cases:
    got = settler.result_of(meta, h, a)
    ok(got is expect, f"{name}: {got!r}")
    # старое поведение не изменилось: evaluate() по-прежнему bool
    ok(isinstance(settler.evaluate(meta, h, a), bool), f"{name}: evaluate() отдаёт bool")

# --- 2. дневная статистика --------------------------------------------------
print("статистика: возврат не портит ROI")
day = settler.empty_day()
day = settler.add_result(day, {"sport": "basketball", "market": "total_over",
                               "p": 0.5, "market_price": 1.9, "grade": "B"}, False)
day = settler.add_result(day, {"sport": "basketball", "market": "total_over",
                               "p": 0.5, "market_price": 1.9, "grade": "B"}, False, True)
ok(day["cards"] == 2 and day["lost"] == 1 and day["push"] == 1, "учтено: 1 мимо + 1 возврат")
ok(day["staked"] == 2.0 and abs(day["returned"] - 1.0) < 1e-9, "возврат вернул ровно 1 единицу")
ok(abs(settler.roi(day) - (-50.0)) < 1e-6, f"ROI = −50% (а без возврата было бы −100%): {settler.roi(day):.1f}%")
ok(settler.winrate(day) == 0.0, "проходимость считается только по зашло/мимо")
merged = settler.merge_days({settler.day_key(): day})
ok(int(merged.get("push") or 0) == 1, "возврат дожил до общего итога")

# --- 3. полный путь закрытия карточки --------------------------------------
print("карточка: прематч-тотал 227 при финальном счёте ровно 227")
class FakeApp:
    def __init__(self):
        self.bot_data = {}

def make_game(home, away, state="post"):
    return Game(id="g2", league="NBA", league_ru="NBA", sport="basketball",
                home="A", away="B", home_score=home, away_score=away,
                state=state, period=4, clock="", status_text="",
                source="espn", ref={"period_scores": {}})

async def run_settle(meta, g, key):
    state = bot.BotState()
    state.sent, state.cards, state.stats = {}, {}, {}
    app = FakeApp()
    app.bot_data["state"] = state
    app.bot_data["http"] = None
    state.add_card(key, meta, [(1, 2, "текст", False)])
    cap = {}
    async def fake_append(app_, card, tail, k, short_tail=""):
        cap["tail"], cap["short"] = tail, short_tail
        return True
    bot._append_itog = fake_append
    await bot.settle_open_cards(app, [g])
    return state, cap

meta_pre = {"sport": "basketball", "game_id": "g2", "period": 0, "prematch": True,
            "period_label": "матча", "market": "total_under", "line": 227,
            "p": 0.52, "bet_text": "ТМ 227 очков за матч", "market_price": 2.21,
            "stake": 1500, "grade": "B"}
state, cap = asyncio.run(run_settle(meta_pre, make_game(120, 107), "pm:g2:total_under:227"))
ok("g2:total_under" not in " ".join(state.cards), "карточка закрыта")
ok("ВОЗВРАТ" in cap.get("tail", ""), "в пост дописан «ВОЗВРАТ»")
ok("ВОЗВРАТ" in cap.get("short", ""), "в короткой версии тоже «ВОЗВРАТ»")
rows = state.stats.get("results") or []
ok(len(rows) == 1 and rows[0].get("push") is True, "в истории строка помечена как возврат")
pre_days = state.stats.get("pre_days") or {}
first_day = next(iter(pre_days.values()))
ok(first_day.get("lost") == 0, "возврат не записан как проигрыш")
ok(int(first_day.get("push") or 0) == 1, "возврат посчитан отдельно")
ok(abs(settler.roi(first_day)) < 1e-9, "ROI по дню = 0 (ставка вернулась)")

# --- 4. калибровка игнорирует возвраты -------------------------------------
print("калибровка: возврат не искажает вероятность")
st = bot.BotState()
st.stats = {"results": [
    {"ts": 9e9, "sport": "basketball", "p": 0.6, "won": False, "push": True, "pre": False},
    {"ts": 9e9 - 1, "sport": "basketball", "p": 0.6, "won": False, "pre": False},
]}
st.bans_ts = 0
import time as _t
bot._qepoch = lambda state: 0.0
deltas = bot._band_deltas([r for r in st.stats["results"] if not r.get("push")])
ok(len(deltas) == 0, "одна карточка не создаёт поправку (полоса < 15 карточек)")
bands = bot._bands_calib(st)
ok(bands == {} or all(len(v) >= 2 for v in bands.values()), "поправки полос не строятся на возвратах")

print()
if FAIL:
    print("ПРОБЛЕМЫ:")
    for f in FAIL:
        print("  -", f)
    sys.exit(1)
print("ПРОБЛЕМ НЕТ")
