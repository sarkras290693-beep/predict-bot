"""Расписание матчей на сегодня (МСК) из открытых данных ESPN.

Нужно, чтобы в канале был пост «что сегодня играют» и команда /today.
Работает без ключей: один запрос scoreboard на лигу, лиги опрашиваются пачками.
"""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from typing import Any, Optional
from zoneinfo import ZoneInfo

import aiohttp

import config
from sources_espn import fetch_json

ESPN = "https://site.api.espn.com/apis/site/v2/sports"
TZ = ZoneInfo(config.SUMMARY_TZ)

# Что показываем в расписании: все лиги, которые бот реально сканирует.
# Список берём из config, чтобы расписание и лайв не расходились.
SOCCER_SHOW = list(config.SOCCER_LEAGUES.keys())
BASKET_SHOW = list(config.BASKETBALL_LEAGUES.keys())

# Одновременных запросов к ESPN: лиг много, но без сотни потоков разом
FIXTURE_CONCURRENCY = 14

SPORT_ORDER = {"basketball": 0, "hockey": 1, "soccer": 2}
SPORT_EMOJI = {"basketball": "🏀", "hockey": "🏒", "soccer": "⚽"}


async def _scoreboard(session: aiohttp.ClientSession, sport: str, league: str,
                      day: str, league_ru: str, sport_key: str) -> list[dict]:
    url = f"{ESPN}/{sport}/{league}/scoreboard?dates={day}&limit=100"
    try:
        data = await fetch_json(session, url)
    except Exception:
        return []
    out: list[dict] = []
    for ev in data.get("events") or []:
        comp = (ev.get("competitions") or [{}])[0]
        home = away = None
        for t in comp.get("competitors") or []:
            nm = (t.get("team") or {}).get("displayName") or (t.get("team") or {}).get("name")
            if t.get("homeAway") == "home":
                home = nm
            else:
                away = nm
        st = ((comp.get("status") or {}).get("type") or {})
        raw = ev.get("date")
        if not raw:
            continue
        try:
            ts = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            continue
        out.append({"ts": ts, "home": home, "away": away,
                    "state": (st.get("state") or "").lower(),
                    "league": league_ru, "sport": sport_key})
    return out


async def fetch_today(session: aiohttp.ClientSession, day: Optional[date] = None) -> list[dict]:
    """Все матчи за календарный день по Москве (включая уже идущие и сыгранные)."""
    day = day or datetime.now(TZ).date()
    # ESPN отдаёт scoreboard по UTC-дате, поэтому берём три дня и фильтруем по МСК
    stamps = [(day + timedelta(days=d)).strftime("%Y%m%d") for d in (-1, 0, 1)]
    jobs = []
    for league in SOCCER_SHOW:
        meta = config.SOCCER_LEAGUES.get(league)
        if meta:
            for d in stamps:
                jobs.append(_scoreboard(session, "soccer", league, d, meta["name"], "soccer"))
    for league in BASKET_SHOW:
        meta = config.BASKETBALL_LEAGUES.get(league)
        if meta:
            for d in stamps:
                jobs.append(_scoreboard(session, "basketball", league, d, meta["name"], "basketball"))
    for d in stamps:
        jobs.append(_scoreboard(session, "hockey", "nhl", d, "NHL", "hockey"))

    sem = asyncio.Semaphore(FIXTURE_CONCURRENCY)

    async def _guarded(job):
        async with sem:
            return await job

    res = await asyncio.gather(*[_guarded(j) for j in jobs], return_exceptions=True)
    seen: set[tuple] = set()
    games: list[dict] = []
    for chunk in res:
        if isinstance(chunk, Exception):
            continue
        for g in chunk:
            local = g["ts"].astimezone(TZ)
            if local.date() != day:
                continue
            key = (local.isoformat(), g["home"], g["away"], g["league"])
            if key in seen:
                continue
            seen.add(key)
            g["local"] = local
            games.append(g)
    games.sort(key=lambda g: (SPORT_ORDER.get(g["sport"], 9), g["local"]))
    return games


def _status(g: dict) -> str:
    if g["state"] == "in":
        return "▶️ идёт"
    if g["state"] == "post":
        return "✅ завершён"
    return "·"


def fixtures_text(games: list[dict], limit: int = 38) -> str:
    """Пост «что играют сегодня»: по виду спорта, по времени МСК."""
    day = datetime.now(TZ).date()
    if games:
        day = games[0]["local"].date()
    head = [f"📅 *МАТЧИ НА {day.strftime('%d.%m')}* (МСК)", "━━━━━━━━━━━━━━━"]
    if not games:
        return "\n".join(head + ["😴 По нашим лигам сегодня матчей нет — ждём следующего дня."])

    lines = list(head)
    groups: dict[tuple, list[dict]] = {}
    for g in games:
        groups.setdefault((g["sport"], g["league"]), []).append(g)
    shown = 0
    ordered = sorted(groups.items(),
                     key=lambda kv: (SPORT_ORDER.get(kv[0][0], 9), -len(kv[1])))
    for (sport, league), items in ordered:
        if shown >= limit:
            lines.append("…и ещё матчи — полный список командой /today")
            break
        lines.append("")
        lines.append(f"{SPORT_EMOJI.get(sport, '🏆')} *{league}* · {len(items)}")
        shown_here = items[:8]
        for i, g in enumerate(shown_here):
            if shown >= limit:
                break
            last = (i == len(shown_here) - 1) and len(items) <= 8
            t = g["local"].strftime("%H:%M")
            lines.append(f"{'└' if last else '├'} {t} · {g['home']} — {g['away']} {_status(g)}".rstrip())
            shown += 1
        if len(items) > 8:
            lines.append(f"└ …ещё {len(items) - 8}")
    lines += ["", "_Время московское. Карточки со ставкой бот присылает, когда матч пойдёт._"]
    return "\n".join(lines)
