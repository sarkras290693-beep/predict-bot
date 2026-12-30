#!/usr/bin/env python3
"""Проверка сохранения состояния: повторяем ровно ту аварию, что была 30.12.

Что случилось в проде: прогон 03:14–03:40 UTC не смог отправить состояние —
push отклонялся как non-fast-forward (удалённый верх ушёл вперёд), а попытка
rebase/merge падала с «refusing to merge unrelated histories». 25 минут тишины
и мягкая остановка.

Тест поднимает локальный «удалённый» репозиторий, делает мелкий клон, двигает
удалённый верх чужим коммитом и требует, чтобы save() всё равно сохранил
состояние (и не потерял чужой коммит).
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import keepalive  # noqa: E402

problems: list[str] = []


def sh(cwd: pathlib.Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(cwd), *args],
                          capture_output=True, text=True)


def check(cond: bool, msg: str) -> None:
    print(("  ок   " if cond else "  БЕДА ") + msg)
    if not cond:
        problems.append(msg)


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="state_save_"))
    try:
        remote = tmp / "remote.git"
        seed = tmp / "seed"
        bot = tmp / "bot"
        other = tmp / "other"

        # «удалённый» репозиторий и первый коммит с состоянием
        subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
        seed.mkdir()
        sh(seed, "init", "-q")
        (seed / "data").mkdir()
        (seed / "data" / "stats.json").write_text('{"v": 1}', encoding="utf-8")
        (seed / "data" / "cards.json").write_text('{}', encoding="utf-8")
        # код в старом состоянии: проверяем, что сохранение состояния его не откатит
        (seed / "bot.py").write_text("OLD CODE", encoding="utf-8")
        sh(seed, "add", "-A")
        sh(seed, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
        sh(seed, "remote", "add", "origin", str(remote))
        sh(seed, "push", "-q", "origin", "HEAD:main")
        sh(remote, "symbolic-ref", "HEAD", "refs/heads/main")

        # бот: мелкий клон, как у actions/checkout (fetch-depth: 1)
        subprocess.run(["git", "clone", "-q", "--depth=1", f"file://{remote}", str(bot)],
                       check=True)
        check((bot / "data" / "stats.json").exists(), "клон получил data/")

        # кто-то (другой прогон/человек) двигает удалённый верх
        subprocess.run(["git", "clone", "-q", f"file://{remote}", str(other)], check=True)
        (other / "data" / "stats.json").write_text('{"v": 2, "from": "other"}', encoding="utf-8")
        (other / "bot.py").write_text("NEW CODE", encoding="utf-8")
        sh(other, "add", "-A")
        sh(other, "-c", "user.name=o", "-c", "user.email=o@o", "commit", "-qm", "state: other")
        sh(other, "push", "-q", "origin", "HEAD:main")
        other_head = sh(other, "rev-parse", "HEAD").stdout.strip()

        # бот сохраняет своё состояние
        keepalive.ROOT = bot
        keepalive.LOCAL_ONLY = False
        (bot / "data" / "cards.json").write_text('{"card": 1}', encoding="utf-8")

        ok = keepalive.save()
        check(ok, "save() вернул True, хотя удалённый верх ушёл вперёд")

        # что теперь в удалённом репозитории
        verify = tmp / "verify"
        subprocess.run(["git", "clone", "-q", f"file://{remote}", str(verify)], check=True)
        cards = json.loads((verify / "data" / "cards.json").read_text(encoding="utf-8"))
        check(cards.get("card") == 1, "наше состояние (cards.json) доехало до репозитория")

        log = sh(verify, "log", "--format=%H", "main").stdout.split()
        check(other_head in log, "чужой коммит не потерян — история линейная")

        code = (verify / "bot.py").read_text(encoding="utf-8")
        check(code == "NEW CODE", "свежий код в репозитории не откатился старым")

        # повторный save() без изменений не должен ругаться
        keepalive.ROOT = bot
        ok2 = keepalive.save()
        check(ok2, "повторный save() без изменений вернул True")

        # и ещё один: бот пишет новое состояние уже после слияния баз
        (bot / "data" / "cards.json").write_text('{"card": 2}', encoding="utf-8")
        ok3 = keepalive.save()
        check(ok3, "третье сохранение подряд прошло")
        verify2 = tmp / "verify2"
        subprocess.run(["git", "clone", "-q", f"file://{remote}", str(verify2)], check=True)
        cards2 = json.loads((verify2 / "data" / "cards.json").read_text(encoding="utf-8"))
        check(cards2.get("card") == 2, "последнее состояние на вершине ветки")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if problems:
        print("ПРОБЛЕМЫ (%d):" % len(problems))
        for p in problems:
            print(" -", p)
        return 1
    print("ПРОБЛЕМ НЕТ — состояние сохраняется даже если ветку увели вперёд")
    return 0


if __name__ == "__main__":
    sys.exit(main())
