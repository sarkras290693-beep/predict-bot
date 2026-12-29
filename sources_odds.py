"""Реальные коэффициенты с рынка (Pinnacle, открытый гостевой API — без ключей).

Зачем: наша «кф ~1.56» — это расчётная цена из вероятности модели (точка
безубытка), а не то, что даёт букмекер. Подписчик видит в Фонбете 1.30 и не
понимает, что делать. Теперь бот проверяет цену на рынке и пишет её в карточке:
если рынок платит меньше нашего расчётного кэфа — запаса нет, карточку не даём.

Источник: guest.api.arcadia.pinnacle.com (тот же, что у их сайта), без регистрации.
Матчи сопоставляем по названиям команд: кириллицу транслитерируем, дальше
нечёткое сравнение. Если матч не нашли — молча живём без рынка.
"""
from __future__ import annotations

import asyncio
import difflib
import json
import re
import time
from typing import Any, Optional

import aiohttp

import config

BASE = "https://guest.api.arcadia.pinnacle.com/0.1"
SPORT_IDS = {"basketball": 4, "hockey": 19, "soccer": 29, "tennis": 33}

# Какие лиги Pinnacle брать для наших лиг (подстрока в названии лиги у Pinnacle).
LEAGUE_HINTS: dict[str, list[str]] = {
    "КХЛ": ["Kontinental"],
    "NHL": ["NHL"],
    "NBA": ["NBA"],
    "WNBA": ["WNBA"],
    "Евролига": ["EuroLeague"],
    "АПЛ": ["England - Premier League"],
    "Ла Лига": ["Spain - LaLiga"],
    "Серия А": ["Italy - Serie A"],
    "Бундеслига": ["Germany - Bundesliga"],
    "Лига 1": ["France - Ligue 1"],
    "РПЛ": ["Russia - Premier League"],
    "Лига чемпионов": ["UEFA - Champions League"],
    "Лига Европы": ["UEFA - Europa League"],
    "Эредивизи": ["Netherlands - Eredivisie"],
    "Лига Португалии": ["Portugal - Primeira Liga"],
    "Суперлига Турции": ["Turkey - Super Lig"],
}

_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh",
    "з": "z", "и": "i", "й": "i", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
    "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "kh", "ц": "ts",
    "ч": "ch", "ш": "sh", "щ": "shch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "iu",
    "я": "ia",
}

_CACHE: dict[str, Any] = {}
_TTL_LEAGUES = 3600.0
_TTL_MATCHUPS = 45.0
_TTL_MARKETS = 25.0


def _norm(name: str, c_style: bool = False) -> str:
    """Нормализуем имя команды: транслит кириллицы, только буквы и цифры.

    «ц» пишут и как ts (Tsska), и как c (CSKA) — поэтому считаем два варианта.
    """
    out = []
    for ch in (name or "").lower():
        if ch == "ц" and c_style:
            out.append("c")
            continue
        out.append(_TRANSLIT.get(ch, ch))
    return re.sub(r"[^a-z0-9]", "", "".join(out))


def _similar(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a in b or b in a:
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def _team_match(our: str, their: str) -> bool:
    best = 0.0
    for c_style in (False, True):
        best = max(best, _similar(_norm(our, c_style), _norm(their, c_style)))
    return best >= 0.72


def american_to_decimal(price: Any) -> Optional[float]:
    """Американский кэф Pinnacle (-228 / +523) -> десятичный (1.44 / 6.23)."""
    try:
        p = float(price)
    except (TypeError, ValueError):
        return None
    if p == 0.0:
        return None
    return round(1.0 + (p / 100.0 if p > 0 else 100.0 / abs(p)), 3)


async def _api(session: aiohttp.ClientSession, path: str) -> Any:
    url = BASE + path
    async with session.get(url, headers={"User-Agent": getattr(config, "USER_AGENT", "Mozilla/5.0"),
                                         "Accept": "application/json"},
                           timeout=aiohttp.ClientTimeout(total=15, sock_connect=6)) as resp:
        resp.raise_for_status()
        return json.loads(await resp.text())


async def _leagues(session: aiohttp.ClientSession, sport: str) -> list[dict]:
    key = f"leagues:{sport}"
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < _TTL_LEAGUES:
        return hit[1]
    data = await _api(session, f"/sports/{SPORT_IDS[sport]}/leagues")
    _CACHE[key] = (time.time(), data)
    return data


async def _matchups(session: aiohttp.ClientSession, league_id: int) -> list[dict]:
    key = f"matchups:{league_id}"
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < _TTL_MATCHUPS:
        return hit[1]
    data = await _api(session, f"/leagues/{league_id}/matchups")
    _CACHE[key] = (time.time(), data)
    return data


async def _markets(session: aiohttp.ClientSession, matchup_id: int) -> list[dict]:
    key = f"markets:{matchup_id}"
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < _TTL_MARKETS:
        return hit[1]
    data = await _api(session, f"/matchups/{matchup_id}/markets/related/straight")
    _CACHE[key] = (time.time(), data)
    return data


def _participants(m: dict) -> tuple[str, str]:
    ps = m.get("participants") or []
    home = away = ""
    for p in ps:
        if p.get("alignment") == "home":
            home = p.get("name") or ""
        elif p.get("alignment") == "away":
            away = p.get("name") or ""
    if not home or not away:
        names = [p.get("name") or "" for p in ps]
        if len(names) >= 2:
            home, away = names[0], names[1]
    return home, away


async def _find_matchup(session: aiohttp.ClientSession, sport: str, league_ru: str,
                        home: str, away: str) -> Optional[dict]:
    """Матч у Pinnacle по нашим названиям команд (или None)."""
    hints = [h for h in LEAGUE_HINTS.get(league_ru, []) if h]
    if not hints or sport not in SPORT_IDS:
        return None
    try:
        leagues = await _leagues(session, sport)
    except Exception:
        return None
    league_id = None
    for lg in leagues:
        name = str(lg.get("name") or "")
        if any(h.lower() in name.lower() for h in hints):
            league_id = lg.get("id")
            break
    if not league_id:
        return None
    try:
        matchups = await _matchups(session, league_id)
    except Exception:
        return None
    found: list[dict] = []
    for m in matchups:
        # берём только сам матч: у Pinnacle рядом висят «производные» рынки
        # (точный счёт, угловые и т.п.) — у них в имени команды цифры и запятая
        if str(m.get("type")) != "matchup":
            continue
        parts = m.get("participants") or []
        if len(parts) != 2:
            continue
        names = [str(p.get("name") or "") for p in parts]
        if any(re.search(r"\d+\s*,", n) for n in names):
            continue
        h, a = _participants(m)
        if not h or not a:
            continue
        if ((_team_match(home, h) and _team_match(away, a)) or
                (_team_match(home, a) and _team_match(away, h))):
            found.append(m)
    if not found:
        return None
    # у части матчей (КХЛ) есть обёртка-родитель: предпочитаем «верхний» матч
    found.sort(key=lambda m: 1 if m.get("parent") else 0)
    return found[0]


async def match_markets(session: aiohttp.ClientSession, sport: str, league_ru: str,
                        home: str, away: str, period: int = 0) -> list[dict]:
    """Все предматчевые рынки матча (по умолчанию — весь матч, period=0)."""
    if not config.MARKET_ODDS_ENABLED:
        return []
    target = await _find_matchup(session, sport, league_ru, home, away)
    if not target:
        return []
    try:
        markets = await _markets(session, target["id"])
    except Exception:
        return []
    mid = str(target["id"])
    return [m for m in markets
            if m.get("period") == period and str(m.get("matchupId")) == mid]


async def find_price(session: aiohttp.ClientSession, sport: str, league_ru: str,
                     home: str, away: str, period: Optional[int],
                     kind: str, line: Optional[float], side: str) -> Optional[dict]:
    """Цена рынка для нашего рынка. None — если матч или рынок не нашли."""
    if not config.MARKET_ODDS_ENABLED or sport not in SPORT_IDS:
        return None
    hints = [h for h in LEAGUE_HINTS.get(league_ru, []) if h]
    if not hints:
        return None
    try:
        leagues = await _leagues(session, sport)
    except Exception:
        return None
    league_id = None
    for lg in leagues:
        name = str(lg.get("name") or "")
        if any(h.lower() in name.lower() for h in hints):
            league_id = lg.get("id")
            break
    if not league_id:
        return None
    try:
        matchups = await _matchups(session, league_id)
    except Exception:
        return None
    target = None
    for m in matchups:
        h, a = _participants(m)
        if not h or not a:
            continue
        if ((_team_match(home, h) and _team_match(away, a)) or
                (_team_match(home, a) and _team_match(away, h))):
            target = m
            break
    if not target:
        return None
    try:
        markets = await _markets(session, target["id"])
    except Exception:
        return None

    pnum = 0 if period in (None, 0) else int(period)
    mid = str(target["id"])
    markets = [m for m in markets if str(m.get("matchupId")) == mid]
    for mk in markets:
        if mk.get("period") != pnum:
            continue
        if str(mk.get("type") or "") != kind:
            continue
        prices = mk.get("prices") or []
        if line is not None:
            pts = [pr.get("points") for pr in prices if pr.get("points") is not None]
            if not pts or abs(float(pts[0]) - float(line)) > 0.01:
                continue
        for pr in prices:
            if str(pr.get("designation") or "") == side:
                dec = american_to_decimal(pr.get("price"))
                if dec:
                    return {"price": dec, "line": pr.get("points"),
                            "period": pnum, "matchup": target["id"],
                            "market": kind, "source": "pinnacle"}
    return None
