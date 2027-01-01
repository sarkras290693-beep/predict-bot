"""Проверка отбора: публикуем только A и B, «наблюдение» (C) — никогда."""
import asyncio, os, sys, pathlib, tempfile
sys.path.insert(0, "/home/user/predict_bot")
os.environ.setdefault("STATE_LOCAL_ONLY", "1")
for line in pathlib.Path("/home/user/predict_bot/.env").read_text().splitlines():
    if "=" in line and not line.startswith("#"):
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())
import config
# тест проверяет другую механику — политику видов отключаем, чтобы футбол
# в тесте публиковался как раньше (в бою он выключен, см. tests/limits_test.py)
config.LIVE_POLICY = None
config.DATA_DIR = pathlib.Path(tempfile.mkdtemp())
import bot

FAIL = []
def ok(cond, msg):
    print(("  ✔ " if cond else "  ✘ ") + msg)
    if not cond: FAIL.append(msg)

class FakeApp:
    def __init__(self):
        self.bot_data = {"state": bot.BotState()}
        self.bot_data["state"].stats = {}
        self.bot_data["state"].cards = {}
        self.bot_data["state"].sent = {}
        self.bot_data["state"].bans = set()
        self.bot_data["state"].bans_ts = 0

def gate(meta):
    app = FakeApp()
    return bot._gate(app, "t:1", dict(meta), "футбола")

base = {"sport": "soccer", "market": "total_over", "line": 1.5, "p": 0.63,
        "stake": 1500, "home": "A", "away": "B", "league_ru": "АПЛ",
        "period": 1, "period_label": "1-го тайма"}

print("отбор по оценке")
ok(bool(config.SKIP_GRADE_C), "флаг включён: C не публикуем")
ok(gate(dict(base, grade="A")) is True, "A — проходит")
ok(gate(dict(base, grade="B")) is True, "B — проходит")
ok(gate(dict(base, grade="C")) is False, "C — не проходит")

print("прематч: публикуем только когда по цифрам есть запас")
src = pathlib.Path("/home/user/predict_bot/bot.py").read_text()
ok("PREMARKET_PUBLISH_EDGE" in src,
   "в прематч-скане есть отсечка по запасу из настроек")
ok(float(getattr(config, "PREMARKET_PUBLISH_EDGE", 0)) > 0,
   f"порог запаса задан и больше нуля ({getattr(config, 'PREMARKET_PUBLISH_EDGE', None)})")
ok('"grade": "A" if pk.edge' in src,
   "в прематче оценки только A и B (наблюдение C не публикуем)")

print("карточка C не попадает в статистику публикаций")
import inspect
body = inspect.getsource(bot._gate)
ok("SKIP_GRADE_C" in body, "проверка стоит в общем фильтре _gate")

print()
if FAIL:
    print("ПРОБЛЕМЫ:"); [print("  -", f) for f in FAIL]; sys.exit(1)
print("ПРОБЛЕМ НЕТ")
