"""Афиша не должна «слепнуть»: ESPN по умолчанию отдаёт свой вчерашний день.

Проверяем без сети:
1) ключи дат — сегодня и завтра по восточному времени США, формат YYYYMMDD;
2) склейка выдач убирает дубли одного матча (иначе один матч мог бы получить
   две карточки);
3) при склейке остаётся более свежая версия матча (со счётом, если он есть).
"""
from __future__ import annotations

import datetime
import sys

sys.path.insert(0, "/home/user/predict_bot")

import sources_espn as se                                  # noqa: E402
from sources_espn import Game                              # noqa: E402

fails: list[str] = []


def ok(cond: bool, text: str) -> None:
    print(("  ✔ " if cond else "  ✘ ") + text)
    if not cond:
        fails.append(text)


def mk(gid: str, state: str, hs=None, as_=None) -> Game:
    return Game(id=gid, league="NBA", league_ru="NBA", sport="basketball",
                home="Detroit Pistons", away="New Orleans Pelicans",
                home_score=hs, away_score=as_, state=state, period=None, clock="",
                status_text="", source="espn", ref={})


print("даты афиши")
keys = se.et_date_keys()
ok(len(keys) == 2, f"спрашиваем два дня: {keys}")
ok(all(len(k) == 8 and k.isdigit() for k in keys), "формат YYYYMMDD")
d0 = datetime.datetime.strptime(keys[0], "%Y%m%d")
d1 = datetime.datetime.strptime(keys[1], "%Y%m%d")
ok((d1 - d0).days == 1, "второй день — ровно следующий")
ok(len(se.et_date_keys(2)) == 3, "можно запросить и три дня")

print("склейка афиши")
a = [mk("1", "pre"), mk("2", "post")]
b = [mk("1", "live", 12, 10), mk("3", "pre")]
got = {g.id: g for g in se.merge_games(a, b)}
ok(set(got) == {"1", "2", "3"}, f"дубли убраны, матчи не потеряны: {sorted(got)}")
ok(got["1"].state == "live" and got["1"].home_score == 12,
   "остаётся более свежая версия матча")
ok(len(se.merge_games([], a)) == 2, "пустая выдача не ломает склейку")

print()
if fails:
    print("ПРОБЛЕМЫ:")
    for f in fails:
        print("  -", f)
    sys.exit(1)
print("ПРОБЛЕМ НЕТ")
