"""«Что пора отключать» — инструмент, который ищет просевшие рынки.

Так был найден баскетбольный «тотал меньше» (43.5% против модели 55.7%).
Проверяем на синтетике: рынок с просадкой попадает в «отключать», рынок с
плюсом — в «оставляем», а при малом числе карточек вывод не делается вовсе.
"""
from __future__ import annotations

import asyncio
import os
import pathlib
import sys
import tempfile
import types

sys.path.insert(0, "/home/user/predict_bot")
os.environ.setdefault("STATE_LOCAL_ONLY", "1")

import config                                             # noqa: E402

config.DATA_DIR = pathlib.Path(tempfile.mkdtemp())
import bot                                                # noqa: E402

fails: list[str] = []


def ok(cond: bool, text: str) -> None:
    print(("  ✔ " if cond else "  ✘ ") + text)
    if not cond:
        fails.append(text)


def rows(sport, market, n, p, won_share):
    out = []
    won = int(round(n * won_share))
    for i in range(n):
        out.append({"sport": sport, "market": market, "p": p,
                    "won": i < won, "push": False, "ts": 1.0})
    return out


results = []
results += rows("basketball", "total_under", 60, 0.556, 0.435)     # просел
results += rows("basketball", "total_over", 60, 0.55, 0.58)        # нормально
results += rows("hockey", "goal_in_period", 30, 0.60, 0.77)        # хорошо
results += rows("soccer", "total_under", 8, 0.55, 0.10)            # мало данных


class State:
    def __init__(self, res):
        self.stats = {"results": res}
        self.cards = {}


data = bot._ban_candidates(State(results))
bad = {(r["sport"], r["market"]) for r in data["bad"]}
good = {(r["sport"], r["market"]) for r in data["good"]}

print("что отключать")
ok(("basketball", "total_under") in bad, "просевший рынок попал в «отключать»")
ok(("basketball", "total_over") not in bad, "нормальный рынок не тронут")
ok(("soccer", "total_under") not in bad and ("soccer", "total_under") not in good,
   "при 8 карточках вывода не делаем — мало данных")
print("что оставляем")
ok(("hockey", "goal_in_period") in good, "сильный рынок в «оставляем»")
ok(data["bad"][0]["diff"] < -0.05, "разница посчитана верно")

print("команда /ban")


class Msg:
    def __init__(self):
        self.text = ""

    async def reply_text(self, text, **kw):
        self.text = text


async def run():
    config.OWNER_CHAT_ID = 42
    msg = Msg()
    upd = types.SimpleNamespace(effective_chat=types.SimpleNamespace(id=42), message=msg)
    ctx = types.SimpleNamespace(application=types.SimpleNamespace(bot_data={"state": State(results)}))
    await bot.cmd_ban(upd, ctx)
    return msg.text


text = asyncio.run(run())
ok("Что пора отключать" in text, "заголовок есть")
ok("total_under" in text and "факт 43" in text and "п.п." in text,
   "цифры по просевшему рынку в ответе")

print()
if fails:
    print("ПРОБЛЕМЫ:")
    for f in fails:
        print("  -", f)
    sys.exit(1)
print("ПРОБЛЕМ НЕТ")
