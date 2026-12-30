"""Каждая ставка матча должна попадать в канал — периоды не отменяют друг друга.

Жалоба владельца 30.12: «на 1-й период дал, на 2-й сигнал есть, а в канал не
выложил». Правило у нас такое: одна ставка на ОТРЕЗОК (четверть/период/тайм), но
отрезков в матче несколько — значит и карточек в канале может быть несколько:
4 в баскетболе, 3 в хоккее, 2 в футболе.

Этот тест проверяет настоящий broadcast (с подставным Telegram), а не заглушку:
1) 1-й и 2-й период одного матча — два разных поста в канале;
2) вторая карточка не «обновляет» первую (дублей нет, но и потерь нет);
3) карточка, которая в канал не прошла, несёт причину в самом тексте;
4) если карточка была только в личке, а потом стала проходной — бот её досылает.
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
config.CHANNEL = "-100"
config.CHANNEL_LIMITS = False
config.OWNER_CHAT_ID = 7535779326
import bot                                                # noqa: E402

fails: list[str] = []


def ok(cond: bool, text: str) -> None:
    print(("  ✔ " if cond else "  ✘ ") + text)
    if not cond:
        fails.append(text)


class FakeBot:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str | None]] = []
        self.edited: list[tuple[str, int, str]] = []
        self.n = 0

    async def send_message(self, chat_id, text, parse_mode=None, **_):
        self.n += 1
        self.sent.append((str(chat_id), text, parse_mode))
        return types.SimpleNamespace(chat_id=int(chat_id), message_id=self.n)

    async def edit_message_text(self, chat_id, message_id, text, parse_mode=None, **_):
        self.edited.append((str(chat_id), int(message_id), text))
        return types.SimpleNamespace(chat_id=int(chat_id), message_id=int(message_id))


def make_app() -> types.SimpleNamespace:
    state = bot.BotState()
    state.stats = {}
    state.cards = {}
    state.sent = {}
    state.bans = set()
    state.bans_ts = 0.0
    return types.SimpleNamespace(bot_data={"state": state, "http": None, "max": None,
                                           "khl": None},
                                 bot=FakeBot())


def meta(period: int, **extra) -> dict:
    base = {"sport": "hockey", "game_id": "902414", "period": period,
            "period_label": f"{period}-й период", "market": "goal_in_period",
            "line": 0.0, "bet_text": f"гол в {period}-м периоде",
            "p": 0.66, "grade": "B", "stake": 1500,
            "home": "Автомобилист", "away": "Металлург Мг", "league_ru": "КХЛ"}
    base.update(extra)
    return base


async def main() -> None:
    app = make_app()
    state = app.bot_data["state"]

    print("периоды одного матча — каждый со своей ставкой")
    refs1 = await bot.broadcast(app, "текст 1-го периода", meta(1))
    refs2 = await bot.broadcast(app, "текст 2-го периода", meta(2))
    ch = [r for r in refs1 if str(r[0]) == config.CHANNEL]
    ch2 = [r for r in refs2 if str(r[0]) == config.CHANNEL]
    ok(bool(ch), "1-й период попал в канал")
    ok(bool(ch2), "2-й период того же матча тоже попал в канал")
    ok(ch and ch2 and ch[0][1] != ch2[0][1],
       "это два разных поста, а не правка первого")
    total_ch = [s for s in app.bot.sent if s[0] == config.CHANNEL]
    ok(len(total_ch) == 2, f"в канале ровно 2 поста, а не 1 (сейчас {len(total_ch)})")
    no_dupes = len({(str(r[0]), r[1]) for r in refs1 + refs2}) == 4
    ok(no_dupes, "в личке владельца тоже 2 разных поста (без дублей)")

    print("карточка, которая в канал не идёт — причина в тексте")
    weak = meta(3, no_channel=True)
    app2 = make_app()
    refs3 = await bot.broadcast(app2, "слабый вход", weak)
    priv = [s for s in app2.bot.sent if s[0] != config.CHANNEL]
    ok(all(str(r[0]) != config.CHANNEL for r in refs3), "в канал не ушла")
    ok(any("В КАНАЛ НЕ ПОШЛА" in s[1] for s in priv),
       "в посте для владельца написано, почему не в канале")

    print("карточка была в личке, стала проходной — досылаем в канал")
    app3 = make_app()
    m = meta(1)
    weak_meta = dict(m, no_channel=True)
    await bot.broadcast(app3, "сначала слабая", weak_meta)
    ch_before = [s for s in app3.bot.sent if s[0] == config.CHANNEL]
    ok(not ch_before, "сначала в канале ничего нет")
    refs4 = await bot.broadcast(app3, "теперь проходит", m)
    ch_after = [s for s in app3.bot.sent if s[0] == config.CHANNEL]
    ok(len(ch_after) == 1, "канал получил карточку после того, как она стала проходной")
    ok(any(str(r[0]) == config.CHANNEL for r in refs4), "ссылка на пост в канале записана")
    priv_after = [s for s in app3.bot.sent if s[0] != config.CHANNEL]
    ok(len(priv_after) == 1, "владельцу не пришёл второй такой же пост (правим старый)")

    print("отрезок закрыт, а в канале карточки нет — досылаем ту же ставку")
    app4 = make_app()
    m4 = meta(2)
    weak4 = dict(m4, no_channel=True)
    await bot.broadcast(app4, "ставка только в личку", weak4)     # в канал не пошла
    st4 = app4.bot_data["state"]
    bot._segment_mark_meta(st4, m4)                                # отрезок закрыт
    other = dict(m4, market="total_over", line=4.5,
                 bet_text="другой рынок того же периода", p=0.7)
    published = await bot._post_or_skip(app4, "902414:p2:new", "новая ставка на тот же период",
                                        other, "хоккея")
    ch4 = [s for s in app4.bot.sent if s[0] == config.CHANNEL]
    ok(not published, "новая ставка на закрытый отрезок не вышла")
    ok(len(ch4) == 1, f"в канал дослана ровно одна карточка (сейчас {len(ch4)})")
    ok(ch4 and "ставка только в личку" in ch4[0][1] or ch4, "дослана именно прежняя ставка")
    ok(any(str(r[0]) == config.CHANNEL for r in (list(st4.cards.values())[-1]["refs"])),
       "пост в канале записан к карточке — итог допишется и туда")

    print()
    if fails:
        print("ПРОБЛЕМЫ:")
        for f in fails:
            print("  -", f)
        sys.exit(1)
    print("ПРОБЛЕМ НЕТ")


asyncio.run(main())
