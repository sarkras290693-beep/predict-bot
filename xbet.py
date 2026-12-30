"""Реальные кэфы второго букмекера (1xBet) — как подстраховка Pinnacle.

Зачем: Pinnacle даёт цену не на все рынки, которые мы играем. Например, тоталы
периодов в хоккее он часто не котирует — и карточка уходила с расчётным кэфом
«по модели от 1.55», то есть с цифрой, которой в конторе нет.

1xBet отдаёт живые кэфы открытым фидом, без ключа и без денег. Проверено 30.12:
8 запросов подряд — 8 ответов 200, на один живой матч 464 рынка.

Главная опасность: у 1xBet в данных нет названий рынков, только номера групп.
Четверти баскетбола по величине не отличаются друг от друга, и «на глаз» легко
взять цену не на тот отрезок. Поэтому правило жёсткое:

    цену 1xBet берём ТОЛЬКО если её можно сверить с Pinnacle по общей линии
    (та же линия, расхождение кэфа не больше PRICE_TOL). Нет сверки — нет цены.

Так подписчик никогда не увидит кэф чужой четверти: либо цена подтверждена
второй конторой, либо карточка идёт как раньше, с расчётной.
"""
from __future__ import annotations

import difflib
import time
from typing import Optional

import aiohttp

BASE = "https://1xbet.com/service-api"
SPORT_IDS = {"soccer": 1, "hockey": 2, "basketball": 3, "tennis": 4}
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36"),
    "Accept": "application/json, text/plain, */*",
}
# пары «больше/меньше» в нумерации 1xBet
OVER_T = (9, 11, 13)
UNDER_T = (10, 12, 14)
PRICE_TOL = 0.12        # расхождение с Pinnacle по общей линии
CACHE_TTL = 30.0

_CACHE: dict[tuple, tuple[float, object]] = {}


def _cached(key: tuple):
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1]
    return None


def _remember(key: tuple, value) -> None:
    _CACHE[key] = (time.time(), value)
    if len(_CACHE) > 400:
        for k in list(_CACHE)[:200]:
            _CACHE.pop(k, None)


async def _get(session: aiohttp.ClientSession, path: str, params: dict) -> Optional[dict]:
    """Запрос к фиду 1xBet. Ошибки не пробрасываем: не смогли — работаем без него."""
    url = f"{BASE}/{path}"
    for attempt in (1, 2):
        try:
            async with session.get(url, params=params, headers=HEADERS,
                                   timeout=aiohttp.ClientTimeout(total=12)) as r:
                if r.status != 200:
                    if attempt == 2:
                        return None
                    continue
                data = await r.json(content_type=None)
                if isinstance(data, dict) and data.get("Success"):
                    return data
                return None
        except Exception:
            if attempt == 2:
                return None
    return None


async def live_events(session: aiohttp.ClientSession, sport: str) -> list[dict]:
    """Живые матчи вида спорта по данным 1xBet."""
    sid = SPORT_IDS.get(sport)
    if not sid:
        return []
    key = ("events", sport)
    hit = _cached(key)
    if hit is not None:
        return hit                                  # type: ignore[return-value]
    data = await _get(session, "LiveFeed/Get1x2_VZip",
                      {"sports": sid, "count": 60, "lng": "en", "mode": 4, "country": 1})
    events = [e for e in ((data or {}).get("Value") or []) if e.get("O1") and e.get("O2")]
    _remember(key, events)
    return events


async def game_markets(session: aiohttp.ClientSession, event_id) -> list[dict]:
    """Все рынки одного живого матча (плоский список исходов)."""
    key = ("zip", str(event_id))
    hit = _cached(key)
    if hit is not None:
        return hit                                  # type: ignore[return-value]
    data = await _get(session, "LiveFeed/GetGameZip",
                      {"id": event_id, "lng": "en", "cfview": 0,
                       "isSubpartnerStat": "false", "whenFilter": "false", "country": 1})
    value = (data or {}).get("Value") or {}
    markets = value.get("E") or []
    _remember(key, markets)
    return markets


def totals_by_group(markets: list[dict]) -> dict[int, dict[float, dict[str, float]]]:
    """Разложить исходы по группам: {группа: {линия: {'over': кф, 'under': кф}}}.

    Номер группы у 1xBet — это и есть «свой» рынок (тотал матча, тотал периода,
    тотал половины...). Названий в данных нет, поэтому группа определяется не по
    номеру, а сверкой цены с Pinnacle.
    """
    out: dict[int, dict[float, dict[str, float]]] = {}
    for o in markets:
        t = o.get("T")
        p = o.get("P")
        c = o.get("C")
        g = o.get("G")
        if g is None or p is None or not c:
            continue
        try:
            line = round(float(p), 1)
            coef = float(c)
        except (TypeError, ValueError):
            continue
        if coef <= 1.01:
            continue
        side = "over" if t in OVER_T else "under" if t in UNDER_T else None
        if side is None:
            continue
        out.setdefault(int(g), {}).setdefault(line, {})[side] = coef
    return {g: v for g, v in out.items() if any(len(s) == 2 for s in v.values())}


def _name_score(a: str, b: str) -> float:
    a, b = (a or "").lower().strip(), (b or "").lower().strip()
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    score = difflib.SequenceMatcher(None, a, b).ratio()
    # «Qingdao Guoxin Haitian Eagle» против «Qingdao Eagles» — общие слова важнее
    sa = {w for w in a.replace("-", " ").split() if len(w) > 3}
    sb = {w for w in b.replace("-", " ").split() if len(w) > 3}
    if sa and sb:
        score = max(score, len(sa & sb) / max(1, min(len(sa), len(sb))) * 0.9)
    return score


def find_event(events: list[dict], home: str, away: str) -> Optional[dict]:
    """Найти матч 1xBet по названиям команд (у них другая запись названий)."""
    best, best_score = None, 0.0
    for e in events:
        fwd = (_name_score(home, e.get("O1", "")) + _name_score(away, e.get("O2", ""))) / 2
        if fwd > best_score:
            best, best_score = e, fwd
    return best if best_score >= 0.62 else None


MIN_OVERLAP = 2      # сколько общих пар «линия-сторона» нужно, чтобы группа считалась своей


def pick_group(groups: dict[int, dict[float, dict[str, float]]],
               ref_prices: dict[float, dict[str, float]]) -> Optional[int]:
    """Какая группа 1xBet — тот же рынок, что у Pinnacle.

    Мало поймать одну похожую цифру: у соседних отрезков линии и кэфы бывают
    рядом, и так легко взять цену чужого периода. Поэтому требуем совпадения
    минимум по двум парам «линия-сторона», и все они должны укладываться в
    PRICE_TOL. Тогда группа — точно тот же отрезок.
    """
    if not ref_prices:
        return None
    best, best_gap = None, None
    for g, lines in groups.items():
        gaps = []
        for line, sides in lines.items():
            ref = ref_prices.get(line) or {}
            for side in ("over", "under"):
                mine, theirs = sides.get(side), ref.get(side)
                if not mine or not theirs or theirs <= 1.01:
                    continue
                gaps.append(abs(mine / theirs - 1.0))
        if len(gaps) < MIN_OVERLAP or max(gaps) > PRICE_TOL:
            continue
        mean_gap = sum(gaps) / len(gaps)
        if best_gap is None or mean_gap < best_gap:
            best, best_gap = g, mean_gap
    return best


def price_in_group(groups: dict[int, dict[float, dict[str, float]]], group: int,
                   line: float, side: str) -> Optional[float]:
    """Кэф 1xBet в найденной группе на нужную линию и сторону."""
    sides = (groups.get(group) or {}).get(round(float(line), 1)) or {}
    coef = sides.get(side)
    if not coef or coef <= 1.01:
        return None
    return float(coef)


async def find_price(session: aiohttp.ClientSession, sport: str, home: str, away: str,
                     line: float, side: str,
                     ref_prices: dict[float, dict[str, float]]) -> Optional[dict]:
    """Цена 1xBet на нашу линию — но только с подтверждением от Pinnacle.

    ref_prices — линии и кэфы Pinnacle на ЭТОТ ЖЕ отрезок ({линия: {'over','under'}}).
    Если сверять не с чем, возвращаем None: без сверки цену не берём.
    """
    if not ref_prices:
        return None
    events = await live_events(session, sport)
    if not events:
        return None
    event = find_event(events, home, away)
    if not event:
        return None
    markets = await game_markets(session, event.get("I"))
    if not markets:
        return None
    groups = totals_by_group(markets)
    group = pick_group(groups, ref_prices)
    if group is None:
        return None
    coef = price_in_group(groups, group, line, side)
    if coef is None:
        return None
    return {"price": coef, "line": round(float(line), 1), "group": group,
            "matchup": event.get("I"), "market": "total", "source": "1xbet"}
