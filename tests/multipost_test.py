import asyncio, sys, types, pathlib, tempfile
sys.path.insert(0, "/home/user/predict_bot")
import config
# тест проверяет другую механику — политику видов отключаем, чтобы футбол
# в тесте публиковался как раньше (в бою он выключен, см. tests/limits_test.py)
config.LIVE_POLICY = None
config.DATA_DIR = pathlib.Path(tempfile.mkdtemp()); config.CHANNEL = "-100"
import bot, sources_espn

edits = []
class Msg:
    def __init__(s, i): s.message_id = i; s.chat_id = -100
class Bot:
    async def send_message(self, chat_id, text, parse_mode=None):
        edits.append(("send", len(edits)+1, text)); return Msg(len(edits))
    async def edit_message_text(self, chat_id, message_id, text, parse_mode=None):
        edits.append(("edit", message_id, text)); return True

async def main():
    async with bot.aiohttp.ClientSession() as s:
        state = bot.BotState()
        app = types.SimpleNamespace(bot_data={"state": state, "http": s, "max": None,
                                             "khl": None}, bot=Bot())
        soc = await sources_espn.fetch_soccer_games(s, "bel.1", "Лига Бельгии", 2.85)
        g = soc[0]
        g.state, g.period, g.clock = "live", 1, "10'"
        g.home_score, g.away_score, g.ref["clock_secs"] = 1, 0, 600
        # 1) карточка тайма
        await bot.handle_soccer(app, g)
        # 2) гол -> обновление с ТОЙ ЖЕ ставкой (тот же ключ)
        g.home_score, g.clock, g.ref["clock_secs"] = 2, "20'", 1200
        await bot.handle_soccer(app, g)
        print("постов отправлено:", sum(1 for e in edits if e[0]=="send"))
        print("карточек в состоянии:", len(state.cards))
        for k, v in state.cards.items():
            print("  ", k, "| постов:", len(v["refs"]), "| текстов:", len(v.get("texts") or {}))
        # 3) перерыв: тайм закончился
        sent_before = sum(1 for e in edits if e[0]=="send")
        g.period, g.clock, g.status_text = 1, "45'+2'", "HT"
        g.home_score, g.away_score, g.ref["clock_secs"] = 2, 1, 2800
        await bot.settle_open_cards(app, [g])
        edits_made = [e for e in edits if e[0]=="edit"]
        print(f"\nправок после перерыва: {len(edits_made)} (карточек было {sent_before})")
        for e in edits_made[:3]:
            tail = e[2].splitlines()[-1]
            print("   пост", e[1], "|", [l for l in e[2].splitlines() if "ИТОГ" in l][:1], "|", tail)
        print("осталось открытых:", len(state.cards))
        day = (state.stats.get("days") or {}).get(bot.settler.day_key()) or {}
        print("статистика:", day.get("cards"), "карточек,", day.get("won"), "зашло")
asyncio.run(main())
