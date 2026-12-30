"""Закрытие карточек по протоколу, когда матч пропал из выдачи (все виды спорта)."""
import asyncio, os, sys, tempfile, pathlib

sys.path.insert(0, "/home/user/predict_bot")
os.environ.setdefault("STATE_LOCAL_ONLY", "1")
for line in pathlib.Path("/home/user/predict_bot/.env").read_text().splitlines():
    if "=" in line and not line.startswith("#"):
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())

import config
config.DATA_DIR = pathlib.Path(tempfile.mkdtemp())
import bot

FAIL = []
def ok(c, m):
    print(("  ✔ " if c else "  ✘ ") + m)
    if not c: FAIL.append(m)

class FakeApp:
    def __init__(self):
        self.bot_data = {}

async def settle(meta, summ_basket=None, summ_hockey=None, summ_soccer=None):
    state = bot.BotState()
    state.cards, state.stats, state.sent = {}, {}, {}
    app = FakeApp(); app.bot_data["state"] = state; app.bot_data["http"] = object()
    key = f"k{len(state.cards)}"
    state.add_card(key, meta, [(111, 222, "текст", False)])
    captured = {}
    async def fake_append(app_, card, tail, k, short_tail=""):
        captured["tail"] = tail
        return True
    bot._append_itog = fake_append
    if summ_basket is not None:
        async def f(session, lg, ev): return summ_basket
        bot.fetch_basketball_summary = f
    if summ_hockey is not None:
        async def f(session, ev): return summ_hockey
        bot.fetch_nhl_summary = f
    if summ_soccer is not None:
        async def f(session, lg, ev): return summ_soccer
        bot.fetch_soccer_summary = f
    # матча в выдаче нет вовсе
    await bot.settle_open_cards(app, [])
    return state, captured, key

print("баскетбол, прематч: матч пропал, протокол даёт 112:104 (итого 216)")
meta = {"sport": "basketball", "game_id": "401918095", "period": 0, "prematch": True,
        "period_label": "матча", "market": "total_over", "line": 214.5, "p": 0.52,
        "bet_text": "ТБ 214.5 очков", "market_price": 1.95, "stake": 1500,
        "src": {"event_id": "401918095", "league_key": "nba"}}
summ = {"completed": True, "periods": {1: (28, 26), 2: (27, 25), 3: (29, 27), 4: (28, 26)},
        "final": (112, 104)}
state, cap, key = asyncio.run(settle(meta, summ_basket=summ))
ok(key not in state.cards, "прематч-карточка баскетбола закрыта по протоколу")
ok("ЗАШЛО" in cap.get("tail", ""), "итог «ЗАШЛО» дописан")
ok(len(state.stats.get("pre_days") or {}) == 1, "результат ушёл в статистику прематча")

print("баскетбол, матч ещё не закончен — не закрываем")
summ_live = {"completed": False, "periods": {1: (28, 26)}, "final": (28, 26)}
state, cap, key = asyncio.run(settle(meta, summ_basket=summ_live))
ok(key in state.cards and not cap, "карточка осталась открытой, итог не писан")

print("хоккей, лайв: 2-й период 1:2, протокол подтверждает конец матча")
mh = {"sport": "hockey", "game_id": "401893027", "period": 2, "period_label": "2-го периода",
      "market": "total_over", "line": 1.5, "p": 0.5, "bet_text": "ТБ 1.5 шайб",
      "market_price": 2.0, "stake": 1500, "src": {"event_id": "401893027", "league_key": ""}}
summ_h = {"completed": True, "periods": {1: (1, 0), 2: (1, 2), 3: (0, 1), 4: (0, 0)}, "final": (2, 3)}
state, cap, key = asyncio.run(settle(mh, summ_hockey=summ_h))
ok(key not in state.cards, "карточка хоккея закрыта по протоколу")
ok("ЗАШЛО" in cap.get("tail", ""), "3 шайбы в периоде > 1.5 — «ЗАШЛО»")

print("футбол, прематч: 3:1 по таймам")
mf = {"sport": "soccer", "game_id": "401879186", "period": 0, "prematch": True,
      "period_label": "матча", "market": "hand_home", "line": -0.5, "p": 0.55,
      "bet_text": "фора -0.5 на хозяев", "market_price": 2.1, "stake": 1500,
      "src": {"event_id": "401879186", "league_key": "eng.1"}}
state, cap, key = asyncio.run(settle(mf, summ_soccer={"completed": True, "halves": {1: (2, 0), 2: (1, 1)}}))
ok(key not in state.cards and "ЗАШЛО" in cap.get("tail", ""), "футбольный прематч закрыт по протоколу")

print()
print("ПРОБЛЕМЫ:", "нет" if not FAIL else FAIL)
