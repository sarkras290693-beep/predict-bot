"""Евролига (баскетбол): расписание и лайв из открытого API — без ключей и регистрации.

Источник тот же, что у официального live-виджета Евролиги:
  • расписание сезона:  https://api-live.euroleague.net/v1/results?seasonCode=E2025
  • live-состояние:     https://live.euroleague.net/api/Header?gamecode=132&seasoncode=E2025

Header отдаёт: Live, Quarter, RemainingPartialTime (остаток в четверти),
ScoreA/ScoreB и накопленный счёт по четвертям (ScoreQuarter1A..4A/B).

Модуль отдаёт те же Game, что и ESPN-источники, поэтому баскетбольная модель,
карточки и закрытие итогов работают без изменений.
"""
from __future__ import annotations

import asyncio
import datetime
import re
import time
from typing import Any, Optional

import aiohttp

import config
from sources_espn import Game

RESULTS = "https://api-live.euroleague.net/v1/results?seasonCode={sc}"
HEADER = "https://live.euroleague.net/api/Header?gamecode={code}&seasoncode={sc}"

DEFAULT_META = {"name": "Евролига", "avg_total": 160.0, "period_minutes": 10.0, "periods": 4}

_GAME_RE = re.compile(r"<game>(.*?)</game>", re.S)
_FIELD_RE = re.compile(r"<(\w+)>([^<]*)</\1>")

# кэш расписания: сезон меняется раз в год, а расписание — раз в сутки
_SCHED: dict[str, Any] = {"ts": 0.0, "season": "", "games": []}
_SCHED_TTL = 900.0


def _headers() -> dict[str, str]:
    return {"User-Agent": getattr(config, "USER_AGENT", "Mozilla/5.0"),
            "Accept": "application/json,text/xml,*/*"}


async def _text(session: aiohttp.ClientSession, url: str) -> str:
    async with session.get(url, headers=_headers(),
                           timeout=aiohttp.ClientTimeout(total=20, sock_connect=8)) as resp:
        resp.raise_for_status()
        return (await resp.read()).decode("utf-8-sig", "replace")


async def _json(session: aiohttp.ClientSession, url: str) -> Any:
    import json
    return json.loads(await _text(session, url))


def _season_candidates(now: Optional[datetime.datetime] = None) -> list[str]:
    """Сезон Евролиги идёт с октября по май: E2025 = сезон 2025/26."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    y = now.year
    return [f"E{y}", f"E{y - 1}", f"E{y + 1}"]


def _to_utc_ts(day: datetime.date, hhmm: str) -> float:
    """Время начала матча. В расписании — центральноевропейское; берём CET/CEST."""
    try:
        hh, mm = [int(x) for x in hhmm.strip().split(":")[:2]]
    except (ValueError, AttributeError):
        hh, mm = 0, 0
    # CEST (UTC+2) с конца марта по конец октября, иначе CET (UTC+1)
    offset = 2 if 4 <= day.month <= 10 else 1
    local = datetime.datetime(day.year, day.month, day.day, hh, mm,
                              tzinfo=datetime.timezone.utc)
    return local.timestamp() - offset * 3600


def _parse_schedule(xml: str) -> list[dict]:
    out: list[dict] = []
    for block in _GAME_RE.findall(xml):
        f = dict(_FIELD_RE.findall(block))
        code = f.get("gamenumber") or ""
        if not code:
            continue
        try:
            day = datetime.datetime.strptime((f.get("date") or "").strip(), "%b %d, %Y").date()
        except ValueError:
            continue
        played = (f.get("played") or "").strip().lower() == "true"
        out.append({
            "code": code,
            "gamecode": f.get("gamecode") or "",
            "home": (f.get("hometeam") or "?").strip(),
            "away": (f.get("awayteam") or "?").strip(),
            "home_code": (f.get("homecode") or "").strip(),
            "away_code": (f.get("awaycode") or "").strip(),
            "home_score": _int(f.get("homescore")),
            "away_score": _int(f.get("awayscore")),
            "played": played,
            "day": day,
            "start_ts": _to_utc_ts(day, f.get("time") or ""),
            "round": (f.get("gameday") or "").strip(),
        })
    return out


def _int(v: Any) -> Optional[int]:
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


async def _schedule(session: aiohttp.ClientSession) -> list[dict]:
    """Расписание текущего сезона (кэш 15 минут, сезон подбирается сам)."""
    now = time.time()
    if _SCHED["games"] and now - _SCHED["ts"] < _SCHED_TTL:
        return _SCHED["games"]
    best: list[dict] = []
    best_season = ""
    today = datetime.datetime.now(datetime.timezone.utc).date()
    for sc in _season_candidates():
        try:
            games = _parse_schedule(await _text(session, RESULTS.format(sc=sc)))
        except Exception:
            continue
        if not games:
            continue
        # сезон подходит, если в нём есть матчи в пределах ±30 дней от сегодня
        near = [g for g in games if abs((g["day"] - today).days) <= 30]
        if near:
            best, best_season = games, sc
            break
        if len(games) > len(best):
            best, best_season = games, sc
    if best:
        _SCHED.update(ts=now, season=best_season, games=best)
    return _SCHED["games"]


def _quarter_points(hdr: dict, side: str) -> dict[int, int]:
    """Накопленный счёт по четвертям -> очки В КАЖДОЙ четверти."""
    cum: list[int] = []
    for q in (1, 2, 3, 4):
        v = _int(hdr.get(f"ScoreQuarter{q}{side}"))
        cum.append(v if v is not None else 0)
    out: dict[int, int] = {}
    prev = 0
    for i, val in enumerate(cum, start=1):
        out[i] = max(0, val - prev)
        prev = val
    return out


def _build(ev: dict, hdr: Optional[dict], meta: dict) -> Game:
    """Собираем Game из строки расписания и (если есть) live-заголовка."""
    live = bool(hdr and hdr.get("Live"))
    quarter = _int(hdr.get("Quarter")) if hdr else None
    home_score = ev["home_score"]
    away_score = ev["away_score"]
    clock = ""
    status = ""
    if hdr:
        home_score = _int(hdr.get("ScoreA")) if hdr.get("ScoreA") not in (None, "") else home_score
        away_score = _int(hdr.get("ScoreB")) if hdr.get("ScoreB") not in (None, "") else away_score

    if live:
        state = "live"
        if quarter and quarter > 4:
            status = "овертайм"
        elif quarter:
            status = f"{quarter}-я четверть"
        clock = (hdr.get("RemainingPartialTime") or "").strip()
        if clock in ("", "00:00") and not quarter:
            clock = ""
        if home_score is None:
            home_score = 0
        if away_score is None:
            away_score = 0
    elif ev["played"]:
        state = "post"
        status = "завершён"
    elif ev["start_ts"] <= time.time():
        state = "post" if (home_score is not None and away_score is not None) else "pre"
        status = "завершён" if state == "post" else "скоро"
    else:
        state = "pre"
        msk = datetime.datetime.fromtimestamp(ev["start_ts"], datetime.timezone.utc) \
            + datetime.timedelta(hours=3)
        status = msk.strftime("%H:%M МСК")

    period_scores: dict[int, tuple[int, int]] = {}
    if hdr:
        hp = _quarter_points(hdr, "A")
        ap = _quarter_points(hdr, "B")
        for q in (1, 2, 3, 4):
            if hp.get(q) or ap.get(q):
                period_scores[q] = (hp[q], ap[q])

    period: Optional[int] = quarter if live and quarter else None
    if state == "live" and not period:
        period = 1

    msk_date = datetime.datetime.fromtimestamp(ev["start_ts"], datetime.timezone.utc) \
        + datetime.timedelta(hours=3)
    return Game(
        id=f"EL{ev['code']}",
        league="EUROLEAGUE",
        league_ru=meta.get("name") or "Евролига",
        sport="basketball",
        home=ev["home"],
        away=ev["away"],
        home_score=home_score,
        away_score=away_score,
        state=state,
        period=period,
        clock=clock,
        status_text=status,
        source="euroleague",
        ref={
            "event_id": ev["code"],
            "league_key": "euroleague",
            "date": msk_date.astimezone(datetime.timezone.utc).isoformat().replace("+00:00", "Z"),
            "avg_total": meta.get("avg_total", 160.0),
            "period_minutes": meta.get("period_minutes", 10.0),
            "periods": meta.get("periods", 4),
            "home_id": ev["home_code"],
            "away_id": ev["away_code"],
            "clock_secs": None,
            "period_scores": period_scores,
            "round": ev["round"],
        },
    )


async def fetch_games(session: aiohttp.ClientSession,
                      meta: Optional[dict] = None) -> list[Game]:
    """Матчи Евролиги на сегодня (МСК): прошедшие, идущие и предстоящие."""
    meta = meta or getattr(config, "EUROLEAGUE_META", DEFAULT_META)
    schedule = await _schedule(session)
    if not schedule:
        return []
    now = time.time()
    msk_today = (datetime.datetime.now(datetime.timezone.utc)
                 + datetime.timedelta(hours=3)).date()

    picked: list[dict] = []
    for ev in schedule:
        start_msk = (datetime.datetime.fromtimestamp(ev["start_ts"], datetime.timezone.utc)
                     + datetime.timedelta(hours=3))
        if start_msk.date() != msk_today:
            # матч начался вчера по МСК, но ещё может идти (ночные игры)
            if not (now - ev["start_ts"] < 4 * 3600 and not ev["played"]):
                continue
        picked.append(ev)
    picked = picked[:12]

    out: list[Game] = []
    for ev in picked:
        hdr: Optional[dict] = None
        started = ev["start_ts"] <= now
        # live-заголовок нужен только по идущим и недавно завершённым
        if started and now - ev["start_ts"] < 5 * 3600:
            try:
                hdr = await _json(session, HEADER.format(code=ev["code"],
                                                         sc=_SCHED.get("season") or ""))
            except Exception:
                hdr = None
        out.append(_build(ev, hdr, meta))
    return out


async def fetch_scoreboard(session: aiohttp.ClientSession) -> list[Game]:
    """Псевдоним для единообразия с ESPN-источниками."""
    return await fetch_games(session)
