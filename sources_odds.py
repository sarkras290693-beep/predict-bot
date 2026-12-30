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
    "NBL Австралии": ["Australia - NBL"],
    "АПЛ": ["England - Premier League"],
    "Чемпионшип": ["England - Championship"],
    "Лига 1 Англии": ["England - League 1"],
    "Ла Лига": ["Spain - La Liga"],
    "Ла Лига 2": ["Spain - Segunda Division"],
    "Серия А": ["Italy - Serie A"],
    "Серия B": ["Italy - Serie B"],
    "Бундеслига": ["Germany - Bundesliga"],
    "2. Бундеслига": ["Germany - Bundesliga 2"],
    "Лига 1": ["France - Ligue 1"],
    "Лига 2": ["France - Ligue 2"],
    "РПЛ": ["Russia - Premier League"],
    "Лига чемпионов": ["UEFA - Champions League"],
    "Лига Европы": ["UEFA - Europa League"],
    "Лига Конференций": ["UEFA - Conference League"],
    "Лига наций УЕФА": ["UEFA - Nations League"],
    "Эредивизи": ["Netherlands - Eredivisie"],
    "Лига Португалии": ["Portugal - Primeira Liga"],
    "Суперлига Турции": ["Turkey - Super League"],
    "Лига Бельгии": ["Belgium - Pro League"],
    "Премьершип Шотландии": ["Scotland - Premiership"],
    "Чемпионшип Шотландии": ["Scotland - Championship"],
    "Премьершип Уэльса": ["Wales - Premier League"],
    "Суперлига Швейцарии": ["Switzerland - Super League"],
    "Бундеслига Австрии": ["Austria - Bundesliga"],
    "Премьер-лига Израиля": ["Israel - Premier League"],
    "Лига MX": ["Mexico - Liga MX"],
    "Лига Коста-Рики": ["Costa Rica - Primera Division"],
    "Премьер-лига Таиланда": ["Thailand - League 1"],
    "И-Лига Индии": ["India - Super League"],
    "A-Лига Австралии": ["Australia - A League"],
    "A-Лига Австралии (жен.)": ["Australia - A League Women"],
}

# Какие «периоды» Pinnacle считаем основным рынком матча. У футбола и баскетбола
# это 0, а у хоккея (КХЛ) полный матч с тоталами лежит в периоде 6 — из-за этого
# по КХЛ приходила только ставка на исход, а тоталов и фор не было вовсе.
MAIN_PERIODS: dict[str, tuple[int, ...]] = {"hockey": (0, 6)}


def _main_periods(sport: str, period) -> tuple[int, ...]:
    """Периоды Pinnacle, в которых лежит нужный нам отрезок.

    У Pinnacle своя нумерация: у баскетбола четверти — это 5, 6, 7, 8, а не
    1..4. Из-за этого живые цены на четверти не находились вообще (в журнале
    «нет цены на период 1»), и карточки по четвертям уходили с расчётным кэфом
    вместо реального. Проверено вживую на NBL: период 1 → пусто,
    период 5 → over 1.943 / under 1.877.
    """
    if period in (None, 0):
        return MAIN_PERIODS.get(sport, (0,))
    pnum = int(period)
    if sport == "basketball" and 1 <= pnum <= 4:
        return (pnum + 4,)
    return (pnum,)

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
_TTL_MARKETS_LIVE = 20.0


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


async def _markets_live(session: aiohttp.ClientSession, matchup_id: int) -> list[dict]:
    """Живые рынки матча.

    Предматчевый фид (/markets/related/straight) отдаёт линии с прошедшим
    cutoffAt — для идущего матча это мусор. Живые цены лежат отдельно,
    в /markets/straight, и обновляются каждые несколько секунд.
    """
    key = f"mlive:{matchup_id}"
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < _TTL_MARKETS_LIVE:
        return hit[1]
    try:
        data = await _api(session, f"/matchups/{matchup_id}/markets/straight")
    except Exception:
        return []
    if not isinstance(data, list):
        return []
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


# Производные «лиги» Pinnacle: угловые, ставки на игроков, спецрынки. Названия
# у них начинаются так же, как у настоящих («England - Premier League Corners»),
# и раньше бот цеплялся именно за них: в такой лиге нет матчей, поэтому цена
# рынка не находилась никогда. Теперь такие лиги отбрасываем.
_DERIVATIVE = ("corners", "props", "player", "specials", "special", "futures",
               "outright", "correct score", "team total", "1st half", "2nd half",
               "quarter", "period", "half ", "exact", "handicap", "totals",
               "team props", "goalscorer", "assists", "rebounds", "bookings",
               "cards", "shots", "race to")


def _pick_league(leagues: list[dict], hints: list[str]) -> Optional[dict]:
    """Выбрать настоящую лигу, а не её производную (угловые, спецрынки и т.п.).

    Приоритет: точное совпадение названия → самая короткая подходящая линия
    (базовая лига всегда короче производной) → больше всего матчей.
    """
    cands = []
    for lg in leagues or []:
        name = str(lg.get("name") or "").strip()
        low = name.lower()
        if not any(h.lower() in low for h in hints):
            continue
        cands.append((name, lg))
    if not cands:
        return None

    def rank(item):
        name, lg = item
        low = name.lower()
        deriv = any(d in low for d in _DERIVATIVE)
        exact = 0 if any(low == h.lower() for h in hints) else 1
        return (deriv, exact, len(name), -int(lg.get("matchupCount") or 0))

    cands.sort(key=rank)
    name, lg = cands[0]
    return lg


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
    picked = _pick_league(leagues, hints)
    league_id = picked.get("id") if picked else None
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
    allowed = _main_periods(sport, period)
    return [m for m in markets
            if m.get("period") in allowed and str(m.get("matchupId")) == mid]


_SETUP_TTL = 45.0
_SETUP_CACHE: dict[tuple, tuple[float, object, list, int]] = {}


def _setup_remember(key: tuple, now: float, target, markets: list, pnum: int) -> None:
    """Запомнить результат поиска рынков (не дольше TTL)."""
    if not markets:
        return
    _SETUP_CACHE[key] = (now, target, markets, pnum)
    if len(_SETUP_CACHE) > 300:
        for k in list(_SETUP_CACHE)[:150]:
            _SETUP_CACHE.pop(k, None)


async def _setup_markets(session: aiohttp.ClientSession, sport: str, league_ru: str,
                         home: str, away: str, period: Optional[int],
                         live: bool) -> tuple[Optional[dict], list[dict], int]:
    """Найти матч Pinnacle и его живые/предматчевые рынки. Общая часть поиска цены.

    Результат кэшируется на 45 секунд: за один отрезок бот спрашивает рынок
    дважды (какие линии есть — и цену по выбранной линии). Без кэша это двойная
    нагрузка на гостевой API, а он на частые запросы отвечает 401.
    """
    key = (sport, str(league_ru), str(home), str(away), bool(live))
    now = time.time()
    hit = _SETUP_CACHE.get(key)
    if hit and now - hit[0] < _SETUP_TTL:
        return hit[1], hit[2], hit[3]
    hints = [h for h in LEAGUE_HINTS.get(league_ru, []) if h]
    if not hints:
        return None, [], 0
    try:
        leagues = await _leagues(session, sport)
    except Exception:
        return None, [], 0
    picked = _pick_league(leagues, hints)
    league_id = picked.get("id") if picked else None
    if not league_id:
        return None, [], 0
    try:
        matchups = await _matchups(session, league_id)
    except Exception:
        return None, [], 0
    found: list[dict] = []
    for m in matchups:
        h, a = _participants(m)
        if not h or not a:
            continue
        if ((_team_match(home, h) and _team_match(away, a)) or
                (_team_match(home, a) and _team_match(away, h))):
            found.append(m)
    if not found:
        return None, [], 0
    found.sort(key=lambda m: (0 if str(m.get("type")) == "matchup" else 1,
                              0 if bool((m.get("parent") or {}).get("isLive")) == live else 1))
    pnum = 0 if period in (None, 0) else int(period)
    markets: list[dict] = []
    target = found[0]
    for cand in found:
        try:
            got = (await _markets_live(session, cand["id"]) if live
                   else await _markets(session, cand["id"]))
        except Exception:
            got = []
        if got:
            markets, target = got, cand
            break
    if not markets:
        _setup_remember(key, now, None, [], pnum)
        return None, [], pnum
    mid = str(target["id"])
    markets = [m for m in markets
               if m.get("matchupId") is None or str(m.get("matchupId")) == mid]
    _setup_remember(key, now, target, markets, pnum)
    return target, markets, pnum


async def find_lines(session: aiohttp.ClientSession, sport: str, league_ru: str,
                     home: str, away: str, period: Optional[int],
                     kind: str, live: bool = False) -> dict[float, dict[str, float]]:
    """Все линии рынка, которые реально есть в конторе: {линия: {'over': кф, 'under': кф}}.

    Зачем: наша модель называет линию, например, 50.5, а в конторе на этот отрезок
    стоят 47.5 и 49.5. Раньше цена не находилась и карточка уходила с расчётным
    кэфом («по модели от 1.55»). Теперь бот сначала смотрит, какие линии есть,
    и ставит на ту, которая есть у конторы — то есть на реальный кэф.
    """
    if not config.MARKET_ODDS_ENABLED or sport not in SPORT_IDS:
        return {}
    target, markets, pnum = await _setup_markets(session, sport, league_ru, home, away,
                                                 period, live)
    if not markets:
        return {}
    allowed = _main_periods(sport, pnum)
    out: dict[float, dict[str, float]] = {}
    for mk in markets:
        if mk.get("period") not in allowed:
            continue
        if str(mk.get("type") or "") != kind:
            continue
        for pr in mk.get("prices") or []:
            pts = pr.get("points")
            if pts is None:
                continue
            dec = american_to_decimal(pr.get("price"))
            if not dec:
                continue
            line = round(float(pts), 1)
            side = str(pr.get("designation") or "")
            out.setdefault(line, {})[side] = dec
    return out


async def find_price(session: aiohttp.ClientSession, sport: str, league_ru: str,
                     home: str, away: str, period: Optional[int],
                     kind: str, line: Optional[float], side: str,
                     live: bool = False) -> Optional[dict]:
    """Цена рынка для нашего рынка. None — если матч или рынок не нашли."""
    if not config.MARKET_ODDS_ENABLED or sport not in SPORT_IDS:
        return None
    target, markets, pnum = await _setup_markets(session, sport, league_ru, home, away,
                                                 period, live)
    if not markets:
        return None
    allowed = _main_periods(sport, pnum)
    for mk in markets:
        if mk.get("period") not in allowed:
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
