"""Сигналы матча — то, по чему отбираем прогноз.

Модель считает ожидаемый тотал по силам команд и темпу. Но в лайве видно больше:
сколько бьют, сколько попадают в цель, сколько подают угловых, сколько бросков
в створ. Этот модуль читает статистику матча из протокола ESPN и говорит,
насколько реальный темп отличается от ожидаемого: `k` — множитель к остатку
отрезка (0.75…1.35), `note` — короткая расшифровка для карточки.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional

import aiohttp

import config
from sources_espn import fetch_json

_CACHE: dict[str, tuple[float, "Tilt"]] = {}
TTL = 120.0

# сколько ударов в створ в среднем нужно на один гол
SOT_PER_GOAL = 3.3
# сколько бросков в створ (хоккей) на один гол
SHOTS_PER_GOAL = 11.0


@dataclass
class Tilt:
    k: float = 1.0                     # множитель к ожидаемому остатку тотала
    note: str = ""                     # «в цель 6:4 · угловые 5:5»
    ok: bool = False                   # были ли данные
    quality: float = 0.0               # 0…1 — насколько сигнал выражен
    extra: dict = field(default_factory=dict)


def _num(v) -> Optional[float]:
    try:
        return float(str(v).replace("%", "").strip())
    except (TypeError, ValueError):
        return None


async def _boxscore_stats(session: aiohttp.ClientSession, url: str) -> list[dict]:
    data = await fetch_json(session, url)
    teams = ((data.get("boxscore") or {}).get("teams")) or []
    out = []
    for t in teams:
        stats = {s.get("name"): s.get("displayValue") for s in (t.get("statistics") or [])}
        out.append({"name": (t.get("team") or {}).get("displayName") or "", "stats": stats})
    return out


def _pair(vals: list[Optional[float]]) -> Optional[tuple[float, float]]:
    if len(vals) >= 2 and vals[0] is not None and vals[1] is not None:
        return float(vals[0]), float(vals[1])
    return None


async def soccer_tilt(session: aiohttp.ClientSession, g, minute: float) -> Tilt:
    """Удары, удары в цель, угловые — насколько матч «живее» модели."""
    if not g.ref.get("event_id") or not g.ref.get("league_key"):
        return Tilt()
    key = f"soc:{g.id}"
    cached = _CACHE.get(key)
    if cached and time.time() - cached[0] < TTL:
        return cached[1]
    url = config.ESPN_SOCCER_SUMMARY.format(lg=g.ref["league_key"], id=g.ref["event_id"])
    try:
        teams = await _boxscore_stats(session, url)
    except Exception:
        return Tilt()
    if len(teams) < 2:
        return Tilt()
    shots = _pair([_num(t["stats"].get("totalShots")) for t in teams])
    sot = _pair([_num(t["stats"].get("shotsOnTarget")) for t in teams])
    corners = _pair([_num(t["stats"].get("wonCorners")) for t in teams])
    poss = _pair([_num(t["stats"].get("possessionPct")) for t in teams])
    goals = (float(g.home_score or 0), float(g.away_score or 0))

    if not sot or minute < 8 or (sot[0] + sot[1]) < 2:
        return Tilt()

    played = max(10.0, minute)
    rem = max(1.0, 90.0 - played)
    total_sot = sot[0] + sot[1]
    # сколько голов «должно» было быть по ударам в цель
    expected_now = total_sot / SOT_PER_GOAL
    scored = goals[0] + goals[1]
    # 1.0 = реализуют ровно по модели; меньше — бьют много, а не забивают (жёстче оборона/вратарь)
    rate_now = (scored + 0.6) / max(0.6, expected_now)
    weight = min(0.65, expected_now / 5.0)      # чем больше ударов, тем сильнее верим сигналу
    k = 1.0 + (rate_now - 1.0) * weight * 0.55
    quality = min(0.6, expected_now / 10.0)

    notes = [f"в цель {int(sot[0])}:{int(sot[1])}"]
    if shots:
        notes.append(f"удары {int(shots[0])}:{int(shots[1])}")
    if corners:
        total_corners = corners[0] + corners[1]
        per_min = total_corners / played
        notes.append(f"угловые {int(corners[0])}:{int(corners[1])}")
        if per_min >= 0.28:          # ~25 угловых за матч — сильное давление
            k *= 1.06
            quality += 0.15
        elif per_min <= 0.12:
            k *= 0.95
            quality += 0.05
    if poss:
        notes.append(f"владение {int(poss[0])}/{int(poss[1])}%")

    k = min(1.35, max(0.75, k))
    tilt = Tilt(k=k, note=" · ".join(notes), ok=True, quality=min(1.0, quality),
                extra={"sot": sot, "corners": corners, "shots": shots, "minute": played,
                       "rem": rem})
    _CACHE[key] = (time.time(), tilt)
    return tilt


async def hockey_tilt(session: aiohttp.ClientSession, g) -> Tilt:
    """Броски в створ — в хоккее лучший опережающий показатель голов."""
    event_id = g.ref.get("event_id")
    if g.source != "espn" or not event_id:
        return Tilt()
    key = f"hoc:{g.id}"
    cached = _CACHE.get(key)
    if cached and time.time() - cached[0] < TTL:
        return cached[1]
    url = (f"https://site.api.espn.com/apis/site/v2/sports/hockey/nhl/summary"
           f"?event={event_id}")
    try:
        teams = await _boxscore_stats(session, url)
    except Exception:
        return Tilt()
    if len(teams) < 2:
        return Tilt()
    shots = _pair([_num(t["stats"].get("shotsTotal") or t["stats"].get("shots")) for t in teams])
    if not shots or (shots[0] + shots[1]) < 8:
        return Tilt()
    goals = float(g.home_score or 0) + float(g.away_score or 0)
    period = max(1, int(g.period or 1))
    expected_now = (shots[0] + shots[1]) / SHOTS_PER_GOAL
    rate = (goals + 0.7) / max(1.0, expected_now)
    k = min(1.25, max(0.80, 0.6 + 0.4 * rate))
    tilt = Tilt(k=k, note=f"броски {int(shots[0])}:{int(shots[1])}", ok=True,
                quality=min(1.0, (shots[0] + shots[1]) / 40.0),
                extra={"shots": shots, "period": period})
    _CACHE[key] = (time.time(), tilt)
    return tilt


async def basketball_tilt(session: aiohttp.ClientSession, g) -> Tilt:
    """Процент попаданий — если обе команды «горячие», очков будет больше нормы."""
    event_id = g.ref.get("event_id")
    if g.source != "espn" or not event_id:
        return Tilt()
    key = f"bb:{g.id}"
    cached = _CACHE.get(key)
    if cached and time.time() - cached[0] < TTL:
        return cached[1]
    league = g.ref.get("league_key") or g.league
    url = (f"https://site.api.espn.com/apis/site/v2/sports/basketball/{league}/summary"
           f"?event={event_id}")
    try:
        teams = await _boxscore_stats(session, url)
    except Exception:
        return Tilt()
    if len(teams) < 2:
        return Tilt()
    fg = _pair([_num(t["stats"].get("fieldGoalPct")) for t in teams])
    three = _pair([_num(t["stats"].get("threePointFieldGoalPct")) for t in teams])
    if not fg:
        return Tilt()
    fg_avg = (fg[0] + fg[1]) / 2.0
    k = 1.0
    if fg_avg >= 50:
        k = 1.06
    elif fg_avg <= 42:
        k = 0.95
    note = f"попадания {fg[0]:.0f}% / {fg[1]:.0f}%"
    if three:
        note += f" · трёшки {three[0]:.0f}% / {three[1]:.0f}%"
    tilt = Tilt(k=k, note=note, ok=True, quality=0.3 if fg_avg else 0.0,
                extra={"fg": fg})
    _CACHE[key] = (time.time(), tilt)
    return tilt
