#!/usr/bin/env python3
"""Внешний сторож бота (запускается отдельным workflow раз в 10 минут).

Бот пишет «пульс» в data/health.json. Сторож смотрит: если пульс старый, значит
бот встал (упал, прогон висит, GitHub не поднял следующий) — сторож снимает
зависший прогон, запускает новый и пишет владельцу в личку. Заодно пересылает
владельцу проблемы, которые нашла сама самопроверка бота.

Ничего не публикует в каналы и не трогает состояние бота.
"""
from __future__ import annotations

import datetime
import json
import os
import sys
import time
import urllib.error
import urllib.request

REPO = os.environ.get("GITHUB_REPOSITORY", "")
TOKEN = os.environ.get("GITHUB_TOKEN", "")
TG_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
OWNER = int(os.environ.get("OWNER_CHAT_ID", "7535779326") or 0)
WORKFLOW = os.environ.get("BOT_WORKFLOW", "bot.yml")
STALE_SECONDS = int(os.environ.get("WATCHDOG_STALE_SECONDS", "900"))     # 15 минут
ALERT_EVERY = int(os.environ.get("WATCHDOG_ALERT_EVERY", "3600"))        # не чаще раза в час
API = "https://api.github.com"
MSK = datetime.timezone(datetime.timedelta(hours=3))


def log(msg: str) -> None:
    print(f"[watchdog] {msg}", flush=True)


def api(path: str, method: str = "GET", body: dict | None = None) -> dict | list | None:
    url = path if path.startswith("http") else API + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Authorization": f"token {TOKEN}",
                                          "Accept": "application/vnd.github+json",
                                          "Content-Type": "application/json",
                                          "User-Agent": "predict-bot-watchdog"})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            raw = r.read().decode("utf-8", "replace")
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as e:
        log(f"{method} {path} -> {e.code} {e.read().decode('utf-8', 'replace')[:200]}")
        return None
    except Exception as e:
        log(f"{method} {path} -> {e}")
        return None


def read_health() -> dict:
    got = api(f"/repos/{REPO}/contents/data/health.json?ref=main")
    if not isinstance(got, dict) or "content" not in got:
        return {}
    try:
        import base64
        return json.loads(base64.b64decode(got["content"]).decode("utf-8", "replace"))
    except Exception:
        return {}


def read_notes() -> tuple[dict, str]:
    got = api(f"/repos/{REPO}/contents/data/watchdog.json?ref=main")
    if not isinstance(got, dict) or "content" not in got:
        return {}, ""
    try:
        import base64
        return json.loads(base64.b64decode(got["content"]).decode("utf-8", "replace")), str(got.get("sha") or "")
    except Exception:
        return {}, ""


def write_notes(data: dict, sha: str) -> None:
    import base64
    body = {"message": "watchdog: отметка", "branch": "main",
            "content": base64.b64encode(json.dumps(data, ensure_ascii=False).encode()).decode()}
    if sha:
        body["sha"] = sha
    api(f"/repos/{REPO}/contents/data/watchdog.json", "PUT", body)


def telegram(text: str) -> bool:
    if not TG_TOKEN or not OWNER:
        log("нет токена/получателя — сообщение не отправить")
        return False
    body = {"chat_id": OWNER, "text": text[:4000], "disable_notification": False}
    req = urllib.request.Request(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
                                 data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return 200 <= r.status < 300
    except Exception as e:
        log(f"telegram: {e}")
        return False


def active_runs() -> list[dict]:
    got = api(f"/repos/{REPO}/actions/workflows/{WORKFLOW}/runs?per_page=10")
    runs = (got or {}).get("workflow_runs") or [] if isinstance(got, dict) else []
    return [r for r in runs if r.get("status") in ("in_progress", "queued")]


def restart() -> str:
    """Снять зависшие прогоны и запустить новый. Возвращает отчёт для владельца."""
    notes = []
    for r in active_runs():
        started = r.get("run_started_at") or ""
        api(f"/repos/{REPO}/actions/runs/{r['id']}/cancel", "POST")
        notes.append(f"снял прогон {r['id']} (с {started})")
    # дать GitHub освободить concurrency и запустить заново
    time.sleep(20)
    res = api(f"/repos/{REPO}/actions/workflows/{WORKFLOW}/dispatches", "POST", {"ref": "main"})
    notes.append("запустил новый прогон" if res is not None else "не смог запустить прогон")
    return "; ".join(notes)


def main() -> int:
    if not REPO or not TOKEN:
        log("нет GITHUB_REPOSITORY/TOKEN — работать не могу")
        return 0

    facts = read_health()
    now = time.time()
    beat_ts = float(facts.get("ts") or 0)
    age = now - beat_ts if beat_ts else None
    probs = facts.get("problems") or []
    errors = [p for p in probs if p.get("level") == "error"]
    notes, sha = read_notes()
    last_alert = float(notes.get("last_alert_ts") or 0)

    log(f"пульс: {('нет' if age is None else f'{age / 60:.1f} мин назад')}, "
        f"проблем: {len(probs)} (ошибок {len(errors)})")

    lines: list[str] = []
    if age is None or age > STALE_SECONDS:
        what = "пульса нет вовсе" if age is None else f"бот молчит {age / 60:.0f} мин"
        lines.append(f"⛔ {what}")
        lines.append(restart())
    elif errors:
        lines.append("⛔ самопроверка бота нашла ошибки:")
        lines += [f"• {p.get('text')}" for p in errors[:5]]
    elif probs:
        lines.append("⚠️ замечания самопроверки:")
        lines += [f"• {p.get('text')}" for p in probs[:5]]

    if not lines:
        log("всё в порядке")
        notes.update({"last_check_ts": now, "state": "ok"})
        write_notes(notes, sha)
        return 0

    if now - last_alert < ALERT_EVERY:
        log("тревога недавно уже была — не спамлю")
        notes.update({"last_check_ts": now, "state": "suppressed"})
        write_notes(notes, sha)
        return 0

    stamp = datetime.datetime.fromtimestamp(now, MSK).strftime("%d.%m %H:%M")
    text = "\n".join([f"🚑 Сторож · {stamp} МСК", *lines])
    if telegram(text):
        notes["last_alert_ts"] = now
    notes.update({"last_check_ts": now, "state": "alerted"})
    write_notes(notes, sha)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:                      # сторож не должен падать сам
        log(f"сбой сторожа: {e}")
        sys.exit(0)
