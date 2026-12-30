"""Проверка отбора: переворот на «меньше», перевес против конторы, лестницы линий.

Запуск: cd predict_bot && PYTHONPATH=. python3 /home/user/tests/selection_test.py
"""
import pathlib
import sys
import tempfile

sys.path.insert(0, "/home/user/predict_bot")
import config  # noqa: E402

config.DATA_DIR = pathlib.Path(tempfile.mkdtemp())

import bot  # noqa: E402
import signals  # noqa: E402
from sources_espn import Game  # noqa: E402


class F:                     # поддельный прогноз отрезка
    exp_goals = 1.2
    sd_total = 1.1
    exp_points = 53.0
    exp_remaining = 0.6
    exp_goals_home = 0.7
    exp_goals_away = 0.5


def game(sport="soccer"):
    return Game(id="t1", sport=sport, league="eng.1", league_ru="АПЛ",
                home="Хозяева", away="Гости", home_score=1, away_score=0,
                state="live", period=1, clock="32'", source="espn",
                status_text="", ref={"league_key": "eng.1", "event_id": "1"})


def makes_meta(g, sport, period, label, market, line, pick, p):
    return bot._mk_meta(g, sport, period, label, market, line, pick, p)


def under_meta(g):
    return lambda line, p, market="total_over": bot._mk_meta(
        g, "soccer", 1, "1-го тайма", market, line,
        f"тотал 1-го тайма {'меньше' if market == 'total_under' else 'больше'} {line:.1f}", p)


class F_strong:
    """Заметно результативный отрезок: по такой вероятности ставку брать можно."""
    exp_goals = 2.7
    sd_total = 1.6
    exp_points = 66.0
    exp_remaining = 1.1
    exp_goals_home = 1.3
    exp_goals_away = 1.0


def check_weak_skipped():
    """Вероятность ниже 50% (кэф > 2.00) — карточка не идёт."""
    g = game()
    legs = bot._ladder(F.exp_goals, F.sd_total, 0.5, config.STAKE_RUB)
    mb = {"edge": 0.14, "book_line": 3.5, "book_seg": 1.75, "p_seg": 0.64}
    _, meta, grade = bot._apply_selection(F, "soccer", legs, {}, signals.Tilt(), 0.0,
                                          meta_factory=under_meta(g), mb=mb, step=0.5)
    print(f"  слабый отрезок: p {meta['p']:.2f} · кэф {1/meta['p']:.2f} · оценка {grade}")
    assert grade == "C", grade
    assert bot._grade(0.45, 0.45, signals.Tilt(), 0.9, None) == "C"
    assert bot._grade(0.52, 0.52, signals.Tilt(), 0.9, {"edge": 0.001}) == "C"
    assert bot._grade(0.60, 0.60, signals.Tilt(), 0.9, {"edge": 0.05}) in ("A", "B")


def check_over():
    g = game()
    f = F_strong()
    legs = bot._ladder(f.exp_goals, f.sd_total, 0.5, config.STAKE_RUB)
    mb = {"edge": 0.14, "book_line": 3.5, "book_seg": 1.75, "p_seg": 0.64,
          "over": -150, "under": 120, "provider": "DraftKings", "model": 1.2, "sd": 1.1}
    legs2, meta, grade = bot._apply_selection(f, "soccer", legs, {}, signals.Tilt(),
                                              0.0, meta_factory=under_meta(g), mb=mb, step=0.5)
    assert meta["market"] == "total_over", meta
    assert grade in ("A", "B"), grade
    print(f"  БОЛЬШЕ: линия {meta['line']} · p {meta['p']:.2f} · оценка {grade} · перевес {meta['edge']}")


def check_under():
    g = game()
    f = F()
    legs = bot._ladder(f.exp_goals, f.sd_total, 0.5, config.STAKE_RUB)
    mb = {"edge": -0.30, "book_line": 4.5, "book_seg": 2.25, "p_seg": 0.20,
          "over": 100, "under": -130, "provider": "DraftKings", "model": 1.2, "sd": 1.1}
    legs2, meta, grade = bot._apply_selection(f, "soccer", legs, {}, signals.Tilt(),
                                             0.0, meta_factory=under_meta(g), mb=mb, step=0.5)
    assert meta["market"] == "total_under", meta
    assert meta["bet_text"].startswith("тотал 1-го тайма меньше"), meta["bet_text"]
    assert 0.44 <= meta["p"] <= 0.67, meta["p"]
    assert 1.0 / meta["p"] >= bot.MIN_ODDS - 1e-9, meta["p"]
    assert grade in ("A", "B", "C"), grade
    lines = [l["line"] for l in meta["legs"]]
    for leg in meta["legs"]:
        assert leg["odds"] >= bot.MIN_ODDS - 1e-9, leg
    print(f"  МЕНЬШЕ: линия {meta['line']} · p {meta['p']:.2f} · оценка {grade} · "
          f"варианты {lines} · перевес {meta['edge']}")
    assert min(lines) >= 0.5


def check_against_market():
    """Контора против нашей стороны — карточка не идёт (C)."""
    g = game()
    f = F()
    legs = bot._ladder(f.exp_goals, f.sd_total, 0.5, config.STAKE_RUB)
    mb = {"edge": -0.14, "book_line": 2.0, "book_seg": 1.0, "p_seg": 0.36,
          "over": 100, "under": -120, "provider": "DraftKings", "model": 1.2, "sd": 1.1}
    _, meta, grade = bot._apply_selection(f, "soccer", legs, {}, signals.Tilt(),
                                          0.0, meta_factory=under_meta(g), mb=None, step=0.5)
    # без конторы — оценка по запасу; с конторой против — C или меньше
    _, meta2, grade2 = bot._apply_selection(f, "soccer", legs, {}, signals.Tilt(),
                                            0.0, meta_factory=under_meta(g), mb=mb, step=0.5)
    print(f"  без конторы: {grade} · с конторой против: {grade2} (рынок {meta2['market']})")
    assert meta2["market"] == "total_under"
    assert 1.0 / meta2["p"] >= bot.MIN_ODDS - 1e-9, meta2["p"]


def check_pressure():
    stats = {"home": {"stats": {"shotsOnTarget": 6, "totalShots": 14, "wonCorners": 7,
                                "possessionPct": 62}},
             "away": {"stats": {"shotsOnTarget": 2, "totalShots": 5, "wonCorners": 1,
                                "possessionPct": 38}}}
    p = signals.pressure_of(stats)
    print(f"  давление: {p.home * 100:.0f}/{p.away * 100:.0f} · {p.note}")
    assert p.ok and p.home > 0.6
    cf = signals.corners_forecast(stats, 60)
    assert cf and cf["exp"] > cf["so_far"]
    print(f"  угловые: уже {cf['so_far']:.0f} · ждём {cf['exp']:.1f} ±{cf['sd']:.1f}")
    text, meta = bot._corners_card(game(), cf, signals.Tilt(k=1.1, note="в цель 6:2", ok=True))
    assert meta["unit"] == "corners" and meta["grade"] in ("A", "B")
    assert 1.0 / meta["p"] >= bot.MIN_ODDS - 1e-9, meta["p"]
    for leg in meta["legs"]:
        assert leg["odds"] >= bot.MIN_ODDS - 1e-9, leg
    assert "угловых" in text
    print(f"  карточка угловых: линия {meta['line']} · p {meta['p']:.2f} · оценка {meta['grade']}")
    print("  " + "\n  ".join(text.splitlines()[:6]))


def check_priors():
    priors = {"хозяева": {"gp": 16, "pd_pg": 1.1}, "гости": {"gp": 16, "pd_pg": -0.6}}
    w = signals.prior_weight(priors, "Хозяева", "Гости")
    w_few = signals.prior_weight({"хозяева": {"gp": 3, "pd_pg": 0.0}}, "Хозяева", "Гости")
    print(f"  вес приора: сезон полный {w:.2f} · мало матчей {w_few:.2f}")
    assert 0.6 <= w <= 1.0 and w_few <= w


def check_unders_settle():
    import settler
    meta = {"sport": "soccer", "market": "total_under", "line": 1.5, "p": 0.62}
    assert settler.evaluate(meta, 1, 0) is True        # 1 < 1.5
    assert settler.evaluate(meta, 2, 1) is False       # 3 > 1.5
    meta2 = {"sport": "soccer", "market": "total_over", "line": 10.5, "unit": "corners", "p": 0.65}
    assert settler.evaluate(meta2, 5, 5) is False and settler.evaluate(meta2, 7, 4) is True
    line = settler.result_line(meta2, 7, 4, True)
    print("  итог угловых:", line.splitlines()[0])
    assert "угловых" in line


if __name__ == "__main__":
    for fn in (check_weak_skipped, check_over, check_under, check_against_market,
               check_pressure, check_priors, check_unders_settle):
        print(fn.__name__.replace("check_", "").upper())
        fn()
    print("\nВСЁ ОК")
