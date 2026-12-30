"""Тест-отчёт по накопленной истории ставок.

Тянет data/stats.json из репозитория бота и считает:
  • ROI и проходимость по видам, рынкам, оценкам и лигам;
  • калибровку: заявленная вероятность против фактической;
  • проверку «вперёд»: перенос калибровки со старых карточек на новые.

Запуск:  python3 /home/user/tests/report.py [путь_к_stats.json]
"""
from __future__ import annotations

import collections
import datetime as dt
import json
import math
import sys
import urllib.request
import zoneinfo

TZ = zoneinfo.ZoneInfo("Europe/Moscow")
RAW = ("https://raw.githubusercontent.com/sarkras290693-beep/predict-bot/"
       "main/data/stats.json")


def load(path: str | None) -> dict:
    if path:
        return json.load(open(path, encoding="utf-8"))
    token = ""
    try:
        token = open("/home/user/predict_bot/.gh_token", encoding="utf-8").read().strip()
    except OSError:
        pass
    req = urllib.request.Request(RAW, headers={"Authorization": f"token {token}"} if token else {})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def brier(rows, f):
    return sum((f(r) - (1.0 if r["won"] else 0.0)) ** 2 for r in rows) / max(1, len(rows))


def day(r):
    return dt.datetime.fromtimestamp(r["ts"], TZ).strftime("%d.%m")


def table(title, rows, key):
    agg = collections.defaultdict(lambda: [0, 0, 0.0, 0.0])
    for r in rows:
        a = agg[key(r)]
        a[0] += 1
        a[1] += 1 if r["won"] else 0
        a[2] += 1.0
        a[3] += (1.0 / float(r["p"])) if r["won"] else 0.0
    print(f"\n{title}")
    for k, (n, won, st, ret) in sorted(agg.items(), key=lambda kv: -kv[1][0]):
        if n < 5:
            continue
        roi = (ret - st) / st * 100.0
        mark = "🟢" if roi >= 0 else "🔴"
        print(f"  {str(k):26} n={n:4d} · {won / n * 100:3.0f}% · ср.кф "
              f"{sum(1 / float(r['p']) for r in rows if key(r) == k) / n:.2f} · {mark} ROI {roi:+.0f}%")


def main() -> None:
    s = load(sys.argv[1] if len(sys.argv) > 1 else None)
    rows = sorted((r for r in (s.get("results") or []) if r.get("p")), key=lambda r: r["ts"])
    if not rows:
        print("Истории пока нет")
        return
    print(f"История: {len(rows)} карточек · {day(rows[0])} — {day(rows[-1])}")
    print(f"Всего: заявляли {sum(r['p'] for r in rows) / len(rows):.3f} · "
          f"факт {sum(1 for r in rows if r['won']) / len(rows):.3f} · "
          f"Brier {brier(rows, lambda r: r['p']):.4f}")

    table("ПО ВИДАМ СПОРТА", rows, lambda r: r["sport"])
    table("ПО РЫНКАМ", rows, lambda r: f"{r['sport']}:{r.get('market')}")
    table("ПО ОЦЕНКАМ", rows, lambda r: f"{r['sport']} {r.get('grade')}")
    if any(r.get("league") for r in rows):
        table("ПО ЛИГАМ", rows, lambda r: r.get("league") or "?")

    print("\nКАЛИБРОВКА (заявляли → факт)")
    for lo in (0.36, 0.45, 0.50, 0.55, 0.60, 0.65, 0.70):
        b = [r for r in rows if lo <= r["p"] < lo + 0.05]
        if len(b) < 10:
            continue
        claim = sum(r["p"] for r in b) / len(b)
        fact = sum(1 for r in b if r["won"]) / len(b)
        se = math.sqrt(max(claim * (1 - claim), 1e-9) / len(b))
        flag = "🟢" if abs(fact - claim) <= se else ("🟡" if abs(fact - claim) <= 2 * se else "🔴")
        print(f"  {lo:.2f}-{lo + 0.05:.2f}: n={len(b):4d} · {claim:.3f} → {fact:.3f} "
              f"· {flag} {(fact - claim) / se:+.1f}σ")

    cut = int(len(rows) * 0.7)
    train, test = rows[:cut], rows[cut:]
    if len(test) < 30:
        return
    print(f"\nПРОВЕРКА ВПЕРЁД: обучение {len(train)} → проверка {len(test)}")
    best = (1.0, 0.0, 1e9)
    k = 0.20
    while k <= 1.30 + 1e-9:
        b0 = -0.10
        while b0 <= 0.06 + 1e-9:
            sc = brier(train, lambda r, k=k, b0=b0: min(0.95, max(0.05, 0.5 + k * (r["p"] - 0.5) + b0)))
            if sc < best[2]:
                best = (round(k, 2), round(b0, 3), sc)
            b0 += 0.01
        k += 0.05
    k, b0, _ = best
    cal = lambda r: min(0.95, max(0.05, 0.5 + k * (r["p"] - 0.5) + b0))  # noqa: E731
    print(f"  лучшая поправка на обучении: k={k} b={b0}")
    print(f"  Brier на проверке: до {brier(test, lambda r: r['p']):.4f} → "
          f"после {brier(test, cal):.4f} → "
          f"{'переносится ✅' if brier(test, cal) < brier(test, lambda r: r['p']) else 'НЕ переносится ❌'}")


if __name__ == "__main__":
    main()
