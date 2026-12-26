"""Сигналы матча — то, по чему отбираем прогноз.

Модель считает ожидаемый тотал по силам команд и темпу. Но в лайве видно больше:
сколько бьют, сколько попадают в цель, сколько подают угловых, сколько бросков,
какой темп и сколько фолов. Этот модуль читает протокол ESPN и говорит:

* `k` — множитель к ожидаемому остатку отрезка (0.75…1.35);
* `note` — короткая расшифровка для карточки;
* `pressure` — индекс давления (кто ведёт игру, 0…1);
* `odds` — линия конторы (DraftKings через ESPN), для проверки перевеса;
* `priors` — сезонная разница мячей, чтобы не верить двум случайным ударам.

Все запросы идут через уже полученный протокол (`data`), чтобы не дублировать сеть.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional

import config

# сколько ударов в створ в среднем нужно на один гол
SOT_PER_GOAL = 3.3
# сколько бросков (хоккей) на один гол
SHOTS_PER_GOAL = 11.0
# сколько угловых в среднем за матч (приор, если матч только начался)
CORNERS_PRIOR = 10.5
# ожидаемый темп NBA (очков за матч) — для поправки на темп
PACE_PRIOR = 225.0


@dataclass
class Tilt:
    k: float = 1.0                     # множитель к ожидаемому остатку тотала
    note: str = ""                     # «в цель 6:4 · угловые 5:5»
    ok: bool = False                   # были ли данные
    quality: float = 0.0               # 0…1 — насколько сигнал выражен
    extra: dict = field(default_factory=dict)


@dataclass
class Pressure:
    """Кто давит: доля атакующих действий каждой команды (0…1)."""
    home: float = 0.5
    away: float = 0.5
    ok: bool = False
    note: str = ""
    shots: tuple = (0.0, 0.0)
    sot: tuple = (0.0, 0.0)
    corners: tuple = (0.0, 0.0)


def _num(v) -> Optional[float]:
    try:
        return float(str(v).replace("%", "").strip())
    except (TypeError, ValueError):
        return None


def _pair(vals: list[Optional[float]]) -> Optional[tuple[float, float]]:
    if len(vals) >= 2 and vals[0] is not None and vals[1] is not None:
        return float(vals[0]), float(vals[1])
    return None


# ---------------------------------------------------------------------------
# Разбор протокола ESPN
# ---------------------------------------------------------------------------

def parse_stats(data: dict) -> dict:
    """Статистика из boxscore: {"home": {...}, "away": {...}} по именам полей."""
    out: dict[str, dict] = {}
    for t in ((data or {}).get("boxscore") or {}).get("teams") or []:
        side = (t.get("homeAway") or "").lower()
        if side not in ("home", "away"):
            continue
        stats = {s.get("name"): _num(s.get("displayValue"))
                 for s in (t.get("statistics") or [])}
        out[side] = {"name": ((t.get("team") or {}).get("displayName") or "").strip(),
                     "stats": stats}
    return out


def parse_odds(data: dict) -> Optional[dict]:
    """Линия конторы по тоталу: ESPN отдаёт pickcenter (обычно DraftKings)."""
    for src in ((data or {}).get("pickcenter") or []) + ((data or {}).get("odds") or []):
        ou = _num(src.get("overUnder"))
        if not ou or ou <= 0:
            continue
        return {
            "line": float(ou),
            "over": _num(src.get("overOdds")),
            "under": _num(src.get("underOdds")),
            "provider": ((src.get("provider") or {}).get("name") or "контора").strip(),
        }
    return None


def parse_priors(data: dict) -> dict:
    """Сезонная разница мячей на игру — приор, чтобы не верить двум ударам."""
    out: dict[str, dict] = {}
    try:
        groups = (((data or {}).get("standings") or {}).get("groups") or [])
        entries = ((groups[0] or {}).get("standings") or {}).get("entries") or []
    except (IndexError, AttributeError, TypeError):
        return out
    for e in entries:
        gp = pd_ = None
        for st in e.get("stats") or []:
            name = st.get("name")
            if name == "gamesPlayed":
                gp = _num(st.get("value"))
            elif name == "pointDifferential":
                pd_ = _num(st.get("value"))
        if not gp or pd_ is None or gp < 5:
            continue
        team = (e.get("team") or "").strip().lower()
        if team:
            out[team] = {"gp": gp, "pd_pg": pd_ / gp}
    return out


def prior_note(priors: dict, home: str, away: str) -> str:
    h = priors.get((home or "").strip().lower())
    a = priors.get((away or "").strip().lower())
    if not h or not a:
        return ""
    return f"сезон: {h['pd_pg']:+.2f} / {a['pd_pg']:+.2f} мяча за игру"


def prior_weight(priors: dict, home: str, away: str) -> float:
    """Насколько верим лайв-сигналу: 0.6 — данных о командах мало, 1.0 — есть сезон.

    Смысл: на 15-й минуте пара случайных ударов не должна переворачивать прогноз.
    Если у команд мало матчей в таблице, вес живых сигналов приглушается.
    """
    h = priors.get((home or "").strip().lower())
    a = priors.get((away or "").strip().lower())
    if not h or not a:
        return 0.85
    games = min(h["gp"], a["gp"])
    return max(0.6, min(1.0, games / 12.0))


def pressure_of(stats: dict) -> Pressure:
    """Индекс давления: удары в створ, всего удары, угловые, владение."""
    if not stats or "home" not in stats or "away" not in stats:
        return Pressure()
    hs, as_ = stats["home"]["stats"], stats["away"]["stats"]

    def val(side: dict, *names) -> float:
        for n in names:
            v = side.get(n)
            if v is not None:
                return float(v)
        return 0.0

    sot = (val(hs, "shotsOnTarget"), val(as_, "shotsOnTarget"))
    shots = (val(hs, "totalShots"), val(as_, "totalShots"))
    corners = (val(hs, "wonCorners"), val(as_, "wonCorners"))
    poss = (val(hs, "possessionPct"), val(as_, "possessionPct"))
    if sot == (0.0, 0.0) and shots == (0.0, 0.0):
        return Pressure()
    h_score = 3.0 * sot[0] + 1.0 * shots[0] + 1.6 * corners[0] + 0.35 * poss[0]
    a_score = 3.0 * sot[1] + 1.0 * shots[1] + 1.6 * corners[1] + 0.35 * poss[1]
    total = h_score + a_score
    if total <= 0:
        return Pressure()
    home = h_score / total
    return Pressure(home=home, away=1.0 - home, ok=True,
                    note=f"давление {home * 100:.0f}/{100 - home * 100:.0f}",
                    shots=shots, sot=sot, corners=corners)


# ---------------------------------------------------------------------------
# Футбол
# ---------------------------------------------------------------------------

def soccer_tilt(g, minute: float, data: dict = None, priors: dict = None) -> Tilt:
    """Удары, удары в цель, угловые, давление — насколько матч «живее» модели."""
    data = data or {}
    stats = parse_stats(data)
    if not stats:
        return Tilt()
    hs, as_ = stats.get("home", {}), stats.get("away", {})
    if not hs or not as_:
        return Tilt()
    sot = _pair([hs["stats"].get("shotsOnTarget"), as_["stats"].get("shotsOnTarget")])
    shots = _pair([hs["stats"].get("totalShots"), as_["stats"].get("totalShots")])
    corners = _pair([hs["stats"].get("wonCorners"), as_["stats"].get("wonCorners")])
    poss = _pair([hs["stats"].get("possessionPct"), as_["stats"].get("possessionPct")])
    goals = (float(g.home_score or 0), float(g.away_score or 0))

    if not sot or (minute or 0) < 8 or (sot[0] + sot[1]) < 2:
        return Tilt()

    played = max(10.0, float(minute or 0))
    rem = max(1.0, 90.0 - played)
    total_sot = sot[0] + sot[1]
    expected_now = total_sot / SOT_PER_GOAL
    scored = goals[0] + goals[1]
    # 1.0 = реализуют ровно по модели; меньше — бьют много, а не забивают
    rate_now = (scored + 0.6) / max(0.6, expected_now)
    weight = min(0.65, expected_now / 5.0)
    prior_w = prior_weight(priors or {}, g.home, g.away)
    weight *= prior_w          # мало матчей в сезоне — меньше верим живым ударам
    k = 1.0 + (rate_now - 1.0) * weight * 0.55
    quality = min(0.6, expected_now / 10.0)

    pnote = prior_note(priors or {}, g.home, g.away)
    notes = [f"в цель {int(sot[0])}:{int(sot[1])}"]
    if shots:
        notes.append(f"удары {int(shots[0])}:{int(shots[1])}")
    press = pressure_of(stats)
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
    if press.ok:
        notes.append(press.note)
        if press.home >= 0.68 or press.home <= 0.32:
            k *= 1.04
            quality += 0.15
    if poss:
        notes.append(f"владение {int(poss[0])}/{int(poss[1])}%")
    if pnote:
        notes.append(pnote)

    k = min(1.35, max(0.75, k))
    return Tilt(k=k, note=" · ".join(notes), ok=True, quality=min(1.0, quality),
                extra={"sot": sot, "corners": corners, "shots": shots, "minute": played,
                       "rem": rem, "pressure": press})


def corners_forecast(stats: dict, minute: float) -> Optional[dict]:
    """Сколько угловых ждём за матч: факт + приор по темпу и давлению."""
    press = pressure_of(stats)
    if not press.ok or not minute or minute < 20:
        return None
    ch, ca = press.corners
    so_far = ch + ca
    if so_far < 3:
        return None
    rate = so_far / minute
    naive = so_far + rate * (90.0 - minute)
    weight = min(0.85, so_far / 9.0)          # чем больше факта, тем меньше приора
    exp_total = naive * weight + CORNERS_PRIOR * (1.0 - weight)
    # давление в одну сторону обычно даёт угловые: слегка поднимаем ожидание
    tilt = 1.0 + max(0.0, abs(press.home - 0.5) - 0.12) * 0.5
    exp_total *= tilt
    sd = max(1.7, (exp_total ** 0.5) * 1.30)
    return {"so_far": so_far, "home": ch, "away": ca, "exp": exp_total, "sd": sd,
            "minute": minute, "rate": rate, "pressure": press}


# ---------------------------------------------------------------------------
# Хоккей
# ---------------------------------------------------------------------------

def hockey_tilt(g, data: dict = None) -> Tilt:
    """Броски по воротам — в хоккее лучший опережающий показатель голов."""
    data = data or {}
    stats = parse_stats(data)
    hs, as_ = stats.get("home", {}), stats.get("away", {})
    if not hs or not as_:
        return Tilt()
    shots = _pair([hs["stats"].get("shotsTotal") or hs["stats"].get("shots"),
                   as_["stats"].get("shotsTotal") or as_["stats"].get("shots")])
    if not shots or (shots[0] + shots[1]) < 8:
        return Tilt()
    goals = float(g.home_score or 0) + float(g.away_score or 0)
    period = max(1, int(g.period or 1))
    expected_now = (shots[0] + shots[1]) / SHOTS_PER_GOAL
    rate = (goals + 0.7) / max(1.0, expected_now)
    k = min(1.25, max(0.80, 0.6 + 0.4 * rate))
    share = shots[0] / max(1.0, shots[0] + shots[1])
    note = f"броски {int(shots[0])}:{int(shots[1])}"
    if share >= 0.62 or share <= 0.38:
        note += f" · давление {share * 100:.0f}/{100 - share * 100:.0f}"
        k = min(1.28, k * 1.03)
    return Tilt(k=k, note=note, ok=True,
                quality=min(1.0, (shots[0] + shots[1]) / 40.0),
                extra={"shots": shots, "period": period, "share": share})


# ---------------------------------------------------------------------------
# Баскетбол
# ---------------------------------------------------------------------------

def _possessions(stats: dict) -> Optional[float]:
    fga = _num(stats.get("fieldGoalsAttempted"))
    oreb = _num(stats.get("offensiveRebounds"))
    tov = _num(stats.get("turnovers"))
    fta = _num(stats.get("freeThrowsAttempted"))
    if fga is None:
        return None
    return fga + 0.44 * (fta or 0) - (oreb or 0) + (tov or 0)


def basketball_tilt(g, data: dict = None, periods: int = 4) -> Tilt:
    """Процент попаданий, темп (владения) и фолы — «живее» ли матч модели."""
    data = data or {}
    stats = parse_stats(data)
    hs, as_ = stats.get("home", {}), stats.get("away", {})
    if not hs or not as_:
        return Tilt()
    sh, sa = hs["stats"], as_["stats"]
    fg = _pair([sh.get("fieldGoalPct"), sa.get("fieldGoalPct")])
    three = _pair([sh.get("threePointFieldGoalPct"), sa.get("threePointFieldGoalPct")])
    threes_made = _pair([sh.get("threePointFieldGoalsMade"), sa.get("threePointFieldGoalsMade")])
    fouls = _pair([sh.get("fouls"), sa.get("fouls")])
    if not fg and not threes_made:
        return Tilt()

    k = 1.0
    quality = 0.0
    notes = []
    if fg:
        fg_avg = (fg[0] + fg[1]) / 2.0
        if fg_avg >= 50:
            k *= 1.06
            quality += 0.25
        elif fg_avg <= 42:
            k *= 0.95
            quality += 0.2
        notes.append(f"попадания {fg[0]:.0f}% / {fg[1]:.0f}%")
    if three:
        notes.append(f"трёшки {three[0]:.0f}% / {three[1]:.0f}%")

    # темп: владения на минуту против нормы лиги
    ph, pa = _possessions(sh), _possessions(sa)
    pace = None
    played = 0.0
    digits = ""
    for ch in (g.clock or ""):
        if ch.isdigit():
            digits += ch
        elif digits:
            break
    # в баскетболе clock идёт «осталось», поэтому считаем по пройденным периодам
    period = max(1, int(g.period or 1))
    played = (period - 1) * 12.0
    if ph is not None and pa is not None and played >= 12:
        pace = (ph + pa) / played * 48.0        # владений за матч
        ratio = pace / 100.0                     # норма ~100 владений на 48 минут
        k *= max(0.94, min(1.08, 0.55 + 0.45 * ratio))
        quality += 0.2
        notes.append(f"темп {pace:.0f} владений/48")
    if fouls:
        notes.append(f"фолы {fouls[0]:.0f}:{fouls[1]:.0f}")
        if fouls[0] + fouls[1] >= 18 * period:
            k *= 1.03                            # много фолов — больше штрафных и очков
            quality += 0.1

    k = min(1.30, max(0.75, k))
    return Tilt(k=k, note=" · ".join(notes), ok=True, quality=min(1.0, quality),
                extra={"fg": fg, "three": three, "threes_made": threes_made,
                       "fouls": fouls, "pace": pace})
