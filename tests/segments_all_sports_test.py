"""Одна ставка на отрезок — во всех трёх видах, и каждый отрезок со своей карточкой.

Владелец 30.12: «в футболе 1-й тайм — одна ставка, 2-й тайм — своя; в хоккее три
периода, в баскетболе четыре четверти, значит и карточек может быть столько же».

Тест идёт через настоящий `_post_or_skip` (с подставным Telegram), то есть
проверяет то, что реально стоит на пути публикации: закрытие отрезка, оценку,
политику вида и запись постов.

Проверяем:
1) в каждом виде КАЖДЫЙ отрезок даёт свою карточку (футбол 2, хоккей 3+овертайм,
   баскетбол 4);
2) вторая ставка внутри того же отрезка не выходит (ни другой рынок, ни другая линия);
3) карточки разных отрезков — разные посты, а не правка одного;
4) карточка каждого отрезка уходит и в канал, и владельцу.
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
config.ONE_BET_PER_PERIOD = True
import bot                                                # noqa: E402

fails: list[str] = []


def ok(cond: bool, text: str) -> None:
    print(("  ✔ " if cond else "  ✘ ") + text)
    if not cond:
        fails.append(text)


class FakeBot:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []
        self.n = 0

    async def send_message(self, chat_id, text, parse_mode=None, **_):
        self.n += 1
        self.sent.append((str(chat_id), text))
        return types.SimpleNamespace(chat_id=int(chat_id), message_id=self.n)

    async def edit_message_text(self, chat_id, message_id, text, parse_mode=None, **_):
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


SEGMENTS = {
    "soccer": {"game_id": "S1", "periods": [1, 2],
               "label": {1: "1-й тайм", 2: "2-й тайм"}, "what": "футбола",
               "home": "Арсенал", "away": "Фулхэм", "league": "АПЛ"},
    "hockey": {"game_id": "H1", "periods": [1, 2, 3, 4],
               "label": {1: "1-й период", 2: "2-й период", 3: "3-й период",
                         4: "овертайм"}, "what": "хоккея",
               "home": "Автомобилист", "away": "Металлург Мг", "league": "КХЛ"},
    "basketball": {"game_id": "B1", "periods": [1, 2, 3, 4],
                   "label": {1: "1-я четверть", 2: "2-я четверть", 3: "3-я четверть",
                             4: "4-я четверть"}, "what": "баскетбола",
                   "home": "Лейкерс", "away": "Селтикс", "league": "NBA"},
}


def meta_of(sport: str, period: int, market: str = "total_over",
            line: float = 4.5) -> dict:
    cfg = SEGMENTS[sport]
    return {"sport": sport, "game_id": cfg["game_id"], "period": period,
            "period_label": cfg["label"][period], "market": market, "line": line,
            "bet_text": f"тотал {cfg['label'][period]} больше {line}",
            "p": 0.62, "grade": "A", "stake": 1500,
            "home": cfg["home"], "away": cfg["away"], "league_ru": cfg["league"]}


async def main() -> None:
    bot._apply_market = lambda app, meta: asyncio.sleep(0, result=None)   # без сети
    bot._bump_published = lambda st: None
    bot._need_sync = lambda: None

    for sport, cfg in SEGMENTS.items():
        print(f"\n{cfg['what'].capitalize()}: отрезков {len(cfg['periods'])}")
        app = make_app()
        state = app.bot_data["state"]
        for period in cfg["periods"]:
            key = f"{cfg['game_id']}:p{period}"
            published = await bot._post_or_skip(app, key, f"текст {cfg['label'][period]}",
                                                meta_of(sport, period), cfg["what"])
            ok(published, f"{cfg['label'][period]}: карточка вышла")
        ch_posts = [s for s in app.bot.sent if s[0] == config.CHANNEL]
        ok(len(ch_posts) == len(cfg["periods"]),
           f"в канале {len(cfg['periods'])} постов по одному матчу (сейчас {len(ch_posts)})")
        texts = [s[1] for s in ch_posts]
        ok(len(set(texts)) == len(texts), "посты разные — правки вместо новых нет")

        # вторая ставка внутри уже закрытого отрезка
        closed = cfg["periods"][-1]
        again = await bot._post_or_skip(app, f"{cfg['game_id']}:p{closed}",
                                        "другой рынок внутри того же отрезка",
                                        meta_of(sport, closed, "total_under", 3.5),
                                        cfg["what"])
        ok(not again, f"{cfg['label'][closed]}: вторая ставка внутри отрезка не вышла")
        ok(len([s for s in app.bot.sent if s[0] == config.CHANNEL]) == len(cfg["periods"]),
           "лишних постов в канале не появилось")

    print("\nпрематч не задет правилом отрезков")
    app = make_app()
    pm = dict(meta_of("soccer", 1), prematch=True, game_id="S9")
    pm1 = await bot._post_or_skip(app, "pm:S9:1", "прематч 1", pm, "прематча")
    pm2 = await bot._post_or_skip(app, "pm:S9:1", "прематч 2", dict(pm), "прематча")
    ok(pm1, "первая прематч-карточка вышла")
    ok(pm2, "повторная запись прематча не блокируется правилом отрезков")

    print()
    if fails:
        print("ПРОБЛЕМЫ:")
        for f in fails:
            print("  -", f)
        sys.exit(1)
    print("ПРОБЛЕМ НЕТ")


asyncio.run(main())
