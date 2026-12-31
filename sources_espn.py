"""Общая модель матча и парсеры ESPN."""
from __future__ import annotations

import asyncio
import datetime
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Optional

import aiohttp

import config

log = logging.getLogger("livepred")


@dataclass
class Game:
    id: str
    league: str            # NHL / KHL / EPL ...
    league_ru: str
    sport: str             # hockey | soccer | basketball
    home: str
    away: str
    home_score: Optional[int]
    away_score: Optional[int]
    state: str             # pre | live | post
    period: Optional[int]   # хоккей: номер периода; футбол: номер тайма
    clock: str             # отображаемое время
    status_text: str
    source: str            # espn | khl
    ref: dict = field(default_factory=dict)   # служебные id для детальных запросов

    @property
    def score_str(self) -> str:
        if self.home_score is None or self.away_score is None:
            return "–"
        return f"{self.home_score}:{self.away_score}"


FETCH_TIMEOUT = aiohttp.ClientTimeout(total=20, sock_connect=8)


async def fetch_json(session: aiohttp.ClientSession, url: str, **kwargs) -> Any:
    """GET+JSON с передышкой на лимитах ESPN.

    31.12: после перехода на полный список лиг (221) бот получил серию 403, и ESPN
    на несколько минут перестал отдавать вообще всё — включая NHL и теннис. Теперь
    на 403/429 сначала ждём и пробуем ещё раз, и только потом сдаёмся.
    """
    import asyncio as _aio

    kwargs.setdefault("timeout", FETCH_TIMEOUT)
    last: Optional[Exception] = None
    for attempt in range(3):
        async with session.get(url, headers={"User-Agent": config.USER_AGENT}, **kwargs) as resp:
            if resp.status in (403, 429) and attempt < 2:
                await resp.release()
                await _aio.sleep(1.5 * (attempt + 1))
                continue
            resp.raise_for_status()
            return await resp.json(content_type=None)
    if last:
        raise last
    raise RuntimeError("ESPN не ответил")


# ---------------------------------------------------------------------------
# Хоккей NHL (ESPN)
# ---------------------------------------------------------------------------

def _espn_comp(event: dict) -> dict:
    comps = event.get("competitions") or [{}]
    return comps[0]


def parse_nhl_event(event: dict) -> Game:
    comp = _espn_comp(event)
    status = comp.get("status", {})
    stype = status.get("type", {})
    state_name = (stype.get("name") or "").upper()
    if state_name in ("STATUS_FINAL", "STATUS_END_PERIOD", "STATUS_POSTPONED", "STATUS_CANCELED"):
        state = "post"
    elif state_name in ("STATUS_SCHEDULED", "STATUS_PRE_GAME", "STATUS_DELAYED"):
        state = "pre"
    else:
        state = "live" if stype.get("state") == "in" or "IN_PROGRESS" in state_name or "INTERMISSION" in state_name else "pre"

    home = away = None
    home_score = away_score = None
    hockey_period_scores: dict[int, tuple[int, int]] = {}
    for c in comp.get("competitors", []):
        try:
            sc = int(c.get("score") or 0)
        except (TypeError, ValueError):
            sc = None
        side_home = c.get("homeAway") == "home"
        if side_home:
            home, home_score = c.get("team", {}).get("displayName", "?"), sc
        else:
            away, away_score = c.get("team", {}).get("displayName", "?"), sc
        for i, ls in enumerate(c.get("linescores") or [], start=1):
            try:
                val = int(float(ls.get("value") if ls.get("value") is not None else ls.get("displayValue")))
            except (TypeError, ValueError):
                continue
            cur = hockey_period_scores.get(i, (0, 0))
            hockey_period_scores[i] = (val, cur[1]) if side_home else (cur[0], val)

    period = status.get("period")
    if period is not None:
        try:
            period = int(period)
        except (TypeError, ValueError):
            period = None

    # Перерыв: ESPN помечает INTERMISSION — считаем live, текст — явно
    if "INTERMISSION" in state_name:
        state = "live"
        if "INTERMISSION" not in (stype.get("detail") or "").upper():
            stype_detail = "Intermission · " + (stype.get("detail") or "")
        else:
            stype_detail = stype.get("detail") or ""
    else:
        stype_detail = stype.get("detail") or stype.get("description") or ""

    display = status.get("displayClock") or ""
    if not display and status.get("clock") is not None:
        try:
            secs = int(float(status["clock"]))
            display = f"{secs // 60}:{secs % 60:02d}"
        except (TypeError, ValueError):
            display = ""

    home_id = away_id = ""
    for c in comp.get("competitors", []):
        tid = str((c.get("team") or {}).get("id") or "")
        if c.get("homeAway") == "home":
            home_id = tid
        else:
            away_id = tid

    return Game(
        id=str(event.get("id")),
        league="NHL",
        league_ru="NHL",
        sport="hockey",
        home=home or "?",
        away=away or "?",
        home_score=home_score,
        away_score=away_score,
        state=state,
        period=period,
        clock=display,
        status_text=stype_detail,
        source="espn",
        ref={
            "event_id": str(event.get("id")),
            "league_key": "nhl",
            "date": event.get("date") or "",
            "home_id": home_id,
            "away_id": away_id,
            "clock_secs": status.get("clock"),
            "period_scores": hockey_period_scores,
        },
    )


# ---------------------------------------------------------------------------
# Афиша США: ESPN по умолчанию отдаёт свой «сегодняшний» день, и он отстаёт.
# Из-за этого в 11 утра по МСК в выдаче лежали только ночные матчи, которые уже
# закончились, а матчи следующей ночи не появлялись вовсе → прематч по NBA/NHL
# их просто не видел. Поэтому спрашиваем ещё и явные даты (сегодня и завтра по
# времени восточного побережья США) и склеиваем ответы без повторов.
def et_date_keys(days_ahead: int = 1) -> tuple[str, ...]:
    now = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=5)
    return tuple((now + datetime.timedelta(days=i)).strftime("%Y%m%d")
                 for i in range(days_ahead + 1))


def merge_games(*lists: list["Game"]) -> list["Game"]:
    """Склейка нескольких выдач: один матч — одна запись (по id, свежая версия)."""
    out: dict[str, "Game"] = {}
    for games in lists:
        for g in games or []:
            out[str(g.id)] = g
    return list(out.values())

async def fetch_nhl_games(session: aiohttp.ClientSession) -> list[Game]:
    urls = [config.ESPN_HOCKEY_SCOREBOARD]
    urls += [f"{config.ESPN_HOCKEY_SCOREBOARD}?dates={d}" for d in et_date_keys()]
    got = await asyncio.gather(*[fetch_json(session, u) for u in urls],
                               return_exceptions=True)
    parts: list[list[Game]] = []
    for data in got:
        if isinstance(data, dict):
            parts.append([parse_nhl_event(e) for e in data.get("events", [])])
    return merge_games(*parts)


async def fetch_nhl_summary(session: aiohttp.ClientSession, event_id: str) -> dict:
    """Сводка матча: голы по периодам (из plays)."""
    data = await fetch_json(session, config.ESPN_HOCKEY_SUMMARY.format(id=event_id))
    plays = data.get("plays", [])
    period_scores: dict[int, tuple[int, int]] = {}
    p2_goals: list[dict] = []
    for p in plays:
        if not p.get("scoringPlay"):
            continue
        per = (p.get("period") or {}).get("number")
        if per is None:
            continue
        hs, as_ = p.get("homeScore"), p.get("awayScore")
        if hs is None or as_ is None:
            continue
        period_scores[int(per)] = (int(hs), int(as_))
        if int(per) == 2:
            p2_goals.append({
                "clock": (p.get("clock") or {}).get("displayValue", ""),
                "text": p.get("text", ""),
                "home": int(hs),
                "away": int(as_),
            })

    # суммы по периодам (счёт после периода -> голы в периоде)
    def period_goals(n: int) -> tuple[int, int]:
        prev = period_scores.get(n - 1, (0, 0))
        cur = period_scores.get(n, prev)
        return cur[0] - prev[0], cur[1] - prev[1]

    periods: dict[int, tuple[int, int]] = {n: period_goals(n) for n in (1, 2, 3, 4)}
    completed = False
    try:
        comp0 = ((data.get("header") or {}).get("competitions") or [{}])[0]
        completed = bool(((comp0.get("status") or {}).get("type") or {}).get("completed"))
    except Exception:
        completed = False
    last = max(period_scores) if period_scores else None
    return {
        "completed": completed,
        "final": period_scores.get(last) if last is not None else None,
        "p1": periods[1],
        "p2": periods[2],
        "p3": periods[3],
        "ot": periods[4],
        "periods": periods,
        "p2_goals": p2_goals,
        "totals": period_scores,
    }


# ---------------------------------------------------------------------------
# Футбол (ESPN)
# ---------------------------------------------------------------------------

def parse_soccer_event(event: dict, league_key: str, league_ru: str, avg_total: float) -> Game:
    comp = _espn_comp(event)
    status = comp.get("status", {})
    stype = status.get("type", {})
    state_name = (stype.get("name") or "").upper()
    st_state = stype.get("state")
    if st_state == "post" or "FULL_TIME" in state_name or state_name.endswith("_POST"):
        state = "post"
    elif st_state == "in" or "IN_PROGRESS" in state_name or "HALFTIME" in state_name or "FIRST_HALF" in state_name or "SECOND_HALF" in state_name:
        state = "live"
    else:
        state = "pre"

    home = away = None
    home_score = away_score = None
    for c in comp.get("competitors", []):
        try:
            sc = int(c.get("score") or 0)
        except (TypeError, ValueError):
            sc = None
        if c.get("homeAway") == "home":
            home, home_score = c.get("team", {}).get("displayName", "?"), sc
        else:
            away, away_score = c.get("team", {}).get("displayName", "?"), sc

    period = status.get("period")
    if period is not None:
        try:
            period = int(period)
        except (TypeError, ValueError):
            period = None
    if "HALFTIME" in state_name:
        period = 1  # перерыв между таймами — тайм 1 завершён, сообщим про 2-й на переходе

    display = status.get("displayClock") or ""

    home_id = away_id = ""
    for c in comp.get("competitors", []):
        tid = str((c.get("team") or {}).get("id") or "")
        if c.get("homeAway") == "home":
            home_id = tid
        else:
            away_id = tid

    return Game(
        id=str(event.get("id")),
        league=league_key,
        league_ru=league_ru,
        sport="soccer",
        home=home or "?",
        away=away or "?",
        home_score=home_score,
        away_score=away_score,
        state=state,
        period=period,
        clock=display,
        status_text=stype.get("detail") or stype.get("description") or "",
        source="espn",
        ref={
            "event_id": str(event.get("id")),
            "league_key": league_key,
            "avg_total": avg_total,
            "date": event.get("date") or "",
            "home_id": home_id,
            "away_id": away_id,
            "clock_secs": status.get("clock"),
        },
    )


async def fetch_soccer_games(session: aiohttp.ClientSession, league_key: str, league_ru: str, avg_total: float) -> list[Game]:
    url = config.ESPN_SOCCER_SCOREBOARD.format(lg=league_key)
    data = await fetch_json(session, url)
    return [parse_soccer_event(e, league_key, league_ru, avg_total) for e in data.get("events", [])]


async def fetch_soccer_summary(session: aiohttp.ClientSession, league_key: str, event_id: str) -> dict:
    """Голы с минутами — для разбивки по таймам."""
    url = config.ESPN_SOCCER_SUMMARY.format(lg=league_key, id=event_id)
    data = await fetch_json(session, url)
    # точный счёт по таймам: ESPN отдаёт его в header.competitions[].competitors[].linescores
    halves: dict[int, tuple[int, int]] = {}
    completed = False
    try:
        comp0 = ((data.get("header") or {}).get("competitions") or [{}])[0]
        completed = bool(((comp0.get("status") or {}).get("type") or {}).get("completed"))
        comp = ((data.get("header") or {}).get("competitions") or [{}])[0]
        home_ls = away_ls = None
        for c in comp.get("competitors") or []:
            vals = [int(str(x.get("displayValue") or 0) or 0) for x in (c.get("linescores") or [])]
            if c.get("homeAway") == "home":
                home_ls = vals
            else:
                away_ls = vals
        if home_ls and away_ls:
            for i in range(min(len(home_ls), len(away_ls), 2)):
                halves[i + 1] = (home_ls[i], away_ls[i])
    except Exception:
        halves = {}
    goals = []
    for ke in data.get("keyEvents", []):
        if (ke.get("type") or {}).get("text") != "Goal":
            continue
        clock = (ke.get("clock") or {}).get("displayValue", "")
        minute = None
        digits = ""
        for ch in clock:
            if ch.isdigit():
                digits += ch
            elif digits:
                break
        if digits:
            minute = int(digits)
        team = ((ke.get("team") or {}).get("displayName")
                or ((ke.get("athletesInvolved") or [{}])[0].get("displayName")))
        goals.append({"minute": minute, "clock": clock, "team": team, "text": ke.get("text", "")})
    return {"goals": goals, "halves": halves, "completed": completed}


# ---------------------------------------------------------------------------
# Баскетбол (ESPN): NBA, WNBA, NCAA, G-Лига, NBL, FIBA
# ---------------------------------------------------------------------------

def parse_basketball_event(event: dict, league_key: str, league_ru: str, meta: dict) -> Game:
    comp = _espn_comp(event)
    status = comp.get("status", {})
    stype = status.get("type", {})
    state_name = (stype.get("name") or "").upper()
    st_state = stype.get("state")
    if st_state == "post" or "FINAL" in state_name or "POSTPONED" in state_name or "CANCELED" in state_name:
        state = "post"
    elif st_state == "in" or "IN_PROGRESS" in state_name or "HALFTIME" in state_name or "END_PERIOD" in state_name:
        state = "live"
    else:
        state = "pre"

    home = away = None
    home_score = away_score = None
    home_id = away_id = ""
    period_scores: dict[int, tuple[int, int]] = {}
    for c in comp.get("competitors", []):
        try:
            sc = int(c.get("score") or 0)
        except (TypeError, ValueError):
            sc = None
        tid = str((c.get("team") or {}).get("id") or "")
        side_home = c.get("homeAway") == "home"
        if side_home:
            home, home_score, home_id = c.get("team", {}).get("displayName", "?"), sc, tid
        else:
            away, away_score, away_id = c.get("team", {}).get("displayName", "?"), sc, tid
        for i, ls in enumerate(c.get("linescores") or [], start=1):
            try:
                val = int(float(ls.get("value") if ls.get("value") is not None else ls.get("displayValue")))
            except (TypeError, ValueError):
                continue
            cur = period_scores.get(i, (0, 0))
            period_scores[i] = (val, cur[1]) if side_home else (cur[0], val)

    period = status.get("period")
    try:
        period = int(period) if period is not None else None
    except (TypeError, ValueError):
        period = None

    display = status.get("displayClock") or ""
    detail = stype.get("detail") or stype.get("description") or ""
    if state == "live" and not display and status.get("clock") is not None:
        try:
            secs = int(float(status["clock"]))
            display = f"{secs // 60}:{secs % 60:02d}"
        except (TypeError, ValueError):
            display = ""

    return Game(
        id=str(event.get("id")),
        league=league_key.upper(),
        league_ru=league_ru,
        sport="basketball",
        home=home or "?",
        away=away or "?",
        home_score=home_score,
        away_score=away_score,
        state=state,
        period=period,
        clock=display,
        status_text=detail,
        source="espn",
        ref={
            "event_id": str(event.get("id")),
            "league_key": league_key,
            "date": event.get("date") or "",
            "avg_total": meta.get("avg_total", 200.0),
            "period_minutes": meta.get("period_minutes", 12.0),
            "periods": meta.get("periods", 4),
            "home_id": home_id,
            "away_id": away_id,
            "clock_secs": status.get("clock"),
            "period_scores": period_scores,
        },
    )


async def fetch_basketball_games(session: aiohttp.ClientSession, league_key: str, league_ru: str, meta: dict) -> list[Game]:
    base = config.ESPN_BASKETBALL_SCOREBOARD.format(lg=league_key)
    urls = [base] + [f"{base}?dates={d}" for d in et_date_keys()]
    got = await asyncio.gather(*[fetch_json(session, u) for u in urls],
                               return_exceptions=True)
    parts: list[list[Game]] = []
    for data in got:
        if isinstance(data, dict):
            parts.append([parse_basketball_event(e, league_key, league_ru, meta)
                          for e in data.get("events", [])])
    return merge_games(*parts)


async def fetch_basketball_summary(session: aiohttp.ClientSession, league_key: str, event_id: str) -> dict:
    """Счёт по периодам из сводки (если есть linescores)."""
    url = config.ESPN_BASKETBALL_SUMMARY.format(lg=league_key, id=event_id)
    data = await fetch_json(session, url)
    completed = False
    try:
        comp0 = ((data.get("header") or {}).get("competitions") or [{}])[0]
        completed = bool(((comp0.get("status") or {}).get("type") or {}).get("completed"))
    except Exception:
        completed = False
    per: dict[int, tuple[int, int]] = {}
    for c in ((data.get("header") or {}).get("competitions") or [{}])[0].get("competitors", []):
        side = 0 if c.get("homeAway") == "home" else 1
        for i, ls in enumerate(c.get("linescores") or [], start=1):
            try:
                val = int(float(ls.get("displayValue") or ls.get("value") or 0))
            except (TypeError, ValueError):
                continue
            cur = per.get(i, (0, 0))
            per[i] = (val, cur[1]) if side == 0 else (cur[0], val)
    final = (sum(v[0] for v in per.values()), sum(v[1] for v in per.values())) if per else None
    return {"periods": per, "completed": completed, "final": final}


# ---------------------------------------------------------------------------
# Таблицы (GF/GA) — кэш
# ---------------------------------------------------------------------------

async def fetch_team_split(session: aiohttp.ClientSession, sport: str, league_key: str,
                            team_id: str, side: str, limit: int = 10) -> Optional[dict]:
    """Последние игры команды на нужной стороне: дома или в гостях.

    Владелец 31.12: прематч должен считаться не по таблице сезона, а по последним
    10 домашним играм хозяев и последним 10 гостевым играм гостей. Здесь и берём
    именно этот срез: фильтруем расписание команды по стороне и берём последние
    завершённые матчи.

    Возвращает {"n", "gf", "ga", "w", "d", "l", "games"} или None, если данных нет.
    """
    if not team_id:
        return None
    path = {"soccer": "soccer", "basketball": "basketball", "hockey": "hockey"}.get(sport)
    if not path:
        return None
    if sport == "hockey":
        league_key = "nhl"          # КХЛ ESPN не отдаёт, там остаётся таблица
    url = config.ESPN_TEAM_SCHEDULE.format(path=path, lg=league_key, team=team_id)
    try:
        data = await fetch_json(session, url)
    except Exception as e:
        log.debug("расписание %s/%s: %s", sport, team_id, e)
        return None
    played: list[tuple[float, float, float]] = []      # (дата, забито, пропущено)
    wins = draws = loses = 0
    for ev in data.get("events") or []:
        comps = ev.get("competitions") or []
        if not comps:
            continue
        comp = comps[0]
        st = (comp.get("status") or {}).get("type") or {}
        if not (st.get("completed") or st.get("state") == "post"):
            continue                     # матч ещё не сыгран
        mine = theirs = None
        for c in comp.get("competitors") or []:
            if str(c.get("homeAway")) == side and \
                    str((c.get("team") or {}).get("id")) == str(team_id):
                mine = c              # наша команда на нужной стороне
            elif str(c.get("homeAway")) != side:
                theirs = c            # соперник — на противоположной
        if mine is None or theirs is None:
            continue                  # в этом матче команда играла не на этой стороне
        try:
            gf = float((mine.get("score") or {}).get("value"))
            ga = float((theirs.get("score") or {}).get("value"))
        except (TypeError, ValueError):
            continue
        ts = 0.0
        try:
            ts = datetime.datetime.fromisoformat(
                str(ev.get("date") or "").replace("Z", "+00:00")).timestamp()
        except Exception:
            ts = 0.0
        played.append((ts, gf, ga))
    if not played:
        return None
    played.sort(key=lambda x: x[0])
    last = played[-limit:]
    n = len(last)
    for _, gf, ga in last:               # счёт серии — по тем же играм, что и средние
        if gf > ga:
            wins += 1
        elif gf < ga:
            loses += 1
        else:
            draws += 1
    return {"n": n,
            "gf": sum(p[1] for p in last) / n,
            "ga": sum(p[2] for p in last) / n,
            "w": wins, "d": draws, "l": loses,
            "side": side}


class StandingsCache:
    def __init__(self) -> None:
        self._hockey: dict[str, tuple[float, float, int]] = {}  # team_id -> (gf, ga, gp)
        self._soccer: dict[str, dict[str, tuple[float, float, int]]] = {}  # league -> {team_id: ...}
        self._basketball: dict[str, dict[str, tuple[float, float, int]]] = {}  # league -> {team_id: (ppg, opp, gp)}
        self._ts: float = 0.0
        self._rr: int = 0            # указатель окна для таблиц футбольных лиг

    def fresh(self) -> bool:
        return time.time() - self._ts < config.STANDINGS_TTL and bool(self._hockey)

    def hockey(self, team_id: str) -> Optional[tuple[float, float, int]]:
        return self._hockey.get(team_id)

    def soccer(self, league_key: str, team_id: str) -> Optional[tuple[float, float, int]]:
        return self._soccer.get(league_key, {}).get(team_id)

    def basketball(self, league_key: str, team_id: str) -> Optional[tuple[float, float, int]]:
        return self._basketball.get(league_key, {}).get(team_id)

    async def refresh(self, session: aiohttp.ClientSession) -> None:
        import asyncio as _aio

        sem = _aio.Semaphore(8)

        async def _get(url: str):
            async with sem:
                try:
                    return await fetch_json(session, url)
                except Exception:
                    return None

        # NHL + футбольные лиги + баскетбольные лиги параллельно.
        # Футбольных лиг теперь 221: качать таблицы по всем сразу — это 221 запрос
        # подряд и бан от ESPN. Берём окно и двигаем его при каждом обновлении,
        # поэтому за несколько обновлений таблицы есть по всем лигам.
        all_soccer = list(config.SOCCER_LEAGUES)
        cap = int(getattr(config, "STANDINGS_LEAGUES_MAX", 60) or 0)
        if cap and cap < len(all_soccer):
            start = self._rr % len(all_soccer)
            soccer_keys = [all_soccer[(start + i) % len(all_soccer)] for i in range(cap)]
            self._rr = (start + cap) % len(all_soccer)
        else:
            soccer_keys = all_soccer
        basket_keys = list(config.BASKETBALL_LEAGUES)
        urls = [config.ESPN_HOCKEY_STANDINGS]
        urls += [config.ESPN_SOCCER_STANDINGS.format(lg=lg) for lg in soccer_keys]
        urls += [config.ESPN_BASKETBALL_STANDINGS.format(lg=lg) for lg in basket_keys]
        results = await _aio.gather(*[_get(u) for u in urls])

        hockey = {}
        if results[0]:
            _walk_espn_standings(results[0], hockey)
        if hockey:
            self._hockey = hockey

        for lg, data in zip(soccer_keys, results[1:1 + len(soccer_keys)]):
            if not data:
                continue
            table: dict[str, tuple[float, float, int]] = {}
            _walk_espn_standings(data, table)
            if table:
                self._soccer[lg] = table

        for lg, data in zip(basket_keys, results[1 + len(soccer_keys):]):
            if not data:
                continue
            table: dict[str, tuple[float, float, int]] = {}
            _walk_basketball_standings(data, table)
            if table:
                self._basketball[lg] = table
        self._ts = time.time()

    def counts(self) -> tuple[int, int, int]:
        return (len(self._hockey), len(self._soccer), len(self._basketball))


def _walk_basketball_standings(node: Any, out: dict, depth: int = 0) -> None:
    """PPG / OPP PPG / GP из таблиц баскетбола (ESPN отдаёт их в stats)."""
    if depth > 8 or node is None:
        return
    if isinstance(node, dict):
        entries = None
        if node.get("entries"):
            entries = node["entries"]
        elif isinstance(node.get("standings"), dict) and node["standings"].get("entries"):
            entries = node["standings"]["entries"]
        if entries:
            for e in entries:
                team = e.get("team") or {}
                tid = str(team.get("id") or "")
                ppg = opp = None
                pf = pa = gp = None
                for s in e.get("stats", []) or []:
                    ab = (s.get("abbreviation") or "").upper().replace(" ", "")
                    try:
                        val = float(s.get("value"))
                    except (TypeError, ValueError):
                        continue
                    if ab == "PPG":
                        ppg = val
                    elif ab == "OPPPPG":
                        opp = val
                    elif ab == "PF":
                        pf = val
                    elif ab == "PA":
                        pa = val
                    elif ab == "GP":
                        gp = val
                if ppg is None and pf:
                    gp_est = gp or 1
                    ppg = pf / gp_est if gp_est else None
                if gp is None and pf and ppg:
                    gp = int(round(pf / ppg))
                if opp is None and pa and gp:
                    opp = pa / gp
                if tid and ppg and opp:
                    out[tid] = (ppg, opp, int(gp or 0))
            return
        for v in node.values():
            _walk_basketball_standings(v, out, depth + 1)
    elif isinstance(node, list):
        for v in node:
            _walk_basketball_standings(v, out, depth + 1)


def _walk_espn_standings(node: Any, out: dict, depth: int = 0) -> None:
    if depth > 8 or node is None:
        return
    if isinstance(node, dict):
        entries = None
        if node.get("entries"):
            entries = node["entries"]
        elif isinstance(node.get("standings"), dict) and node["standings"].get("entries"):
            entries = node["standings"]["entries"]
        if entries:
            for e in entries:
                team = e.get("team") or {}
                tid = str(team.get("id") or "")
                gf = ga = gp = None
                for s in e.get("stats", []) or []:
                    ab = (s.get("abbreviation") or "").upper()
                    try:
                        val = float(s.get("value"))
                    except (TypeError, ValueError):
                        continue
                    if ab in ("GF", "F"):
                        gf = val
                    elif ab in ("GA", "A"):
                        ga = val
                    elif ab == "GP":
                        gp = val
                if tid and gf is not None and ga is not None:
                    out[tid] = (gf, ga, int(gp or 0))
            return
        for v in node.values():
            _walk_espn_standings(v, out, depth + 1)
    elif isinstance(node, list):
        for v in node:
            _walk_espn_standings(v, out, depth + 1)


STANDINGS = StandingsCache()
