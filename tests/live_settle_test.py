"""Проверка закрытия карточек: лайв и прематч, отчёт «зашло/не зашло»."""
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
import bot
from sources_espn import Game

FAIL = []
def ok(cond, msg):
    print(("  ✔ " if cond else "  ✘ ") + msg)
    if not cond: FAIL.append(msg)

class FakeApp:
    def __init__(self):
        self.bot_data = {}

async def run_settle(card_meta, game, key):
    state = bot.BotState()
    state.sent = {}
    state.cards = {}
    state.stats = {}
    app = FakeApp()
    app.bot_data["state"] = state
    app.bot_data["http"] = None
    state.add_card(key, card_meta, [(111, 222, "текст карточки", False)])
    captured = {}
    async def fake_append(app_, card, tail, k, short_tail=""):
        captured["tail"] = tail
        captured["short"] = short_tail
        return True
    bot._append_itog = fake_append
    await bot.settle_open_cards(app, [game])
    return state, captured

def game(period=2, state="live", ps=None, home=20, away=18):
    return Game(id="g1", league="NBA", league_ru="NBA", sport="basketball",
                home="A", away="B", home_score=home, away_score=away,
                state=state, period=period, clock="", status_text="",
                source="espn", ref={"period_scores": ps or {1: (20, 18)}})

print("лайв: тотал 1-го отрезка больше 30.5, в отрезке 20:18 = 38")
meta = {"sport": "basketball", "game_id": "g1", "period": 1, "period_label": "1-й отрезок",
        "market": "total_over", "line": 30.5, "p": 0.55, "bet_text": "ТБ 30.5 очков",
        "market_price": 1.9, "stake": 1500}
state, cap = asyncio.run(run_settle(meta, game(), "g1:p1:total_over"))
ok("g1:p1:total_over" not in state.cards, "карточка закрыта и снята с учёта")
ok("ЗАШЛО" in cap.get("tail", ""), "в пост дописан итог «ЗАШЛО»")
ok(len(state.stats.get("results") or []) == 1, "результат попал в статистику")
ok((state.stats.get("days") or {}) != {}, "лайв-результат учтён в днях лайва")

print("лайв: ставка проиграла (21:15 = 36 < 40.5)")
meta2 = dict(meta, line=40.5)
state, cap = asyncio.run(run_settle(meta2, game(), "g1:p1:total_over"))
ok("НЕ ЗАШЛО" in cap.get("tail", ""), "в пост дописан итог «НЕ ЗАШЛО»")

print("прематч: фора +1 на хозяев, финал 3:3")
pm = {"sport": "soccer", "game_id": "g9", "period": 0, "prematch": True,
      "period_label": "матча", "market": "hand_home", "line": 1.0, "p": 0.5,
      "bet_text": "фора +1 на хозяев", "market_price": 2.3, "stake": 1500}
g9 = Game(id="g9", league="EPL", league_ru="АПЛ", sport="soccer", home="A", away="B",
          home_score=3, away_score=3, state="post", period=2, clock="", status_text="",
          source="espn", ref={})
state, cap = asyncio.run(run_settle(pm, g9, "pm:g9:hand_home:1.0"))
ok("pm:g9:hand_home:1.0" not in state.cards, "прематчевая карточка закрыта")
ok("ЗАШЛО" in cap.get("tail", ""), "прематч: итог «ЗАШЛО» дописан")
ok(len((state.stats.get("pre_days") or {})) == 1, "прематч-результат лёг в отдельную статистику")

print("незакрываемый рынок снимается без отчёта")
bad = {"sport": "basketball", "game_id": "g1", "period": 1, "market": "goal_next_5",
       "line": 0, "p": 0.5, "bet_text": "гол в ближ. 5 мин", "stake": 1500}
state, cap = asyncio.run(run_settle(bad, game(), "g1:p1:goal_next_5"))
ok("g1:p1:goal_next_5" not in state.cards and not cap, "карточка снята, итог не писан")

print()
print("ПРОБЛЕМЫ:", "нет" if not FAIL else FAIL)
