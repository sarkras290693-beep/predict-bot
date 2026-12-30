"""Самопроверка бота: ловит именно те поломки, из-за которых мы возвращались.

Проверки без сети:
1) встал скан (нет пульса) — это ошибка, а не «наблюдение»;
2) источник замолчал (0 матчей) — ошибка;
3) состояние не уезжает в репозиторий — ошибка (карточки останутся без итога);
4) карточка без итога дольше 5 часов — замечание;
5) дубль ставки по одному отрезку — ошибка;
6) текст сообщения владельцу содержит проблему и цифры;
7) пульс не спамит: второе сообщение раньше 45 минут не уходит.
"""
from __future__ import annotations

import asyncio
import json
import os
import pathlib
import sys
import tempfile
import time

sys.path.insert(0, "/home/user/predict_bot")
os.environ.setdefault("STATE_LOCAL_ONLY", "1")

import config                                             # noqa: E402

config.DATA_DIR = pathlib.Path(tempfile.mkdtemp())
import health                                             # noqa: E402

fails: list[str] = []


def ok(cond: bool, text: str) -> None:
    print(("  ✔ " if cond else "  ✘ ") + text)
    if not cond:
        fails.append(text)


class FakeGame:
    def __init__(self, state="live", source="espn"):
        self.state = state
        self.source = source


class FakeState:
    def __init__(self, matches=7, live=2, cards=None, results=None, scan_age=5.0):
        self.last_games = [FakeGame("live")] * live + [FakeGame("pre")] * max(0, matches - live)
        self.cards = cards or {}
        self.stats = {"results": results or []}
        self.last_scan = time.time() - scan_age


def card(market="total_over", line="4.5", period="2", ts=None, game="g1"):
    return {"meta": {"game_id": game, "market": market, "line": line, "period": period},
            "ts": ts if ts is not None else time.time() - 600, "texts": {}}


def codes(facts) -> set[str]:
    return {p["code"] for p in facts["problems"]}


print("здоровый бот")
(config.DATA_DIR / ".state_ok").write_text(str(int(time.time())), encoding="utf-8")
res = [{"ts": time.time() - 100, "sport": "hockey"}]
facts = health.beat(FakeState(cards={"k1": card()}, results=res))
ok(not facts["problems"], f"проблем нет: {facts['problems']}")
ok(facts["matches"] == 7 and facts["live"] == 2, "цифры в пульсе совпадают")

print("встал скан")
facts = health.beat(FakeState(cards={"k1": card()}, results=res, scan_age=3600))
ok("stall" in codes(facts), "нет сканов час — ошибка «бот встал»")

print("источники замолчали")
facts = health.beat(FakeState(matches=0, live=0, cards={}, results=res))
ok("no_games" in codes(facts), "0 матчей в афише — ошибка")

print("состояние не уезжает")
(config.DATA_DIR / ".state_ok").write_text(str(int(time.time()) - 3600), encoding="utf-8")
facts = health.beat(FakeState(cards={"k1": card()}, results=res))
ok("state" in codes(facts), "сохранения нет час — ошибка «состояние не уезжает»")
(config.DATA_DIR / ".state_ok").write_text(str(int(time.time())), encoding="utf-8")

print("карточка без итога")
old = card(ts=time.time() - 6 * 3600)
facts = health.beat(FakeState(cards={"k1": old}, results=res))
ok("stuck" in codes(facts), "карточка висит 6 часов — замечание")

print("дубль по одному отрезку")
dup = {"a": card(), "b": card()}
facts = health.beat(FakeState(cards=dup, results=res))
ok("dupes" in codes(facts), "две записи одной ставки — ошибка")

print("текст для владельца")
facts = health.beat(FakeState(cards={}, results=res, scan_age=3600))
text = health.report_text(facts)
ok("Самопроверка" in text and "встал" in text, "в сообщении есть шапка и проблема")
ok("матчей" in text and "итогов" in text, "в сообщении есть цифры состояния")


print("не спамит")


class FakeBot:
    def __init__(self):
        self.sent: list[str] = []

    async def send_message(self, chat_id=None, text="", disable_notification=True, **kw):
        self.sent.append(text)


class FakeApp:
    def __init__(self):
        self.bot = FakeBot()


async def spam_check():
    config.OWNER_CHAT_ID = 1
    app = FakeApp()
    st = FakeState(cards={}, results=res, scan_age=3600)
    health._save({})                       # чистый пульс
    await health.beat_and_report(app, st)
    await health.beat_and_report(app, st)  # сразу повторно — должно молчать
    return len(app.bot.sent)


n = asyncio.run(spam_check())
ok(n == 1, f"за две проверки подряд отправлено одно сообщение (отправлено {n})")

print()
if fails:
    print("ПРОБЛЕМЫ:")
    for f in fails:
        print("  -", f)
    sys.exit(1)
print("ПРОБЛЕМ НЕТ")
