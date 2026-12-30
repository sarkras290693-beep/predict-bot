"""Журнал «почему молчали» + команда /why.

Раньше причины пропусков жили только в boot.log, который обрезается до 40 строк,
и на вопрос «а почему по этому матчу ничего не вышло» ответить было нечем.
Теперь последние 300 причин лежат в data/skips.json, а /why их показывает.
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


print("журнал пропусков")
bot._SKIPS_BUF = None
bot._SKIPS_SAVED = 0.0
bot._log_skip("g1:h2", "оценка C · наблюдение — не публикуем")
ok(bot._SKIPS_FILE.exists(), "файл data/skips.json создаётся")
rows = bot._skips_load()
ok(len(rows) == 1 and rows[0]["key"] == "g1:h2", "запись сохранилась с ключом отрезка")

bot._SKIPS_SAVED = 0.0
bot._log_skip("g2:h1", "нечего ставить (нет рынка в диапазоне)")
bot._SKIPS_BUF = None                     # как будто бот перезапустили
rows = bot._skips_load()
ok(len(rows) == 2, f"после перезапуска причины на месте ({len(rows)})")
ok(any("нет рынка" in r["msg"] for r in rows), "текст причины не потерялся")

print("журнал не растёт бесконечно")
bot._SKIPS_BUF = []
for i in range(320):
    bot._SKIPS_SAVED = 0.0
    bot._log_skip(f"g{i}", f"причина {i}")
rows = bot._skips_load()
ok(len(rows) == 300, f"хранится не больше 300 причин ({len(rows)})")
ok(rows[-1]["key"] == "g319", "остаются самые свежие")

print("команда /why")


class FakeMsg:
    def __init__(self):
        self.text = ""

    async def reply_text(self, text, **kw):
        self.text = text


async def run_cmd():
    config.OWNER_CHAT_ID = 42
    msg = FakeMsg()
    upd = types.SimpleNamespace(effective_chat=types.SimpleNamespace(id=42), message=msg)
    await bot.cmd_why(upd, None)
    return msg.text


text = asyncio.run(run_cmd())
ok("Почему молчали" in text, "заголовок есть")
ok("причина 319" in text, "свежая причина попала в ответ")


async def foreign():
    config.OWNER_CHAT_ID = 42
    msg = FakeMsg()
    upd = types.SimpleNamespace(effective_chat=types.SimpleNamespace(id=777), message=msg)
    await bot.cmd_why(upd, None)
    return msg.text


ok("владельца" in asyncio.run(foreign()).lower(), "чужому не показывает журнал")

print()
if fails:
    print("ПРОБЛЕМЫ:")
    for f in fails:
        print("  -", f)
    sys.exit(1)
print("ПРОБЛЕМ НЕТ")
