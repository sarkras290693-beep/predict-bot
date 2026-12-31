"""Итоги отправленных карточек: зашло / не зашло, статистика, ROI.

Каждая отправленная карточка хранит `meta` — описание ставки:
    sport, game_id, period, period_label, market, line, p, bet_text

По нему после окончания отрезка считается результат, пост в канале
редактируется (дописывается итог), а цифры уходят в статистику.
"""
from __future__ import annotations

import os
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Any, Optional

# какие рынки можно закрыть по счёту отрезка (остальные просто снимаем)
SETTLEABLE = {"total_over", "total_under", "it_home_over", "it_away_over", "home_more",
              "away_more", "both_min", "goal_in_period", "btts", "both_over",
              "hand_home", "hand_away"}


def _plural(n: int, one_: str, few: str, many: str) -> str:
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return one_
    if 2 <= n % 10 <= 4 and not (12 <= n % 100 <= 14):
        return few
    return many


def unit_word(sport: str, n: int) -> str:
    """«1 очко / 3 очка / 5 очков», «1 гол / 2 гола / 5 голов»."""
    if sport == "corners":
        return _plural(n, "угловой", "угловых", "угловых")
    if sport == "basketball":
        return _plural(n, "очко", "очка", "очков")
    if sport == "tennis":
        return _plural(n, "гейм", "гейма", "геймов")
    return _plural(n, "гол", "гола", "голов")


# ---------------------------------------------------------------------------
# Данные матча
# ---------------------------------------------------------------------------

def period_points(g: Any, period: int) -> Optional[tuple[int, int]]:
    """Очки/голы каждой команды в конкретном отрезке."""
    ps = g.ref.get("period_scores") or {}
    v = ps.get(period)
    if v is None:
        v = ps.get(str(period))
    if v is None:
        return None
    try:
        return int(v[0]), int(v[1])
    except (TypeError, IndexError):
        return None


ZERO_CLOCKS = {"0.0", "0:00", "0:00.0", "00:00"}


def period_is_final(g: Any, period: int) -> bool:
    """Отрезок закончился: матч завершён, идёт следующий отрезок или часы на нуле."""
    if g.state == "post":
        return True
    cur = g.period or 0
    if cur > period:
        return True
    if cur == period and (g.clock or "").strip() in ZERO_CLOCKS:
        pts = period_points(g, period)
        # нули на часах в начале отрезка не считаем концом: счёт отрезка должен быть ненулевым
        if pts and (pts[0] + pts[1]) > 0:
            return True
    return False


# ---------------------------------------------------------------------------
# Результат ставки
# ---------------------------------------------------------------------------

def evaluate(meta: dict, h: int, a: int) -> bool:
    """Засчиталась ли ставка при счёте отрезка h:a."""
    m = meta.get("market")
    line = float(meta.get("line") or 0.0)
    if m == "total_over":
        return (h + a) > line
    if m == "total_under":
        return (h + a) < line
    if m == "it_home_over":
        return h > line
    if m == "it_away_over":
        return a > line
    if m == "home_more":
        return h > a
    if m == "away_more":
        return a > h
    if m == "both_min":
        return h >= line and a >= line
    if m == "goal_in_period":
        # line — сколько голов в отрезке уже было к моменту прогноза:
        # 0 значит «гол в отрезке», 3 значит «ещё хотя бы один»
        return (h + a) > line
    if m == "btts":
        return h > 0 and a > 0
    if m == "both_over":
        # обе команды больше линии (1.5 = у каждой минимум две шайбы)
        return h > line and a > line
    if m == "hand_home":
        return h + line > a
    if m == "hand_away":
        return a + line > h
    return False


def result_of(meta: dict, h: int, a: int) -> Optional[bool]:
    """Итог ставки в трёх значениях: True — зашло, False — мимо, None — возврат.

    Возврат (push) бывает там, где линия целая: тотал 227 очков при ровно 227,
    фора 0 при ничьей, ИТ 5 при ровно 5. Такой исход не прибыль и не убыток —
    ставка возвращается целиком, и в статистике он не должен выглядеть как
    проигрыш (раньше именно так и было, из-за этого форы в прематче врали).
    """
    m = meta.get("market")
    line = float(meta.get("line") or 0.0)
    total = h + a
    if m == "total_over":
        if total == line:
            return None
        return total > line
    if m == "total_under":
        if total == line:
            return None
        return total < line
    if m == "it_home_over":
        if h == line:
            return None
        return h > line
    if m == "it_away_over":
        if a == line:
            return None
        return a > line
    if m == "hand_home":
        if h + line == a:
            return None
        return h + line > a
    if m == "hand_away":
        if a + line == h:
            return None
        return a + line > h
    return evaluate(meta, h, a)


def _rub(v: float) -> str:
    """Сумма в рублях с пробелами и знаком."""
    sign = "+" if v >= 0 else "−"
    return sign + f"{abs(v):,.0f}".replace(",", " ") + " ₽"


def short_result_line(meta: dict, h: int, a: int, won: bool, push: bool = False) -> str:
    """Короткий итог для подписчиков: одна строка вместо блока на 10 строк."""
    sport = meta.get("unit") or meta.get("sport", "")
    total = h + a
    m = meta.get("market")
    if m in ("it_home_over", "it_away_over"):
        detail = f"{h}:{a}"
    elif m in ("home_more", "away_more"):
        detail = f"{h}:{a}"
    elif m in ("goal_in_period", "btts", "both_over"):
        detail = f"{h}:{a} — {total} {unit_word(sport, total)}"
    else:
        detail = f"{h}:{a} = {total} {unit_word(sport, total)}"
    p = float(meta.get("p") or 0.0)
    odds = (1.0 / p) if p > 0.02 else 0.0
    stake = float(meta.get("stake") or 0.0)
    if push:
        money = f"*ставка вернулась ({stake:,.0f} ₽)*".replace(",", " ")
    elif won and odds:
        money = f"*+{_rub(stake * (odds - 1.0)).lstrip('+')}*"
    elif won:
        money = "*зашло*"
    else:
        money = f"*−{stake:,.0f} ₽*".replace(",", " ")
    head = "↩️ *ВОЗВРАТ*" if push else ("✅ *ЗАШЛО*" if won else "❌ *МИМО*")
    title = meta.get("period_label") or "отрезка"
    head_line = "🏁 *ИТОГ МАТЧА*" if title in ("матча", "матч") else f"🏁 *ИТОГ · {title}*"
    return "\n".join([SEP2, head_line, f"{head} · {detail} · {money}"])


def result_line(meta: dict, h: int, a: int, won: bool, push: bool = False) -> str:
    """Итог, который дописывается в пост после окончания отрезка."""
    sport = meta.get("sport", "")
    if meta.get("unit"):                     # «угловые» считаем своими словами
        sport = meta["unit"]
    unit = unit_word(sport, h + a)
    plabel = (meta.get("period_label") or "отрезка")
    bet = meta.get("bet_text") or "ставка"
    total = h + a
    m = meta.get("market")
    if m in ("it_home_over", "it_away_over"):
        detail = f"{h}:{a} в разрезе команд"
    elif m in ("home_more", "away_more"):
        detail = f"{h}:{a}"
    elif m in ("goal_in_period", "btts", "both_over"):
        detail = f"{h}:{a} — {total} {unit_word(sport, total)}"
    else:
        detail = f"{h}:{a} = {total} {unit_word(sport, total)}"

    p = float(meta.get("p") or 0)
    price = float(meta.get("market_price") or 0)
    odds = price if price > 1.0 else ((1.0 / p) if p > 0.02 else 0.0)
    mark = ("↩️ *ВОЗВРАТ* — ставка вернулась целиком" if push
            else (f"✅ *ЗАШЛО* — {bet}" if won else f"❌ *НЕ ЗАШЛО* — {bet}"))

    legs = meta.get("legs") or []
    if not legs:
        stake = float(meta.get("stake") or 1500.0)
        if push:
            money = f"💵 ставка {_rub(stake).lstrip('+')} вернулась — ни прибыли, ни убытка"
        elif won and odds:
            money = f"💵 кф {odds:.2f} → *+{_rub(stake * (odds - 1.0)).lstrip('+')}*"
        elif won:
            money = "💵 ставка зашла"
        elif odds:
            money = f"💵 кф {odds:.2f} → *−{_rub(stake).lstrip('+')}*"
        else:
            money = "💵 ставка не зашла"
        title = "ИТОГ МАТЧА" if plabel in ("матча", "матч") else f"ИТОГ · {plabel}"
        return "\n".join([SEP2, f"🏁 *{title}*: {detail}", mark, money])

    title = "ИТОГ МАТЧА" if plabel in ("матча", "матч") else f"ИТОГ · {plabel}"
    lines = [SEP2, f"🏁 *{title}*: {detail}", mark, "💵 *По линиям:*"]
    money_sum = 0.0
    for i, leg in enumerate(legs):
        lp = float(leg.get("p") or 0)
        line = float(leg.get("line") or 0)
        stake = float(leg.get("stake") or 0)
        lo = (1.0 / lp) if lp > 0.02 else 0.0
        ok = total > line
        delta = (stake * (lo - 1.0)) if ok else -stake
        money_sum += delta
        tail = f" · кф {lo:.2f}" if lo else ""
        lines.append(f"{'└' if i == len(legs) - 1 else '├'} {leg.get('name', '')} "
                     f"больше {line:.1f} — {'✅' if ok else '❌'} {_rub(delta)}{tail}")
    lines.append(f"💵 Итог по линиям: *{_rub(money_sum)}*")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Статистика
# ---------------------------------------------------------------------------

def day_key(ts: float | None = None) -> str:
    """Ключ дня статистики по Москве (а не по UTC раннера).

    Сводка выходит в 06:00 МСК, поэтому «сегодня» должно считаться по МСК,
    иначе ночные матчи попадают во вчерашний UTC-день и отчёт пишет «нет прогнозов».
    """
    tz = ZoneInfo(os.environ.get("SUMMARY_TZ", "Europe/Moscow"))
    dt = datetime.fromtimestamp(ts, tz) if ts else datetime.now(tz)
    return dt.strftime("%Y-%m-%d")


def empty_day() -> dict:
    return {"cards": 0, "won": 0, "lost": 0, "push": 0, "staked": 0.0,
            "returned": 0.0, "odds_sum": 0.0,
            "by_sport": {}}


def add_result(day: dict, meta: dict, won: bool, push: bool = False) -> dict:
    """Добавить результат в дневную статистику (флэт: 1 единица на ставку).

    push=True — возврат: ставка возвращается целиком, в «зашло» и «мимо» не идёт,
    в ROI учитывается как 1.0 возврата (то есть нулевой результат).
    """
    p = float(meta.get("p") or 0.0)
    # считаем по реальной цене, если она известна: ROI должен быть про то,
    # что реально платят, а не про расчётную цифру модели
    price = float(meta.get("market_price") or 0.0)
    odds = price if price > 1.0 else ((1.0 / p) if p > 0 else 1.0)
    sport = meta.get("sport", "other")
    d = day if isinstance(day, dict) and "cards" in day else empty_day()
    d["cards"] += 1
    d["staked"] += 1.0
    d["odds_sum"] += odds
    if push:
        d["push"] = int(d.get("push") or 0) + 1
        d["returned"] += 1.0            # ставка вернулась — ноль, не убыток
    elif won:
        d["won"] += 1
        d["returned"] += odds
    else:
        d["lost"] += 1
    sp = d.setdefault("by_sport", {}).setdefault(
        sport, {"cards": 0, "won": 0, "staked": 0.0, "returned": 0.0})
    sp["cards"] += 1
    sp["staked"] += 1.0
    if push:
        sp["push"] = int(sp.get("push") or 0) + 1
        sp["returned"] += 1.0
    elif won:
        sp["won"] += 1
        sp["returned"] += odds
    # отдельно считаем качество отбора: видно, какие оценки реально заходят
    grade = meta.get("grade") or "—"
    bg = d.setdefault("by_grade", {}).setdefault(
        grade, {"cards": 0, "won": 0, "staked": 0.0, "returned": 0.0})
    bg["cards"] += 1
    bg["staked"] += 1.0
    if push:
        bg["push"] = int(bg.get("push") or 0) + 1
        bg["returned"] += 1.0
    elif won:
        bg["won"] += 1
        bg["returned"] += odds
    # разрез по рынкам: сразу видно, какой рынок течёт (тотал, победитель отрезка…)
    mk = f"{sport}:{meta.get('market') or '?'}"
    bm = d.setdefault("by_market", {}).setdefault(
        mk, {"cards": 0, "won": 0, "staked": 0.0, "returned": 0.0})
    bm["cards"] += 1
    bm["staked"] += 1.0
    if push:
        bm["push"] = int(bm.get("push") or 0) + 1
        bm["returned"] += 1.0
    elif won:
        bm["won"] += 1
        bm["returned"] += odds
    # калибровка: заявляли p, сколько реально зашло — по корзинам вероятности
    # «до 0.50» отдельной корзиной: в прематче бывают ставки с вероятностью
    # 33–45%, и раньше они сваливались в корзину «0.50-0.55», из-за чего в сводке
    # стояло «0.50-0.55: заявляли 34%».
    bucket = ("до 0.50" if p < 0.50 else "0.50-0.55" if p < 0.55 else
              "0.55-0.60" if p < 0.60 else "0.60-0.65" if p < 0.65 else "0.65+")
    if not push:          # возврат не проверяет калибровку — в корзину не идёт
        bp = d.setdefault("by_p", {}).setdefault(bucket, {"cards": 0, "won": 0, "p_sum": 0.0})
        bp["cards"] += 1
        bp["p_sum"] += p
        if won:
            bp["won"] += 1
    return d


def merge_days(days: dict) -> dict:
    total = empty_day()
    for d in (days or {}).values():
        total["cards"] += d.get("cards", 0)
        total["won"] += d.get("won", 0)
        total["lost"] += d.get("lost", 0)
        total["push"] = int(total.get("push") or 0) + int(d.get("push") or 0)
        total["staked"] += d.get("staked", 0.0)
        total["returned"] += d.get("returned", 0.0)
        total["odds_sum"] += d.get("odds_sum", 0.0)
    return total


def roi(day: dict) -> float:
    st = day.get("staked", 0.0)
    if st <= 0:
        return 0.0
    return (day.get("returned", 0.0) - st) / st * 100.0


def winrate(day: dict) -> float:
    n = day.get("won", 0) + day.get("lost", 0)
    return (day.get("won", 0) / n * 100.0) if n else 0.0


SEP2 = "━━━━━━━━━━━━━━━"

SPORT_RU = {"basketball": "🏀 баскетбол", "hockey": "🏒 хоккей", "soccer": "⚽ футбол",
             "tennis": "🎾 теннис"}


SPORT_MARKET_RU = {
    "basketball:total_over": "🏀 тотал больше", "basketball:total_under": "🏀 тотал меньше",
    "basketball:home_more": "🏀 хозяева больше", "basketball:away_more": "🏀 гости больше",
    "basketball:it_home_over": "🏀 ИТБ хозяев", "basketball:it_away_over": "🏀 ИТБ гостей",
    "soccer:total_over": "⚽ тотал больше", "soccer:total_under": "⚽ тотал меньше",
    "soccer:goal_in_period": "⚽ гол в отрезке", "soccer:btts": "⚽ обе забьют",
    "hockey:both_over": "🏒 обе больше линии",
    "hockey:total_over": "🏒 тотал больше", "hockey:total_under": "🏒 тотал меньше",
    "hockey:goal_in_period": "🏒 гол в периоде", "hockey:btts": "🏒 обе забросят",
    "corners:total_over": "🚩 угловые больше", "corners:total_under": "🚩 угловые меньше",
    "tennis:total_over": "🎾 геймы больше",
}


def _share_line(won: int, n: int, claim: float) -> str:
    """Строка «зашло N/M · факт% против модели%»."""
    fact = won / n * 100.0 if n else 0.0
    mark = "🟢" if fact >= claim else ("🟡" if fact >= claim - 4 else "🔴")
    return f"{won}/{n} · {mark} {fact:.0f}% (модель {claim:.0f}%)"


def corners_summary(rows: list, epoch: float = 0.0, bank: float = 100000.0,
                    stake: float = 1000.0) -> str:
    """Итоги только по угловым — для отдельного канала.

    Считаем по построчной истории угловых (своя статистика, свой банк): у канала
    угловых другая логика отбора, смешивать её с лайвом по голам нельзя.
    """
    rows = [r for r in (rows or []) if float(r.get("ts") or 0.0) >= float(epoch or 0.0)]
    if not rows:
        return ("🚩 *ИТОГИ ДНЯ · УГЛОВЫЕ*\n" + SEP2 + "\n"
                "😴 По угловым пока нет закрытых прогнозов — ждём матчи.\n\n"
                "18+ Играй ответственно.")
    today = day_key()

    def block(rs: list) -> list[str]:
        n = w = l = pu = 0
        st = ret = 0.0
        for r in rs:
            n += 1
            if r.get("push"):
                pu += 1
                continue
            o = float(r.get("odds") or 0.0)
            st += 1.0
            if r.get("won"):
                w += 1
                ret += o
            else:
                l += 1
        if not n:
            return ["😴 Закрытых прогнозов пока нет — ждём матчи."]
        share = w / max(1, w + l) * 100.0
        roi_ = (ret - st) / st * 100.0 if st else 0.0
        arrow = "🟢" if roi_ >= 0 else "🔴"
        avg = st / max(1, w + l)
        lines = [f"✅ Зашло: *{w}* ┃ ❌ Мимо: *{l}*"
                 + (f" ┃ ↩️ Возвраты: *{pu}*" if pu else ""),
                 f"🎯 Проходимость: *{share:.0f}%*",
                 f"{arrow} ROI: *{roi_:+.1f}%* (флэт 1 ед.)"]
        odds_sum = sum(float(r.get("odds") or 0.0) for r in rs if not r.get("push"))
        if odds_sum:
            lines.append(f"📈 Средний кф: ~{odds_sum / max(1, w + l):.2f}")
        return lines

    day_rows = [r for r in rows if day_key(float(r.get("ts") or 0.0)) == today]
    tz = ZoneInfo(os.environ.get("SUMMARY_TZ", "Europe/Moscow"))
    lines = ["🚩 *ИТОГИ ДНЯ · УГЛОВЫЕ*", SEP2]
    if epoch:
        stamp = datetime.fromtimestamp(float(epoch), tz).strftime("%d.%m %H:%M")
        lines.append(f"🎬 Отсчёт с {stamp} МСК")
    dd, mm = today[8:10], today[5:7]
    lines += [f"🗓 {dd}.{mm} · закрыто прогнозов: *{len(day_rows)}*", ""]
    lines += block(day_rows)

    # по лигам за день: видно, где угловые считаются верно, а где нет
    by_league: dict[str, list] = {}
    for r in day_rows:
        if r.get("push"):
            continue
        by_league.setdefault(str(r.get("league") or "—"), []).append(r)
    parts = []
    for lg, rs in sorted(by_league.items(), key=lambda x: -len(x[1])):
        w = sum(1 for r in rs if r.get("won"))
        st = len(rs)
        ret = sum(float(r.get("odds") or 0.0) for r in rs if r.get("won"))
        roi_ = (ret - st) / st * 100.0 if st else 0.0
        mark = "🟢" if roi_ >= 0 else "🔴"
        parts.append(f"{lg}: {w}/{st} · {mark} {roi_:+.0f}%")
    if parts:
        lines += ["", "🧩 *По лигам*"] + [f"├ {p_}" if i < len(parts) - 1 else f"└ {p_}"
                                          for i, p_ in enumerate(parts[:8])]

    # банк угловых отдельный: у канала своя касса
    all_st = sum(1.0 for r in rows if not r.get("push"))
    all_ret = sum(float(r.get("odds") or 0.0) for r in rows if r.get("won"))
    cash = float(bank) + (all_ret - all_st) * float(stake)
    arrow = "🟢" if cash >= float(bank) else "🔴"
    lines += ["", "🏦 *Банк угловых*",
              f"├ старт {int(bank):,} ₽ → сейчас {int(round(cash)):,} ₽ · {arrow} "
              f"{int(round(cash - float(bank))):+,} ₽".replace(",", " "),
              f"└ ставка {int(stake):,} ₽".replace(",", " ")]
    lines += ["", "📚 *За всё время*"] + [f"├ {x}" if i < 2 else f"└ {x}"
                                          for i, x in enumerate(block(rows))]
    lines += ["", "_18+ Играй ответственно. Проигрыш не догоняем._"]
    return "\n".join(lines)


def breakdown_text(results: list, epoch: float = 0.0, title: str = "РАЗБОР СТАТИСТИКИ") -> str:
    """Инструмент разбора: где модель права, где врёт, что кормит канал.

    Считается по построчной истории результатов, поэтому видно не только
    «зашло / не зашло», но и расхождение с обещанной вероятностью.
    """
    rows = [r for r in (results or [])
            if float(r.get("ts") or 0.0) >= float(epoch or 0.0) and not r.get("push")]
    if not rows:
        return "📊 Закрытых прогнозов пока нет — разбирать нечего."
    n_all = len(rows)
    won_all = sum(1 for r in rows if r.get("won"))
    claim_all = sum(float(r.get("p") or 0.0) for r in rows) / n_all * 100.0

    def agg(key_fn) -> list[tuple[str, int, int, float]]:
        acc: dict[str, list[float]] = {}
        for r in rows:
            k = key_fn(r)
            if not k:
                continue
            a = acc.setdefault(k, [0.0, 0.0, 0.0])
            a[0] += 1.0
            a[1] += 1.0 if r.get("won") else 0.0
            a[2] += float(r.get("p") or 0.0)
        return [(k, int(v[0]), int(v[1]), v[2] / v[0] * 100.0)
                for k, v in sorted(acc.items(), key=lambda kv: -kv[1][0])]

    lines = [f"🔍 *{title}*", SEP2,
             f"🗂 Карточек в разборе: *{n_all}*",
             f"🎯 Итог: *{won_all}/{n_all}* ({won_all / n_all * 100:.0f}%) против модели {claim_all:.0f}%", ""]

    markets = agg(lambda r: SPORT_MARKET_RU.get(f"{r.get('sport')}:{r.get('market')}",
                                                f"{r.get('sport')} · {r.get('market')}"))
    if markets:
        part = [f"├ {k}: {_share_line(w, m, c)}" for k, m, w, c in markets[:6]]
        lines += ["🧩 *Рынки (где зарабатываем, где течёт)*"] + part + [""]

    leagues = agg(lambda r: r.get("league") or "")
    leagues = [x for x in leagues if x[1] >= 10][:6]
    if leagues:
        lines += ["🏆 *Лиги*"] + [f"├ {k}: {_share_line(w, m, c)}" for k, m, w, c in leagues] + [""]

    # полосы вероятности: видно, какие входы модель переоценивает
    bands = (("40-45%", 0.40, 0.45), ("45-50%", 0.45, 0.50), ("50-55%", 0.50, 0.55),
             ("55-60%", 0.55, 0.60), ("60-65%", 0.60, 0.65), ("65%+", 0.65, 1.01))
    cal = []
    for name, lo, hi in bands:
        sel = [r for r in rows if lo <= float(r.get("p") or 0.0) < hi]
        if len(sel) < 12:
            continue
        claim = sum(float(r.get("p") or 0.0) for r in sel) / len(sel) * 100.0
        fact = sum(1 for r in sel if r.get("won")) / len(sel) * 100.0
        delta = fact - claim
        mark = "🟢" if delta >= -1.5 else ("🟡" if delta >= -5 else "🔴")
        cal.append(f"├ {name}: заявляли {claim:.0f}% → зашло {fact:.0f}% {mark} ({len(sel)})")
    if cal:
        lines += ["🎚 *Калибровка по полосам*"] + cal + [""]

    # оценки карточек: работает ли наш собственный отбор
    grades = agg(lambda r: r.get("grade") if r.get("grade") in ("A", "B", "C") else "")
    if grades:
        label = {"A": "🟢 A · сильная", "B": "🟡 B · рабочая", "C": "🟠 C · наблюдение"}
        lines += ["🎯 *Оценки карточек*"] + [
            f"├ {label.get(k, k)}: {_share_line(w, m, c)}" for k, m, w, c in grades] + [""]

    # время: где модель систематически проваливается
    hours: dict[int, list] = {}
    for r in rows:
        hh = datetime.fromtimestamp(float(r.get("ts") or 0.0),
                                    ZoneInfo(os.environ.get("SUMMARY_TZ", "Europe/Moscow"))).hour
        hours.setdefault(hh, []).append(r)
    worst = sorted(((hh, v) for hh, v in hours.items() if len(v) >= 15),
                   key=lambda kv: sum(1 for r in kv[1] if r.get("won")) / len(kv[1]))[:3]
    if worst:
        lines += ["⏰ *Слабые часы (МСК)*"] + [
            f"├ {hh:02d}:00 — {_share_line(sum(1 for r in v if r.get('won')), len(v), sum(float(r.get('p') or 0) for r in v) / len(v) * 100)}"
            for hh, v in worst] + [""]

    lines.append("_Разбор по закрытым карточкам. Если кф расчётный (1/вероятность), "
                 "это проверка модели, а не заработок._")
    return "\n".join(lines)


def summary_text(days: dict, title: str = "ИТОГИ ДНЯ", epoch: float = 0.0,
                 qepoch: float = 0.0, mode: str = "live") -> str:
    """Пост-сводка для канала: цифры за сутки и за всё время.

    epoch — момент пост-отсечки: всё, что закрыто раньше, в отчёт не попадает,
    чтобы старые прогнозы не смешивались с новыми.
    """
    days = days or {}
    results: list = []
    if "days" in days and isinstance(days.get("days"), dict):
        epoch = float(days.get("epoch") or epoch or 0.0)
        results = list(days.get("results") or [])
        days = days["days"]          # передали весь state.stats — берём внутренний словарь
    if epoch:
        epoch_day = day_key(epoch)
        days = {k: v for k, v in days.items() if k >= epoch_day}
    today = day_key()
    day = days.get(today) or empty_day()
    total = merge_days(days)

    def block(d: dict) -> list[str]:
        if not d.get("cards"):
            return ["😴 Закрытых прогнозов пока нет — ждём матчи."]
        avg_odds = d["odds_sum"] / max(1, d["cards"])
        r = roi(d)
        arrow = "🟢" if r >= 0 else "🔴"
        out = [
            f"✅ Зашло: *{d['won']}* ┃ ❌ Мимо: *{d['lost']}*"
            + (f" ┃ ↩️ Возвраты: *{int(d.get('push') or 0)}*" if d.get("push") else ""),
            f"🎯 Проходимость: *{winrate(d):.0f}%*",
            f"{arrow} ROI: *{r:+.1f}%* (флэт 1 ед.)",
            f"📈 Средний кф: ~{avg_odds:.2f}",
        ]
        return out

    dd, mm = today[8:10], today[5:7]
    lines = [f"📊 *{title}*", SEP2]
    if epoch:
        tz = ZoneInfo(os.environ.get("SUMMARY_TZ", "Europe/Moscow"))
        stamp = datetime.fromtimestamp(epoch, tz).strftime("%d.%m %H:%M")
        lines.append(f"🎬 Отсчёт с {stamp} МСК — ставки до отсечки не считаем")
    lines += [f"🗓 {dd}.{mm} · закрыто прогнозов: *{day['cards']}*", ""]
    lines += block(day)

    by = day.get("by_sport") or {}
    parts = []
    for key, sp in by.items():
        if not sp.get("cards"):
            continue
        r = (sp["returned"] - sp["staked"]) / sp["staked"] * 100.0 if sp["staked"] else 0.0
        mark = "🟢" if r >= 0 else "🔴"
        parts.append(f"{SPORT_RU.get(key, key)}: {sp['won']}/{sp['cards']} · "
                     f"{mark} {r:+.0f}%")
    if parts:
        lines += ["", "🧩 *По видам спорта*"] + [f"├ {p}" if i < len(parts) - 1 else f"└ {p}"
                                                for i, p in enumerate(parts)]

    bg = day.get("by_grade") or {}
    grades = [("A", "🟢 A — берём"), ("B", "🟡 B — рабочие"), ("C", "🔴 C — пропуск")]
    gparts = []
    for key, label in grades:
        gsp = bg.get(key)
        if not gsp or not gsp.get("cards"):
            continue
        share = gsp["won"] / gsp["cards"] * 100.0
        r = (gsp["returned"] - gsp["staked"]) / gsp["staked"] * 100.0 if gsp["staked"] else 0.0
        gparts.append(f"{label}: {gsp['won']}/{gsp['cards']} · {share:.0f}% · ROI {r:+.0f}%")
    if gparts:
        lines += ["", "🎚 *По отбору*"] + [f"├ {p}" if i < len(gparts) - 1 else f"└ {p}"
                                          for i, p in enumerate(gparts)]

    # калибровка: заявленная вероятность против фактической проходимости
    bp = day.get("by_p") or {}
    cal = []
    for key in ("до 0.50", "0.50-0.55", "0.55-0.60", "0.60-0.65", "0.65+"):
        b = bp.get(key)
        if not b or not b.get("cards"):
            continue
        claim = b["p_sum"] / b["cards"] * 100.0
        fact = b["won"] / b["cards"] * 100.0
        delta = fact - claim
        mark = "🟢" if delta >= -1.5 else ("🟡" if delta >= -5 else "🔴")
        cal.append(f"{key}: заявляли {claim:.0f}% → зашло {fact:.0f}% {mark} "
                   f"({b['won']}/{b['cards']})")
    # зрелость выборки: сколько шума и сколько карточек нужно для уверенного вывода
    noise = ""
    n_day = day.get("cards") or 0
    if n_day >= 20:
        p_hat = day["won"] / max(1, day["won"] + day["lost"])
        odds = day["odds_sum"] / max(1, n_day)
        win = odds - 1.0
        mean = p_hat * win - (1.0 - p_hat)
        var = p_hat * win ** 2 + (1.0 - p_hat) - mean ** 2
        sd = var ** 0.5 if var > 0 else 0.0
        se = sd / (n_day ** 0.5)
        if mean > 0 and sd > 0:
            need_n = (2.0 * sd / mean) ** 2
            noise = (f"шум ±{se * 100:.0f} п.п. · для 2σ нужно ~{need_n:.0f} карточек "
                     f"(есть {n_day})")
        else:
            noise = f"шум ±{se * 100:.0f} п.п. · средний перевес пока не отличим от нуля"
    if cal:
        tail = [f"├ {c}" for c in cal] + ([f"└ {noise}"] if noise else [])
        if not noise:
            tail = [f"├ {c}" if i < len(cal) - 1 else f"└ {c}" for i, c in enumerate(cal)]
        lines += ["", "🧪 *Калибровка модели*"] + tail

    # рынки: где реально зарабатываем, а где течёт
    bm = day.get("by_market") or {}
    MARKET_RU = {"basketball:total_over": "🏀 тотал больше", "basketball:total_under": "🏀 тотал меньше",
                 "basketball:home_more": "🏀 хозяева больше", "basketball:away_more": "🏀 гости больше",
                 "basketball:it_home_over": "🏀 ИТБ хозяев", "basketball:it_away_over": "🏀 ИТБ гостей",
                 "soccer:total_over": "⚽ тотал больше", "soccer:total_under": "⚽ тотал меньше",
                 "soccer:goal_in_period": "⚽ гол в отрезке", "soccer:home_more": "⚽ хозяева больше",
                 "soccer:away_more": "⚽ гости больше", "soccer:it_home_over": "⚽ ИТБ хозяев",
                 "soccer:it_away_over": "⚽ ИТБ гостей", "soccer:both_min": "⚽ обе забьют+",
                 "hockey:total_over": "🏒 тотал больше", "hockey:total_under": "🏒 тотал меньше",
                 "hockey:goal_in_period": "🏒 гол в периоде", "hockey:btts": "🏒 обе забросят",
                 "hockey:both_over": "🏒 обе больше линии",
                 "corners:total_over": "🚩 угловые больше", "tennis:total_over": "🎾 геймы больше"}
    rows = []
    for key, m in sorted(bm.items(), key=lambda kv: -kv[1].get("cards", 0))[:5]:
        if not m.get("staked"):
            continue
        r = (m["returned"] - m["staked"]) / m["staked"] * 100.0
        mark = "🟢" if r >= 0 else "🔴"
        rows.append(f"{MARKET_RU.get(key, key)}: {m['won']}/{m['cards']} · {mark} {r:+.0f}%")
    if rows:
        lines += ["", "🧩 *Рынки за день*"] + [f"├ {r}" if i < len(rows) - 1 else f"└ {r}"
                                               for i, r in enumerate(rows)]

    # отдельно — как работает отбор после апгрейда (старые карточки не в счёт)
    if qepoch:
        fresh = [r for r in results if float(r.get("ts") or 0.0) >= float(qepoch)]
        if len(fresh) >= 5:
            won = sum(1 for r in fresh if r.get("won"))
            staked = float(len(fresh))
            ret = sum(float(r.get("odds") or 0) for r in fresh if r.get("won"))
            mark = "🟢" if ret - staked >= 0 else "🔴"
            stamp = datetime.fromtimestamp(qepoch, ZoneInfo(os.environ.get("SUMMARY_TZ", "Europe/Moscow"))).strftime("%d.%m %H:%M")
            lines += ["", f"🚀 *После апгрейда* (с {stamp} МСК)",
                      f"└ {won}/{len(fresh)} · {won / len(fresh) * 100:.0f}% · "
                      f"{mark} ROI {(ret - staked) / staked * 100:+.0f}%"]

    # банк: от какой суммы считаем деньги. Ставка — фиксированная доля банка,
    # поэтому в отчёте видно и старт, и текущий размер (владелец: 100 000 ₽).
    try:
        import config as _cfg
        bank = float(getattr(_cfg, "BANK_RUB", 0) or 0)
        stake = float(getattr(_cfg, "STAKE_RUB", 0) or 0)
    except Exception:
        bank = stake = 0.0
    if bank > 0 and total.get("staked"):
        money = (float(total["returned"]) - float(total["staked"])) * stake
        mark = "🟢" if money >= 0 else "🔴"
        money_txt = f"{money:+,.0f}".replace(",", " ")
        lines += ["", "🏦 *Банк*",
                  f"└ старт {bank:,.0f} ₽ → сейчас {bank + money:,.0f} ₽ · {mark} {money_txt} ₽".replace(",", " "),
                  f"└ ставка {stake:,.0f} ₽ = {stake / bank * 100:.1f}% банка".replace(",", " ")]

    if total["cards"] > day["cards"]:
        lines += ["", "📚 *За всё время*"] + block(total)

    if mode == "pre":
        tail = ("Завтра снова прематч: футбол, хоккей, баскетбол — за несколько часов "
                "до матча, с проверкой цены по рынку. 18+ Играй ответственно.")
        price_note = ("кф — реальная цена рынка, если она есть, иначе расчётная "
                      "1/вероятность модели")
    else:
        tail = ("Завтра снова лайв: хоккей — по периодам, баскетбол — по четвертям, "
                "футбол — по таймам. Разбор карточки — в закреплённом посте. "
                "18+ Играй ответственно.")
        price_note = ("кф — реальная цена рынка, если она есть, иначе расчётная "
                      "1/вероятность модели")
    lines += ["", f"_Считаем по закрытым прогнозам: 1 единица на ставку, {price_note}. "
                   "ROI — прибыль на оборот, не гарантия._",
              "", tail]
    return "\n".join(lines)
