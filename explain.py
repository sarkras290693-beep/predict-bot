"""Разбор расчёта прогноза по шагам — «от чего бот отталкивается».

Запуск:  python3 explain.py
Показывает: откуда взяты числа, как посчитан темп, откуда вероятности,
и какая ставка выбирается. Работает на реальных матчах (живой или ближайший).
"""
from __future__ import annotations

import asyncio
import math

import aiohttp

import config
import bot as B
from predictor import forecast_basketball_period, forecast_hockey_period
from sources_espn import STANDINGS, Game, fetch_basketball_games, fetch_nhl_games


def _pick_game(games: list[Game]) -> Game | None:
    live = [g for g in games if g.state == "live"]
    if live:
        return live[0]
    pre = [g for g in games if g.state == "pre"]
    return pre[0] if pre else (games[0] if games else None)


def explain_basketball(g: Game, meta: dict) -> None:
    periods = int(meta.get("periods", 4))
    pm = float(meta.get("period_minutes", 12.0))
    avg = float(meta.get("avg_total", 200.0))
    h = STANDINGS.basketball(g.ref["league_key"], g.ref.get("home_id", ""))
    a = STANDINGS.basketball(g.ref["league_key"], g.ref.get("away_id", ""))
    per_team_game = avg / 2.0

    print(f"\n{'=' * 78}")
    print(f"🏀 {meta['name']}: {g.home} — {g.away}   (состояние: {g.state}, "
          f"период {g.period}, часы {g.clock or '—'})")
    print("=" * 78)
    print("\n[1] ОТКУДА ДАННЫЕ")
    print(f"    • счёт, период, часы — ESPN scoreboard ({meta['name']})")
    print(f"    • сила команд — ESPN standings ({meta['name']}), PPG и OPP PPG")
    if h:
        print(f"      {g.home}: {h[0]:.1f} очка за матч, {h[1]:.1f} пропускает, {h[2]} игр")
    else:
        print(f"      {g.home}: статистики нет → берём среднее по лиге")
    if a:
        print(f"      {g.away}: {a[0]:.1f} очка за матч, {a[1]:.1f} пропускает, {a[2]} игр")
    else:
        print(f"      {g.away}: статистики нет → берём среднее по лиге")

    print("\n[2] БАЗА: сколько в среднем набирает команда лиги за матч")
    print(f"    средний тотал лиги {avg:.0f} очков → {per_team_game:.1f} на команду")
    print(f"    доля периода ({periods} пер.): квартал = "
          f"{config.BASKETBALL_PERIOD_SHARES.get(1, 0.25):.3f} от матча")

    print("\n[3] СИЛА АТАКИ И ЗАЩИТЫ (относительно среднего по лиге)")
    if h:
        print(f"    {g.home}: атака {h[0]:.1f}/{per_team_game:.1f} = {h[0] / per_team_game:.3f}, "
              f"защита {h[1]:.1f}/{per_team_game:.1f} = {h[1] / per_team_game:.3f}")
    if a:
        print(f"    {g.away}: атака {a[0]:.1f}/{per_team_game:.1f} = {a[0] / per_team_game:.3f}, "
              f"защита {a[1]:.1f}/{per_team_game:.1f} = {a[1] / per_team_game:.3f}")

    print("\n[4] ОЖИДАНИЕ НА ПЕРИОД = база × атака своя × защита соперника")
    share = config.BASKETBALL_PERIOD_SHARES.get(1, 0.25)
    if h and a:
        hh = per_team_game * share * (h[0] / per_team_game) * (a[1] / per_team_game)
        aa = per_team_game * share * (a[0] / per_team_game) * (h[1] / per_team_game)
        print(f"    {g.home}: {per_team_game:.1f} × {share:.3f} × "
              f"{h[0] / per_team_game:.3f} × {a[1] / per_team_game:.3f} = {hh:.1f}")
        print(f"    {g.away}: {per_team_game:.1f} × {share:.3f} × "
              f"{a[0] / per_team_game:.3f} × {h[1] / per_team_game:.3f} = {aa:.1f}")
        print(f"    итого на период: ~{hh + aa:.1f} очка")

    print("\n[5] LIVE-ПОПРАВКА НА ТЕМП (если матч уже идёт)")
    print("    темп матча = (набрано + 8) / (ожидалось к этому моменту + 8),")
    print("    отдельно темп текущей четверти, веса смешиваются; ограничение 0.6–1.8")
    print(f"    сейчас: набрано {g.home_score or 0}:{g.away_score or 0}, "
          f"четверть {g.period or 1}, часов {g.clock or '—'}")

    print("\n[6] ДИСПЕРСИЯ И ВЕРОЯТНОСТИ")
    print(f"    σ команды = {config.BASKETBALL_SD_RATIO} × ожидание, "
          f"σ тотала = √(σ₁² + σ₂²); вероятности — через нормальное распределение")

    period = g.period if g.state == "live" and g.period else 1
    rem = B._period_remaining_secs(g) if g.state == "live" else None
    elapsed = max(0.0, pm - rem / 60.0) if rem is not None else 0.0
    f = forecast_basketball_period(
        h[0] if h else None, h[1] if h else None, h[2] if h else 0,
        a[0] if a else None, a[1] if a else None, a[2] if a else 0,
        league_avg_total=avg, periods=periods, period=period,
        points_in_period=(0, 0), current_score=(g.home_score or 0, g.away_score or 0),
        minutes_elapsed_in_period=elapsed, period_minutes=pm,
    )
    if g.state != "live":
        g = Game(**{**g.__dict__, "period": 1, "clock": "12:00", "state": "live"})
        f = forecast_basketball_period(
            h[0] if h else None, h[1] if h else None, h[2] if h else 0,
            a[0] if a else None, a[1] if a else None, a[2] if a else 0,
            league_avg_total=avg, periods=periods, period=1,
            points_in_period=(0, 0), current_score=(0, 0),
            minutes_elapsed_in_period=0.0, period_minutes=pm,
        )

    print("\n[7] ЧТО ВЫБИРАЕТСЯ В СТАВКУ")
    print("    берём самый вероятный рынок из диапазона 50–85% (выше — уже не ставка);")
    print("    если ни один не дотягивает до 50% — «пропуск». кф = 1 / вероятность")
    print("\n[8] ИТОГОВАЯ КАРТОЧКА (её и пришлёт бот)")
    print("-" * 78)
    print(B._basketball_text(g, f, 1 if g.state != "live" else (g.period or 1), periods)
          .replace("*", "").replace("_", ""))
    print("-" * 78)


def explain_hockey(g: Game, league_avg: float) -> None:
    h = STANDINGS.hockey(g.ref.get("home_id", ""))
    a = STANDINGS.hockey(g.ref.get("away_id", ""))
    per_team_game = league_avg / 2.0
    print(f"\n{'=' * 78}")
    print(f"🏒 {g.league_ru}: {g.home} — {g.away}   (состояние: {g.state}, "
          f"период {g.period}, часы {g.clock or '—'})")
    print("=" * 78)
    print("\n[1] ОТКУДА ДАННЫЕ")
    print("    • счёт/период/часы — ESPN scoreboard (NHL) или REST khl.ru (КХЛ)")
    print("    • сила команд — таблица лиги: забитые и пропущенные за сезон")
    if h:
        print(f"      {g.home}: {h[0]:.0f} забито / {h[1]:.0f} пропущено за {h[2]} игр "
              f"→ {h[0] / max(1, h[2]):.2f} и {h[1] / max(1, h[2]):.2f} за матч")
    if a:
        print(f"      {g.away}: {a[0]:.0f} / {a[1]:.0f} за {a[2]} игр "
              f"→ {a[0] / max(1, a[2]):.2f} и {a[1] / max(1, a[2]):.2f} за матч")
    print("\n[2] БАЗА: голы на период")
    print(f"    средний тотал лиги {league_avg:.2f} → {per_team_game:.2f} на команду за матч")
    print(f"    доли периодов: " + ", ".join(
        f"{p}-й {s:.2f}" for p, s in sorted(config.PERIOD_SHARES.items())))
    print("\n[3] ОЖИДАНИЕ = база × доля периода × атака своя × защита соперника")
    print("    (сила = (голы/игры) ÷ средний тотал команды лиги, ограничение 0.55–1.6)")
    print("\n[4] LIVE-ПОПРАВКА")
    print("    • темп матча: сколько уже забили против ожидаемого к этой минуте")
    print("    • счёт: отстающая команда атакует активнее (×1.06), ведущая — осторожнее (×0.98)")
    print("    • остаток периода масштабирует ожидание")
    print("\n[5] ВЕРОЯТНОСТИ — ПУАССОН")
    print("    P(k голов) = e^-λ · λ^k / k!  — отсюда гол в периоде, тотал > 1.5,")
    print("    «забьёт каждая», гол в ближ. 5/10 минут")
    print("\n[6] ИТОГОВАЯ КАРТОЧКА")
    print("-" * 78)
    periods = {1: (0, 0), 2: (0, 0), 3: (0, 0)}
    gg = Game(**{**g.__dict__, "period": 1, "clock": "20:00", "state": "live",
                 "home_score": 0, "away_score": 0})
    f = forecast_hockey_period(
        h[0] if h else None, h[1] if h else None, h[2] if h else 0,
        a[0] if a else None, a[1] if a else None, a[2] if a else 0,
        league_avg_total=league_avg, period=1, goals_in_period=(0, 0),
        current_score=(0, 0), minutes_elapsed_in_period=0.0,
    )
    print(B._hockey_period_text(gg, f, 1, periods).replace("*", "").replace("_", ""))
    print("-" * 78)


async def main() -> None:
    async with aiohttp.ClientSession() as session:
        await STANDINGS.refresh(session)
        nh, ns, nb = STANDINGS.counts()
        print(f"таблицы загружены: NHL {nh} команд, футбольных лиг {ns}, баскетбольных {nb}")

        # баскетбол — самый интересный матч NBA
        meta = config.BASKETBALL_LEAGUES["nba"]
        games = await fetch_basketball_games(session, "nba", meta["name"], meta)
        g = _pick_game(games)
        if g:
            explain_basketball(g, meta)

        # хоккей — ближайший матч NHL
        nhl = await fetch_nhl_games(session)
        hg = _pick_game(nhl)
        if hg:
            explain_hockey(hg, config.NHL_AVG_TOTAL)


if __name__ == "__main__":
    asyncio.run(main())
