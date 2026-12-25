"""Самопроверка без Telegram: источники + модели (хоккей все периоды, баскетбол, футбол).

Запуск:  python3 dry_run.py
"""
from __future__ import annotations

import asyncio
import sys

import aiohttp

import config
from predictor import (
    forecast_basketball_period,
    forecast_hockey_period,
    forecast_soccer_half,
    pct,
)
from sources_espn import (
    STANDINGS,
    fetch_basketball_games,
    fetch_nhl_games,
    fetch_soccer_games,
)
from sources_khl import KhlClient


async def main() -> int:
    ok = True
    async with aiohttp.ClientSession() as session:
        # 1) Таблицы
        try:
            await STANDINGS.refresh(session)
            nh, ns, nb = STANDINGS.counts()
            print(f"[OK] таблицы: NHL {nh} команд, футбольных лиг {ns}, баскетбольных лиг {nb}")
        except Exception as e:
            ok = False
            print(f"[FAIL] таблицы: {e}")

        # 2) NHL
        try:
            gs = await fetch_nhl_games(session)
            print(f"[OK] NHL: {len(gs)} матчей, живых {sum(1 for g in gs if g.state == 'live')}")
        except Exception as e:
            ok = False
            print(f"[FAIL] NHL: {e}")

        # 3) КХЛ
        try:
            khl = KhlClient(session)
            gs = await khl.calendar_today()
            table = await khl.standings()
            print(f"[OK] КХЛ: {len(gs)} матчей, таблица {len(table)} команд")
        except Exception as e:
            ok = False
            print(f"[FAIL] КХЛ: {e}")

        # 4) Баскетбол — все лиги
        for lg, meta in config.BASKETBALL_LEAGUES.items():
            try:
                evs = await fetch_basketball_games(session, lg, meta["name"], meta)
                live = [g for g in evs if g.state == "live"]
                print(f"[OK] {meta['name']}: {len(evs)} матчей, живых {len(live)}")
            except Exception as e:
                ok = False
                print(f"[FAIL] {meta['name']}: {e}")

        # 5) Футбол — все лиги
        soccer_bad = 0
        for lg, meta in config.SOCCER_LEAGUES.items():
            try:
                await fetch_soccer_games(session, lg, meta["name"], meta["avg_total"])
            except Exception as e:
                soccer_bad += 1
                print(f"[FAIL] {meta['name']}: {e}")
        print(f"[{'OK' if not soccer_bad else 'FAIL'}] футбол: {len(config.SOCCER_LEAGUES) - soccer_bad}"
              f"/{len(config.SOCCER_LEAGUES)} лиг")
        ok = ok and soccer_bad == 0

        # 6) Модель хоккея — все периоды
        for period in (1, 2, 3, 4):
            try:
                f = forecast_hockey_period(
                    111.6, 97.2, 36, 104.4, 104.4, 36,
                    league_avg_total=config.NHL_AVG_TOTAL,
                    period=period,
                    goals_in_period=(1, 0) if period <= 3 else (0, 0),
                    current_score=(1, 0),
                    minutes_elapsed_in_period=5.0,
                )
                label = "овертайм" if period == 4 else f"{period}-й период"
                print(f"[OK] хоккей, {label}: E={f.exp_goals:.2f} (остаток {f.exp_remaining:.2f}) "
                      f"P(гол)={pct(f.p_any_goal)} O1.5={pct(f.p_over_1_5)} "
                      f"BTTS={pct(f.p_btts)} 5м={pct(f.p_goal_next_5)}")
            except Exception as e:
                ok = False
                print(f"[FAIL] хоккей, период {period}: {e}")

        # 7) Модель баскетбола — все четверти
        for period in (1, 2, 3, 4, 5):
            try:
                f = forecast_basketball_period(
                    115.0, 112.0, 30, 112.0, 115.0, 30,
                    league_avg_total=228.0, periods=4, period=period,
                    points_in_period=(12, 10) if period == 3 else (0, 0),
                    current_score=(59, 59),
                    minutes_elapsed_in_period=4.0,
                    period_minutes=12.0,
                )
                label = "овертайм" if period == 5 else f"{period}-я четверть"
                print(f"[OK] баскетбол, {label}: E={f.exp_points:.0f} баллов · "
                      f"тотал>{f.line_low:.1f}={pct(f.p_over_low)}, "
                      f">{f.line_high:.1f}={pct(f.p_over_high)} · "
                      f"обе {f.team_line:.0f}+={pct(f.p_both_min)} · "
                      f"5м={f.exp_next_5:.0f} ({pct(f.p_next_5_over)})")
            except Exception as e:
                ok = False
                print(f"[FAIL] баскетбол, период {period}: {e}")

        # 8) Футбол
        try:
            f = forecast_soccer_half(
                1.8, 0.9, 16, 1.2, 1.4, 16,
                avg_total=2.9, half=2,
                goals_in_half=(0, 1),
                minutes_elapsed=10.0,
                match_score=(0, 1),
            )
            print(f"[OK] футбол, 2-й тайм: E={f.exp_goals:.2f} P(гол)={pct(f.p_any_goal)} "
                  f"O1.5={pct(f.p_over_1_5)} BTTS={pct(f.p_btts)}")
        except Exception as e:
            ok = False
            print(f"[FAIL] футбол-прогноз: {e}")

    print("\nИТОГ:", "все проверки пройдены" if ok else "есть ошибки")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
