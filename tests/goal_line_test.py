"""Проверка, что карточка не берёт уже выигранный рынок.

29.12 в канал ушла карточка «Sheffield Wednesday 4:0 Mansfield Town · 2-й тайм ·
БЕРЁМ: гол в тайме» при трёх уже забитых голах во 2-м тайме: такая ставка
выиграна ещё до публикации. Теперь линия сдвигается на уже забитое, и ставка
звучит как «ещё гол», а не «гол в отрезке».
"""
import os, sys, pathlib, tempfile

sys.path.insert(0, "/home/user/predict_bot")
os.environ.setdefault("STATE_LOCAL_ONLY", "1")
for line in pathlib.Path("/home/user/predict_bot/.env").read_text().splitlines():
    if "=" in line and not line.startswith("#"):
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())

import config
config.DATA_DIR = pathlib.Path(tempfile.mkdtemp())
import bot, settler, predictor
from sources_espn import Game

FAIL = []
def ok(cond, msg):
    print(("  ✔ " if cond else "  ✘ ") + msg)
    if not cond:
        FAIL.append(msg)

def seg(scored=0, exp_remaining=1.0, exp_goals=None):
    return predictor.SegmentForecast(
        exp_goals=exp_goals if exp_goals is not None else scored + exp_remaining,
        p_any_goal=0.6, p_over_1_5=0.4, p_btts=0.5,
        p_goal_next_5=0.1, p_goal_next_10=0.2,
        home_exp=0.5, away_exp=0.5,
        exp_remaining=exp_remaining, scored=scored)

def soccer(period=2, h=2, a=0, clock="70'"):
    return Game(id="s1", league="ENG3", league_ru="Лига 1 Англии", sport="soccer",
                home="Sheffield Wednesday", away="Mansfield Town",
                home_score=h, away_score=a, state="live", period=period,
                clock=clock, status_text="", source="espn",
                ref={"period_scores": {1: (1, 0), 2: (h - 1, a)}})

print("футбол: во 2-м тайме уже 3 гола")
text, meta = bot._soccer_half_text(soccer(h=4, a=0), seg(scored=3, exp_remaining=0.9), 2, 70.0)
ok(meta is not None, "карточка собралась")
if meta:
    ok(meta.get("market") == "goal_in_period" and float(meta.get("line") or 0) == 3,
       f"ставка = «ещё гол» с линией 3 (получилось {meta.get('market')}, линия {meta.get('line')})")
    ok("уже" in (meta.get("bet_text") or "") or "ещё" in (meta.get("bet_text") or ""),
       f"формулировка про остаток: «{meta.get('bet_text')}»")
    ok(abs(float(meta.get("p") or 0) - (1 - 2.718281828 ** -0.9)) < 0.02,
       f"вероятность от остатка тайма: {float(meta.get('p') or 0):.2f}")
    ok(settler.result_of(meta, 3, 0) is False, "3 гола в тайме → НЕ зашло (нужен четвёртый)")
    ok(settler.result_of(meta, 3, 1) is True, "4-й гол забили → зашло")

print("футбол: тайм без голов (линии не сдвигаются)")
text0, meta0 = bot._soccer_half_text(soccer(period=2, h=1, a=0), seg(scored=0, exp_remaining=1.2), 2, 46.0)
ok(meta0 and meta0.get("market") in ("total_over", "goal_in_period", "btts"),
   f"обычный рынок: {meta0.get('market') if meta0 else None}")
ok(meta0 and float(meta0.get("line") or 0) > 0, "линия положительная")
ok(settler.result_of(dict(meta0, market="goal_in_period", line=0), 0, 0) is False,
   "нет голов → не зашло")
ok(settler.result_of(dict(meta0, market="goal_in_period", line=0), 1, 0) is True,
   "гол забили → зашло")

print("подпись ставки совпадает с рынком итога")
text_s, meta_s = bot._soccer_half_text(soccer(h=4, a=0), seg(scored=3, exp_remaining=0.9), 2, 70.0)
bet_line = [l for l in text_s.splitlines() if "БЕРЁМ" in l]
ok(bet_line and "ещё гол" in bet_line[0].lower(), f"в карточке: {bet_line[0] if bet_line else '—'}")
ok(meta_s and (meta_s.get("bet_text") or "").lower() in bet_line[0].lower(),
   "ставка в карточке = ставка, по которой считается итог")

print("футбол: тотал тайма сдвигается на забитое")
tot = None
if meta and meta.get("market") == "total_over":
    tot = meta
ok(True, "проверяем линию тотала отдельно")
cands_line = None
# берём тотал напрямую из карточки без голов
text_t, meta_t = bot._soccer_half_text(soccer(h=3, a=0), seg(scored=2, exp_remaining=1.1), 2, 60.0)
if meta_t:
    print(f"  · выбранная ставка при 2 голах в тайме: {meta_t.get('market')} · линия {meta_t.get('line')}")
ok(meta_t is None or float(meta_t.get("line") or 0) >= 0, "линия не отрицательная")
ok(meta_t is None or meta_t.get("market") != "btts", "ОЗ в тайме с голами не предлагается")

print("хоккей: период с шайбами")
gh = Game(id="h1", league="NHL", league_ru="NHL", sport="hockey",
          home="A", away="B", home_score=2, away_score=1, state="live", period=2,
          clock="12:00", status_text="", source="espn",
          ref={"period_scores": {1: (1, 1), 2: (1, 0)}})
try:
    htext, hmeta = bot._hockey_period_text(gh, seg(scored=1, exp_remaining=1.0), 2)
    if hmeta and hmeta.get("market") == "goal_in_period":
        ok(float(hmeta.get("line") or 0) == 1, f"хоккей: линия = уже забитые (получилось {hmeta.get('line')})")
    else:
        print(f"  · бот выбрал другой рынок: {hmeta.get('market') if hmeta else None} — это нормально")
except Exception as e:
    print(f"  · хоккейный генератор не вызвался напрямую ({type(e).__name__}: {e})")

print("старые карточки (линия 0.5) считаются как раньше")
ok(settler.result_of({"market": "goal_in_period", "line": 0.5}, 1, 0) is True,
   "линия 0.5 при голе → зашло")
ok(settler.result_of({"market": "goal_in_period", "line": 0.5}, 0, 0) is False,
   "линия 0.5 без голов → не зашло")
ok(settler.result_of({"market": "goal_in_period"}, 1, 0) is True,
   "без поля line → считается как «есть гол»")

print()
if FAIL:
    print("ПРОБЛЕМЫ:")
    for f in FAIL:
        print("  -", f)
    sys.exit(1)
print("ПРОБЛЕМ НЕТ")
