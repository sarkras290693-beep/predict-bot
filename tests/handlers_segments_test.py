"""Обработчики лайва: по карточке на КАЖДЫЙ отрезок, а не одна на матч.

Проверяем сами обработчики (хоккей, баскетбол, футбол), а не только общий фильтр:
матч «идёт» через периоды, а мы смотрим, сколько карточек он выставил и в какие
посты они ушли. Подставлено только то, что требует сети (прогноз, сигналы, цена);
публикация — настоящая, через `_post_or_skip` и `broadcast`.

Ожидание: хоккей 3 периода → 3 карточки, баскетбол 4 четверти → 4, футбол 2 тайма
→ 2; повторный скан того же отрезка новых карточек не даёт.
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
from sources_espn import Game                             # noqa: E402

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


def channel_posts(app) -> list[str]:
    return [t for c, t in app.bot.sent if c == config.CHANNEL]


# --- заглушки сети -----------------------------------------------------------
async def no_ctx(app, g):
    return {}


async def fake_tilt(app, g, ctx):
    return types.SimpleNamespace(ok=True, k=1.15, note="броски в створ")


def fake_forecast(*_a, **_k):
    return types.SimpleNamespace(exp_goals=1.3, exp_remaining=1.1, exp_total=4.5,
                                 p_any=0.72, p_total=0.6, p_btts=0.5,
                                 p_goal_next_5=0.36, p_goal_next_10=0.6, scored=False,
                                 exp_num=4.5, sd=1.2, mean=4.5, exp=4.5)


def fake_text(*_a, **_k):
    meta = {"sport": "hockey", "game_id": "X", "period": 1, "period_label": "1-й период",
            "market": "total_over", "line": 4.5, "bet_text": "тотал больше 4.5",
            "p": 0.62, "grade": "A", "stake": 1500}
    return "карточка", meta


def fake_bias(*_a, **_k):
    return None


async def no_lines(*_a, **_k):
    return []


def prep_common() -> None:
    bot._apply_market = lambda app, meta: asyncio.sleep(0, result=None)
    bot._bump_published = lambda st: None
    bot._need_sync = lambda: None
    bot._match_ctx = no_ctx
    bot._tilt_for = fake_tilt
    bot._market_bias = fake_bias
    bot._market_line_list = no_lines


async def check_hockey() -> None:
    print("хоккей: три периода — три карточки")
    app = make_app()
    state = app.bot_data["state"]
    bot._hockey_period_scores = lambda a, g: asyncio.sleep(0, result={1: (0, 0), 2: (0, 0), 3: (0, 0)})
    bot._period_remaining_secs = lambda g: 600.0          # до конца периода далеко
    bot._period_elapsed = lambda g, p, pm, st: 5.0
    bot._hockey_forecast = lambda *a, **k: fake_forecast()

    def hockey_text(g, f, period, periods, tilt, mb, market_lines=None):
        meta = {"sport": "hockey", "game_id": "H1", "period": period,
                "period_label": f"{period}-й период", "market": "total_over",
                "line": 4.5, "bet_text": f"тотал {period}-го периода больше 4.5",
                "p": 0.62, "grade": "A", "stake": 1500,
                "home": "Автомобилист", "away": "Металлург Мг", "league_ru": "КХЛ",
                "segment": f"{period}-й период"}
        return f"хоккей {period}", meta

    bot._hockey_period_text = hockey_text

    for period in (1, 2, 3):
        g = Game(id="H1", league="KHL", league_ru="КХЛ", sport="hockey",
                 home="Автомобилист", away="Металлург Мг", home_score=0, away_score=0,
                 state="live", period=period, clock="10:00", status_text="идёт",
                 source="khl", ref={})
        await bot.handle_hockey(app, g)
        await bot.handle_hockey(app, g)          # второй скан того же периода
    posts = channel_posts(app)
    ok(len(posts) == 3, f"три периода дали три поста в канале (сейчас {len(posts)})")


async def check_basketball() -> None:
    print("баскетбол: четыре четверти — четыре карточки")
    app = make_app()
    bot._period_remaining_secs = lambda g: 600.0
    bot._period_elapsed = lambda g, p, pm, st: 3.0
    bot._basketball_forecast = lambda *a, **k: fake_forecast()

    def bb_text(g, f, period, periods, update=False, tilt=None, mb=None, market_lines=None):
        meta = {"sport": "basketball", "game_id": "B1", "period": period,
                "period_label": f"{period}-я четверть", "market": "total_over",
                "line": 55.5, "bet_text": f"тотал {period}-й четверти больше 55.5",
                "p": 0.62, "grade": "A", "stake": 1500,
                "home": "Лейкерс", "away": "Селтикс", "league_ru": "NBA",
                "segment": f"{period}-я четверть"}
        return f"баскетбол {period}", meta

    bot._basketball_text = bb_text

    for period in (1, 2, 3, 4):
        g = Game(id="B1", league="NBA", league_ru="NBA", sport="basketball",
                 home="Лейкерс", away="Селтикс", home_score=0, away_score=0,
                 state="live", period=period, clock="08:00", status_text="идёт",
                 source="espn", ref={"periods": 4, "period_minutes": 12.0})
        await bot.handle_basketball(app, g)
        await bot.handle_basketball(app, g)
    posts = channel_posts(app)
    ok(len(posts) == 4, f"четыре четверти дали четыре поста в канале (сейчас {len(posts)})")


async def check_soccer() -> None:
    print("футбол: два тайма — две карточки")
    app = make_app()
    bot._soccer_elapsed = lambda g, half: 10.0
    bot._soccer_half_forecast = lambda a, g, half: asyncio.sleep(0, result=(fake_forecast(), 10.0))

    def soccer_text(g, f, half, elapsed, tilt, mb):
        meta = {"sport": "soccer", "game_id": "S1", "period": half,
                "period_label": f"{half}-й тайм", "market": "total_over",
                "line": 1.5, "bet_text": f"тотал {half}-го тайма больше 1.5",
                "p": 0.62, "grade": "A", "stake": 1500,
                "home": "Арсенал", "away": "Фулхэм", "league_ru": "АПЛ",
                "segment": f"{half}-й тайм"}
        return f"футбол {half}", meta

    bot._soccer_half_text = soccer_text

    for half in (1, 2):
        g = Game(id="S1", league="EPL", league_ru="АПЛ", sport="soccer",
                 home="Арсенал", away="Фулхэм", home_score=0, away_score=0,
                 state="live", period=half, clock="10:00", status_text="идёт",
                 source="espn", ref={})
        await bot.handle_soccer(app, g)
        await bot.handle_soccer(app, g)
    posts = channel_posts(app)
    ok(len(posts) == 2, f"два тайма дали два поста в канале (сейчас {len(posts)})")


async def main() -> None:
    prep_common()
    await check_hockey()
    await check_basketball()
    await check_soccer()
    print()
    if fails:
        print("ПРОБЛЕМЫ:")
        for f in fails:
            print("  -", f)
        sys.exit(1)
    print("ПРОБЛЕМ НЕТ")


asyncio.run(main())
