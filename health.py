"""Самопроверка бота — чтобы не узнавать о поломке от владельца.

Почти каждое «а почему опять не работает» начиналось одинаково: бот молча
перестал делать работу (встал скан, перестало уезжать состояние, источник
замолчал), а замечали это через час-два по пустому каналу. Здесь бот сам
каждый скан снимает «показатели здоровья» в data/health.json и, если что-то
не так, пишет владельцу в личку.

Наружу (в GitHub Actions) это использует watchdog.py: он видит свежесть
health.json и, если бот встал, поднимает новый прогон.
"""
from __future__ import annotations

import datetime
import json
import time
from typing import Any, Optional

import config

HEALTH_FILE = config.DATA_DIR / "health.json"

STALL_SECONDS = 900           # 15 минут без сканов — уже тревога
STATE_AGE_LIMIT = 1800        # состояние не уезжает в репозиторий 30 минут
CARD_STUCK_SECONDS = 5 * 3600  # карточка без итога через 5 часов после выхода
ALERT_EVERY = 2700            # владельцу не чаще раза в 45 минут
OK_REPORT_HOUR = 10           # раз в сутки «всё в порядке» в 10:00 МСК
MSK = datetime.timezone(datetime.timedelta(hours=3))


def _msk(ts: Optional[float] = None) -> str:
    return datetime.datetime.fromtimestamp(ts or time.time(), MSK).strftime("%d.%m %H:%M")


def _load() -> dict:
    try:
        return json.loads(HEALTH_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save(data: dict) -> None:
    try:
        HEALTH_FILE.parent.mkdir(parents=True, exist_ok=True)
        HEALTH_FILE.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _state_ok_age() -> Optional[float]:
    """Сколько секунд назад состояние последний раз уехало в репозиторий."""
    try:
        p = config.DATA_DIR / ".state_ok"
        return max(0.0, time.time() - float(p.read_text(encoding="utf-8").strip()))
    except Exception:
        return None


def _results_fresh(results: list) -> int:
    """Сколько итогов добавлено за последние сутки."""
    cut = time.time() - 86400
    n = 0
    for r in results or []:
        try:
            if float((r or {}).get("ts") or 0) >= cut:
                n += 1
        except Exception:
            continue
    return n


def _stuck_cards(cards: dict, now: float) -> list[str]:
    """Карточки, которые давно вышли, а итога так и нет."""
    out: list[str] = []
    for key, c in (cards or {}).items():
        meta = (c or {}).get("meta") or {}
        ts = float((c or {}).get("ts") or 0)
        if not ts or meta.get("prematch"):
            continue                       # прематч закрывается по матчу, не по отрезку
        if now - ts > CARD_STUCK_SECONDS:
            out.append(str(key))
    return out


def _dupes(cards: dict) -> list[str]:
    """Одна и та же ставка по одному отрезку двумя записями — такого быть не должно."""
    seen: dict[tuple, int] = {}
    for key, c in (cards or {}).items():
        meta = (c or {}).get("meta") or {}
        sig = (str(meta.get("game_id") or ""), str(meta.get("market") or ""),
               str(meta.get("line") or ""), str(meta.get("period") or ""),
               bool(meta.get("prematch")))
        seen[sig] = seen.get(sig, 0) + 1
    return [f"{g} {m} {ln} (период {p})" for (g, m, ln, p, _pre), n in seen.items() if n > 1]


def collect(state) -> dict:
    """Показатели здоровья на текущий момент."""
    now = time.time()
    results = list((getattr(state, "stats", {}) or {}).get("results") or [])
    cards = dict(getattr(state, "cards", {}) or {})
    games = list(getattr(state, "last_games", []) or [])
    return {
        "ts": now,
        "last_scan": float(getattr(state, "last_scan", 0) or 0),
        "scan_age": now - float(getattr(state, "last_scan", 0) or 0),
        "matches": len(games),
        "live": sum(1 for g in games if getattr(g, "state", "") == "live"),
        "khl": sum(1 for g in games if getattr(g, "source", "") == "khl"),
        "cards_open": len(cards),
        "results": len(results),
        "results_24h": _results_fresh(results),
        "state_ok_age": _state_ok_age(),
        "stuck": _stuck_cards(cards, now),
        "dupes": _dupes(cards),
    }


def problems(facts: dict) -> list[dict]:
    """Список проблем: level=error — бот не делает работу, warn — делает хуже обычного."""
    out: list[dict] = []

    def add(level: str, code: str, text: str) -> None:
        out.append({"level": level, "code": code, "text": text})

    if float(facts.get("scan_age") or 0) > STALL_SECONDS:
        add("error", "stall", f"сканов нет {facts['scan_age'] / 60:.0f} мин — бот встал")
    if int(facts.get("matches") or 0) == 0:
        add("error", "no_games", "источники не отдают матчи (0 матчей в афише)")
    age = facts.get("state_ok_age")
    if age is not None and float(age) > STATE_AGE_LIMIT:
        add("error", "state", f"состояние не уезжает в репозиторий {float(age) / 60:.0f} мин"
                              " — карточки могут остаться без итога")
    if facts.get("stuck"):
        n = len(facts["stuck"])
        add("warn", "stuck", f"{n} карточек без итога дольше {CARD_STUCK_SECONDS // 3600} ч")
    if facts.get("dupes"):
        add("error", "dupes", f"дубли ставок по одному отрезку: {', '.join(facts['dupes'][:3])}")
    if int(facts.get("results") or 0) > 0 and int(facts.get("results_24h") or 0) == 0:
        add("warn", "frozen_stats", "за сутки не закрылось ни одной карточки — статистика стоит")
    return out


def beat(state) -> dict:
    """Снять показатели и сохранить. Возвращает записанное (с проблемами и историей)."""
    facts = collect(state)
    prev = _load()
    facts["problems"] = problems(facts)
    # с какого времени «всё хорошо» / как долго длится текущая проблема
    if facts["problems"]:
        facts["since_ok"] = None
        facts["issue_since"] = (prev.get("issue_since")
                                if prev.get("issue_since") and prev.get("problems") else facts["ts"])
    else:
        facts["during_up"] = prev.get("during_up") or 0
        facts["since_ok"] = (prev.get("since_ok") if prev.get("since_ok") else facts["ts"])
        facts["issue_since"] = None
        facts["during_up"] = max(facts["during_up"], facts["ts"] - facts["since_ok"])
    facts["last_alert_ts"] = prev.get("last_alert_ts") or 0
    facts["last_ok_ts"] = prev.get("last_ok_ts") or 0
    _save(facts)
    return facts


def _human(seconds: float) -> str:
    seconds = max(0, int(seconds))
    d, rem = divmod(seconds, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    if d:
        return f"{d} д {h} ч"
    if h:
        return f"{h} ч {m} мин"
    return f"{m} мин"


def report_text(facts: dict) -> str:
    """Короткое сообщение владельцу: что не так и что с остальным."""
    probs = facts.get("problems") or []
    head = f"🩺 Самопроверка · {_msk(facts.get('ts'))} МСК"
    lines = [head]
    for p in probs:
        mark = "⛔" if p["level"] == "error" else "⚠️"
        lines.append(f"{mark} {p['text']}")
    if probs and facts.get("issue_since"):
        lines.append(f"длится {_human(facts['ts'] - float(facts['issue_since']))}")
    total = (f"матчей {facts.get('matches', 0)}, живых {facts.get('live', 0)}, "
             f"открытых карточек {facts.get('cards_open', 0)}, "
             f"итогов {facts.get('results', 0)} (+{facts.get('results_24h', 0)} за сутки)")
    if probs:
        lines.append("")
        lines.append(f"остальное: {total}")
    else:
        up = facts.get("during_up") or 0
        lines.append(f"✅ сбоев нет уже {_human(up)}" if up > 3600 else "✅ сбоев нет")
        lines.append(total)
    return "\n".join(lines)


async def beat_and_report(app, state) -> None:
    """Вызывать в конце каждого скана: снять показатели и, если надо, написать владельцу."""
    facts = beat(state)
    owner = int(getattr(config, "OWNER_CHAT_ID", 0) or 0)
    if not owner:
        return
    now = facts["ts"]
    probs = facts.get("problems") or []
    alert = float(facts.get("last_alert_ts") or 0)
    last_ok = float(facts.get("last_ok_ts") or 0)

    send = False
    silent = True
    if probs and (now - alert > ALERT_EVERY):
        send, silent = True, not any(p["level"] == "error" for p in probs)
    elif not probs:
        hour = datetime.datetime.fromtimestamp(now, MSK).hour
        if hour == OK_REPORT_HOUR and now - last_ok > 20 * 3600:
            send, silent = True, True
    if not send:
        return
    try:
        await app.bot.send_message(chat_id=owner, text=report_text(facts),
                                   disable_notification=silent)
        facts["last_alert_ts" if probs else "last_ok_ts"] = now
        _save(facts)
    except Exception:
        pass
