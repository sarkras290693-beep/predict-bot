"""Прогон настоящего цикла сканирования без Telegram: ловим ошибки и кривой Markdown."""
import asyncio, sys, types, pathlib, tempfile
sys.path.insert(0, "/home/user/predict_bot")
import config
config.DATA_DIR = pathlib.Path(tempfile.mkdtemp())
config.CHANNEL = "-1000000001"
import bot, sources_khl

sent = []
class Msg:
    def __init__(self, i): self.message_id = i
class FakeBot:
    async def send_message(self, chat_id, text, parse_mode=None):
        sent.append((len(sent) + 1, text))
        return Msg(len(sent))
    async def edit_message_text(self, chat_id, message_id, text, parse_mode=None):
        sent.append((message_id, text))
        return True

def md_ok(t):
    return t.count("*") % 2 == 0 and len(t) < 4096

async def main():
    async with bot.aiohttp.ClientSession(timeout=bot.aiohttp.ClientTimeout(total=25)) as s:
        state = bot.BotState()
        state.khl_table = await sources_khl.KhlClient(s).standings()
        state.khl_table_ts = 9e18          # таблицу уже взяли
        app = types.SimpleNamespace(bot_data={"state": state, "khl": sources_khl.KhlClient(s),
                                             "http": s, "max": None}, bot=FakeBot())
        for i in range(2):
            try:
                await bot.scan(app)
                print(f"скан {i+1}: прошёл без исключений")
            except Exception as e:
                print(f"скан {i+1}: ИСКЛЮЧЕНИЕ {type(e).__name__}: {e}")
            await asyncio.sleep(3)
        print(f"\nсообщений/правок: {len(sent)}")
        bad = [(i, t) for i, t in sent if not md_ok(t)]
        print("с кривой разметкой:", len(bad))
        for i, t in bad[:3]:
            print("----", i, t[:300])
        sports = {}
        for _, t in sent:
            for key, emoji in (("basketball", "🏀"), ("hockey", "🏒"), ("soccer", "⚽"), ("tennis", "🎾")):
                if t.startswith(emoji): sports[key] = sports.get(key, 0) + 1
        print("карточек по видам:", sports)
        print("открыто карточек в состоянии:", len(state.cards))
        for k, v in list(state.cards.items())[:5]:
            m = v["meta"]; print("  ", k, "|", m.get("sport"), m.get("period_label"), "| линия", m.get("line"), "| линий в блоке", len(m.get("legs") or []))
asyncio.run(main())
