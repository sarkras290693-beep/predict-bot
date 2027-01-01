#!/usr/bin/env python3
"""Проверки по решению владельца 30.12:

1. В посте есть блок «ВАРИАНТЫ» — все рынки с процентами, выбранный помечен.
2. Индивидуальные тоталы команд есть у хоккея и футбола (у баскетбола были).
3. Ставка = самый вероятный вариант, по которому кэф не ниже 1.50.
4. Порог публикации 55%: ниже — карточка не выходит вовсе, прематч не задет.
"""
from __future__ import annotations

import os
import pathlib
import sys
import tempfile

sys.path.insert(0, "/home/user/predict_bot")
os.environ.setdefault("STATE_LOCAL_ONLY", "1")
for line in pathlib.Path("/home/user/predict_bot/.env").read_text().splitlines():
    if "=" in line and not line.startswith("#"):
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())

import config  # noqa: E402

config.DATA_DIR = pathlib.Path(tempfile.mkdtemp(prefix="variants_"))
import bot  # noqa: E402
from predictor import QuarterForecast, SegmentForecast  # noqa: E402
from sources_espn import Game  # noqa: E402

FAIL: list[str] = []


def ok(cond: bool, msg: str) -> None:
    print(("  ✔ " if cond else "  ✘ ") + msg)
    if not cond:
        FAIL.append(msg)


def variants_of(text: str, meta: dict) -> list[dict]:
    return meta.get("variants") or []


def check_block(name: str, text: str, meta: dict, want_it: bool) -> None:
    vs = variants_of(text, meta)
    card = bot._short_text(meta)          # именно это уходит в канал
    ok("ВАРИАНТЫ" in card, f"{name}: блок «варианты» есть в карточке канала")
    block = [ln for ln in card.splitlines() if ln.startswith("├")]
    ok(bool(block) and all("по модели от" in ln for ln in block),
       f"{name}: у каждого варианта подписано «по модели от …», а не голый «кф»")
    ok(all("· кф " not in ln for ln in block),
       f"{name}: расчётная цена не выдаётся за котировку конторы")
    # выплата должна совпадать с показанным кэфом: 1 500 × 1.74 = 2 610 ₽
    money = [ln for ln in card.splitlines() if ln.startswith("💰")]
    if money:
        import re as _re
        m = _re.search(r"от (\d+\.\d+) · \d+% · 1 500 ₽ → ([\d\s]+) ₽", money[0])
        if m:
            shown = float(m.group(1))
            paid = float(m.group(2).replace(" ", ""))
            ok(abs(paid - 1500 * shown) <= 1,
               f"{name}: выплата посчитана по той же цене, что в карточке "
               f"({paid:.0f} = 1 500 × {shown})")
    ok(len(vs) >= 3, f"{name}: вариантов {len(vs)} (нужно ≥3)")
    picks = [v for v in vs if v.get("pick")]
    ok(len(picks) == 1, f"{name}: выбран ровно один вариант ({len(picks)})")
    if picks:
        best = max((v for v in vs if not v.get("odds") or v["odds"] >= config.MIN_ODDS - 1e-9),
                   key=lambda v: v["p"])
        ok(abs(picks[0]["p"] - best["p"]) < 1e-6,
           f"{name}: выбран самый вероятный из доступных по кэфу "
           f"({picks[0]['p']:.2f} против {best['p']:.2f})")
        ok(picks[0]["odds"] >= config.MIN_ODDS - 1e-9,
           f"{name}: кэф выбранного {picks[0]['odds']:.2f} ≥ {config.MIN_ODDS}")
    if want_it:
        def is_it(v):
            lab = str(v["label"]).lower()
            return "итб" in lab or "индивидуальный тотал" in lab

        ok(any(is_it(v) for v in vs), f"{name}: есть индивидуальный тотал команды")
        ok(any(is_it(v) for v in vs[:4]),
           f"{name}: он виден в первых четырёх строках")


# ---------------------------------------------------------------- хоккей ---
print("хоккей")
hg = Game(id="T1", league="NHL", league_ru="NHL", sport="hockey",
          home="Seattle Kraken", away="Philadelphia Flyers",
          home_score=0, away_score=0, state="live", period=2, clock="20:00",
          status_text="2-й период", source="espn", ref={"period_scores": {}})
hf = SegmentForecast(exp_goals=1.86, p_any_goal=0.844, p_over_1_5=0.555,
                     p_btts=0.366, p_goal_next_5=0.372, p_goal_next_10=0.60,
                     home_exp=0.97, away_exp=0.89, exp_remaining=1.86, scored=0)
htext = bot._hockey_period_text(hg, hf, 2, {}, None, None)
hmeta = bot._hockey_period_text.__wrapped__ if hasattr(bot._hockey_period_text, "__wrapped__") else None
# мета достаётся из текста карточки: _post_or_skip берёт её из билдера, поэтому
# проверяем через отдельный вызов с перехватом
hmeta_box: dict = {}
_orig = bot._pick_block


def _spy(pick, p, short, alts, meta=None):
    out = _orig(pick, p, short, alts, meta)
    if isinstance(meta, dict):
        hmeta_box.setdefault("m", meta)
    return out


bot._pick_block = _spy
bot._hockey_period_text(hg, hf, 2, {}, None, None)
bot._pick_block = _orig
hmeta = hmeta_box.get("m") or {}
check_block("хоккей", htext, hmeta, want_it=True)

# ----------------------------------------------------------------- футбол ---
print("футбол")
sg = Game(id="T2", league="EPL", league_ru="АПЛ", sport="soccer",
          home="Hull City", away="Leeds United", home_score=0, away_score=0,
          state="live", period=2, clock="60:00", status_text="2-й тайм",
          source="espn", ref={"league_key": "eng.1", "clock_secs": 3600})
sf = SegmentForecast(exp_goals=0.58, p_any_goal=0.438, p_over_1_5=0.114,
                     p_btts=0.058, p_goal_next_5=0.09, p_goal_next_10=0.175,
                     home_exp=0.21, away_exp=0.37, exp_remaining=0.58, scored=0)
smeta_box: dict = {}


def _spy2(pick, p, short, alts, meta=None):
    out = _orig(pick, p, short, alts, meta)
    if isinstance(meta, dict):
        smeta_box.setdefault("m", meta)
    return out


bot._pick_block = _spy2
stext = bot._soccer_half_text(sg, sf, 2, 15.0, None, None)
bot._pick_block = _orig
smeta = smeta_box.get("m") or {}
check_block("футбол", stext, smeta, want_it=True)

# -------------------------------------------------------------- баскетбол ---
print("баскетбол")
bg = Game(id="T3", league="NBA", league_ru="NBA", sport="basketball",
          home="Los Angeles Lakers", away="Houston Rockets",
          home_score=102, away_score=88, state="live", period=4, clock="5:29",
          status_text="4-я четверть", source="espn",
          ref={"league_key": "nba", "period_scores": {4: (8, 5)}, "periods": 4})
bf = QuarterForecast(exp_points=33.7, home_exp=18.2, away_exp=15.5, line=57.0,
                     p_over_line=0.4, line_low=29.5, p_over_low=0.733,
                     line_high=38.5, p_over_high=0.36, team_line=14.0,
                     p_both_min=0.555, p_home_more=0.658, p_away_more=0.342,
                     home_line=17.5, away_line=14.5, p_home_over=0.554,
                     p_away_over=0.589, exp_next_5=14.0, p_next_5_over=0.5,
                     next_5_line=12.0, remaining_min=5.5, exp_remaining=33.7)
bmeta_box: dict = {}


def _spy3(pick, p, short, alts, meta=None):
    out = _orig(pick, p, short, alts, meta)
    if isinstance(meta, dict):
        bmeta_box.setdefault("m", meta)
    return out


bot._pick_block = _spy3
btext = bot._basketball_text(bg, bf, 4, 4, update=False, tilt=None, mb=None)
bot._pick_block = _orig
bmeta = bmeta_box.get("m") or {}
check_block("баскетбол", btext, bmeta, want_it=True)

# ----------------------------------------------------------------- порог ---

print("цена конторы не путается с расчётом")
meta_real = dict(hmeta)
meta_real["market_price"] = 1.63
card_real = bot._short_text(meta_real)
ok("в конторе 1.63" in card_real, "реальная цена показана отдельной пометкой")
ok("кф 1.63" in card_real, "в строке «БЕРЁМ» стоит настоящий кэф конторы")

print("порог публикации")


class FakeApp:
    def __init__(self):
        self.bot_data = {"state": bot.BotState()}
        st = self.bot_data["state"]
        st.stats = {}
        st.cards = {}
        st.sent = {}
        st.bans = set()
        st.bans_ts = 0


base = {"sport": "hockey", "market": "total_over", "line": 1.5, "stake": 1500,
        "home": "A", "away": "B", "league_ru": "NHL", "period": 2,
        "period_label": "2-го периода", "grade": "B"}
ok(float(config.PUBLISH_MIN_P) == 0.60, "порог 60% в конфиге (поднят 01.01)")
ok(bot._gate(FakeApp(), "p:1", dict(base, p=0.50), "хоккея") is False,
   "50% — не публикуем")
ok(bot._gate(FakeApp(), "p:2", dict(base, p=0.56), "хоккея") is False,
   "56% — уже не публикуем (порог 60%)")
ok(bot._gate(FakeApp(), "p:2b", dict(base, p=0.61), "хоккея") is True,
   "61% — публикуем")
ok(bot._gate(FakeApp(), "p:3", dict(base, p=0.45, prematch=True), "хоккея") is True,
   "прематч порог не задевает")

print("карточка, которую не даём в канал, так и подписана")
card = ("🧊 Хоккей | 1-й период\n\n🎯 БЕРЁМ: ещё гол до конца 1-го периода\n"
        "💰 по модели от 1.55 · 65% · 1 500 ₽ → 2 325 ₽")
weak = bot._inject_market(card, dict(base, market_price=1.26, market_edge=-0.20,
                                      no_channel=True))
ok(weak.startswith("⛔"), "первая строка — «НЕ СТАВИМ»")
ok("кф 1.26" in weak and "по модели от 1.55" not in weak,
   "в карточке цена конторы, а не расчётная")
ok("ниже нашего минимума 1.50" in weak, "сказано, почему не ставим")
good = bot._inject_market(card, dict(base, market_price=1.74, market_edge=0.06))
ok(not good.startswith("⛔"), "нормальная цена — предупреждения нет")
ok("кф 1.74 · Pinnacle" in good, "цена конторы на месте")
ok("2 610 ₽" in good, "выплата пересчитана по цене конторы")

print()
if FAIL:
    print("ПРОБЛЕМЫ:")
    for f in FAIL:
        print("  -", f)
    sys.exit(1)
print("ПРОБЛЕМ НЕТ")
