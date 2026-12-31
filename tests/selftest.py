"""Полная проверка бота: карточки всех видов спорта, итоги, статистика."""
import asyncio, sys, types, pathlib, tempfile, traceback
sys.path.insert(0, "/home/user/predict_bot")
import config
config.DATA_DIR = pathlib.Path(tempfile.mkdtemp())
import bot, settler, predictor, sources_espn, sources_khl, sources_tennis

ok, bad = [], []
def check(name, cond, detail=""):
    (ok if cond else bad).append(f"{name}{' — ' + detail if detail and not cond else ''}")

def md_balanced(t: str) -> bool:
    return t.count("*") % 2 == 0

def meta_ok(m: dict) -> bool:
    if not m: return False
    need = ("sport", "game_id", "period", "market", "line", "p")
    if any(k not in m for k in need): return False
    if not (0 < float(m["p"]) < 1): return False
    if float(m["line"]) <= 0 and m["market"] not in ("goal_in_period", "btts", "home_more", "away_more"):
        return False
    legs = m.get("legs") or []
    if legs:
        lines = [l["line"] for l in legs]
        if lines != sorted(lines): return False
        if any(not (0.02 < l["p"] < 0.98) for l in legs): return False
        if any(abs(l["odds"] - 1 / l["p"]) > 1e-6 for l in legs): return False
        if any(abs(l["payout"] - l["stake"] * l["odds"]) > 1e-6 for l in legs): return False
    return True

async def main():
    async with bot.aiohttp.ClientSession() as s:
        state = bot.BotState()
        state.khl_table = await sources_khl.KhlClient(s).standings()
        k = sources_khl.KhlClient(s)
        app = types.SimpleNamespace(bot_data={"state": state, "khl": k, "http": s})

        # ---------- 1. Данные всех источников ----------
        nb = await sources_espn.fetch_basketball_games(s, "nba", "NBA", config.BASKETBALL_LEAGUES["nba"])
        nhl = await sources_espn.fetch_nhl_games(s)
        soc = await sources_espn.fetch_soccer_games(s, "aus.1", "A-Лига Австралии", 2.9)
        khl = await k.calendar_today()
        ten = await sources_tennis.fetch_tennis_matches(s)
        for name, arr, mn in (("NBA", nb, 1), ("NHL", nhl, 1), ("футбол", soc, 1), ("теннис", ten, 5)):
            check(f"источник {name}: получено {len(arr)}", len(arr) >= mn)
        # КХЛ: в праздники и в межсезонье календарь на сегодня пустой — это норма,
        # а не поломка источника. Требуем данные, только если матчи в календаре есть.
        if khl:
            check(f"источник КХЛ: получено {len(khl)}", len(khl) >= 1)
        else:
            print("  КХЛ: матчей на сегодня нет (источник ответил без ошибок)")

        # ---------- 2. Карточки баскетбола ----------
        g = nb[0]
        g.state, g.period, g.clock = "live", 2, "6:30"
        g.ref["period_scores"] = {1: (28, 25), 2: (10, 12)}
        f = bot._basketball_forecast(app, g, 2, 5.5)
        t, m = bot._basketball_text(g, f, 2, 4)
        check("карточка баскетбола", md_balanced(t) and len(t) < 4000 and meta_ok(m))
        check("баскетбол: 3 варианта линии", len(m.get("legs") or []) == 3)
        check("баскетбол: вероятность главной ставки 50–85%", 0.5 <= m["p"] <= 0.85, f"{m['p']:.2f}")

        # ---------- 3. Карточки хоккея (NHL и КХЛ) ----------
        h = nhl[0]
        h.state, h.period, h.clock = "live", 1, "8:15"
        h.ref["period_scores"] = {1: (1, 0)}
        fh = bot._hockey_forecast(app, h, 1, 11.0, {1: (1, 0)})
        th, mh = bot._hockey_period_text(h, fh, 1, {1: (1, 0)})
        check("карточка NHL", md_balanced(th) and len(th) < 4000 and meta_ok(mh))
        check("NHL: варианты линии не ниже кэфа 1.50", all(l["odds"] >= bot.MIN_ODDS - 1e-9 for l in (mh.get("legs") or [])) and len(mh.get("legs") or []) >= 1)

        if not khl:
            # в календаре КХЛ на сегодня матчей нет (бывает в праздники и в межсезонье):
            # проверять нечего, но и падать из-за этого нельзя
            print("  пропуск КХЛ: сегодня матчей в календаре нет")
            khl = []
        kg = khl[0] if khl else None
        if kg is not None:
            kg.state, kg.period, kg.home_score, kg.away_score = "live", 2, 1, 1
            fk = bot._hockey_forecast(app, kg, 2, 8.0, {1: (1, 0), 2: (0, 1)})
            tk, mk = bot._hockey_period_text(kg, fk, 2, {1: (1, 0), 2: (0, 1)})
            check("карточка КХЛ", md_balanced(tk) and len(tk) < 4000
                  and (meta_ok(mk) or "ПРОПУСК" in tk))
            check("КХЛ: лига и падеж верные", "КХЛ" in tk and "2-го периода" in tk)
            # овертайм
            fo = bot._hockey_forecast(app, kg, 4, 2.0, {1: (1, 0), 2: (0, 1), 3: (1, 1)})
            to, mo = bot._hockey_period_text(kg, fo, 4, {1: (1, 0), 2: (0, 1), 3: (1, 1)})
            # овертайм малопродуктивен: либо нормальная карточка, либо честный «ПРОПУСК»
            check("карточка овертайма хоккея",
                  md_balanced(to) and "овертайм" in to and (meta_ok(mo) or "ПРОПУСК" in to))

        # ---------- 4. Карточки футбола ----------
        sg = soc[0]
        sg.state, sg.period, sg.clock = "live", 1, "23'"
        sg.home_score, sg.away_score = 1, 0
        sg.ref["clock_secs"] = 1380
        fs, el = await bot._soccer_half_forecast(app, sg, 1)
        ts, ms = bot._soccer_half_text(sg, fs, 1, el)
        check("карточка футбола", md_balanced(ts) and len(ts) < 4000 and meta_ok(ms))
        check("футбол: варианты линии не ниже кэфа 1.50", all(l["odds"] >= bot.MIN_ODDS - 1e-9 for l in (ms.get("legs") or [])) and len(ms.get("legs") or []) >= 1)

        # ---------- 5. Теннис ----------
        tm = sources_tennis.TennisMatch(id="T1", tour="ATP", tournament="Тест", p1="Игрок А", p2="Игрок Б",
                                       state="in", sets=[(6, 4), (3, 2)], best_of=3, set_no=2, detail="2-й сет")
        ft = predictor.forecast_tennis_total(tm.games_total, sum(tm.current_games), 1, 0, 3)
        tt, mt = bot._tennis_text(tm, ft)
        check("карточка тенниса", md_balanced(tt) and len(tt) < 4000 and meta_ok(mt))
        check("теннис: варианты линии не ниже кэфа 1.50", all(l["odds"] >= bot.MIN_ODDS - 1e-9 for l in (mt.get("legs") or [])) and len(mt.get("legs") or []) >= 2)
        t5 = sources_tennis.TennisMatch(id="T2", tour="ATP", tournament="Тест", p1="A", p2="B",
                                       state="in", sets=[(6, 4), (4, 6), (2, 1)], best_of=5, set_no=3)
        f5 = predictor.forecast_tennis_total(t5.games_total, 3, 1, 1, 5)
        t5txt, m5 = bot._tennis_text(t5, f5)
        check("теннис: матч до 3 сетов", md_balanced(t5txt) and meta_ok(m5))

        # ---------- 6. Итоги по всем видам ----------
        line = settler.result_line(m, 30, 28, True)
        check("итог баскетбола", "ЗАШЛО" in line and "По линиям" in line and "₽" in line)
        line = settler.result_line(mh, 1, 1, False)
        check("итог хоккея", "НЕ ЗАШЛО" in line and "₽" in line)
        line = settler.result_line(ms, 2, 1, True)
        check("итог футбола", "ЗАШЛО" in line and "гол" in line)
        line = settler.result_line(mt, 12, 7, False)
        check("итог тенниса", "ИТОГ МАТЧА" in line and "гейм" in line)

        # ---------- 7. Точный счёт по таймам/периодам ----------
        post_soc = [x for x in soc if x.state == "post"]
        if post_soc:
            pg = post_soc[0]
            halves = {h_: await bot._soccer_period_points(app, pg, h_) for h_ in (1, 2)}
            total = sum(sum(v) for v in halves.values() if v)
            check("футбол: счёт таймов = итог матча",
                  total == (pg.home_score or 0) + (pg.away_score or 0),
                  f"таймы {halves} против {pg.home_score}:{pg.away_score}")
        live_khl = [x for x in khl if x.state == "live"]
        if live_khl:
            periods = await bot._hockey_period_scores(app, live_khl[0])
            check("КХЛ: счёт по периодам приходит", isinstance(periods, dict))

        # ---------- 8. Статистика и сводка ----------
        day = settler.empty_day()
        for mm, won in ((m, True), (mh, False), (ms, True), (mt, False)):
            day = settler.add_result(day, mm, won)
        txt = settler.summary_text({settler.day_key(): day})
        txt2 = settler.summary_text({"days": {settler.day_key(): day}})
        check("сводка: одинаково для обеих форм", txt == txt2)
        check("сводка: все 4 вида спорта", all(w in txt for w in ("баскетбол", "хоккей", "футбол", "теннис")))
        check("сводка: без ошибок", "Проходимость" in txt and "%" in txt)

    print("=== ПРОЙДЕНО ===")
    for x in ok: print(" ✔", x)
    if bad:
        print("\n=== ОШИБКИ ===")
        for x in bad: print(" ✘", x)
    print(f"\nвсего: {len(ok)} ок, {len(bad)} ошибок")

asyncio.run(main())
