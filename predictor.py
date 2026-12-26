"""Модели прогнозов.

Хоккей — любой период (1-й, 2-й, 3-й, овертайм), в т.ч. live.
Футбол — 1-й или 2-й тайм.
Баскетбол — любая четверть (или половина в NCAA), в т.ч. live.

Метод: силы атаки/защиты из таблиц (GF/GA, PPG/OPP PPG) + live-подстройка
по уже набранному темпу и текущему счёту. Хоккей/футбол — пуассон,
баскетбол — нормальное приближение на период.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

import config


@dataclass
class SegmentForecast:
    """Прогноз по отрезку матча (период хоккея / тайм футбола)."""
    exp_goals: float              # ожидаемые голы в отрезке (обе команды)
    p_any_goal: float             # P(хотя бы 1 гол в отрезке)
    p_over_1_5: float             # P(тотал отрезка > 1.5)
    p_btts: float                 # P(забьёт каждая команда в отрезке)
    p_goal_next_5: float          # P(гол в ближайшие 5 мин)
    p_goal_next_10: float         # P(гол в ближайшие 10 мин)
    home_exp: float               # ожидаемые голы команды в отрезке (всего)
    away_exp: float
    exp_remaining: float = 0.0    # из них — за оставшееся время
    scored: int = 0               # уже забито в отрезке
    note: str = ""


@dataclass
class QuarterForecast:
    """Прогноз по периоду баскетбола."""
    exp_points: float             # ожидаемые очки обеих команд в периоде
    home_exp: float
    away_exp: float
    line: float                   # справочная предматчевая линия лиги
    p_over_line: float            # P(тотал периода больше неё)
    line_low: float               # live-линия ниже прогноза
    p_over_low: float
    line_high: float              # live-линия выше прогноза
    p_over_high: float
    team_line: float              # «каждая команда наберёт» — от текущего прогноза
    p_both_min: float             # P(обе команды наберут team_line+)
    p_home_more: float            # P(хозяева наберут больше в периоде)
    p_away_more: float
    home_line: float = 0.0        # индивидуальный тотал хозяев (линия)
    away_line: float = 0.0        # индивидуальный тотал гостей (линия)
    p_home_over: float = 0.0      # P(хозяева наберут больше home_line)
    p_away_over: float = 0.0
    exp_next_5: float = 0.0       # ожидаемые очки в ближайшие 5 минут
    p_next_5_over: float = 0.0    # P(>= порога очков в ближайшие 5 минут)
    next_5_line: float = 0.0
    remaining_min: float = 12.0
    exp_remaining: float = 0.0    # ожидаемые очки за остаток периода
    scored: int = 0               # уже набрано в периоде
    note: str = ""


@dataclass
class TennisForecast:
    """Прогноз тотала геймов в теннисном матче."""
    games_so_far: int
    exp_remaining: float
    exp_total: float
    sd_total: float
    sets_left: float
    best_of: int
    line_low: float = 0.0
    p_over_low: float = 0.0
    note: str = ""


def _exp_additional_sets(a: int, b: int, need: int, p: float = 0.5, depth: int = 0) -> float:
    """Сколько сетов ещё в среднем играть при счёте по сетам a:b (до need побед)."""
    if a >= need or b >= need or depth > 8:
        return 0.0
    return 1.0 + p * _exp_additional_sets(a + 1, b, need, p, depth + 1) \
               + (1.0 - p) * _exp_additional_sets(a, b + 1, need, p, depth + 1)


AVG_SET_GAMES = 9.8      # средний тотал геймов в сете (ATP/WTA)


def forecast_tennis_total(games_so_far: int, current_set_games: int,
                          sets_a: int, sets_b: int, best_of: int = 3,
                          match_over: bool = False) -> TennisForecast:
    """Тотал геймов матча: уже сыгранные + ожидаемые в текущем сете и в оставшихся сетах."""
    need = 2 if best_of <= 3 else 3
    if match_over:
        return TennisForecast(games_so_far, 0.0, float(games_so_far), 0.0, 0.0, best_of,
                              note="матч завершён")
    sets_left = _exp_additional_sets(sets_a, sets_b, need)
    if sets_left < 1:
        sets_left = 1.0                      # текущий сет точно доигрывается
    # геймов осталось в текущем сете
    g = current_set_games
    if g >= 12:
        rem_set = 0.6
    elif g >= 10:
        rem_set = 1.6
    else:
        rem_set = max(0.8, AVG_SET_GAMES - g)
    exp_remaining = rem_set + max(0.0, sets_left - 1.0) * AVG_SET_GAMES
    exp_total = games_so_far + exp_remaining
    sd_total = max(2.5, 3.2 * math.sqrt(max(1.0, sets_left)))
    line_low = float(round(exp_total - 0.65 * sd_total)) - 0.5
    p_over_low = 1.0 - _norm_cdf(line_low, exp_total, sd_total)
    return TennisForecast(games_so_far, exp_remaining, exp_total, sd_total, sets_left,
                          best_of, line_low, p_over_low)


def _poisson_pmf(k: int, lam: float) -> float:
    if lam <= 0:
        return 1.0 if k == 0 else 0.0
    return math.exp(-lam) * lam ** k / math.factorial(k)


def _poisson_over(lam: float, threshold: float) -> float:
    """P(X > threshold) для пуассона (threshold обычно 1.5 -> X>=2)."""
    k_max = int(math.floor(threshold))
    cdf = sum(_poisson_pmf(k, lam) for k in range(k_max + 1))
    return max(0.0, min(1.0, 1.0 - cdf))


def _poisson_at_least(lam: float, k: int) -> float:
    """P(X >= k) для пуассона."""
    if k <= 0:
        return 1.0
    cdf = sum(_poisson_pmf(i, lam) for i in range(k))
    return max(0.0, min(1.0, 1.0 - cdf))


def _exp_no_goal(lam_total: float, minutes: float, segment_minutes: float) -> float:
    """P(гол в ближайшие `minutes` при пуассоновском потоке за весь отрезок)."""
    if segment_minutes <= 0 or lam_total <= 0:
        return 0.0
    rate_per_min = lam_total / segment_minutes
    return 1.0 - math.exp(-rate_per_min * min(minutes, segment_minutes))


def _full_segment(scored: tuple[int, int], h_r: float, a_r: float) -> dict:
    """Статистика по ВСЕМУ отрезку: уже забитые голы (фикс) + пуассон на остаток."""
    sh, sa = scored
    total_r = h_r + a_r
    goals = sh + sa
    return {
        "total": goals + total_r,
        "home": sh + h_r,
        "away": sa + a_r,
        "p_any": 1.0 if goals > 0 else 1.0 - math.exp(-total_r),
        # P(тотал отрезка > 1.5) = P(пуассон на остаток >= 2 - уже забитые)
        "p_over": 1.0 if goals >= 2 else _poisson_at_least(total_r, 2 - goals),
        "p_btts": (1.0 if sh > 0 else 1.0 - math.exp(-h_r))
                  * (1.0 if sa > 0 else 1.0 - math.exp(-a_r)),
    }


def _clip(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def _norm_cdf(x: float, mu: float, sigma: float) -> float:
    if sigma <= 0:
        return 1.0 if x >= mu else 0.0
    return 0.5 * (1.0 + math.erf((x - mu) / (sigma * math.sqrt(2.0))))


# ---------------------------------------------------------------------------
# Хоккей: произвольный период (1, 2, 3, овертайм)
# ---------------------------------------------------------------------------

def period_share(period: int) -> float:
    """Доля голов, приходящаяся на период (для овертайма — отдельная логика)."""
    if period >= 4:
        return 0.0
    return config.PERIOD_SHARES.get(period, 1.0 / 3.0)


def _hockey_live_pace(
    goals_total: int,
    period: int,
    minutes_elapsed_in_period: float,
    per_team_game: float,
) -> float:
    """Темп матча: во сколько раз забивают больше/меньше ожидаемого к этому моменту."""
    expected = 0.0
    for p in range(1, period):
        expected += 2.0 * per_team_game * period_share(p)
    frac = _clip(minutes_elapsed_in_period / config.PERIOD_MINUTES, 0.0, 1.0)
    expected += 2.0 * per_team_game * period_share(period) * frac
    k = 1.6  # сглаживание (мало данных в начале)
    return (goals_total + k) / (expected + k)


def forecast_hockey_period(
    home_gf: Optional[float], home_ga: Optional[float], home_gp: int,
    away_gf: Optional[float], away_ga: Optional[float], away_gp: int,
    league_avg_total: float,
    period: int = 2,
    goals_in_period: tuple[int, int] = (0, 0),
    current_score: tuple[int, int] = (0, 0),
    minutes_elapsed_in_period: float = 0.0,
    goals_before_period: Optional[int] = None,
) -> SegmentForecast:
    """Прогноз голов в заданном периоде (1/2/3/овертайм).

    goals_in_period — уже заброшенные в этом периоде шайбы,
    goals_before_period — сколько всего голов было до начала периода
    (по умолчанию считается из current_score - goals_in_period).
    minutes_elapsed_in_period — сколько минут периода уже прошло.
    """
    per_team_game = league_avg_total / 2.0

    def strength(gf: Optional[float], ga: Optional[float], gp: int) -> tuple[float, float]:
        if not gp or gf is None or ga is None:
            return 1.0, 1.0
        return (_clip((gf / gp) / per_team_game, 0.55, 1.6),
                _clip((ga / gp) / per_team_game, 0.55, 1.6))

    h_atk, h_dfn = strength(home_gf, home_ga, home_gp)
    a_atk, a_dfn = strength(away_gf, away_ga, away_gp)

    # --- овертайм: короткий отрезок 3-на-3, отдельная база
    if period >= 4:
        base = config.OT_EXP_GOALS / 2.0
        home_exp = base * h_atk * a_dfn
        away_exp = base * a_atk * h_dfn
        frac = _clip(1.0 - minutes_elapsed_in_period / config.OT_MINUTES, 0.0, 1.0)
        h_r, a_r = max(0.02, home_exp * frac), max(0.02, away_exp * frac)
        total_r = h_r + a_r
        if frac <= 0:
            return SegmentForecast(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, note="овертайм завершён")
        full = _full_segment(goals_in_period, h_r, a_r)
        return SegmentForecast(
            exp_goals=full["total"],
            p_any_goal=full["p_any"],
            p_over_1_5=full["p_over"],
            p_btts=full["p_btts"],
            p_goal_next_5=_exp_no_goal(total_r, min(5.0, config.OT_MINUTES), config.OT_MINUTES),
            p_goal_next_10=1.0 - math.exp(-total_r),
            home_exp=full["home"],
            away_exp=full["away"],
            exp_remaining=total_r,
            scored=goals_in_period[0] + goals_in_period[1],
            note="овертайм",
        )

    share = period_share(period)
    home_exp = per_team_game * share * h_atk * a_dfn
    away_exp = per_team_game * share * a_atk * h_dfn

    # --- live-подстройка по темпу матча
    goals_total = (current_score[0] + current_score[1]) if current_score else 0
    pace = _clip(_hockey_live_pace(goals_total, period, minutes_elapsed_in_period, per_team_game),
                 0.55, 1.9)
    alpha = 0.40
    pace_f = (1 - alpha) + alpha * pace
    home_exp *= pace_f
    away_exp *= pace_f

    # --- счёт: отстающая команда играет агрессивнее
    diff = current_score[0] - current_score[1]
    home_exp *= config.BOOST_TRAILING if diff < 0 else config.BOOST_LEADING if diff > 0 else 1.0
    away_exp *= config.BOOST_TRAILING if diff > 0 else config.BOOST_LEADING if diff < 0 else 1.0

    home_exp = max(0.05, home_exp)
    away_exp = max(0.05, away_exp)

    remaining = max(0.0, config.PERIOD_MINUTES - minutes_elapsed_in_period)
    if remaining <= 0:
        scored = goals_in_period[0] + goals_in_period[1]
        return SegmentForecast(
            exp_goals=0.0, p_any_goal=0.0,
            p_over_1_5=1.0 if scored >= 2 else 0.0,
            p_btts=0.0, p_goal_next_5=0.0, p_goal_next_10=0.0,
            home_exp=0.0, away_exp=0.0, note="период завершён",
        )

    frac = remaining / config.PERIOD_MINUTES
    h_r, a_r = home_exp * frac, away_exp * frac
    total_r = h_r + a_r
    full = _full_segment(goals_in_period, h_r, a_r)

    return SegmentForecast(
        exp_goals=full["total"],
        p_any_goal=full["p_any"],
        p_over_1_5=full["p_over"],
        p_btts=full["p_btts"],
        p_goal_next_5=_exp_no_goal(total_r, 5, remaining),
        p_goal_next_10=_exp_no_goal(total_r, 10, remaining),
        home_exp=full["home"],
        away_exp=full["away"],
        exp_remaining=total_r,
        scored=goals_in_period[0] + goals_in_period[1],
    )


def forecast_hockey_p2(*args, **kwargs) -> SegmentForecast:
    """Совместимость: прогноз на 2-й период."""
    kwargs.setdefault("period", 2)
    if len(args) >= 9:
        args = args[:8]
    return forecast_hockey_period(*args, **kwargs)


# ---------------------------------------------------------------------------
# Футбол: тайм (1-й или 2-й)
# ---------------------------------------------------------------------------

def forecast_soccer_half(
    home_gf: Optional[float], home_ga: Optional[float], home_gp: int,
    away_gf: Optional[float], away_ga: Optional[float], away_gp: int,
    avg_total: float,
    half: int,                       # 1 или 2
    goals_in_half: tuple[int, int] = (0, 0),
    minutes_elapsed: float = 0.0,    # минут в этом тайме (0..45+)
    match_score: tuple[int, int] = (0, 0),
) -> SegmentForecast:
    """Прогноз голов в тайме. minutes_elapsed — сколько минут тайма уже прошло."""
    per_team_game = avg_total / 2.0
    share = config.FIRST_HALF_SHARE if half == 1 else config.SECOND_HALF_SHARE
    base_per_team = per_team_game * share

    def strengths(gf, ga, gp):
        if not gp or gf is None or ga is None:
            return 1.0, 1.0
        return _clip((gf / gp) / per_team_game, 0.55, 1.6), _clip((ga / gp) / per_team_game, 0.55, 1.6)

    h_atk, h_dfn = strengths(home_gf, home_ga, home_gp)
    a_atk, a_dfn = strengths(away_gf, away_ga, away_gp)

    home_exp = base_per_team * h_atk * a_dfn
    away_exp = base_per_team * a_atk * h_dfn

    # live-подстройка: наблюдаемый темп тайма против ожидаемого
    elapsed = max(0.0, minutes_elapsed)
    frac_done = min(1.0, elapsed / config.HALF_MINUTES)
    expected_so_far_h = base_per_team * frac_done
    alpha = 0.5 if elapsed >= 10 else 0.25
    if half == 1 or elapsed > 0:
        ratio_h = _clip((goals_in_half[0] + 0.3) / (expected_so_far_h + 0.3), 0.5, 2.0)
        ratio_a = _clip((goals_in_half[1] + 0.3) / (expected_so_far_h + 0.3), 0.5, 2.0)
        home_exp *= (1 - alpha) + alpha * ratio_h
        away_exp *= (1 - alpha) + alpha * ratio_a

    # счёт матча: отстающая команда рискует
    diff = match_score[0] - match_score[1]
    if half == 2:
        home_exp *= 1.07 if diff < 0 else 0.97 if diff > 0 else 1.0
        away_exp *= 1.07 if diff > 0 else 0.97 if diff < 0 else 1.0

    home_exp = max(0.03, home_exp)
    away_exp = max(0.03, away_exp)

    remaining = max(0.0, config.HALF_MINUTES - elapsed)
    frac_remaining = remaining / config.HALF_MINUTES
    h_r, a_r = home_exp * frac_remaining, away_exp * frac_remaining
    total_r = h_r + a_r

    if remaining <= 0:
        scored = goals_in_half[0] + goals_in_half[1]
        return SegmentForecast(
            exp_goals=0.0, p_any_goal=0.0,
            p_over_1_5=1.0 if scored >= 2 else 0.0,
            p_btts=0.0, p_goal_next_5=0.0, p_goal_next_10=0.0,
            home_exp=0.0, away_exp=0.0, note="тайм завершён",
        )

    full = _full_segment(goals_in_half, h_r, a_r)
    return SegmentForecast(
        exp_goals=full["total"],
        p_any_goal=full["p_any"],
        p_over_1_5=full["p_over"],
        p_btts=full["p_btts"],
        p_goal_next_5=_exp_no_goal(total_r, 5, remaining),
        p_goal_next_10=_exp_no_goal(total_r, 10, remaining),
        home_exp=full["home"],
        away_exp=full["away"],
        exp_remaining=total_r,
        scored=goals_in_half[0] + goals_in_half[1],
    )


# ---------------------------------------------------------------------------
# Баскетбол: период (четверть / половина NCAA)
# ---------------------------------------------------------------------------

def forecast_basketball_period(
    home_ppg: Optional[float], home_opp: Optional[float], home_gp: int,
    away_ppg: Optional[float], away_opp: Optional[float], away_gp: int,
    league_avg_total: float,
    periods: int = 4,
    period: int = 1,
    points_in_period: tuple[int, int] = (0, 0),
    current_score: tuple[int, int] = (0, 0),
    minutes_elapsed_in_period: float = 0.0,
    period_minutes: float = 12.0,
) -> QuarterForecast:
    """Прогноз по периоду баскетбола: тотал периода, «обе наберут», очки в 5 мин."""
    per_team_game = league_avg_total / 2.0

    def strength(ppg: Optional[float], opp: Optional[float], gp: int) -> tuple[float, float]:
        if not gp or ppg is None or opp is None or ppg <= 0 or opp <= 0:
            return 1.0, 1.0
        return (_clip(ppg / per_team_game, 0.75, 1.3),
                _clip(opp / per_team_game, 0.75, 1.3))

    h_atk, h_dfn = strength(home_ppg, home_opp, home_gp)
    a_atk, a_dfn = strength(away_ppg, away_opp, away_gp)

    # базовое ожидание на период
    if period <= periods:
        share = config.BASKETBALL_PERIOD_SHARES.get(period, 1.0 / periods)
        if periods == 2:  # NCAA: половины
            share = 0.49 if period == 1 else 0.51
    else:  # овертайм
        share = 0.0
        ot_base = per_team_game * (5.0 / 48.0) * 1.15
        home_exp = ot_base * h_atk * a_dfn
        away_exp = ot_base * a_atk * h_dfn
        frac = _clip(1.0 - minutes_elapsed_in_period / 5.0, 0.0, 1.0)
        sh, sa = points_in_period
        return _quarter_result(sh + home_exp * frac, sa + away_exp * frac, 5.0, frac * 5.0,
                               per_team_game, base_total=ot_base * 2.0, note="овертайм",
                               exp_remaining=(home_exp + away_exp) * frac, scored=sh + sa)

    home_exp = per_team_game * share * h_atk * a_dfn
    away_exp = per_team_game * share * a_atk * h_dfn

    # live-подстройка по темпу матча
    elapsed_in_period = _clip(minutes_elapsed_in_period, 0.0, period_minutes)
    expected_before = sum(2.0 * per_team_game * config.BASKETBALL_PERIOD_SHARES.get(p, 1.0 / periods)
                          for p in range(1, period))
    if periods == 2:
        expected_before = 2.0 * per_team_game * (0.49 if period == 2 else 0.0)
    expected_in_period = 2.0 * per_team_game * share
    expected_so_far = expected_before + expected_in_period * (elapsed_in_period / period_minutes)
    scored = (current_score[0] + current_score[1]) if current_score else 0
    # темп всего матча
    game_pace = _clip((scored + 8.0) / (expected_so_far + 8.0), 0.6, 1.8)
    # темп именно этой четверти (важнее к концу периода)
    period_expected_so_far = expected_in_period * (elapsed_in_period / period_minutes)
    period_scored = points_in_period[0] + points_in_period[1]
    period_pace = _clip((period_scored + 6.0) / (period_expected_so_far + 6.0), 0.6, 1.8)
    w_period = 0.5 * _clip(elapsed_in_period / max(1.0, period_minutes / 4.0), 0.0, 1.0)
    pace_f = (1 - w_period) * game_pace + w_period * period_pace
    if elapsed_in_period < 3:
        pace_f = 1.0 + 0.25 * (pace_f - 1.0)  # в начале периода мало данных — тянем к норме
    # в мусорное время результативность падает — лёгкая поправка по большой разнице
    diff = current_score[0] - current_score[1]
    if abs(diff) >= 20:
        pace_f *= 0.96
    home_exp = max(3.0, home_exp * pace_f)
    away_exp = max(3.0, away_exp * pace_f)

    remaining = max(0.0, period_minutes - elapsed_in_period)
    frac = remaining / period_minutes
    h_r, a_r = home_exp * frac, away_exp * frac

    if remaining <= 0:
        return QuarterForecast(
            exp_points=0.0, home_exp=0.0, away_exp=0.0,
            line=0.0, p_over_line=0.0, line_low=0.0, p_over_low=0.0,
            line_high=0.0, p_over_high=0.0, team_line=0.0, p_both_min=0.0,
            p_home_more=0.0, p_away_more=0.0, exp_next_5=0.0, p_next_5_over=0.0,
            next_5_line=0.0, remaining_min=0.0, note="период завершён",
        )
    # полный период = уже набранные очки + ожидание за остаток
    sh, sa = points_in_period
    return _quarter_result(sh + h_r, sa + a_r, period_minutes, remaining, per_team_game,
                           base_total=2.0 * per_team_game * share,
                           exp_remaining=h_r + a_r, scored=sh + sa,
                           sd_h=max(config.BASKETBALL_SD_FLOOR, config.BASKETBALL_SD_RATIO * (sh + h_r)),
                           sd_a=max(config.BASKETBALL_SD_FLOOR, config.BASKETBALL_SD_RATIO * (sa + a_r)))


def _quarter_result(h_r: float, a_r: float, period_minutes: float, remaining: float,
                    per_team_game: float, base_total: float, note: str = "",
                    exp_remaining: float = 0.0, scored: int = 0,
                    sd_h: Optional[float] = None, sd_a: Optional[float] = None) -> QuarterForecast:
    total_r = h_r + a_r
    if sd_h is None:
        sd_h = max(config.BASKETBALL_SD_FLOOR, config.BASKETBALL_SD_RATIO * h_r)
    if sd_a is None:
        sd_a = max(config.BASKETBALL_SD_FLOOR, config.BASKETBALL_SD_RATIO * a_r)
    sd_total = math.sqrt(sd_h ** 2 + sd_a ** 2)

    # линия тотала периода: круглое число чуть ниже «нормального» тотала периода
    # справочная предматчевая линия (средний тотал периода в лиге)
    normal_total = max(1.0, base_total)
    line = float(int(round(normal_total / 2.0)) * 2) - 0.5
    p_over = 1.0 - _norm_cdf(line, total_r, sd_total)

    # live-линии вокруг прогноза: одна «ниже» (вероятнее) и одна «выше» (риск)
    step = max(2.0, round(total_r * 0.12))
    line_low = float(round(total_r - step)) - 0.5
    line_high = float(round(total_r + step)) - 0.5
    p_over_low = 1.0 - _norm_cdf(line_low, total_r, sd_total)
    p_over_high = 1.0 - _norm_cdf(line_high, total_r, sd_total)

    # линия «каждая команда наберёт» — от текущего прогноза по слабейшей команде
    team_line = float(max(5, int(math.floor(min(h_r, a_r))) - 1))
    p_both = (1.0 - _norm_cdf(team_line - 0.5, h_r, sd_h)) * (1.0 - _norm_cdf(team_line - 0.5, a_r, sd_a))

    p_home_more = 1.0 - _norm_cdf(0.0, h_r - a_r, math.sqrt(sd_h ** 2 + sd_a ** 2))
    p_away_more = max(0.0, 1.0 - p_home_more)

    # индивидуальные тоталы команд в периоде (линия чуть ниже ожидания)
    home_line = max(5.0, float(math.floor(h_r)) - 0.5)
    away_line = max(5.0, float(math.floor(a_r)) - 0.5)
    p_home_over = 1.0 - _norm_cdf(home_line, h_r, sd_h)
    p_away_over = 1.0 - _norm_cdf(away_line, a_r, sd_a)

    rate = (exp_remaining or total_r) / remaining if remaining > 0 else 0.0
    window = min(5.0, remaining)
    exp_next_5 = rate * window
    next_5_line = float(max(2, int(round(exp_next_5 * 0.85))))
    p_next_5 = _poisson_at_least(exp_next_5, int(next_5_line))

    return QuarterForecast(
        exp_points=total_r,
        home_exp=h_r,
        away_exp=a_r,
        line=line,
        p_over_line=p_over,
        line_low=line_low,
        p_over_low=p_over_low,
        line_high=line_high,
        p_over_high=p_over_high,
        team_line=team_line,
        p_both_min=p_both,
        p_home_more=p_home_more,
        p_away_more=p_away_more,
        home_line=home_line,
        away_line=away_line,
        p_home_over=p_home_over,
        p_away_over=p_away_over,
        exp_next_5=exp_next_5,
        p_next_5_over=p_next_5,
        next_5_line=next_5_line,
        remaining_min=remaining,
        exp_remaining=exp_remaining or total_r,
        scored=scored,
        note=note,
    )


def pct(x: float) -> str:
    return f"{round(x * 100)}%"


def period_ru(period: int, sport: str = "hockey", periods: int = 4) -> str:
    if sport == "basketball":
        if period > periods:
            n = period - periods
            return "овертайм" if n == 1 else f"{n}-й овертайм"
        if periods == 2:
            return "1-я половина" if period == 1 else "2-я половина"
        return f"{period}-я четверть"
    if period >= 4:
        return "овертайм"
    return f"{period}-й период"


def format_hockey_forecast(f: SegmentForecast, period: int = 2) -> str:
    p = period_ru(period, "hockey")
    return "\n".join([
        f"• Ожидается голов в {p}: {f.exp_goals:.2f}",
        f"• Гол в {p}: {pct(f.p_any_goal)}",
        f"• Тотал {p} >1.5: {pct(f.p_over_1_5)}",
        f"• Забьёт каждая команда: {pct(f.p_btts)}",
        f"• Гол в ближ. 5 мин: {pct(f.p_goal_next_5)} · 10 мин: {pct(f.p_goal_next_10)}",
    ])


def format_basketball_forecast(f: QuarterForecast, period: int = 1, periods: int = 4) -> str:
    p = period_ru(period, "basketball", periods)
    return "\n".join([
        f"• Ожидается очков в {p}: {f.exp_points:.1f} (хозяева {f.home_exp:.1f} / гости {f.away_exp:.1f})",
        f"• Тотал {p} > {f.line:.1f}: {pct(f.p_over_line)}",
        f"• Каждая команда наберёт {f.team_line:.0f}+: {pct(f.p_both_min)}",
        f"• ИТБ хозяев {f.home_line:.1f}: {pct(f.p_home_over)} · ИТБ гостей {f.away_line:.1f}: {pct(f.p_away_over)}",
        f"• Кто больше в {p}: хозяева {pct(f.p_home_more)} / гости {pct(f.p_away_more)}",
        f"• Очки в ближ. 5 мин: ~{f.exp_next_5:.1f} · P(≥{f.next_5_line:.0f}): {pct(f.p_next_5_over)}",
    ])


def format_soccer_forecast(f: SegmentForecast, half: int) -> str:
    half_ru = "1-й" if half == 1 else "2-й"
    return "\n".join([
        f"• Ожидается голов в {half_ru} тайме: {f.exp_goals:.2f}",
        f"• Гол в {half_ru} тайме: {pct(f.p_any_goal)}",
        f"• Тотал тайма >1.5: {pct(f.p_over_1_5)}",
        f"• Забьёт каждая команда: {pct(f.p_btts)}",
        f"• Гол в ближ. 5 мин: {pct(f.p_goal_next_5)} · 10 мин: {pct(f.p_goal_next_10)}",
    ])
