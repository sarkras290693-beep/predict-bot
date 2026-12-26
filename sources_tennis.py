"""Теннис: ATP и WTA с открытого API ESPN (без ключа).

Берём одиночные матчи и их счёт по сетам (геймы). Из этого считаем тотал геймов матча —
именно тот рынок, который в теннисе торгуется чаще всего.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Optional

import aiohttp

import config
from sources_espn import fetch_json

ESPN = "https://site.api.espn.com/apis/site/v2/sports/tennis"
TOURS = (("atp", "ATP"), ("wta", "WTA"))


@dataclass
class TennisMatch:
    id: str
    tour: str                       # ATP / WTA
    tournament: str
    p1: str
    p2: str
    state: str                      # pre / in / post
    sets: list[tuple[int, int]] = field(default_factory=list)
    best_of: int = 3
    set_no: int = 1                 # текущий сет (1-based)
    detail: str = ""
    round_name: str = ""
    surface: str = ""

    @property
    def games_total(self) -> int:
        return sum(g1 + g2 for g1, g2 in self.sets)

    @property
    def current_games(self) -> tuple[int, int]:
        return self.sets[-1] if self.sets else (0, 0)

    def sets_won(self) -> tuple[int, int]:
        a = b = 0
        for g1, g2 in self.sets:
            if g1 > g2:
                a += 1
            elif g2 > g1:
                b += 1
        return a, b

    @property
    def score_str(self) -> str:
        if not self.sets:
            return "0:0"
        return " ".join(f"{g1}:{g2}" for g1, g2 in self.sets)


def _parse_competition(c: dict, tour: str, tournament: str) -> Optional[TennisMatch]:
    typ = (c.get("type") or {}).get("text") or ""
    if "Doubles" in typ:
        return None                      # пары не берём: другая модель
    comps = c.get("competitors") or []
    if len(comps) != 2:
        return None
    names, sets = [], []
    for comp in comps:
        ath = comp.get("athlete") or {}
        names.append(ath.get("displayName") or ath.get("shortName") or "?")
        sets.append([int(x.get("value") or 0) for x in (comp.get("linescores") or [])])
    st = ((c.get("status") or {}).get("type") or {})
    state = (st.get("state") or "").lower() or "pre"
    n = min(len(sets[0]), len(sets[1]))
    pairs = [(sets[0][i], sets[1][i]) for i in range(n)]
    periods = int((((c.get("format") or {}).get("regulation") or {}).get("periods") or 3))
    best_of = 5 if periods >= 5 else 3
    return TennisMatch(
        id=str(c.get("id") or ""),
        tour=tour,
        tournament=tournament,
        p1=names[0],
        p2=names[1],
        state=state,
        sets=pairs,
        best_of=best_of,
        set_no=max(1, int((c.get("status") or {}).get("period") or len(pairs) or 1)),
        detail=st.get("shortDetail") or st.get("detail") or "",
        round_name=((c.get("round") or {}).get("displayName") or ""),
        surface=((((c.get("venue") or {}).get("fullName")) or "")),
    )


async def fetch_tennis_matches(session: aiohttp.ClientSession,
                               tours: tuple = TOURS) -> list[TennisMatch]:
    """Все одиночные матчи ATP и WTA за день (pre/in/post)."""
    jobs = [fetch_json(session, f"{ESPN}/{slug}/scoreboard") for slug, _ in tours]
    res = await asyncio.gather(*jobs, return_exceptions=True)
    out: list[TennisMatch] = []
    for (slug, tour), data in zip(tours, res):
        if isinstance(data, Exception) or not isinstance(data, dict):
            continue
        for ev in data.get("events") or []:
            tournament = ev.get("name") or tour
            for grouping in ev.get("groupings") or []:
                for c in grouping.get("competitions") or []:
                    try:
                        m = _parse_competition(c, tour, tournament)
                    except Exception:
                        m = None
                    if m:
                        out.append(m)
    return out
