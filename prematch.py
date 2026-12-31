"""Предматчевые прогнозы (до старта матча) — отдельно от лайва.

Как считаем:
1. Берём матчи, которые ещё не начались (футбол, хоккей, баскетбол).
2. Своя модель: атака/защита из таблиц (ESPN) или таблицы КХЛ.
   Футбол и хоккей — пуассон, баскетбол — нормальное приближение.
3. Тянем реальные предматчевые цены из Pinnacle (гостевой API, без ключей).
4. Убираем маржу конторы (девиг) и смешиваем нашу вероятность с рыночной:
   на предматче рынок сильнее модели, поэтому модель — только поправка.
5. Публикуем, если итоговая вероятность выше рыночной на ощутимую величину —
   иначе «запас» был бы фантазией.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

import config
import sources_odds

HOCKEY_TOTAL = {"КХЛ": 5.35, "NHL": 6.15}

# поправка уверенности по видам спорта — её выставляет бот по фактическим
# результатам прематч-карточек (см. bot._pre_calib)
CALIB: dict[str, float] = {}
DEFAULT_TOTAL = {"soccer": 2.7, "hockey": 5.6, "basketball": 220.0}


@dataclass
class Pick:
    sport: str
    league_ru: str
    home: str
    away: str
    start_ts: float
    market: str                 # total_over / total_under / win_home / win_away
    line: Optional[float]
    p: float                    # итоговая вероятность (модель + рынок)
    p_model: float
    p_market: float
    price: float
    edge: float
    bet_text: str
    why: str
    game_id: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def key(self) -> str:
        line = f"{self.line:g}" if self.line is not None else "-"
        return f"pm:{self.game_id}:{self.market}:{line}"


# ---------------------------------------------------------------------------
# вероятности
# ---------------------------------------------------------------------------

def _pois(k: int, lam: float) -> float:
    if lam <= 0:
        return 1.0 if k == 0 else 0.0
    try:
        return math.exp(-lam) * lam ** k / math.factorial(k)
    except (OverflowError, ValueError):
        return 0.0


def _p_over(mean: float, line: float) -> float:
    if line < 0:
        return 1.0
    upto = int(math.floor(line))
    return max(0.0, min(1.0, 1.0 - sum(_pois(k, mean) for k in range(upto + 1))))


def _p_over_normal(mean: float, sd: float, line: float) -> float:
    if sd <= 0:
        return 1.0 if mean > line else 0.0
    z = (line - mean) / sd
    return 0.5 * (1.0 - math.erf(z / math.sqrt(2.0)))


def _norm_p_over(mu: float, sd: float, line: float) -> float:
    """P(X > line) для нормального распределения."""
    if sd <= 0:
        return 1.0 if mu > line else 0.0
    z = (line - mu) / sd
    return max(0.0, min(1.0, 0.5 * (1.0 - math.erf(z / math.sqrt(2.0)))))


def _norm_p_eq(mu: float, sd: float, line: float) -> float:
    """Плотность в точке — вероятность «ровно линия» для целых линий."""
    if sd <= 0:
        return 0.0
    z = (line - mu) / sd
    return math.exp(-0.5 * z * z) / (sd * math.sqrt(2.0 * math.pi))


def _spread_probs(exp_h: float, exp_a: float, hp: float) -> tuple[float, float]:
    """Вероятности по форе hp на хозяев: (шанс хозяев, шанс возврата).

    Считаем по совместному распределению голов: хозяева выигрывают фору, если
    h - a + hp > 0, возврат — если ровно ноль.
    """
    win = push = 0.0
    top = 11
    for h in range(top):
        ph = _pois(h, exp_h)
        if ph < 1e-9:
            continue
        for a in range(top):
            pr = ph * _pois(a, exp_a)
            d = h - a + hp
            if d > 1e-9:
                win += pr
            elif abs(d) <= 1e-9:
                push += pr
    total = sum(_pois(h, exp_h) for h in range(top)) * sum(_pois(a, exp_a) for a in range(top))
    if total <= 0:
        return 0.0, 0.0
    return win / total, push / total


def _p_eq(mean: float, line: float) -> float:
    """Вероятность ровно line. На целых линиях (5, 6, 2) это возврат ставки."""
    if line < 0 or abs(line - round(line)) > 1e-9:
        return 0.0
    return _pois(int(round(line)), mean)


def _strength(gf: float, ga: float, gp: int, base: float) -> tuple[float, float]:
    if gp <= 0 or base <= 0:
        return 1.0, 1.0
    att = (gf / gp) / base
    dfn = (ga / gp) / base
    w = min(1.0, gp / 12.0) * 0.75      # мало матчей — не верим крайностям
    return 1.0 + (att - 1.0) * w, 1.0 + (dfn - 1.0) * w


def expected_goals(avg_total: float, home, away,
                   home_boost: float = 1.05) -> tuple[float, float]:
    half = avg_total / 2.0
    att_h, _ = _strength(home[0], home[1], home[2], half) if home else (1.0, 1.0)
    _, def_h = _strength(home[0], home[1], home[2], half) if home else (1.0, 1.0)
    att_a, _ = _strength(away[0], away[1], away[2], half) if away else (1.0, 1.0)
    _, def_a = _strength(away[0], away[1], away[2], half) if away else (1.0, 1.0)
    exp_h = max(0.15, half * att_h * def_a) * home_boost
    exp_a = max(0.15, half * att_a * def_h) / home_boost
    return exp_h, exp_a


def _p_1x2(exp_h: float, exp_a: float) -> tuple[float, float, float]:
    ph = pa = pd = 0.0
    for h in range(0, 9):
        for a in range(0, 9):
            pr = _pois(h, exp_h) * _pois(a, exp_a)
            if h > a:
                ph += pr
            elif a > h:
                pa += pr
            else:
                pd += pr
    s = ph + pa + pd
    return (ph / s, pd / s, pa / s) if s else (0.33, 0.34, 0.33)


def devig(prices: list[float]) -> list[float]:
    """Убираем маржу: 1/кф нормируем на сумму."""
    inv = [1.0 / p for p in prices if p > 1.0]
    s = sum(inv)
    return [x / s for x in inv] if s else []


# ---------------------------------------------------------------------------
# рынки
# ---------------------------------------------------------------------------

async def market_groups(session, sport: str, league_ru: str,
                        home: str, away: str) -> list[dict]:
    """Предматчевые рынки матча: тоталы, исход, ИТ каждой команды, фора, «обе забьют»."""
    markets = await sources_odds.match_markets(session, sport, league_ru, home, away)
    totals: dict[float, dict] = {}
    tt: dict[tuple[str, float], dict] = {}
    ml: dict = {}
    spreads: list[dict] = []

    def _dec(pr) -> Optional[float]:
        return sources_odds.american_to_decimal(pr.get("price"))

    for m in markets:
        typ = m.get("type")
        prices = m.get("prices") or []
        if typ == "moneyline":
            for pr in prices:
                side = pr.get("designation")
                dec = _dec(pr)
                if dec and side in ("home", "away", "draw"):
                    ml[side] = dec
        elif typ == "total":
            line = next((p.get("points") for p in prices if p.get("points") is not None), None)
            if line is None:
                continue
            line = float(line)
            if abs(line * 2 - round(line * 2)) > 1e-6:      # 2.25 / 2.75 — половина выигрыша
                continue
            row = totals.setdefault(line, {})
            for pr in prices:
                dec = _dec(pr)
                if dec and pr.get("designation") in ("over", "under"):
                    row[pr["designation"]] = dec
        elif typ == "team_total":
            key = str(m.get("key") or "")
            side = "home" if key.endswith(";home") else ("away" if key.endswith(";away") else "")
            line = next((p.get("points") for p in prices if p.get("points") is not None), None)
            if not side or line is None:
                continue
            line = float(line)
            if abs(line * 2 - round(line * 2)) > 1e-6:
                continue
            row = tt.setdefault((side, line), {})
            for pr in prices:
                dec = _dec(pr)
                if dec and pr.get("designation") in ("over", "under"):
                    row[pr["designation"]] = dec
        elif typ == "spread":
            got = {}
            for pr in prices:
                dec = _dec(pr)
                if dec and pr.get("designation") in ("home", "away"):
                    got[pr["designation"]] = (dec, pr.get("points"))
            if "home" in got and "away" in got and got["home"][1] is not None:
                hp = float(got["home"][1])
                if abs(hp * 2 - round(hp * 2)) <= 1e-6:     # ¼-фору пропускаем
                    spreads.append({"kind": "spread", "line": hp,
                                    "home": got["home"][0], "away": got["away"][0]})

    out: list[dict] = []
    for line, row in sorted(totals.items()):
        if "over" in row and "under" in row:
            out.append({"kind": "total", "line": line, **row})
    for (side, line), row in sorted(tt.items()):
        if "over" in row and "under" in row:
            out.append({"kind": "team_total", "line": line, "side": side, **row})
    out.extend(spreads)
    if ml.get("home") and ml.get("away"):
        out.append({"kind": "ml", **ml})

    # «обе забьют»: у Pinnacle своего рынка нет, но его можно собрать из ИТ 0.5
    if sport == "soccer":
        ph = tt.get(("home", 0.5))
        pa = tt.get(("away", 0.5))
        if ph and pa:
            dh = devig([ph["over"], ph["under"]])
            da = devig([pa["over"], pa["under"]])
            if len(dh) == 2 and len(da) == 2:
                out.append({"kind": "btts", "p_market": dh[0] * da[0], "derived": True})
    # хоккей: «обе забьют» по одной шайбе — слишком мало (владелец 31.12),
    # поэтому берём «обе больше линии»: сначала 1.5, если обе команды такой ИТ
    # в линии есть, иначе 2.5. Цена — произведение двух реальных ИТ Pinnacle.
    if sport == "hockey":
        for ln in (1.5, 2.5):
            ph = tt.get(("home", ln))
            pa = tt.get(("away", ln))
            if not (ph and pa):
                continue
            dh = devig([ph["over"], ph["under"]])
            da = devig([pa["over"], pa["under"]])
            if len(dh) == 2 and len(da) == 2:
                out.append({"kind": "both_over", "line": ln,
                            "p_market": dh[0] * da[0], "derived": True})
                break
    return out


# ---------------------------------------------------------------------------
# отбор
# ---------------------------------------------------------------------------

def _clamp_near(x: float, ref: float, cap: float) -> float:
    """Держим модельную вероятность рядом с рыночной: сильные расхождения — это
    не «запас», а ошибка модели."""
    return max(ref - cap, min(ref + cap, x))


async def evaluate(session, game, sport: str, league_ru: str, home: str, away: str,
                   start_ts: float, game_id: str, avg_total: float,
                   home_stats, away_stats,
                   home_boost: Optional[float] = None) -> list[Pick]:
    """Ставки по матчу: наша вероятность, рынок, запас.

    Рынок Pinnacle берём не только как цену, но и как поверку модели: если модель
    расходится с рынком сильнее разумного, подтягиваем её к рынку, иначе получаем
    фантастические «запасы» на ровном месте.
    """
    picks: list[Pick] = []
    if not home_stats or not away_stats:
        return picks                 # нет данных по командам — модель была бы монеткой
    groups = await market_groups(session, sport, league_ru, home, away)
    if not groups:
        return picks

    blend = float(getattr(config, "PREMARKET_BLEND", 0.35))
    min_edge = float(config.PREMARKET_MIN_EDGE)
    min_gap = float(getattr(config, "PREMARKET_MIN_GAP", 0.02))
    mean_cap = {"soccer": 0.45, "hockey": 0.35, "basketball": 4.0}.get(sport, 0.45)
    prob_cap = {"soccer": 0.12, "hockey": 0.12, "basketball": 0.10}.get(sport, 0.12)

    # --- модель -----------------------------------------------------------
    if home_boost is None:
        # по умолчанию: баскетбол без поправки, футбол/хоккей +5% хозяевам.
        # Если считаем по срезу «дома у хозяев / в гостях у гостей», поправка не
        # нужна — домашнее преимущество уже внутри самих цифр.
        boost = 1.0 if sport == "basketball" else 1.05
    else:
        boost = float(home_boost)
    exp_h, exp_a = expected_goals(avg_total, home_stats, away_stats, boost)
    mean = exp_h + exp_a

    # «сырые» цифры среза — до всякой подтяжки к рынку. Направление ставки берём
    # именно отсюда, а не из смеси с рынком: иначе модель уходит против своих же
    # показателей (владелец 31.12: «идём по цифрам, а не против них»).
    raw_h, raw_a, raw_mean = exp_h, exp_a, mean
    if sport == "basketball":
        dir_h, dir_a = raw_h / raw_mean, raw_a / raw_mean
    else:
        dir_h, _, dir_a = _p_1x2(raw_h, raw_a)

    def over_at(mu: float, line: float) -> float:
        if sport == "basketball":
            return _p_over_normal(mu, max(6.0, 0.085 * mu), line)
        return _p_over(mu, line)

    # --- что рынок думает о результативности ------------------------------
    obs = []
    for g in groups:
        if g["kind"] != "total":
            continue
        pr = devig([g["over"], g["under"]])
        if len(pr) == 2:
            obs.append((g["line"], pr[0]))
    mkt_mean = None
    if obs:
        best = None
        mu = max(0.2, 0.30 * avg_total)
        step = max(0.01, avg_total / 400.0)
        while mu < 2.4 * avg_total:
            err = sum((over_at(mu, ln) - po) ** 2 for ln, po in obs)
            if best is None or err < best[1]:
                best = (mu, err)
            mu += step
        if best:
            mkt_mean = best[0]
    if mkt_mean and mean > 0 and abs(mean - mkt_mean) > mean_cap:
        target = mkt_mean + math.copysign(mean_cap, mean - mkt_mean)
        k = target / mean
        exp_h, exp_a = exp_h * k, exp_a * k
        mean = exp_h + exp_a

    sd = max(6.0, 0.085 * mean) if sport == "basketball" else 0.0

    def p_over(line: float) -> float:
        return _p_over_normal(mean, sd, line) if sport == "basketball" else _p_over(mean, line)

    if sport == "basketball":
        ph, pd, pa = exp_h / mean, 0.0, exp_a / mean
    else:
        ph, pd, pa = _p_1x2(exp_h, exp_a)

    # --- исход: тоже не отрываемся от рынка -------------------------------
    ml = [g for g in groups if g["kind"] == "ml"]
    if ml:
        g0 = ml[0]
        if g0.get("draw"):
            pr = devig([g0["home"], g0["draw"], g0["away"]])
            if len(pr) == 3:
                mh, md, ma = pr
                ph = _clamp_near(ph, mh, prob_cap)
                pd = _clamp_near(pd, md, prob_cap)
                pa = _clamp_near(pa, ma, prob_cap)
                t = ph + pd + pa
                ph, pd, pa = ph / t, pd / t, pa / t
        else:
            pr = devig([g0["home"], g0["away"]])
            if len(pr) == 2:
                mh, ma = pr
                t = ph + pa or 1.0
                ph = _clamp_near(ph / t, mh, prob_cap)
                pa = _clamp_near(pa / t, ma, prob_cap)
                t = ph + pa
                ph, pa, pd = ph / t, pa / t, 0.0

    k_cal = float(CALIB.get(sport, 1.0) or 1.0)

    def _add(kind: str, line: Optional[float], price: float,
             p_model: float, p_market: float, push: float = 0.0,
             allow: bool = True) -> None:
        # Владелец 31.12: идём ТОЛЬКО по цифрам. Если по последним играм сильнее
        # другой исход этого рынка (например, дома сильнее хозяева), этот исход
        # не публикуем — против своих же показателей не ставим.
        if not allow:
            return
        p_use = blend * p_model + (1.0 - blend) * p_market
        if k_cal < 0.999:            # модель переоценивает себя — подтягиваем к 50/50
            p_use = 0.5 + (p_use - 0.5) * k_cal
        if p_use - p_market < min_gap:
            return
        # на целой линии возможен возврат: часть ставок не играет, поэтому
        # перевес умножаем на долю «играющих» исходов
        edge = (1.0 - min(0.9, push)) * (p_use * price - 1.0)
        max_edge = float(getattr(config, "PREMARKET_MAX_EDGE", 0.15))
        if edge < min_edge or edge > max_edge:
            return
        if p_use < 0.20 or price > 5.5:      # слишком маловероятное — не публикуем
            return
        if price < float(getattr(config, "PREMARKET_MIN_ODDS", 1.60)):
            return                           # дешевле 1.60 не берём (владелец 31.12)
        picks.append(Pick(
            sport=sport, league_ru=league_ru, home=home, away=away, start_ts=start_ts,
            market=kind, line=line, p=p_use, p_model=p_model, p_market=p_market,
            price=price, edge=edge, bet_text=_bet_text(sport, kind, line),
            # в карточке показываем цифры среза, а не подтянутые к рынку:
            # направление ставки взято именно из них
            why=(_why_text(sport, raw_h, raw_a, raw_h + raw_a)
                 + f" · по модели ставка проходит в {p_use * 100:.0f}% случаев"),
            game_id=game_id))

    # фора: разницу голов/очков подтягиваем к рыночной — иначе модель даёт
    # фантастический перевес на андердогах, как когда-то с тоталами
    spreads = [g for g in groups if g["kind"] == "spread"]
    mkt_margin = None
    if spreads:
        best = None
        for g in spreads:
            pr = devig([g["home"], g["away"]])
            if len(pr) != 2:
                continue
            d = abs(pr[0] - 0.5)
            if best is None or d < best[1]:
                best = (float(g["line"]), d)     # фора при 50/50 = минус ожидаемая разница
        if best is not None:
            mkt_margin = -best[0]
    margin_cap = {"basketball": 3.5, "soccer": 0.45, "hockey": 0.35}.get(sport, 0.45)
    mu_m = exp_h - exp_a
    if mkt_margin is not None and abs(mu_m - mkt_margin) > margin_cap:
        target = mkt_margin + math.copysign(margin_cap, mu_m - mkt_margin)
        shift = (target - mu_m) / 2.0
        new_h, new_a = exp_h + shift, exp_a - shift
        if new_h > 0.05 and new_a > 0.05:
            exp_h, exp_a = new_h, new_a

    sd_team = max(6.0, 0.105 * max(exp_h, exp_a)) if sport == "basketball" else 0.0
    sd_margin = max(8.0, 0.065 * mean) if sport == "basketball" else 0.0

    for g in groups:
        kind = g["kind"]
        if kind == "total":
            probs = devig([g["over"], g["under"]])
            if len(probs) != 2:
                continue
            line = float(g["line"])
            push = _p_eq(mean, line)          # ровно линия = возврат ставки
            live = max(1e-6, 1.0 - push)      # доля исходов, где ставка реально играет
            over_win = p_over(line)           # P(больше линии)
            under_win = max(0.0, 1.0 - over_win - push)   # P(меньше линии)
            # куда смотрит срез: если цифры ждут больше линии — берём «больше»
            if sport == "basketball":
                raw_over = _norm_p_over(raw_mean, max(6.0, 0.085 * raw_mean), line)
            else:
                raw_over = _p_over(raw_mean, line)
            _add("total_over", line, g["over"], over_win / live, probs[0], push,
                 allow=raw_over >= 0.5)
            _add("total_under", line, g["under"], under_win / live, probs[1], push,
                 allow=raw_over < 0.5)
        elif kind == "team_total":
            probs = devig([g["over"], g["under"]])
            if len(probs) != 2:
                continue
            line = float(g["line"])
            side = g["side"]
            exp_team = exp_h if side == "home" else exp_a
            if sport == "basketball":
                over_win = _norm_p_over(exp_team, sd_team, line)
                push = _norm_p_eq(exp_team, sd_team, line) \
                    if abs(line - round(line)) < 1e-9 else 0.0
            else:
                over_win = _p_over(exp_team, line)
                push = _p_eq(exp_team, line)
            live = max(1e-6, 1.0 - push)
            raw_team = raw_h if side == "home" else raw_a
            if sport == "basketball":
                raw_team_over = _norm_p_over(raw_team, max(6.0, 0.105 * raw_team), line)
            else:
                raw_team_over = _p_over(raw_team, line)
            _add("it_home_over" if side == "home" else "it_away_over", line,
                 g["over"], over_win / live, probs[0], push,
                 allow=raw_team_over >= 0.5)
        elif kind == "spread":
            hp = float(g["line"])
            probs = devig([g["home"], g["away"]])
            if len(probs) != 2:
                continue
            if sport == "basketball":
                mu_m = exp_h - exp_a
                win_home = _norm_p_over(mu_m, sd_margin, -hp)
                push = _norm_p_eq(mu_m, sd_margin, -hp) \
                    if abs(hp - round(hp)) < 1e-9 else 0.0
            else:
                win_home, push = _spread_probs(exp_h, exp_a, hp)
            win_away = max(0.0, 1.0 - win_home - push)
            live = max(1e-6, 1.0 - push)
            _add("hand_home", hp, g["home"], win_home / live, probs[0], push,
                 allow=win_home >= win_away)
            _add("hand_away", -hp, g["away"], win_away / live, probs[1], push,
                 allow=win_away > win_home)
        elif kind == "both_over":
            pm_b = float(g.get("p_market") or 0.0)
            ln = float(g.get("line") or 1.5)
            if not (0.02 < pm_b < 1.0):
                continue
            p_model = _p_over(raw_h, ln) * _p_over(raw_a, ln)
            # берём только когда цифры и правда ждут больше линии у каждой команды
            _add("both_over", ln, 1.0 / pm_b, p_model, pm_b,
                 allow=(raw_h > ln and raw_a > ln))
        elif kind == "btts":
            pm_btts = float(g.get("p_market") or 0.0)
            if not (0.02 < pm_btts < 1.0):
                continue
            p_model = max(0.0, min(1.0, (1.0 - math.exp(-exp_h)) * (1.0 - math.exp(-exp_a))))
            # своего рынка у Pinnacle нет — цену собираем из ИТ 0.5, так и подписываем
            _add("btts", None, 1.0 / pm_btts, p_model, pm_btts,
                 allow=p_model >= 0.5)
        else:
            keys = ["home", "away"] + (["draw"] if g.get("draw") else [])
            probs = devig([g[k] for k in keys])
            if len(probs) != len(keys):
                continue
            if g.get("draw"):
                # три исхода: ничья на рынке — отдельная ставка, в победы её не подмешиваем
                pm_home, pm_away = ph, pa
            else:
                t = ph + pa or 1.0
                pm_home, pm_away = ph / t, pa / t
            _add("win_home", None, g["home"], pm_home, probs[0],
                 allow=dir_h >= dir_a)
            _add("win_away", None, g["away"], pm_away, probs[1],
                 allow=dir_a > dir_h)

    picks.sort(key=lambda x: -x.edge)
    return picks


def _fmt_line(x: float) -> str:
    return f"{x:g}"


def _bet_text(sport: str, kind: str, line: Optional[float]) -> str:
    unit = {"soccer": "голов", "hockey": "шайб", "basketball": "очков"}.get(sport, "")
    push = ""
    if line is not None and abs(float(line) - round(float(line))) < 1e-9:
        push = f" (при {_fmt_line(float(line))} — возврат)"   # целая линия
    elif line is not None and abs(float(line) * 2 - round(float(line) * 2)) < 1e-9:
        push = ""
    if kind == "total_over":
        return f"ТБ {_fmt_line(float(line))} {unit} за матч{push}"
    if kind == "total_under":
        return f"ТМ {_fmt_line(float(line))} {unit} за матч{push}"
    if kind == "win_home":
        return "победа хозяев"
    if kind == "win_away":
        return "победа гостей"
    if kind == "it_home_over":
        return f"ИТ1 больше {_fmt_line(float(line))} {unit}{push}"
    if kind == "it_away_over":
        return f"ИТ2 больше {_fmt_line(float(line))} {unit}{push}"
    if kind in ("hand_home", "hand_away"):
        who = "хозяев" if kind == "hand_home" else "гостей"
        return f"фора {float(line):+g} на {who}{push}"
    if kind == "btts":
        return "обе забьют"
    if kind == "both_over":
        need = int(float(line or 1.5) + 0.5)
        return f"обе больше {_fmt_line(float(line or 1.5))} шайб (у каждой минимум {need})"
    return "победа гостей"


def _why_text(sport: str, exp_h: float, exp_a: float, mean: float) -> str:
    unit = {"soccer": "гола", "hockey": "шайбы", "basketball": "очка"}.get(sport, "")
    return (f"ждём {mean:.1f} {unit} за матч "
            f"({exp_h:.1f} у хозяев против {exp_a:.1f} у гостей)")
