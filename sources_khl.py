"""Источник данных КХЛ: официальный REST khl.ru (без ключа).

Сессия: GET главной страницы -> cookie + Bitrix sessid, затем POST /rest/.../.
"""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timezone
from typing import Optional

import aiohttp

import config
from sources_espn import Game

_SESSID_RE = re.compile(r"sessid['\"]?\s*[:=]\s*['\"]([0-9a-f]{32})['\"]")


class KhlClient:
    def __init__(self, session: aiohttp.ClientSession) -> None:
        self._session = session
        self._sessid: str = ""
        self._lock = asyncio.Lock()
        self._last_request: float = 0.0

    async def _prime(self) -> None:
        headers = {
            "User-Agent": config.USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "ru-RU,ru;q=0.9",
        }
        async with self._session.get(config.KHL_SITE + "/", headers=headers, allow_redirects=True) as resp:
            html = await resp.text(errors="ignore")
        m = _SESSID_RE.search(html)
        if not m:
            raise RuntimeError("khl.ru: sessid не найден")
        self._sessid = m.group(1)

    async def _post(self, path: str, form: dict) -> dict:
        async with self._lock:
            # не чаще 1 запроса в секунду к khl.ru
            wait = 1.0 - (asyncio.get_event_loop().time() - self._last_request)
            if wait > 0:
                await asyncio.sleep(wait)
            if not self._sessid:
                await self._prime()
            headers = {
                "User-Agent": config.USER_AGENT,
                "X-Requested-With": "XMLHttpRequest",
                "Origin": config.KHL_SITE,
                "Referer": config.KHL_SITE + "/",
                "Accept": "application/json, text/javascript, */*; q=0.01",
            }
            data = {"sessid": self._sessid, **form}
            url = config.KHL_SITE + path
            async with self._session.post(url, data=data, headers=headers, allow_redirects=False) as resp:
                self._last_request = asyncio.get_event_loop().time()
                if resp.status == 307:  # sessid истёк — пере-примусь один раз
                    self._sessid = ""
                    await self._prime()
                    data["sessid"] = self._sessid
                    async with self._session.post(url, data=data, headers=headers, allow_redirects=False) as resp2:
                        if resp2.status not in (200, 302):
                            raise RuntimeError(f"khl.ru {path}: HTTP {resp2.status}")
                        payload = await resp2.json(content_type=None)
                elif resp.status == 200:
                    payload = await resp.json(content_type=None)
                else:
                    raise RuntimeError(f"khl.ru {path}: HTTP {resp.status}")
        if payload.get("status") not in (None, "success"):
            raise RuntimeError(f"khl.ru {path}: {payload.get('errors') or payload.get('status')}")
        return payload

    # ------------------------------------------------------------------
    async def calendar_today(self) -> list[Game]:
        """Матчи сегодня из /rest/calendar/list/."""
        payload = await self._post(
            "/rest/calendar/list/",
            {"season": "2027", "stage": "regular", f"values[tournament]": str(config.KHL_TOURNAMENT)},
        )
        data = payload.get("data") or {}
        teams = data.get("TEAMS") or {}
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        # GAMES: список недель -> {date: [games]}
        games: list[Game] = []
        for week in data.get("GAMES") or []:
            if not isinstance(week, dict):
                continue
            for date, glist in week.items():
                if date != today:
                    continue
                for g in glist or []:
                    games.append(self._parse_game(g, teams))
        return games

    def _parse_game(self, g: dict, teams: dict) -> Game:
        gid = str(g.get("id"))
        home_id, away_id = str(g.get("teama")), str(g.get("teamb"))
        home = (teams.get(home_id) or {}).get("NAME", f"team {home_id}")
        away = (teams.get(away_id) or {}).get("NAME", f"team {away_id}")

        online = g.get("online") or {}
        status_text = str(online.get("status") or "")
        sc_p = online.get("scP") or {}

        # счёт
        home_score = away_score = None
        if online.get("homeScore") is not None:
            home_score = _to_int(online.get("homeScore"))
            away_score = _to_int(online.get("visitorScore"))
        elif g.get("homeScore") is not None and g.get("win") is not None:
            # завершённый матч: итоговый счёт в homeScore/visitorScore
            home_score = _to_int(g.get("homeScore"))
            away_score = _to_int(g.get("visitorScore"))

        # статус
        if status_text:
            low = status_text.lower()
            if "заверш" in low or "окончен" in low:
                state = "post"
            else:
                state = "live"
        elif g.get("win") is not None or g.get("scP1"):
            # результат уже есть — завершён
            state = "post" if g.get("win") is not None else "pre"
        else:
            state = "pre"

        # текущий период: из online.scP (ключи "1","2","3") — сыгранные периоды
        period: Optional[int] = None
        if state == "live":
            low = status_text.lower()
            # scP содержит и текущий период: {"1": "0:0"} = идёт 1-й
            played = sum(1 for k in ("1", "2", "3")
                         if isinstance(sc_p.get(k), str) and ":" in sc_p.get(k))
            m = re.search(r"(\d)\s*[-–—]?\s*[йя]?\s*(?:период|тайм)", status_text, re.I)
            if "буллит" in low:
                period = 4
            elif re.search(r"овертайм|\bот\b", low):
                period = 4
            elif m:
                period = max(1, min(4, int(m.group(1))))
            elif "перерыв" in low:
                period = max(1, played)          # период закончился, идёт перерыв
            else:
                period = max(1, min(4, played))  # текущий период = сколько уже в scP
        elif state == "post":
            period = None

        # время старта (Москва) -> отображение
        clock = str(g.get("time_format") or "")
        if state == "live":
            clock = status_text or "live"

        return Game(
            id=gid,
            league="KHL",
            league_ru="КХЛ",
            sport="hockey",
            home=home,
            away=away,
            home_score=home_score,
            away_score=away_score,
            state=state,
            period=period,
            clock=clock,
            status_text=status_text,
            source="khl",
            ref={"game_id": gid, "tournament": str(g.get("tnId") or config.KHL_TOURNAMENT),
                 "home_cid": home_id, "away_cid": away_id},
        )

    async def standings(self) -> dict[str, tuple[float, float, int]]:
        """clubid -> (GF, GA, GP) из таблицы регулярного чемпионата."""
        payload = await self._post("/rest/standings/regular/", {})
        data = payload.get("data") or {}
        league = ((data.get("json") or {}).get("league") or [{}])[0]
        out: dict[str, tuple[float, float, int]] = {}
        for row in league.get("rows") or []:
            s = row.get("s") or {}
            g = str(s.get("g") or "")
            if "-" not in g:
                continue
            gf_s, _, ga_s = g.partition("-")
            try:
                out[str(row.get("clubid"))] = (float(gf_s), float(ga_s), int(s.get("gp") or 0))
            except ValueError:
                continue
        return out

    async def game_header(self, game_id: str, tournament: str) -> dict:
        payload = await self._post(
            "/rest/game/header/",
            {"values[gameid]": game_id, "values[tournament]": tournament},
        )
        return payload.get("data") or {}

    async def period_scores(self, game_id: str, tournament: str) -> dict:
        """Голы по периодам из заголовка матча (scP / online.scP)."""
        data = await self.game_header(game_id, tournament)
        game = data.get("game") or {}
        online = data.get("online") or {}
        sc = online.get("scP") or {}
        result = {}
        for k in ("1", "2", "3"):
            v = sc.get(k) or (game.get(f"scP{k}") if k in ("1", "2", "3") else None)
            if isinstance(v, str) and ":" in v:
                h, a = v.split(":")
                result[int(k)] = (_to_int(h) or 0, _to_int(a) or 0)
        # если online нет — берём из game.scP (список)
        if not result and isinstance(game.get("scP"), list):
            for i, v in enumerate(game["scP"][:3], start=1):
                if isinstance(v, str) and ":" in v:
                    h, a = v.split(":")
                    result[i] = (_to_int(h) or 0, _to_int(a) or 0)
        return result


def _to_int(v) -> Optional[int]:
    if v is None or v == "":
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None
