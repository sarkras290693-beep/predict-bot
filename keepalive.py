#!/usr/bin/env python3
"""Супервизор бота для бесплатного запуска на GitHub Actions.

Что делает:
  • запускает bot.py и перезапускает его при падении;
  • каждые STATE_PUSH_SECONDS сохраняет data/*.json в репозиторий,
    чтобы между запусками не терять «что уже отправлено» (иначе после
    каждого перезапуска прилетали бы дубли карточек);
  • останавливается сам за 15 минут до лимита job'а GitHub (6 часов).

Переменные окружения:
  STATE_PUSH_SECONDS  — как часто коммитить состояние (по умолчанию 600 = 10 мин)
  MAX_RUNTIME_SECONDS — сколько работать до мягкой остановки (по умолчанию 5ч45м)
  STATE_LOCAL_ONLY=1  — не трогать git (для локального запуска)
"""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent
PUSH_EVERY = int(os.environ.get("STATE_PUSH_SECONDS", "600"))
MAX_RUNTIME = int(os.environ.get("MAX_RUNTIME_SECONDS", str(5 * 3600 + 45 * 60)))
LOCAL_ONLY = os.environ.get("STATE_LOCAL_ONLY") == "1"


GIT_TIMEOUT = int(os.environ.get("GIT_TIMEOUT", "90"))


def git(*args: str) -> subprocess.CompletedProcess:
    """Запустить git, но никогда не висеть на нём бесконечно.

    ровно из-за этого бот уже дважды «замирал»: git push/fetch уходил в сеть и
    не возвращался, супервизор навсегда застревал в цикле сохранения, состояние
    переставало уезжать в репозиторий. Теперь у каждой команды таймаут, а
    запрос пароля отключён (GIT_TERMINAL_PROMPT=0), чтобы git не ждал ввода.
    """
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    try:
        return subprocess.run(["git", "-C", str(ROOT), *args],
                              capture_output=True, text=True,
                              timeout=GIT_TIMEOUT, env=env)
    except subprocess.TimeoutExpired:
        print(f"[state] git {' '.join(args)} не ответил за {GIT_TIMEOUT} с", flush=True)
        return subprocess.CompletedProcess(
            ["git", *args], 124, "", f"timeout {GIT_TIMEOUT}s")


def branch() -> str:
    r = git("rev-parse", "--abbrev-ref", "HEAD")
    return r.stdout.strip() or "main"


def _mark_ok() -> None:
    """Отметка «состояние только что уехало в репозиторий».

    По ней бот понимает, можно ли публиковать новые карточки: если отметка
    старая, значит сохранение не идёт, и публиковать нельзя — иначе карточка
    выйдет в канал, не попадёт в сохранённое состояние и останется без итога
    (так и случилось 30.12: три карточки в 06:2x МСК до сих пор без расчёта).
    """
    try:
        (ROOT / "data" / ".state_ok").write_text(str(int(time.time())), encoding="utf-8")
    except Exception:
        pass


def restore() -> None:
    """Подтянуть сохранённое состояние из репозитория."""
    if LOCAL_ONLY:
        return
    git("fetch", "--depth=1", "origin", branch())
    # Всегда берём свежее состояние из репозитория: иначе после перезапуска
    # бот видел «устаревшие» отметки и повторял уже опубликованные прогнозы.
    r = git("checkout", f"origin/{branch()}", "--", "data")
    if r.returncode != 0:
        git("checkout", "--", "data")
    else:
        print("[state] состояние подтянуто из репозитория", flush=True)


def save() -> bool:
    """Закоммитить состояние data/ и отправить в репозиторий.

    Возвращает True при успехе. Любая проблема печатается в лог целиком,
    чтобы её было видно в логах GitHub Actions.

    Почему именно так (30.12, третий случай «тишины»):

      Первая версия сначала коммитила, потом пушила, а при отказе пыталась
      сделать rebase/merge с origin. В прогоне 03:14–03:40 UTC это кончилось
      «! [rejected] non-fast-forward» и «fatal: refusing to merge unrelated
      histories» (клон мелкий, общего предка нет) — 25 минут состояние не
      уезжало, супервизор мягко остановился, а следующий запуск по расписанию
      был только через 3 часа. Бот молчал 2 часа.

      Теперь порядок обратный и без rebase/merge:
        1) fetch свежего верха ветки,
        2) reset --soft на этот верх (наши изменения data/ остаются
           подготовленными к коммиту),
        3) коммит и push — всегда fast-forward.
    """
    data = ROOT / "data"
    if not data.exists():
        print("[state] папки data/ нет — сохранять нечего", flush=True)
        return False
    if LOCAL_ONLY:
        return False

    def run(*args: str, label: str) -> bool:
        r = git(*args)
        if r.returncode != 0:
            print(f"[state] {label} — код {r.returncode}", flush=True)
            print(f"[state] stdout: {r.stdout.strip()[:500]}", flush=True)
            print(f"[state] stderr: {r.stderr.strip()[:500]}", flush=True)
        return r.returncode == 0

    run("add", "-f", "data", label="git add")
    if git("diff", "--cached", "--quiet").returncode == 0:
        print("[state] изменений в data/ нет", flush=True)
        return True

    br = branch()
    print(f"[state] ветка: {br}", flush=True)

    def align() -> None:
        """Поставить наш коммит ровно на верх удалённой ветки.

        reset БЕЗ --soft (то есть --mixed): он двигает верх ветки и приводит
        список файлов к удалённому, а файлы на диске не трогает. Дальше
        добавляем к коммиту только data/ — то есть наше состояние. Так коммит
        не может «откатить» код, если прогон стартовал со старого коммита
        (запуск из очереди пиннит старый SHA — именно это и случилось 30.12).
        """
        if run("fetch", "-q", "origin", br, label="git fetch"):
            base = f"origin/{br}"
        else:
            base = "FETCH_HEAD"
        run("reset", "-q", base, label=f"git reset {base}")
        run("add", "-f", "data", label="git add после сброса")

    align()
    run("-c", "user.name=bot", "-c", "user.email=bot@users.noreply.github.com",
        "commit", "-qm", "state: %d" % int(time.time()), label="git commit")

    for attempt in range(1, 4):
        if run("push", "-q", "origin", f"HEAD:{br}", label=f"git push (попытка {attempt})"):
            print(f"[state] сохранено, попытка {attempt}", flush=True)
            _mark_ok()
            return True
        # кто-то успел запушить между нашими шагами — снова выравниваем базу
        align()
        run("-c", "user.name=bot", "-c", "user.email=bot@users.noreply.github.com",
            "commit", "-qm", "state: %d" % int(time.time()), label="git commit (повтор)")
        time.sleep(3)
    print("[state] НЕ УДАЛОСЬ сохранить состояние", flush=True)
    return False


MAX_SAVE_STALL = int(os.environ.get("MAX_SAVE_STALL", "1500"))   # 25 минут


def main() -> None:
    restore()
    # состояние только что получено из репозитория — публиковать можно сразу,
    # не дожидаясь первого сохранения
    _mark_ok()
    deadline = time.time() + MAX_RUNTIME
    last_save = time.time()
    last_ok = time.time()          # когда состояние последний раз реально уехало

    while time.time() < deadline:
        # «пульс» — по нему видно в репозитории, что бот жив (коммитится вместе с data/)
        try:
            (ROOT / "data").mkdir(exist_ok=True)
            (ROOT / "data" / "heartbeat.txt").write_text(
                "alive %s pid=%d\n" % (time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()), os.getpid()),
                encoding="utf-8")
        except Exception:
            pass
        print("[supervisor] запуск bot.py", flush=True)
        proc = subprocess.Popen([sys.executable, "bot.py"], cwd=ROOT)
        while proc.poll() is None:
            time.sleep(5)
            # срочное сохранение: бот только что опубликовал карточку
            mark = ROOT / "data" / ".need_sync"
            if mark.exists():
                try:
                    mark.unlink()
                except OSError:
                    pass
                last_save = time.time()
                if save():
                    last_ok = time.time()
            if time.time() - last_save > PUSH_EVERY:
                last_save = time.time()
                if save():
                    last_ok = time.time()
            # сохранение не идёт слишком долго (сеть, блокировка ветки) —
            # выходим мягко: следующий запуск Actions подхватит состояние с диска
            if time.time() - last_ok > MAX_SAVE_STALL:
                print(f"[supervisor] состояние не сохраняется "
                      f"{int(time.time() - last_ok)} с — мягкая остановка, "
                      f"чтобы запустился следующий прогон", flush=True)
                proc.terminate()
                try:
                    proc.wait(timeout=25)
                except subprocess.TimeoutExpired:
                    proc.kill()
                save()
                return
            if time.time() >= deadline:
                print("[supervisor] подходит к лимиту времени — мягкая остановка", flush=True)
                proc.terminate()
                try:
                    proc.wait(timeout=25)
                except subprocess.TimeoutExpired:
                    proc.kill()
                save()
                return
        print(f"[supervisor] bot.py завершился с кодом {proc.returncode}, "
              f"перезапуск через 10 с", flush=True)
        save()
        last_save = time.time()
        time.sleep(10)


if __name__ == "__main__":
    main()
