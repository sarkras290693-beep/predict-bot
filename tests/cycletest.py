"""Полный цикл по каждому виду: карточка -> итог -> статистика."""
import asyncio, time, sys, types, pathlib, tempfile
sys.path.insert(0, "/home/user/predict_bot")
import config
# тест проверяет другую механику — политику видов отключаем, чтобы футбол
# в тесте публиковался как раньше (в бою он выключен, см. tests/limits_test.py)
config.LIVE_POLICY = None
config.DATA_DIR = pathlib.Path(tempfile.mkdtemp())
config.CHANNEL = "-1000000001"
import bot, settler, sources_espn, sources_khl, sources_tennis

# Проверяем цикл «карточка → итог → статистика», а не строгость отбора:
# ослабляем пороги, иначе на синтетических матчах без данных карточка не выйдет.
config.MIN_P_CARD = 0.0
config.GOOD_P_CARD = 0.0
config.MIN_EDGE = -1.0
config.MAX_CARDS_PER_DAY = 10_000
# тест проверяет закрытие итогов, а не лимит публикаций в канал — снимаем его
config.CHANNEL_MAX_PER_HOUR = 10_000
config.CHANNEL_MAX_PER_DAY = 10_000
config.SPORT_SHRINK = {}
config.SPORT_MIN_P = {}
# Тест проверяет «карточка → итог → статистика», а не отбор: на синтетическом
# футбольном матче без статистики оценка выходит C, и с SKIP_GRADE_C карточки
# просто нет — закрывать нечего. Отбор проверяет grade_filter_test.py.
config.SKIP_GRADE_C = False
# и порог публикации: тест проверяет закрытие итогов, а не отбор
config.PUBLISH_MIN_P = 0.0
# сверку с реальной ценой рынка тоже снимаем: 30.12 живая цена на «гол в 1-м
# тайме» (1.35 при вероятности модели 14%) законно отбраковывала карточку, и
# тест «итог не закрылся» ругался не на то. Сверку с рынком проверяет odds_test.
config.MARKET_ODDS_ENABLED = False

sent = []
class Msg:
    def __init__(s, i): s.message_id = i; s.chat_id = -1000000001
class FakeBot:
    async def send_message(self, chat_id, text, parse_mode=None):
        sent.append(text); return Msg(len(sent))
    async def edit_message_text(self, chat_id, message_id, text, parse_mode=None):
        sent.append(text); return True

def last_itog():
    for t in reversed(sent):
        if "ИТОГ" in t: return t
    return ""

async def main():
    problems = []
    async with bot.aiohttp.ClientSession() as s:
        k = sources_khl.KhlClient(s)
        state = bot.BotState(); state.khl_table = await k.standings()
        app = types.SimpleNamespace(bot_data={"state": state, "khl": k, "http": s, "max": None}, bot=FakeBot())

        # ---------- БАСКЕТБОЛ: 1-я четверть -> конец ----------
        nb = await sources_espn.fetch_basketball_games(s, "nba", "NBA", config.BASKETBALL_LEAGUES["nba"])
        if not nb:
            # утром по МСК матчей NBA может не быть вовсе — это не поломка
            for lg in ("wnba", "nbl"):
                nb = await sources_espn.fetch_basketball_games(
                    s, lg, config.BASKETBALL_LEAGUES[lg]["name"], config.BASKETBALL_LEAGUES[lg])
                if nb:
                    break
        if not nb:
            print("баскетбол: матчей сейчас нет — блок пропущен")
        else:
            g = nb[0]
            g.state, g.period, g.clock = "live", 1, "7:20"
            g.home_score, g.away_score = 12, 9
            g.ref["period_scores"] = {1: (12, 9)}
            await bot.handle_basketball(app, g)
            n1 = len(sent)
            g.period, g.clock = 2, "11:00"           # четверть закончилась
            g.ref["period_scores"] = {1: (30, 26), 2: (0, 0)}
            g.home_score, g.away_score = 30, 26
            await bot.settle_open_cards(app, [g])
            print(f"баскетбол: карточек {n1}, итог {'есть' if 'ИТОГ' in last_itog() else 'НЕТ'}")
            if 'ИТОГ' not in last_itog():
                problems.append("баскетбол: нет итога")
            print("   ", last_itog().splitlines()[1] if last_itog() else "")

        # ---------- КХЛ: 1-й период -> перерыв ----------
        kg = sources_espn.Game(id="KHL1", league="КХЛ", league_ru="КХЛ", sport="hockey",
                               home="Локомотив", away="Лада", home_score=0, away_score=1,
                               state="live", period=1, clock="", status_text="1-й период",
                               source="khl", ref={"period_scores": {}, "tournament": "khl"})
        # КХЛ не отдаёт часы периода: говорим боту, что период идёт 10 минут -
        # без этого он законно ждёт статистику и карточку не публикует
        state.period_seen[f"{kg.id}:1"] = time.time() - 600
        await bot.handle_hockey(app, kg)
        n2 = len(sent)
        kg.status_text = "1-й перерыв"          # период закончился
        kg.ref["period_scores"] = {1: (0, 1)}   # счёт периода задаём явно: API КХЛ не всегда отдаёт
        await bot.settle_open_cards(app, [kg])
        ok2 = 'ИТОГ' in last_itog() and '1-го периода' in last_itog()
        print(f"КХЛ: карточек {n2 - n1}, итог {'есть' if ok2 else 'НЕТ'}")
        if not ok2: problems.append("КХЛ: итог периода не закрылся")
        print("   ", last_itog().splitlines()[1] if last_itog() else "")

        # ---------- ФУТБОЛ: 1-й тайм -> перерыв ----------
        # таблицы: в проде их обновляет скан раз в несколько часов, а тест
        # раньше шёл без них — прогноз по футболу не строился, карточка не
        # выходила, и проверять было нечего (30.12 «итог тайма не закрылся»).
        # Таблицы задаём явно: тест не должен зависеть от того, какой матч сегодня
        # первым попадётся в выдаче (30.12 из-за этого «итог тайма не закрылся» —
        # у случайного матча не оказалось данных, карточка не строилась).
        _real_soccer = bot.STANDINGS.soccer
        bot.STANDINGS.soccer = lambda lg, tid: (1.6, 1.2, 10)
        soc = await sources_espn.fetch_soccer_games(s, "aus.1", "A-Лига Австралии", 2.9)
        sg = soc[0]
        sg.state, sg.period, sg.clock = "live", 1, "20'"
        sg.home_score, sg.away_score, sg.ref["clock_secs"] = 0, 0, 1200
        await bot.handle_soccer(app, sg)
        n3 = len(sent)
        sg.period, sg.clock = 2, "50'"
        sg.home_score, sg.away_score, sg.ref["clock_secs"] = 2, 1, 3000
        await bot.settle_open_cards(app, [sg])
        bot.STANDINGS.soccer = _real_soccer
        ok3 = 'ИТОГ' in last_itog() and 'тайма' in last_itog()
        print(f"футбол: карточек {n3 - n2}, итог {'есть' if ok3 else 'НЕТ'}")
        if not ok3: problems.append("футбол: итог тайма не закрылся")
        print("   ", last_itog().splitlines()[1] if last_itog() else "")

        # ---------- ТЕННИС: сет -> конец матча ----------
        tm = sources_tennis.TennisMatch(id="TT", tour="ATP", tournament="Тест", p1="А", p2="Б",
                                        state="in", sets=[(6, 4), (3, 2)], best_of=3, set_no=2)
        await bot.handle_tennis(app, tm)
        n4 = len(sent)
        fin = sources_tennis.TennisMatch(id="TT", tour="ATP", tournament="Тест", p1="А", p2="Б",
                                         state="post", sets=[(6, 4), (6, 3)], best_of=3, set_no=2)
        await bot.settle_tennis_cards(app, [fin])
        ok4 = 'ИТОГ МАТЧА' in last_itog()
        print(f"теннис: карточек {n4 - n3}, итог {'есть' if ok4 else 'НЕТ'}")
        if not ok4: problems.append("теннис: нет итога матча")
        print("   ", last_itog().splitlines()[1] if last_itog() else "")

        # ---------- статистика ----------
        day = (state.stats.get("days") or {}).get(settler.day_key()) or {}
        print("\nстатистика дня:", {kk: day.get(kk) for kk in ("cards", "won", "lost")},
              "| по видам:", {kk: (v["won"], v["cards"]) for kk, v in (day.get("by_sport") or {}).items()})
        if not day.get("cards"): problems.append("статистика пустая")
        print("открытых карточек осталось:", len(state.cards))
        bad = [t for t in sent if t.count("*") % 2]
        if bad: problems.append(f"кривая разметка в {len(bad)} постах")
    print("\nПРОБЛЕМЫ:", problems or "нет")
asyncio.run(main())
