"""Telegram-бот live-прогнозов.

Хоккей (NHL, КХЛ): прогнозы на каждый период — 1-й, 2-й, 3-й и овертайм.
Баскетбол (NBA, WNBA, NBL, FIBA): прогнозы на каждую четверть. NCAA и G-Лига выключены.
Футбол (62 лиги): прогнозы на 1-й или 2-й тайм.
"""
from __future__ import annotations

import asyncio
import re
import datetime
import json
import logging
import math
import statistics
import sys
import time
from pathlib import Path
from typing import Optional

import aiohttp
from telegram import BotCommand, Update
from telegram.error import Forbidden, TelegramError

try:                                     # python-telegram-bot умеет отдавать точную паузу
    from telegram.error import RetryAfter
except Exception:                        # pragma: no cover
    class RetryAfter(TelegramError):     # type: ignore
        retry_after = 5
from telegram.ext import (Application, CommandHandler, ContextTypes,
                           MessageHandler, filters)

import config
import fixtures
import health
import settler
import sources_tennis
import sources_euroleague
import xbet
import sources_odds
import prematch
import signals
from predictor import (
    QuarterForecast,
    SegmentForecast,
    forecast_basketball_period,
    forecast_hockey_period,
    forecast_soccer_half,
    forecast_tennis_total,
    TennisForecast,
    pct,
    _norm_cdf,
)
import sources_espn
from sources_espn import (
    STANDINGS,
    Game,
    fetch_json,
    fetch_basketball_games,
    fetch_basketball_summary,
    fetch_nhl_games,
    fetch_nhl_summary,
    fetch_soccer_games,
    fetch_soccer_summary,
)
from sources_khl import KhlClient
from sources_max import MaxPublisher

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("livepred")

SENT_TTL = 48 * 3600
DISCLAIMER = "_Модель: силы команд из таблиц + темп матча. Не гарантия — ставки на свой риск._"

PIN_TEXT = """📌 *КАК ЧИТАТЬ ПРОГНОЗЫ «СПОРТИВНЫЙ ИНСАЙД»*

Мы даём живые прогнозы *по отрезкам*: хоккей — период, баскетбол — четверть, футбол — тайм. Ставка всегда на конкретный отрезок, а не на исход матча.

*Разбираем карточку*
🏒 *Локомотив 1:0 Лада*
КХЛ · 2-й период
🎯 БЕРЁМ: гол в периоде
💰 кф 1.30 · 64% · 1 500 ₽ → 1 950 ₽
📉 по модели выгодно от 1.56 — сейчас ниже
🟡 B · рабочая
Почему: броски 18:14 · темп высокий, по модели ждём 1.9 шайбы

• Первая строка — счёт прямо сейчас
• Вторая — лига и отрезок (период / четверть / тайм)
• 🎯 *БЕРЁМ* — сама ставка: ТБ — тотал больше, ТМ — тотал меньше, «гол в периоде» — хотя бы одна шайба до конца отрезка
• 🎲 64% — вероятность события по модели
• 💰 кф — *реальная цена Pinnacle* на этот рынок прямо сейчас. Выплата в карточке считается именно по ней
• 📉 *по модели выгодно от 1.56* — цена, начиная с которой ставка имеет смысл
• 🟢 A · сильная / 🟡 B · рабочая / 🟠 C · наблюдение — качество сигнала. C можно спокойно пропустить
• *Почему* — на чём основан прогноз: броски, удары, темп, ожидание модели на отрезок

*Главное: как считается коэффициент*
Модель считает вероятность события. Честный коэффициент — это 1 ÷ вероятность. Например, вероятность 64% → 1 ÷ 0.64 = 1.56. Это цена, при которой ставка отбивает риск.

Дальше правило одной строкой:
✅ В твоей конторе кф *1.56 или выше* — берём, перевес на нашей стороне
❌ В конторе кф *ниже 1.56* (1.30, 1.40, 1.50) — не берём: в этой цене перевеса уже нет

Поэтому в карточке две цифры: сколько платят сейчас (Pinnacle) и от какой цены ставка вообще имеет смысл. Если у твоего букмекера кф ниже второй цифры — прогноз пропускаем, даже когда он верный.

Простая проверка: событие 64%, кф 1.30 → 0.64 × 1.30 = 0.83. То есть на дистанции ты теряешь, хотя угадываешь чаще половины. Угадать исход и заработать — разные вещи.

Если Pinnacle цену не даёт, вместо 💰 пишем «по модели от X» — это честно помечено как расчёт, а не как реальная цена.

*Как мы работаем*
• Только лайв и только отрезки
• Итог приходит правкой того же поста: ✅ ЗАШЛО или ❌ МИМО
• Каждый день в *10:00 МСК* — итоги: сколько зашло, проходимость, ROI
• Никаких обещаний по проходимости и «прогрузов»: цифры по факту, включая минусовые дни

*Пять правил, которые экономят деньги*
1️⃣ Одна и та же сумма на каждый прогноз (в расчёте — 1 500 ₽)
2️⃣ Кф ниже 1.50 не берём: риск не отбивается. Порог считаем по реальной цене, не по расчётной
3️⃣ Метку C можно пропускать — это наблюдение, а не рекомендация
4️⃣ 1–3 ставки в день — норма, гнать объём не надо
5️⃣ Проигрыш не догоняем, сумму не удваиваем

18+ Ставки — это риск. Играй ответственно. Связь — @AlexBoldrev"""


# ---------------------------------------------------------------------------
# Состояние
# ---------------------------------------------------------------------------

def _load_json(path: Path, default):
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        log.warning("не удалось прочитать %s", path)
    return default


def _save_json(path: Path, data) -> None:
    try:
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception:
        log.warning("не удалось сохранить %s", path)


class BotState:
    def __init__(self) -> None:
        self.subscribers: set[int] = set(
            _load_json(config.DATA_DIR / "subscribers.json", [])
        )
        self.sent: dict[str, float] = _load_json(config.DATA_DIR / "sent.json", {})
        # счёт по периодам: game_id -> {"1": [h, a], ...}
        self.period_cache: dict[str, dict[str, list[int]]] = _load_json(
            config.DATA_DIR / "periods.json", {}
        )
        self.periods_total: dict[str, tuple[int, int]] = {}   # под какой общий счёт кэш
        # когда впервые увидели отрезок: "game:period" -> unixtime (переживает перезапуск)
        self.period_seen: dict[str, float] = _load_json(config.DATA_DIR / "period_seen.json", {})
        if self.period_seen:
            cut = time.time() - 2 * 86400
            self.period_seen = {k: v for k, v in self.period_seen.items() if float(v) > cut}
        self.goals_seen: dict[tuple[str, int], tuple[int, int]] = {}  # (голы в периоде)
        self.prev_score: dict[str, tuple[int, int]] = {}
        self.lock = asyncio.Lock()
        self.last_games: list[Game] = []
        self.khl_table: dict[str, tuple[float, float, int]] = {}
        self.khl_table_ts: float = 0.0
        self.last_scan: float = time.time()
        self.last_post: dict[str, float] = {}   # матч -> когда последний раз писали карточку
        # отправленные, но ещё не закрытые карточки: key -> {meta, text, refs, ts}
        self.cards: dict[str, dict] = _load_json(config.DATA_DIR / "cards.json", {})
        # статистика по дням: {"days": {"2026-12-25": {...}}}
        self.stats: dict[str, dict] = _load_json(config.DATA_DIR / "stats.json", {})
        self.bans: set[tuple[str, str]] = set()      # рынки под автобаном
        self.bans_ts: float = 0.0

    # --- карточки и статистика -------------------------------------------
    def add_card(self, key: str, meta: dict, entries: list) -> None:
        """Запомнить карточку, чтобы потом дописать в неё итог.

        Одна и та же ставка может публиковаться несколько раз (вход в отрезок и
        обновление после гола) — храним ВСЕ посты, иначе часть из них остаётся
        без итога.
        """
        cur = self.cards.get(key) or {}
        texts = dict(cur.get("texts") or {})
        if not texts and cur.get("text"):
            for chat_id, message_id in cur.get("refs") or []:
                texts[f"{chat_id}:{message_id}"] = cur["text"]
        all_refs = list(cur.get("refs") or [])
        short_keys = set(cur.get("short") or [])
        for chat_id, message_id, sent_text, is_short in entries:
            ref = f"{chat_id}:{message_id}"
            texts[ref] = sent_text
            if is_short:
                short_keys.add(ref)
            else:
                short_keys.discard(ref)
            if [chat_id, message_id] not in [list(x) for x in all_refs]:
                all_refs.append([chat_id, message_id])
        text = entries[0][2] if entries else ""
        self.cards[key] = {
            "meta": cur.get("meta") or meta,
            "text": (cur.get("text") or text),
            "texts": texts,
            "refs": all_refs,
            "short": sorted(short_keys),
            "ts": cur.get("ts") or time.time(),
        }
        _save_json(config.DATA_DIR / "cards.json", self.cards)

    def drop_card(self, key: str) -> None:
        if self.cards.pop(key, None) is not None:
            _save_json(config.DATA_DIR / "cards.json", self.cards)

    def register_result(self, meta: dict, won: bool, ts: Optional[float] = None,
                        push: bool = False) -> None:
        epoch = float(self.stats.get("epoch") or 0.0)
        if epoch and ts and float(ts) < epoch:
            return          # карточка открыта до отсечки — в новую статистику не идёт
        is_pre = bool(meta.get("prematch") or meta.get("pre"))
        # Угловые живут в отдельном канале и считаются отдельно: свой банк, своя
        # проходимость. Иначе они разбавляли статистику лайва по голам, и ни то,
        # ни другое нельзя было оценить.
        is_corners = str(meta.get("unit") or "") == "corners"
        days = self.stats.setdefault(
            "corners_days" if is_corners else ("pre_days" if is_pre else "days"), {})
        day_key = settler.day_key()
        day = days.get(day_key) or settler.empty_day()
        days[day_key] = settler.add_result(day, meta, won, push)
        # построчная история: по ней считаются калибровка, рынки и автобан
        p = float(meta.get("p") or 0.0)
        rows = self.stats.setdefault("corners_results" if is_corners else "results", [])
        rows.append({"ts": round(float(ts or time.time()), 1),
                     "sport": meta.get("sport"), "market": meta.get("market"),
                     "league": meta.get("league") or meta.get("league_ru"),
                     "grade": meta.get("grade") or "—",
                     "p": round(p, 4),
                     "odds": round((float(meta.get("market_price") or 0.0)
                                    if float(meta.get("market_price") or 0.0) > 1.0
                                    else ((1.0 / p) if p > 0.02 else 1.0)), 3),
                     "edge": round(float(meta.get("market_edge") or 0.0), 4),
                     "pre": is_pre, "won": bool(won), "push": bool(push),
                     # ключ карточки и признак реальной цены: без них нельзя
                     # ни дедуплицировать историю, ни посчитать настоящие деньги
                     "key": meta.get("card_key"),
                     "unit": meta.get("unit"),
                     "odds_real": bool(float(meta.get("market_price") or 0.0) > 1.0)})
        del rows[:-4000]
        _save_json(config.DATA_DIR / "stats.json", self.stats)

    def mark(self, key: str) -> bool:
        """Возвращает True, если ключ новый (и запоминает его)."""
        now = time.time()
        # вычистить протухшие
        if len(self.sent) > 500:
            self.sent = {k: v for k, v in self.sent.items() if now - v < SENT_TTL}
        if key in self.sent:
            return False
        self.sent[key] = now
        _save_json(config.DATA_DIR / "sent.json", self.sent)
        return True

    def mark_period_start(self, gid: str, period: int) -> float:
        """Время первого наблюдения отрезка. Пишется на диск, чтобы после
        перезапуска «сколько уже идёт период» не обнулялось."""
        key = f"{gid}:{int(period)}"
        start = self.period_seen.get(key)
        if start is None:
            start = time.time()
            self.period_seen[key] = start
            _save_json(config.DATA_DIR / "period_seen.json", self.period_seen)
        return float(start)

    def save_subs(self) -> None:
        _save_json(config.DATA_DIR / "subscribers.json", sorted(self.subscribers))

    def cache_periods(self, gid: str, periods: dict[int, tuple[int, int]],
                      total: tuple[int, int]) -> None:
        self.period_cache[gid] = {str(k): [int(v[0]), int(v[1])] for k, v in periods.items()}
        self.periods_total[gid] = total
        if len(self.period_cache) > 400:
            self.period_cache = dict(list(self.period_cache.items())[-200:])
        _save_json(config.DATA_DIR / "periods.json", self.period_cache)

    def get_periods(self, gid: str) -> dict[int, tuple[int, int]]:
        raw = self.period_cache.get(gid) or {}
        return {int(k): (int(v[0]), int(v[1])) for k, v in raw.items()}


# ---------------------------------------------------------------------------
# Рассылка
# ---------------------------------------------------------------------------

def _too_soon(state: "BotState", game_id: str, gap: float = 120.0) -> bool:
    """Карточку по этому матчу писали только что — не засоряем канал."""
    return time.time() - float(state.last_post.get(str(game_id), 0.0)) < gap


async def _refresh_card(app: Application, card: dict, full_text: str,
                        short_text: str) -> int:
    """Переписать уже существующий пост (вместо нового сообщения).

    Спасает от дублей, когда бот перезапустился и потерял отметку «уже писали»:
    вместо второй такой же карточки подписчики видят обновление первой.
    """
    done = 0
    texts = card.setdefault("texts", {})
    for chat_id, message_id in card.get("refs") or []:
        ref = f"{chat_id}:{message_id}"
        is_short = ref in (card.get("short") or [])
        body = short_text if (short_text and is_short) else full_text
        for mode in ("Markdown", None):
            try:
                await app.bot.edit_message_text(chat_id=chat_id, message_id=int(message_id),
                                                text=_cut(body), parse_mode=mode)
                texts[f"{chat_id}:{message_id}"] = body
                done += 1
                break
            except TelegramError as e:
                if "not modified" in str(e).lower():
                    done += 1
                    break
                pause = _flood_pause(e)
                if pause:
                    await asyncio.sleep(pause)
    return done


async def broadcast(app: Application, text: str, meta: Optional[dict] = None) -> list:
    """Отправить прогноз: в канал короткую карточку, в личку — полную.

    Подписчики в канале пугаются простыней с расчётами, поэтому им уходит
    короткая версия (5 строк). Полная — владельцу бота в личку, чтобы было
    видно всю логику. Итог потом дописывается в оба варианта.
    """
    state: BotState = app.bot_data["state"]
    entries: list[tuple] = []                 # (chat_id, message_id, отправленный текст)
    short = _short_text(meta) if meta else ""
    channel_text = short or text
    # Угловые идут в свой канал, остальное — в основной лайв. Пока канал угловых
    # не привязан, карточка по углам выходит только владельцу в личку (молча
    # сваливать её в общий канал нельзя: владелец просил отдельно).
    target = _channel_for(meta or {})
    is_corners = str((meta or {}).get("unit") or "") == "corners"

    # 0) По этой ставке пост уже есть — обновляем его, а не плодим дубль
    if meta:
        existing = state.cards.get(_card_key(meta))
        if not (existing and existing.get("refs")):
            sig = _sig(meta)
            if sig:                     # тот же матч, отрезок и рынок под другим id
                for cand in state.cards.values():
                    if cand.get("refs") and _sig(cand.get("meta") or {}) == sig:
                        existing = cand
                        break
        if existing and existing.get("refs"):
            # 30.12: карточка жила только в личке (в канал не проходила), а потом
            # стала проходной — раньше мы её только «обновляли», и канал так и не
            # получал ставку. Теперь: если канал разрешён, а поста там нет — добьём.
            refs = existing.get("refs") or []
            has_channel = (not target) or any(str(r[0]) == str(target) for r in refs)
            if not has_channel and _channel_allowed(state, meta) \
                    and not (meta or {}).get("no_channel"):
                try:
                    got = await app.bot.send_message(target, short or text,
                                                     parse_mode="Markdown")
                    existing["refs"] = list(refs) + [[got.chat_id, got.message_id]]
                    existing.setdefault("short", []).append(f"{got.chat_id}:{got.message_id}")
                    existing.setdefault("texts", {})[f"{got.chat_id}:{got.message_id}"] = short or text
                    _bump_published(state)
                    _note(f"канал: дослал ранее пропущенную карточку {_card_key(meta)}")
                except TelegramError as e:
                    log.warning("канал: досылка не прошла (%s)", e)
                    _note(f"канал: досылка не прошла — {e}")
                n = await _refresh_card(app, existing, text, short or "")
                _need_sync()
                log.info("карточка %s: обновил посты (%d), в канале: %s",
                         _card_key(meta), n, "да" if has_channel else "дослал")
                return [list(r) for r in existing["refs"]]
            n = await _refresh_card(app, existing, text, short)
            if n:
                log.info("обновил существующую карточку %s (постов: %d)", _card_key(meta), n)
                return [list(r) for r in existing["refs"]]

    to_channel = _channel_allowed(state, meta)
    if (meta or {}).get("no_channel"):
        to_channel = False            # рынок платит меньше расчётного — в канал не идём
    if meta is not None:
        meta["channel"] = to_channel

    # 1) Канал — короткая версия (если не выбрали лимит на этот час)
    channel_why = ""
    if not to_channel:
        channel_why = _channel_block_reason(state, meta)
        log.info("канал пропущен (%s): карточка только в личку владельцу", channel_why)
        _log_skip(_card_key(meta), f"в канал не пошла — {channel_why} · {_card_key(meta)}")
    elif is_corners and not target:
        channel_why = ("канал угловых не привязан — напишите любое сообщение "
                       "в канале угловых, бот запомнит его id")
        log.warning("угловые: канал не привязан — только личка владельцу")
        _log_skip(_card_key(meta), f"в канал не пошла — {channel_why} · {_card_key(meta)}")
    elif not target:
        # 30.12: карточка уходила владельцу, а в канал не шла, и причины не было
        # видно ни в журнале, ни в самом посте. Теперь пишем и туда, и туда.
        channel_why = "канал не настроен (TELEGRAM_CHANNEL пустой)"
        log.warning("канал не настроен: TELEGRAM_CHANNEL пустой — только личка")
        _log_skip(_card_key(meta), f"в канал не пошла — {channel_why} · {_card_key(meta)}")
    if target and to_channel:
        for mode in ("Markdown", None):
            for attempt in (1, 2):
                try:
                    msg = await app.bot.send_message(target, channel_text,
                                                     parse_mode=mode)
                    break
                except TelegramError as e:
                    pause = _flood_pause(e)
                    if pause and attempt == 1:
                        log.warning("канал: притормозил на %.0f с (%s)", pause, e)
                        await asyncio.sleep(pause)
                        continue
                    msg = None
                    if mode == "Markdown":
                        # чаще всего это кривая разметка в тексте: пробуем без неё,
                        # чтобы карточка всё-таки дошла до канала
                        log.warning("канал: разметка не прошла (%s) — отправляю без неё", e)
                        _note(f"канал: разметка не прошла ({e}) — отправляю без неё")
                    else:
                        channel_why = f"Telegram не принял пост: {e}"
                        log.warning("канал %s: %s — проверьте права администратора",
                                    target, e)
                        _note(f"канал: пост не ушёл — {e}")
                        _log_skip(_card_key(meta),
                                  f"в канал не пошла — {channel_why} · {_card_key(meta)}")
                    break
            if msg is not None:
                entries.append((msg.chat_id, msg.message_id, channel_text, bool(short)))
                _bump_published(state)
                log.info("канал: карточка отправлена message_id=%s", msg.message_id)
                channel_why = ""
                break

    # 1б) Если карточка в канал не пошла — причина должна быть видна в самом посте,
    #     иначе владелец видит прогноз в боте и не понимает, где канал.
    if channel_why:
        text = (f"⛔ В КАНАЛ НЕ ПОШЛА: {channel_why}\n"
                f"_в боте показываю всегда, в канал — только когда всё в порядке_\n\n{text}")
        if short:
            short = (f"⛔ в канал не пошла: {channel_why}\n\n{short}")

    # 2) Мессенджер MAX (если настроен)
    max_pub: Optional[MaxPublisher] = app.bot_data.get("max")
    if max_pub is not None and max_pub.configured and to_channel:
        try:
            sent_n = await max_pub.broadcast(channel_text)
            if sent_n:
                log.debug("MAX: отправлено в %d чат(ов)", sent_n)
        except Exception as e:
            log.warning("MAX: %s", e)

    # 3) Полная версия — в личку владельцу. Идёт ВСЕГДА, даже когда включён
    #    режим «только канал»: в канале короткая карточка, у хозяина бота —
    #    полная с расчётом. Остальным личные рассылки режет CHANNEL_ONLY.
    owner = int(getattr(config, "OWNER_CHAT_ID", 0) or 0)
    targets = ([owner] if owner else []) + [c for c in state.subscribers if c != owner]
    for chat_id in targets:
        if config.CHANNEL_ONLY and chat_id != owner:
            continue
        try:
            msg = await app.bot.send_message(chat_id, text, parse_mode="Markdown")
            if msg is not None:
                entries.append((msg.chat_id, msg.message_id, text, False))
        except Forbidden:
            if chat_id == owner:
                # владельца не выкидываем: он мог просто не нажать /start
                log.warning("личка владельца %s недоступна — напиши боту /start", chat_id)
                _note(f"личка владельца {chat_id} недоступна: нужен /start")
            else:
                state.subscribers.discard(chat_id)
                state.save_subs()
        except TelegramError as e:
            log.warning("send %s: %s", chat_id, e)

    if meta and entries:
        state.add_card(_card_key(meta), meta, entries)
        if meta.get("game_id"):
            state.last_post[str(meta["game_id"])] = time.time()
    return [e[:2] for e in entries]


def _note(msg: str) -> None:
    """Короткая диагностика в data/boot.log (уезжает в репозиторий вместе с состоянием)."""
    try:
        p = config.DATA_DIR / "boot.log"
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists() and p.stat().st_size > 6000:
            lines = p.read_text(encoding="utf-8").splitlines()[-40:]
            p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        with p.open("a", encoding="utf-8") as f:
            f.write(time.strftime("%m-%d %H:%M:%S") + " " + msg + "\n")
    except Exception:
        pass


def _refresh_stake(state: "BotState") -> int:
    """Ставка 1 000 ₽, пока итогов нового отсчёта меньше 200; дальше 1 500 ₽.

    Решение владельца 31.12 (вариант 3): пока выборки мало, банк бережём.
    Значение читается из config.STAKE_RUB во всех местах карточки, поэтому
    достаточно обновить его один раз в начале скана.
    """
    try:
        ep = _epoch(state)
        n = sum(1 for r in (state.stats.get("results") or [])
                if not r.get("push") and float(r.get("ts") or 0.0) >= ep)
    except Exception:
        return int(getattr(config, "STAKE_RUB", 1000))
    small = int(getattr(config, "STAKE_RUB_SMALL", 1000))
    full = int(getattr(config, "STAKE_RUB_FULL", 1500))
    need = int(getattr(config, "STAKE_BACK_RESULTS", 200))
    want = full if n >= need else small
    if int(getattr(config, "STAKE_RUB", 0)) != want:
        _note(f"ставка: {want} ₽ (закрытых итогов нового отсчёта: {n} из {need})")
        config.STAKE_RUB = want
    return want


# ---------------------------------------------------------------------------
# Отсечка статистики: с этого поста всё считается заново
# ---------------------------------------------------------------------------

def _epoch(state: "BotState") -> float:
    try:
        return float((state.stats or {}).get("epoch") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _msk_stamp(ts: float) -> str:
    """Время по Москве — на раннере системное время UTC."""
    import datetime
    import os
    from zoneinfo import ZoneInfo
    tz = ZoneInfo(os.environ.get("SUMMARY_TZ", "Europe/Moscow"))
    return datetime.datetime.fromtimestamp(ts, tz).strftime("%d.%m %H:%M")


def _epoch_text(moment: float) -> str:
    stamp = _msk_stamp(moment)
    return "\n".join([
        "🎬 *НОВЫЙ ОТСЧЁТ — СЧИТАЕМ ЗАНОВО*",
        SEP,
        f"🗓 С *{stamp} МСК* статистика ведётся с нуля.",
        "",
        "🧮 *Что обнуляем*",
        "├ карточки, проходимость, окупаемость, средний кф",
        "├ разрез по видам спорта",
        "└ разрез по отбору A/B/C",
        "",
        "⚽ *Футбол возвращается в лайв*",
        "По нему был минус, но те карточки — из периода, когда бот ещё не был",
        "настроен: не было сверки с линией конторы, цена подставлялась расчётная,",
        "и оценка ставилась иначе. Теперь правила другие — поэтому футбол играем",
        "снова и считаем его отдельно, а не по старой статистике.",
        "",
        "🚀 *Как работаем с этого момента*",
        "├ три вида: ⚽ футбол, 🏒 хоккей, 🏀 баскетбол",
        "├ только сильные входы: оценка A/B, вероятность от 55%",
        "├ цена — настоящая, из конторы; нет цены — так и подписано «по модели»",
        "├ одна ставка на отрезок: внутри четверти/периода ставку не меняем",
        "└ 🚩 угловые — отдельный эксперимент, выходят редко",
        "",
        "📌 Ставки до этой отсечки в новую статистику не попадают —",
        "старая история остаётся, мы её не стираем.",
        "",
        "_Итоги по-прежнему дописываются в тот же пост._",
    ])


async def ensure_epoch(app: Application) -> None:
    """Один раз после обновления: поставить пост-отсечку и обнулить отсчёт."""
    state: BotState = app.bot_data["state"]
    if _epoch(state):
        if not state.stats.get("epoch_reset"):
            # отсечка была (например, поставлена вручную) — чистим день, в котором она стоит
            days = state.stats.setdefault("days", {})
            days[settler.day_key(_epoch(state))] = settler.empty_day()
            state.stats["epoch_reset"] = True
            _save_json(config.DATA_DIR / "stats.json", state.stats)
            log.info("отсечка: статистика дня обнулена под %s", state.stats.get("epoch_label"))
            _note("отсечка: день обнулён, считаем заново")
        return
    moment = time.time()
    text = _epoch_text(moment)
    refs = await broadcast(app, text)
    state.stats["epoch"] = moment
    state.stats["epoch_label"] = _msk_stamp(moment) + " МСК"
    state.stats.setdefault("days", {})[settler.day_key(moment)] = settler.empty_day()
    state.stats["epoch_reset"] = True
    _save_json(config.DATA_DIR / "stats.json", state.stats)
    log.info("отсечка статистики: %s (постов: %d)", state.stats["epoch_label"], len(refs))
    _note(f"отсечка статистики: {state.stats['epoch_label']}")
    for chat_id, message_id in refs:
        try:
            await app.bot.pin_chat_message(chat_id=chat_id, message_id=message_id,
                                           disable_notification=True)
            break
        except TelegramError as e:
            log.debug("закрепить отсечку не вышло: %s", e)


def _cut(text: str, limit: int = 3900) -> str:
    """Обрезка по границе строки — чтобы не разорвать *жирный* и не ловить ошибку разметки."""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    i = cut.rfind("\n")
    return cut[:i] if i > 0 else cut


async def _reply_safe(update: Update, text: str) -> None:
    """Ответ в личку: если разметка не прошла — отправляем тот же текст без неё.

    Иначе при кривой звёздочке Telegram отвечает 400, команда «молчит», и
    кажется, что бот умер, хотя он жив (случай 30.12).
    """
    try:
        await update.message.reply_text(_cut(text), parse_mode="Markdown")
    except TelegramError as e:
        log.warning("ответ без разметки: %s", e)
        await update.message.reply_text(_cut(text))


def _sig(meta: dict) -> str:
    """Подпись ставки без id игры: команды + отрезок + рынок + линия.

    Нужна, потому что один и тот же матч может прийти из источника с другим
    внутренним id — тогда ключ карточки другой, и бот постил прогноз дважды.
    """
    meta = meta or {}
    home = (meta.get("home") or "").strip().lower()
    away = (meta.get("away") or "").strip().lower()
    if not home or not away:
        return ""
    return f"{home}|{away}|p{meta.get('period')}|{meta.get('market')}|{meta.get('line')}"


_MKT_LINES_CACHE: dict[tuple, tuple[float, list[float]]] = {}
_MKT_PRICES_CACHE: dict[tuple, dict] = {}


def _market_ref_prices(game_id, period) -> dict:
    """Линии и кэфы Pinnacle на этот отрезок — ориентир для сверки с 1xBet."""
    if not game_id:
        return {}
    return _MKT_PRICES_CACHE.get((str(game_id), int(period or 0), "total")) or {}


async def _market_line_list(app: Application, g: Game, period: int,
                            kind: str = "total") -> list[float]:
    """Линии тотала, которые реально есть в конторе на этот отрезок (кэш 60 с).

    Пустой список — либо матч не нашли, либо рынка нет: тогда работает как раньше
    (расчётная линия и подпись «по модели от»).
    """
    if not getattr(config, "SNAP_TO_MARKET_LINES", True):
        return []
    http = app.bot_data.get("http")
    if http is None:
        return []
    key = (str(g.id), int(period), kind)
    now = time.time()
    hit = _MKT_LINES_CACHE.get(key)
    if hit and now - hit[0] < 60.0:
        return hit[1]
    lines: list[float] = []
    prices: dict = {}
    try:
        got = await sources_odds.find_lines(http, g.sport, g.league_ru or g.league,
                                           g.home, g.away, int(period), kind, live=True)
        lines = sorted(float(k) for k in got)
        prices = {float(k): dict(v) for k, v in got.items()}
    except Exception as e:
        log.debug("линии конторы %s: %s", g.id, e)
    _MKT_LINES_CACHE[key] = (now, lines)
    _MKT_PRICES_CACHE[key] = prices
    if len(_MKT_PRICES_CACHE) > 400:
        for k in list(_MKT_PRICES_CACHE)[:200]:
            _MKT_PRICES_CACHE.pop(k, None)
    if len(_MKT_LINES_CACHE) > 400:
        for k in list(_MKT_LINES_CACHE)[:200]:
            _MKT_LINES_CACHE.pop(k, None)
    return lines


def _seg_key_of(game_id, period) -> str:
    return f"seg:{game_id}:{period}"


def _segment_closed(state: "BotState", game_id, period) -> bool:
    """На этот отрезок ставка уже вышла — второй не будет (правило владельца)."""
    if not getattr(config, "ONE_BET_PER_PERIOD", True):
        return False
    if not game_id:
        return False
    return _seg_key_of(game_id, period) in state.sent


def _segment_mark(state: "BotState", game_id, period) -> None:
    """Закрыть отрезок: любая следующая ставка по нему не пройдёт."""
    if not getattr(config, "ONE_BET_PER_PERIOD", True):
        return
    if not game_id:
        return
    state.mark(_seg_key_of(game_id, period))


def _segment_mark_meta(state: "BotState", meta: Optional[dict]) -> None:
    meta = meta or {}
    if meta.get("prematch") or meta.get("pre"):
        return            # прематч живёт по своим правилам — отрезков там нет
    _segment_mark(state, meta.get("game_id"), meta.get("period"))


def _seg_card(state: "BotState", game_id, period) -> Optional[dict]:
    """Карточка, которая уже вышла на этот отрезок (по любому рынку)."""
    gid, per = str(game_id or ""), period
    for card in (state.cards or {}).values():
        m = card.get("meta") or {}
        if str(m.get("game_id") or "") != gid:
            continue
        try:
            if int(m.get("period") or 0) != int(per or 0):
                continue
        except (TypeError, ValueError):
            continue
        if card.get("refs"):
            return card
    return None


CORNERS_CHAT_FILE = "corners_chat.txt"


def _corners_chat() -> str:
    """id канала для угловых: сначала переменная, потом файл в data/."""
    env = (getattr(config, "CORNERS_CHANNEL", "") or "").strip()
    if env:
        return env
    try:
        return (config.DATA_DIR / CORNERS_CHAT_FILE).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _bind_corners_chat(chat_id: int) -> None:
    try:
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        (config.DATA_DIR / CORNERS_CHAT_FILE).write_text(str(chat_id), encoding="utf-8")
    except OSError as e:
        log.warning("не смог записать канал угловых: %s", e)


def _channel_for(meta: Optional[dict]) -> str:
    """Канал для этой карточки: угловые — свой, всё остальное — основной лайв."""
    if str((meta or {}).get("unit") or "") == "corners":
        return _corners_chat()
    return (getattr(config, "CHANNEL", "") or "").strip()


def _has_channel_ref(card: dict, chat: Optional[str] = None) -> bool:
    target = chat if chat is not None else _channel_for(card.get("meta") or {})
    if not target:
        return True
    return any(str(r[0]) == str(target) for r in (card.get("refs") or []))


async def _catch_up_channel(app: Application, card: dict) -> bool:
    """Досылаем в канал карточку, которая вышла раньше только в личку.

    30.12: второй период Автомобилист — Металлург зашёл, а в канале карточки не
    было вообще. Ставку уже не меняем (правило «одна на отрезок»), поэтому шлём
    СОХРАНЁННЫЙ текст этой же карточки, а не новую ставку.
    """
    meta = card.get("meta") or {}
    chat = _channel_for(meta)
    if not chat or _has_channel_ref(card, chat):
        return False
    body = _short_text(meta) or card.get("text") or ""
    if not body:
        return False
    for mode in ("Markdown", None):
        try:
            msg = await app.bot.send_message(chat, _cut(body), parse_mode=mode)
        except TelegramError as e:
            log.warning("канал: досылка не прошла (%s)", e)
            continue
        if msg is None:
            continue
        ref = f"{msg.chat_id}:{msg.message_id}"
        card["refs"] = list(card.get("refs") or []) + [[msg.chat_id, msg.message_id]]
        card.setdefault("short", []).append(ref)
        card.setdefault("texts", {})[ref] = body
        _save_json(config.DATA_DIR / "cards.json", app.bot_data["state"].cards)
        _bump_published(app.bot_data["state"])
        log.info("канал: дослал пропущенную карточку message_id=%s", msg.message_id)
        _note(f"канал: дослал пропущенную карточку ({meta.get('bet_text') or ''})")
        return True
    return False


def _card_key(meta: dict) -> str:
    return (f"{meta.get('game_id')}:p{meta.get('period')}:"
            f"{meta.get('market')}:{meta.get('line')}")


async def _soccer_period_points(app: Application, g: Game, half: int) -> Optional[tuple[int, int]]:
    """Голы каждой команды в тайме: у футбола ESPN не отдаёт period_scores, считаем по протоколу."""
    cached = g.ref.get("period_scores") or {}
    v = cached.get(half) or cached.get(str(half))
    if v is not None:
        try:
            return int(v[0]), int(v[1])
        except (TypeError, IndexError):
            pass
    session: aiohttp.ClientSession = app.bot_data.get("http")
    if session is None:
        return None
    try:
        summ = await fetch_soccer_summary(session, g.ref.get("league_key", ""), g.ref.get("event_id", ""))
    except Exception as e:
        log.warning("soccer summary %s: %s", g.id, e)
        return None
    halves = summ.get("halves") or {}
    exact = halves.get(half) or halves.get(str(half))
    if exact is not None:
        try:
            return int(exact[0]), int(exact[1])
        except (TypeError, IndexError):
            pass
    h = a = 0
    for gl in summ.get("goals") or []:
        m = gl.get("minute")
        if m is None:
            continue
        try:
            m = int(m)
        except (TypeError, ValueError):
            continue
        gl_half = 1 if m <= 45 else 2
        if gl_half != half:
            continue
        team = gl.get("team") or ""
        if team == g.home:
            h += 1
        elif team == g.away:
            a += 1
    return h, a


def _register_card_result(state: BotState, meta: dict, won: bool, total: int,
                          ts: Optional[float] = None, key: str = "",
                          push: bool = False) -> None:
    """Записать в статистику основную ставку и каждую линию «лестницы»."""
    if key:
        meta = dict(meta, card_key=key)
    state.register_result(meta, won, ts, push)
    # Ступени «лестницы» больше НЕ идут в общую статистику.
    # 31.12 выяснилось: одна карточка писала 2–4 строки (главная ставка + каждая
    # ступень), и в сводке это выглядело как 2–4 отдельные ставки по 1 500 ₽.
    # Банк таял втрое быстрее реального, проходимость и калибровка считались по
    # ставкам, которых подписчики не получали. Ступени копим отдельно — для
    # будущего разбора, но в деньги и проценты они не входят.
    legs = meta.get("legs") or []
    if legs:
        rows = state.stats.setdefault("leg_results", [])
        for leg in legs:
            try:
                leg_line = float(leg.get("line") or 0)
            except (TypeError, ValueError):
                continue
            rows.append({"ts": round(float(ts or time.time()), 1),
                         "key": key, "sport": meta.get("sport"),
                         "league": meta.get("league") or meta.get("league_ru"),
                         "line": leg_line, "p": round(float(leg.get("p") or 0), 4),
                         "odds": round(float(leg.get("odds") or 0), 3),
                         "won": bool(total > leg_line),
                         "push": bool(total == leg_line), "leg": True})
        del rows[:-4000]
        try:
            _save_json(config.DATA_DIR / "stats.json", state.stats)
        except Exception:
            log.exception("сохранение ступеней")


def _flood_pause(e: Exception) -> float:
    """Сколько ждать, если Telegram просит притормозить (flood control)."""
    msg = str(e)
    if not (isinstance(e, RetryAfter) or "flood" in msg.lower() or "too many requests" in msg.lower()):
        return 0.0
    secs = float(getattr(e, "retry_after", 0) or 0)
    if not secs:
        m = re.search(r"retry in (\d+)", msg, re.I)
        secs = float(m.group(1)) if m else 5.0
    return max(1.0, min(30.0, secs))


async def _notify_orphan_itog(app: Application, card: dict, tail: str, key: str) -> bool:
    """Итог карточки, чей пост потерялся: сообщаем ТОЛЬКО владельцу в личку.

    В канал такое писать нельзя: подписчик видит итог без карточки и не понимает,
    откуда он взялся (замечание 30.12). Если нужен итог именно в старом посте —
    пришлите ссылку на пост, бот допишет его туда через repair.json.
    """
    meta = card.get("meta") or {}
    owner = int(getattr(config, "OWNER_CHAT_ID", 0) or 0)
    if not owner:
        return True
    teams = " — ".join(x for x in (meta.get("home"), meta.get("away")) if x)
    seg = meta.get("segment") or meta.get("period_label") or ""
    lines = ["🏁 *ИТОГ (в канал не публиковал)*"]
    if teams:
        lines.append(f"_{teams}{(' · ' + seg) if seg else ''}_")
    if meta.get("bet_text"):
        lines.append(f"🎯 БЕРЁМ: {meta['bet_text']}")
    if tail:
        lines += ["", tail]
    lines += ["", "_Пост этой карточки не найден: её id не сохранился. Если нужен "
                  "итог в самом посте — пришлите ссылку на него._"]
    text = _cut("\n".join(lines))
    for mode in ("Markdown", None):
        try:
            await app.bot.send_message(owner, text, parse_mode=mode)
            _note(f"итог без поста: сообщил только владельцу · {key}")
            return True
        except TelegramError as e:
            log.warning("итог-уведомление %s: %s", key, e)
    return True


async def _append_itog(app: Application, card: dict, tail: str, key: str,
                       short_tail: str = "") -> bool:
    """Дописать итог во ВСЕ посты карточки. Возвращает True, если хоть один обновлён."""
    texts = card.get("texts") or {}
    refs = card.get("refs") or []
    if not refs:
        # Пост карточки неизвестен (его id не сохранился). В КАНАЛ ничего не
        # пишем: подписчику непонятно, откуда взялся итог без карточки, и это
        # выглядит как мусор. Итог уходит только владельцу в личку, а в канал
        # его можно дописать, если прислать ссылку на пост (см. repair.json).
        return await _notify_orphan_itog(app, card, tail or short_tail, key)
    done = 0
    for chat_id, message_id in refs:
        if done:
            await asyncio.sleep(1.7)   # Telegram: не больше ~1 правки в секунду на канал
        base = texts.get(f"{chat_id}:{message_id}") or card.get("text") or ""
        is_short = (f"{chat_id}:{message_id}" in (card.get("short") or [])
                    or ("РАСЧЁТ" not in base and bool(card.get("short") is None)))
        add = short_tail if (short_tail and is_short) else tail
        new_text = (base + "\n\n" + add) if base else add
        for mode in ("Markdown", None):
            try:
                await app.bot.edit_message_text(chat_id=chat_id, message_id=int(message_id),
                                                text=_cut(new_text), parse_mode=mode)
                done += 1
                break
            except TelegramError as e:
                msg = str(e)
                if "not modified" in msg.lower():
                    done += 1
                    break
                log.warning("правка %s/%s (%s): %s", chat_id, message_id, mode, msg)
                _note(f"правка поста {message_id} не удалась: {msg[:70]}")
                pause = _flood_pause(e)
                if pause:
                    await asyncio.sleep(pause)
    if not done and refs:
        card["tries"] = int(card.get("tries") or 0) + 1
        # пробуем долго: Telegram любит отвечать «flood control», когда карточек много
        if card["tries"] >= 12 and time.time() - float(card.get("ts") or 0) > 3 * 3600:
            _note(f"итог не удалось дописать за 12 попыток: {key}")
            return True
        return False
    return True


async def _settle_by_summary(app: Application, state: "BotState", key: str, card: dict) -> bool:
    """Матч ушёл из выдачи, а отрезок/матч уже закончился: считаем итог по протоколу.

    Работает для всех видов спорта. Раньше умел только футбол, из-за чего
    карточки баскетбола и хоккея (особенно предматчевые, которые играются
    ночью и пропадают из списка при смене суток) оставались без итога.
    """
    meta = card.get("meta") or {}
    src = meta.get("src") or {}
    sport = meta.get("sport")
    event_id = str(src.get("event_id") or meta.get("game_id") or "")
    league_key = src.get("league_key") or ""
    period = int(meta.get("period") or 0)
    is_pre = bool(meta.get("prematch") or meta.get("pre") or period == 0)
    if not event_id:
        return False
    session: aiohttp.ClientSession = app.bot_data.get("http")
    if session is None:
        return False

    pts: Optional[tuple[int, int]] = None
    try:
        if sport == "soccer":
            summ = await fetch_soccer_summary(session, league_key, event_id)
            if not summ.get("completed"):
                return False
            halves = summ.get("halves") or {}
            if is_pre:
                if not halves:
                    return False
                pts = (sum(v[0] for v in halves.values()), sum(v[1] for v in halves.values()))
            else:
                v = halves.get(period) or halves.get(str(period))
                if v is None:
                    return False
                pts = (int(v[0]), int(v[1]))
        elif sport == "basketball":
            summ = await fetch_basketball_summary(session, league_key, event_id)
            if not summ.get("completed"):
                return False
            per = summ.get("periods") or {}
            v = summ.get("final") if is_pre else (per.get(period) or per.get(str(period)))
            if v is None:
                return False
            pts = (int(v[0]), int(v[1]))
        elif sport == "hockey":
            if not event_id:
                return False
            summ = await fetch_nhl_summary(session, event_id)
            if not summ.get("completed"):
                return False
            per = summ.get("periods") or {}
            v = summ.get("final") if is_pre else (per.get(period) or per.get(str(period)))
            if v is None:
                return False
            pts = (int(v[0]), int(v[1]))
        else:
            return False
    except Exception as e:
        log.debug("протокол %s (%s): %s", key, sport, e)
        return False

    if pts is None:
        return False
    h, a = int(pts[0]), int(pts[1])
    res = settler.result_of(meta, h, a)      # None — возврат по целой линии
    won, push = (res is True), (res is None)
    tail = settler.result_line(meta, h, a, won, push)
    short_tail = settler.short_result_line(meta, h, a, won, push)
    if not await _append_itog(app, card, tail, key, short_tail):
        return False           # попробуем на следующем скане
    _register_card_result(state, meta, won, h + a, card.get("ts"), key, push)
    state.drop_card(key)
    _note(f"итог по протоколу · {key} · {h}:{a} · "
          f"{'возврат' if push else ('зашло' if won else 'не зашло')}"
          + (" · прематч" if is_pre else ""))
    log.info("итог по протоколу: %s — %d:%d", key, h, a)
    return True


async def _settle_soccer_by_summary(app: Application, state: "BotState", key: str, card: dict) -> bool:
    """Матч пропал из списка: у футбола считаем итог тайма по протоколу ESPN."""
    meta = card.get("meta") or {}
    src = meta.get("src") or {}
    league_key, event_id = src.get("league_key"), src.get("event_id")
    if not league_key or not event_id:
        return False
    session: aiohttp.ClientSession = app.bot_data.get("http")
    if session is None:
        return False
    try:
        summ = await fetch_soccer_summary(session, league_key, event_id)
    except Exception as e:
        log.warning("протокол %s: %s", event_id, e)
        return False
    if not summ.get("completed"):
        return False
    period = int(meta.get("period") or 0)
    halves = summ.get("halves") or {}
    pts = halves.get(period) or halves.get(str(period))
    if not pts:
        return False
    h, a = int(pts[0]), int(pts[1])
    res = settler.result_of(meta, h, a)
    won, push = (res is True), (res is None)
    tail = settler.result_line(meta, h, a, won, push)
    short_tail = settler.short_result_line(meta, h, a, won, push)
    if not await _append_itog(app, card, tail, key, short_tail):
        return True          # попробуем в следующий раз
    _register_card_result(state, meta, won, h + a, card.get("ts"), key, push)
    state.drop_card(key)
    log.info("итог по протоколу: %s — %d:%d", key, h, a)
    return True


# ---------------------------------------------------------------------------
# Угловые — отдельный рынок футбола
# ---------------------------------------------------------------------------

def _corners_card(g: Game, cf: dict, tilt: signals.Tilt) -> tuple[str, dict]:
    """Карточка «тотал угловых»: считаем по темпу матча с приором на лигу."""
    exp, sd = float(cf["exp"]), float(cf["sd"])
    minute = float(cf["minute"])
    line, p_sel = None, 0.0
    cand = math.floor(exp - 0.35 * sd) + 0.5
    while cand <= exp + 1.5:
        p = _shrink(_prob_over(cand, exp, sd, True), "corners")
        if 0.50 <= p <= min(0.66, _P_CAP):
            line, p_sel = cand, p
            break
        cand += 0.5
    if line is None:
        line = math.floor(exp - 0.5 * sd) + 0.5
        p_sel = _prob_over(line, exp, sd, True)
    legs: list[dict] = []
    for name, off in (("🟢 надёжный", -1.0), ("🟡 средний", 0.0), ("🔴 риск", 1.0)):
        ln = max(0.5, line + off)
        pp = _shrink(min(0.95, max(0.03, _prob_over(ln, exp, sd, True))), "corners")
        odds = (1.0 / pp) if pp > 0.02 else 0.0
        if odds and odds < MIN_ODDS - 1e-9:
            continue                       # мелкий кэф не показываем
        legs.append({"key": name, "name": name, "line": ln, "p": pp, "odds": odds,
                     "payout": (config.STAKE_RUB * odds) if odds else 0.0,
                     "stake": config.STAKE_RUB})
    grade = _grade(p_sel, p_sel, tilt, 0.35, None, sport="corners")
    if len(legs) < 2:
        grade = "C"                 # без ступеней линии карточка не нужна
    meta = _mk_meta(g, "soccer", 0, "матча (угловые)", "total_over", line,
                    f"тотал угловых больше {line:.1f}", p_sel)
    meta.update(unit="corners", grade=grade, legs=legs, stake=config.STAKE_RUB,
                signals=(tilt.note if tilt.ok else ""), p=p_sel,
                exp=round(float(exp), 2))

    press = cf["pressure"]
    score = f"{g.home} {g.home_score or 0} : {g.away_score or 0} {g.away}"
    subs = [f"🚩 Угловые: {cf['home']:.0f}:{cf['away']:.0f} — всего {cf['so_far']:.0f}",
            f"📈 Темп: ~{cf['rate'] * 90:.0f} за матч · {press.note}"]
    lines = _head("🚩", g.league_ru or g.league, "угловые", f"{minute:.0f}'", score, subs)
    alts = [(f"тотал угловых больше {lg2['line']:.1f}", lg2["p"], "угловые")
            for lg2 in legs if abs(lg2["line"] - line) > 1e-6]
    lines += _pick_block(f"тотал угловых больше {line:.1f}", p_sel, f"ТУ {line:.1f}", alts, meta)
    lines += _ladder_block(legs, line, title="тотал угловых")
    lines += _calc_block(_selection_line(meta) + [
        f"Ждём всего угловых: {exp:.1f} (уже {cf['so_far']:.0f} + ~{exp - cf['so_far']:.1f})",
        f"ТБ {line:.1f}: {pct(p_sel)} · ТБ {line + 1:.1f}: {pct(_prob_over(line + 1, exp, sd, True))}",
        f"Темп {cf['rate']:.2f}/мин · приор лиги 10.5 · разброс ±{sd:.1f}",
    ])
    lines += ["", DISCLAIMER]
    return "\n".join(lines), meta


async def _maybe_corners(app: Application, g: Game) -> None:
    """Одна карточка на угловые за матч — только если темп реально высокий."""
    state: BotState = app.bot_data["state"]
    if g.sport != "soccer" or g.source != "espn":
        return
    corners_key = f"{g.id}:corners"
    if corners_key in state.sent:
        return                       # по этому матчу угловые уже давали (метка переживает перезапуск)
    if _segment_closed(state, g.id, g.period):
        return                       # на этот тайм ставка уже есть — не добавляем вторую
    ctx = await _match_ctx(app, g)
    minute = 0.0
    try:
        minute = float((g.ref.get("clock_secs") or 0) / 60.0)
    except (TypeError, ValueError):
        minute = 0.0
    if not minute:
        digits = ""
        for ch in g.clock or "":
            if ch.isdigit():
                digits += ch
            elif digits:
                break
        minute = float(digits or 0)
        if g.period == 2 and minute < 45:
            minute += 45
    if minute < 25 or minute > 78:
        return
    cf = signals.corners_forecast(ctx.get("stats") or {}, minute)
    # порог поднят 30.12: угловые идут отдельным экспериментом (футбол в лайве
    # выключен, а этот рынок проверяем сами) — берём только явно высокий темп
    if not cf or cf["exp"] < float(getattr(config, "CORNERS_MIN_EXP", 12.0)):
        return
    tilt = await _tilt_for(app, g, ctx)
    text, meta = _corners_card(g, cf, tilt)
    if float(meta.get("p") or 0.0) < float(getattr(config, "CORNERS_MIN_P", 0.57)):
        _log_skip(corners_key, f"угловые: {float(meta.get('p') or 0) * 100:.0f}% ниже "
                               f"{float(getattr(config, 'CORNERS_MIN_P', 0.57)) * 100:.0f}% · {corners_key}")
        return
    if MIN_GRADE in ("A", "B") and not _gate(app, corners_key, meta, "угловых"):
        return
    state.mark(corners_key)
    _segment_mark(state, g.id, g.period)
    await broadcast(app, text, meta)
    _bump_published(state)


async def _settle_corners(app: Application) -> None:
    """Угловые считаем по финальному протоколу: карточка живёт до конца матча."""
    state: BotState = app.bot_data["state"]
    session: aiohttp.ClientSession = app.bot_data.get("http")
    if session is None:
        return
    for key in list(state.cards):
        card = state.cards.get(key) or {}
        meta = card.get("meta") or {}
        if meta.get("unit") != "corners":
            continue
        src = meta.get("src") or {}
        lg, ev = src.get("league_key"), src.get("event_id")
        if not lg or not ev:
            state.drop_card(key)
            continue
        try:
            data = await fetch_json(session, config.ESPN_SOCCER_SUMMARY.format(lg=lg, id=ev))
        except Exception as e:
            log.debug("угловые %s: %s", ev, e)
            continue
        comp0 = ((data.get("header") or {}).get("competitions") or [{}])[0]
        completed = bool(((comp0.get("status") or {}).get("type") or {}).get("completed"))
        if not completed:
            continue
        st = signals.parse_stats(data)
        hs, as_ = st.get("home"), st.get("away")
        if not hs or not as_:
            continue
        ch = int(hs["stats"].get("wonCorners") or 0)
        ca = int(as_["stats"].get("wonCorners") or 0)
        total = ch + ca
        res = settler.result_of(meta, ch, ca)
        won, push = (res is True), (res is None)
        p = float(meta.get("p") or 0)
        odds = (1.0 / p) if p > 0.02 else 0.0
        _st = float(meta.get("stake") or config.STAKE_RUB)
        money = 0.0 if push else ((_st * (odds - 1)) if won else -_st)
        head = "↩️ *ВОЗВРАТ*" if push else ("✅ *ЗАШЛО*" if won else "❌ *НЕ ЗАШЛО*")
        tail = ("\n\n" + SEP + "\n"
                f"📊 *ИТОГ · угловые*: {ch}:{ca} = {total} угловых\n"
                f"{head} — {meta.get('bet_text')}\n"
                f"💵 {'0' if push else ('+' if won else '−')}{_money(abs(money))} "
                f"при ставке {_money(float(meta.get('stake') or config.STAKE_RUB))}")
        short_tail = settler.short_result_line(meta, ch, ca, won, push)
        if not await _append_itog(app, card, tail, key, short_tail):
            continue
        _register_card_result(state, meta, won, total, card.get("ts"), key, push)
        state.drop_card(key)
        log.info("итог угловых: %s — %d:%d", key, ch, ca)


async def settle_open_cards(app: Application, games: list[Game]) -> None:
    """Закрыть карточки, чьи отрезки уже закончились: дописать итог в пост."""
    state: BotState = app.bot_data["state"]
    if not state.cards:
        return
    by_id = {g.id: g for g in games}
    for key in list(state.cards):
        card = state.cards[key]
        meta = card.get("meta") or {}
        if meta.get("unit") == "corners":
            continue                 # закрываются отдельно, по финальному протоколу
        g = by_id.get(str(meta.get("game_id")))
        if g is None:
            # матч ушёл из выдачи — пробуем закрыть по протоколу (любой вид спорта)
            try:
                if await _settle_by_summary(app, state, key, card):
                    continue
            except Exception:
                log.exception("протокол %s", key)
            # иначе не держим карточку вечно: но такую потерю видно в boot.log
            if time.time() - float(card.get("ts") or 0) > 6 * 3600:
                log.warning("снимаю зависшую карточку: %s", key)
                _note(f"карточка снята без итога (матч пропал из выдачи, "
                      f"протокол не помог): {key}")
                state.drop_card(key)
            continue
        if meta.get("market") not in settler.SETTLEABLE:
            state.drop_card(key)   # «гол в ближ. 5 мин» по счёту отрезка не проверить
            continue
        period = int(meta.get("period") or 0)
        if period == 0 and meta.get("prematch"):
            # предматчевая карточка: считаем по финальному счёту матча
            if g.state != "post" or g.home_score is None or g.away_score is None:
                continue
            h0, a0 = int(g.home_score), int(g.away_score)
            res0 = settler.result_of(meta, h0, a0)     # None — возврат (целая линия)
            won0, push0 = (res0 is True), (res0 is None)
            tail0 = settler.result_line(meta, h0, a0, won0, push0)
            short0 = settler.short_result_line(meta, h0, a0, won0, push0)
            if not await _append_itog(app, card, tail0, key, short0):
                continue
            _register_card_result(state, meta, won0, h0 + a0, card.get("ts"), key, push0)
            state.drop_card(key)
            word0 = "возврат" if push0 else ("зашло" if won0 else "не зашло")
            _note(f"итог прематч · {key} · {h0}:{a0} · {word0}")
            log.info("итог прематч: %s — %s (%d:%d)", key, word0, h0, a0)
            continue
        final = settler.period_is_final(g, period)
        if not final and meta.get("sport") == "hockey" \
                and "перерыв" in (g.status_text or "").lower():
            final = True          # КХЛ: перерыв между периодами = отрезок закончился
        if not final and meta.get("sport") == "soccer" and period == 1:
            st = (g.status_text or "").lower()
            secs = g.ref.get("clock_secs")
            if "ht" in st or "halftime" in st or "перерыв" in st \
                    or (secs and float(secs) >= 46 * 60):
                final = True      # перерыв в футболе = 1-й тайм закончился
        if not final:
            continue
        pts = settler.period_points(g, period)
        if pts is None and meta.get("sport") == "soccer":
            pts = await _soccer_period_points(app, g, period)
        if pts is None and meta.get("sport") == "hockey":
            # КХЛ: счёт по периодам лежит не в ref, а в отдельном запросе
            try:
                pts = (await _hockey_period_scores(app, g)).get(period)
            except Exception as e:
                log.warning("периоды %s: %s", g.id, e)
        if pts is None:
            continue  # разбивки по отрезкам ещё нет — закроем на следующем скане
        h, a = pts
        res = settler.result_of(meta, h, a)
        won, push = (res is True), (res is None)
        tail = settler.result_line(meta, h, a, won, push)
        short_tail = settler.short_result_line(meta, h, a, won, push)
        if not await _append_itog(app, card, tail, key, short_tail):
            continue          # не смогли обновить посты — попробуем на следующем скане
        _register_card_result(state, meta, won, h + a, card.get("ts"), key, push)
        state.drop_card(key)
        word = "возврат" if push else ("зашло" if won else "не зашло")
        _note(f"итог лайв · {key} · {h}:{a} · {word}")
        log.info("итог: %s — %s (%d:%d)", key, word, h, a)


# ---------------------------------------------------------------------------
# Форматирование
# ---------------------------------------------------------------------------

MIN_GRADE = getattr(config, "MIN_GRADE", "B")      # какие карточки публикуем
MIN_ODDS = float(getattr(config, "MIN_ODDS", 1.5))  # ниже этого кэфа не берём
_P_CAP = 1.0 / MIN_ODDS                            # максимальная вероятность ставки


_JSON_CACHE: dict[str, tuple[float, dict]] = {}


def _summary_url(g: Game) -> str:
    """Адрес протокола матча — для каждого вида спорта свой."""
    ev = g.ref.get("event_id")
    lg = g.ref.get("league_key") or ""
    if g.sport == "soccer":
        return config.ESPN_SOCCER_SUMMARY.format(lg=lg, id=ev)
    if g.sport == "hockey":
        return config.ESPN_HOCKEY_SUMMARY.format(id=ev)
    return config.ESPN_BASKETBALL_SUMMARY.format(lg=lg or "nba", id=ev)


async def _match_ctx(app: Application, g: Game) -> dict:
    """Протокол матча одним запросом: сигналы + линия конторы + сезонные приоры."""
    ctx = {"data": {}, "stats": {}, "odds": None, "priors": {}}
    if g.source != "espn" or not g.ref.get("event_id"):
        return ctx
    session: aiohttp.ClientSession = app.bot_data.get("http")
    if session is None:
        return ctx
    key = f"{g.sport}:{g.ref.get('event_id')}"
    hit = _JSON_CACHE.get(key)
    if hit and time.time() - hit[0] < 45:
        data = hit[1]
    else:
        try:
            data = await fetch_json(session, _summary_url(g))
        except Exception as e:
            log.debug("протокол %s: %s", g.id, e)
            return ctx
        _JSON_CACHE[key] = (time.time(), data)
    ctx["data"] = data
    ctx["stats"] = signals.parse_stats(data)
    ctx["odds"] = signals.parse_odds(data)
    ctx["priors"] = signals.parse_priors(data)
    return ctx


def _american(v) -> str:
    """Американский кэф (-165) → привычный (1.61)."""
    try:
        a = float(v)
    except (TypeError, ValueError):
        return "—"
    return f"{1 + 100 / abs(a):.2f}" if a < 0 else f"{1 + a / 100:.2f}"


def _match_minutes(g: Game) -> float:
    """Сколько минут матча уже сыграно — для проверки, не устарела ли линия."""
    digits = ""
    for ch in (g.clock or ""):
        if ch.isdigit():
            digits += ch
        elif digits:
            break
    d = float(digits or 0)
    if g.sport == "soccer":
        if d and (d > 45 or int(g.period or 1) == 1):
            return d
        return 45.0 + d if d else 45.0 * (max(1, int(g.period or 1)) - 1)
    per = 20.0 if g.sport == "hockey" else 12.0
    base = (max(1, int(g.period or 1)) - 1) * per
    return base + d


def _market_bias(g: Game, f, sport: str, ctx: dict, seg_share: float) -> Optional[dict]:
    """Перевес модели против линии конторы (линия матча приводится к отрезку).

    Линия в ESPN предматчевая: если темп матча уже сильно разошёлся с ней,
    сравнивать бессмысленно — возвращаем None и считаем по модели.
    """
    odds = (ctx or {}).get("odds")
    if not odds or seg_share <= 0:
        return None
    played = _match_minutes(g)
    total_min = {"soccer": 90.0, "hockey": 60.0, "basketball": 48.0}.get(sport, 90.0)
    scored = float((g.home_score or 0) + (g.away_score or 0))
    if played > 3.0 and scored > 0:
        pace = scored / played
        book_pace = float(odds["line"]) / total_min
        if book_pace > 0 and not (0.85 <= pace / book_pace <= 1.18):
            return {"stale": True, "book_line": float(odds["line"]), "edge": None,
                    "over": odds.get("over"), "under": odds.get("under"),
                    "provider": odds.get("provider") or "контора"}  # линия устарела
    mean = _seg_mean(f, sport)
    sd = _total_sd(f, sport)
    book_seg = float(odds["line"]) * seg_share
    p_seg = min(0.95, max(0.05, _prob_over(book_seg, mean, sd, _is_count(sport))))
    edge = max(-0.25, min(0.25, p_seg - 0.5))
    return {"book_line": float(odds["line"]), "book_seg": book_seg, "p_seg": p_seg,
            "edge": edge, "over": odds.get("over"), "under": odds.get("under"),
            "provider": odds.get("provider") or "контора", "model": mean, "sd": sd,
            "played": played}


def _market_line(mb: Optional[dict]) -> list[str]:
    """Строка «контора против модели» для блока расчёта."""
    if not mb:
        return []
    kf = ""
    if mb.get("over") is not None and mb.get("under") is not None:
        kf = f" · кф {_american(mb['over'])}/{_american(mb['under'])}"
    if mb.get("edge") is None:
        return [f"Контора: тотал {mb['book_line']:.1f}{kf} (предматчевая — темп ушёл, не сравниваем)"]
    side = "больше" if mb["edge"] >= 0 else "меньше"
    return [f"Контора: тотал {mb['book_line']:.1f}{kf} → на отрезок {mb['book_seg']:.2f} · "
            f"модель {mb['p_seg'] * 100:.0f}% на больше → перевес {mb['edge'] * 100:+.0f}% на {side}"]


def _under_legs(mean: float, sd: float, step: float, stake: int,
                discrete: bool = False) -> list[dict]:
    """Варианты линии на «меньше»: линии выше ожидания, кэфы тоже не ниже MIN_ODDS."""
    specs = OVER_SPECS_TWO if step < 1.0 else OVER_SPECS_THREE
    return _legs_by_prob(mean, sd, step, stake, specs, under=True, discrete=discrete)


async def _tilt_for(app: Application, g: Game, ctx: Optional[dict] = None) -> signals.Tilt:
    """Сигналы матча (удары, угловые, броски, темп) — с защитой от ошибок."""
    if ctx is None:
        ctx = await _match_ctx(app, g)
    data = ctx.get("data") or {}
    try:
        if g.sport == "soccer":
            mins = 0.0
            secs = g.ref.get("clock_secs")
            if secs:
                mins = float(secs) / 60.0
            else:
                digits = ""
                for ch in g.clock or "":
                    if ch.isdigit():
                        digits += ch
                    elif digits:
                        break
                mins = float(digits or 0)
            return signals.soccer_tilt(g, mins, data, ctx.get("priors"))
        if g.sport == "hockey":
            return signals.hockey_tilt(g, data)
        if g.sport == "basketball":
            return signals.basketball_tilt(g, data)
    except Exception as e:
        log.debug("сигналы %s: %s", g.id, e)
    return signals.Tilt()


def _grade(p: float, p_base: float, tilt: signals.Tilt, gap: float,
           mb: Optional[dict] = None, under: bool = False, sport: str = "soccer") -> str:
    """A — сигналы и модель согласны и есть перевес против конторы; C — не берём."""
    if p <= 0.02:
        return "C"
    if (1.0 / p) < MIN_ODDS - 1e-9:
        return "C"                        # кэф ниже минимального
    floor = max(config.LABEL_MIN_P, float(config.SPORT_MIN_P.get(sport, 0.0)))
    if p < floor:
        return "C"                        # кэф выше 2.00 — андердог, не берём
    edge = None
    if mb is not None and mb.get("edge") is not None:
        edge = (-mb["edge"]) if under else mb["edge"]
        if edge < config.MIN_EDGE:
            return "C"                    # линия конторы не даёт перевеса — не спорим
    p_ok = p >= config.GOOD_P_CARD
    strong_p = p >= config.STRONG_P_CARD          # A — только заведомо сильные вероятности
    weak_sport = sport in _SPORT_WEAK             # вид, который статистика забраковала
    if edge is None:
        # линии нет: без перевеса берём только заведомо сильные вероятности
        if strong_p and tilt.ok and gap >= 0.30 and (p - p_base) >= -0.02 and not weak_sport:
            return "A"
        return "B" if p_ok else "C"
    if (strong_p and tilt.ok and gap >= 0.35 and edge >= config.STRONG_EDGE
            and (p - p_base) >= -0.02 and not weak_sport):
        return "A"
    if p_ok or edge >= 0.04:
        return "B"
    return "C"


def _sync_pick(pick: str, short: str, meta: Optional[dict]) -> tuple[str, str]:
    """Привести подпись ставки к тому рынку, по которому считается итог.

    Иначе получалось так: в карточке стояло «забьёт каждая команда», а итог
    считался по тоталу 1.5 — человек видел одно, проверяли другое.
    """
    if not meta:
        return pick, short
    market = meta.get("market")
    try:
        line = float(meta.get("line") or 0)
    except (TypeError, ValueError):
        line = 0.0
    text = (meta.get("bet_text") or "").strip()
    if market in ("total_over", "total_under") and text:
        word = "ТБ" if market == "total_over" else "ТМ"
        return text, f"{word} {line:.1f}"
    if market == "goal_in_period" and line > 0 and text:
        return text, "ещё гол"
    return pick, short


def _apply_selection(f, sport: str, legs: list[dict], pick_meta: dict,
                     tilt: signals.Tilt, scored: float = 0.0,
                     meta_factory=None, mb: Optional[dict] = None,
                     step: Optional[float] = None,
                     preserve_market: bool = False,
                     market_lines: Optional[list[float]] = None
                     ) -> tuple[list[dict], dict, str]:
    """Пересчитывает линии под сигналы и контору, ставит оценку отбора (A/B/C).

    Правило по кэфу: всё, что ниже MIN_ODDS (1.50), не берём — ни в главной ставке,
    ни в вариантах линии. Если контора ждёт заметно больше модели — ставим «меньше».
    """
    tilt = tilt or signals.Tilt()
    step = step or (0.5 if sport in ("hockey", "soccer") else 1.0)
    mean = _seg_mean(f, sport)
    sd = _total_sd(f, sport)
    p_base = float((pick_meta or {}).get("p") or (legs[len(legs) // 2]["p"] if legs else 0.0))
    discrete = _is_count(sport)
    min_under = 25.0 if sport == "basketball" else 1.0
    under = (bool(mb) and mb.get("edge") is not None
             and mb["edge"] <= -config.UNDER_FLIP_EDGE
             and mean >= min_under)      # на пустом отрезке «меньше» играть нечем
    if tilt.ok:
        mean = max(0.0, scored + max(0.0, mean - scored) * tilt.k)

    legs = (_under_legs if under else _ladder)(mean, sd, step, config.STAKE_RUB, discrete)
    if market_lines:
        # ставим ровно на те линии, которые есть в конторе — тогда в карточке
        # будет её цена, а не расчётная
        snapped = _ladder_from_lines(market_lines, mean, sd, config.STAKE_RUB,
                                     discrete=discrete, under=under)
        if snapped:
            legs = snapped
    # линия ниже уже набранного = ставка выиграна заранее (или проиграна).
    # Такие варианты выбрасываем: подписчику нельзя давать пустышку.
    legs = [l for l in legs if float(l.get("line") or 0) > float(scored or 0)]
    # калибровка вида спорта: сжимаем уверенность, кэф пересчитываем от честной p
    if sport in config.SPORT_SHRINK:
        legs = [dict(l, p=_shrink(float(l["p"]), sport)) for l in legs]
    legs = _reodds(legs, config.STAKE_RUB)
    if not legs:
        return [], {}, "C"                  # ни один вариант не даёт нужный кэф

    line = None
    p_adj = 0.0
    if not under and pick_meta and float(pick_meta.get("p") or 0) > 0.02:
        cand_line = float(pick_meta.get("line") or 0)
        if market_lines and not any(abs(cand_line - float(x)) < 0.05 for x in market_lines):
            cand_line = 0.0      # нашей линии в конторе нет — берём её линию ниже
        cand_p = (min(0.95, max(0.03, _prob_under(cand_line, mean, sd, discrete))) if under
                  else min(0.95, max(0.03, _prob_over(cand_line, mean, sd, discrete))))
        if (1.0 / cand_p) >= MIN_ODDS - 1e-9 and (preserve_market
                                                  or cand_line > float(scored or 0)):
            line, p_adj = cand_line, cand_p
    if line is None:
        target = 0.58 if under else 0.60
        pick_leg = min(legs, key=lambda l: abs(float(l["p"]) - target))
        line, p_adj = float(pick_leg["line"]), float(pick_leg["p"])
        market = "total_under" if under else "total_over"
        if meta_factory is not None:
            pick_meta = meta_factory(line, p_adj, market)

    if preserve_market and pick_meta:
        # отрезок уже не пустой: оставляем выбранный рынок («ещё гол»), иначе
        # бот подменял его тоталом, линия которого могла быть уже взята
        p_adj = _shrink(float(pick_meta.get("p") or 0.0), sport)
        gap = ((line - mean) if under else (mean - line)) / sd if sd > 0 else 0.0
        grade = _grade(p_adj, _shrink(p_base, sport), tilt, gap, mb, under, sport)
        pick_meta = dict(pick_meta, p=p_adj, legs=legs, stake=config.STAKE_RUB,
                         grade=grade, signals=(tilt.note if tilt.ok else ""),
                         exp=round(float(mean), 2), sd=round(float(sd), 2),
                         tilt=round(tilt.k, 2) if tilt.ok else 1.0,
                         odds=round(1.0 / p_adj, 2) if p_adj > 0.02 else 0.0)
        return legs, pick_meta, grade

    p_adj = _shrink(p_adj, sport)
    p_base = _shrink(p_base, sport)
    gap = ((line - mean) if under else (mean - line)) / sd if sd > 0 else 0.0
    grade = _grade(p_adj, p_base, tilt, gap, mb, under, sport)
    if pick_meta:
        pick_meta = dict(pick_meta, p=p_adj, legs=legs, stake=config.STAKE_RUB,
                         grade=grade, signals=(tilt.note if tilt.ok else ""),
                         exp=round(float(mean), 2), sd=round(float(sd), 2),
                         tilt=round(tilt.k, 2) if tilt.ok else 1.0,
                         market=("total_under" if under else "total_over"),
                         edge=(round((-mb["edge"] if under else mb["edge"]), 3)
                               if mb and mb.get("edge") is not None else None),
                         book=(f"{mb['book_line']:.1f}" if mb else ""),
                         odds=round(1.0 / p_adj, 2) if p_adj > 0.02 else 0.0)
    return legs, pick_meta, grade


def _selection_line(pick_meta: dict) -> list[str]:
    """Строка «🎚 Отбор» для блока расчёта."""
    grade = (pick_meta or {}).get("grade")
    if not grade:
        return []
    if config.COVER_ALL:
        word = {"A": "🟢 A — сильный", "B": "🟡 B — рабочий",
                "C": "🟠 C — слабый (в тесте, ставка не усилена)"}.get(grade, grade)
    else:
        word = {"A": "🟢 A — берём", "B": "🟡 B — рабочий", "C": "🔴 C — пропуск"}.get(grade, grade)
    sig = (pick_meta or {}).get("signals") or ""
    text = f"🎚 Отбор: {word}"
    if sig:
        text += f" · {sig}"
    return [text]


def _period_forms(period: int, sport: str = "hockey", periods: int = 4) -> tuple[str, str, str]:
    """(на что, в чём, родительный): («3-ю четверть», «3-й четверти», «3-й четверти»)."""
    if sport == "basketball":
        if period > periods:
            n = period - periods
            if n == 1:
                return "овертайм", "овертайме", "овертайма"
            return f"{n}-й овертайм", f"{n}-м овертайме", f"{n}-го овертайма"
        if periods == 2:
            if period == 1:
                return "1-ю половину", "1-й половине", "1-й половины"
            return "2-ю половину", "2-й половине", "2-й половины"
        return f"{period}-ю четверть", f"{period}-й четверти", f"{period}-й четверти"
    if period >= 4:
        return "овертайм", "овертайме", "овертайма"
    return f"{period}-й период", f"{period}-м периоде", f"{period}-го периода"


def _period_nom(period: int, sport: str = "hockey", periods: int = 4) -> str:
    """Именительный падеж: «3-я четверть», «2-й период», «овертайм»."""
    if sport == "basketball":
        if period > periods:
            n = period - periods
            return "овертайм" if n == 1 else f"{n}-й овертайм"
        if periods == 2:
            return "1-я половина" if period == 1 else "2-я половина"
        return f"{period}-я четверть"
    return "овертайм" if period >= 4 else f"{period}-й период"


def _by_periods_line(periods: dict[int, tuple[int, int]], sport: str, n: int) -> str:
    if not periods:
        return ""
    parts = []
    for p in range(1, n + 1):
        v = periods.get(p)
        parts.append(f"{v[0]}:{v[1]}" if v else "–")
    label = "По четвертям" if sport == "basketball" else "По периодам"
    return f"{label}: " + " ▸ ".join(parts)


def _confidence_word(p: float) -> str:
    if p >= 0.60:
        return "высокая"
    if p >= 0.53:
        return "средняя"
    return "низкая"


def _odds(p: float) -> str:
    if p <= 0.02:
        return "—"
    return f"{1.0 / p:.2f}"


def _pick(cands: list[tuple]) -> tuple[str, float, str, dict]:
    """Главный прогноз: самый вероятный рынок из «разумного» диапазона 50–85%.

    Элемент cands: (текст ставки, вероятность, короткая метка, meta для расчёта итога).
    """
    good = [c for c in cands if 0.36 <= c[1] <= min(0.85, _P_CAP)]
    if good:
        label, p, short, *rest = max(good, key=lambda x: x[1])
        return label, p, short, (rest[0] if rest else {})
    # в «разумный» диапазон ничего не попало — берём самый вероятный не-мусорный вариант,
    # чтобы карточка всегда содержала ставку и по ней потом был итог
    alt = [c for c in cands if 0.33 <= c[1] <= min(0.85, _P_CAP)]
    if alt:
        label, p, short, *rest = max(alt, key=lambda x: x[1])
        return label, p, short, (rest[0] if rest else {})
    return "", 0.0, "", {}


def _segment_nom(sport: str, period: int) -> str:
    """Название отрезка в именительном падеже: «2-я четверть», «1-й тайм»."""
    if period <= 0:
        return "матч"
    if sport == "basketball":
        return "овертайм" if period > 4 else f"{period}-я четверть"
    if sport == "hockey":
        return "овертайм" if period > 3 else f"{period}-й период"
    return f"{period}-й тайм"


_UNIT_NOM = {
    "hockey": ("шайба", "шайбы", "шайб"),
    "basketball": ("очко", "очка", "очков"),
    "soccer": ("гол", "гола", "голов"),
    "corners": ("угловой", "угловых", "угловых"),
    "tennis": ("гейм", "гейма", "геймов"),
}

_UNIT_WORDS = {
    "hockey": ("шайбу", "шайбы", "шайб"),
    "basketball": ("очко", "очка", "очков"),
    "soccer": ("гол", "гола", "голов"),
    "corners": ("угловой", "угловых", "угловых"),
    "tennis": ("гейм", "гейма", "геймов"),
}


def _plural(n: float, forms: tuple[str, str, str]) -> str:
    """1 шайбу / 2 шайбы / 5 шайб — чтобы «Почему» читалось по-человечески."""
    one, few, many = forms
    n = abs(float(n))
    if abs(n - round(n)) > 1e-9:          # 1.6 — дробное, всегда «шайбы/очка»
        return few
    k = int(round(n))
    if k % 10 == 1 and k % 100 != 11:
        return one
    if 2 <= k % 10 <= 4 and not 12 <= k % 100 <= 14:
        return few
    return many


def _short_bet(meta: dict) -> str:
    """Ставка одной строкой без пояснений: «ТБ 1.5 шайб», «гол в периоде»."""
    meta = meta or {}
    sport = meta.get("unit") or meta.get("sport") or "soccer"
    forms = _UNIT_WORDS.get(sport, ("", "", ""))
    m = meta.get("market")
    line = meta.get("line")
    try:
        line = float(line) if line is not None else None
    except (TypeError, ValueError):
        line = None
    # «ТБ 0.5 голов» и «гол в тайме» — одна и та же ставка (хотя бы один гол).
    # Владелец заметил, что две карточки одного смысла подписаны по-разному,
    # поэтому называем одинаково: пока в отрезке пусто, это «гол в тайме/периоде».
    if m == "total_over" and line is not None and line <= 0.5:
        return {"hockey": "гол в периоде", "soccer": "гол в тайме",
                "corners": "гол в отрезке"}.get(sport, "гол в отрезке")
    if m in ("total_over", "total_under") and line:
        side = "ТБ" if m == "total_over" else "ТМ"
        return f"{side} {line:g} {forms[2]}".strip()
    if m == "goal_in_period":
        what = {"hockey": "в периоде", "soccer": "в тайме"}.get(sport, "в отрезке")
        return f"ещё гол {what}" if (line or 0) > 0 else f"гол {what}"
    if m == "btts":
        return "забьёт каждая"
    return _short_bet_text(meta.get("bet_text") or "ставка")


def _short_bet_text(text: str, limit: int = 70) -> str:
    """Осенний вариант: убираем пояснения в скобках и лишние хвосты."""
    t = " ".join((text or "").split())
    out, depth = [], 0
    for ch in t:
        if ch == "(":
            depth += 1
            continue
        if ch == ")":
            depth = max(0, depth - 1)
            continue
        if depth == 0:
            out.append(ch)
    t = "".join(out).replace(" ,", ",").strip(" ,.;")
    t = (t[0].upper() + t[1:]) if t else t
    if len(t) > limit:
        cut = t[:limit]
        t = (cut[:cut.rfind(" ")] + "…") if " " in cut else cut + "…"
    return t


def _enrich(meta: Optional[dict], tilt=None, exp=None, note: str = "") -> Optional[dict]:
    """Дополнить мету тем, из чего строится строка «Почему» в короткой карточке."""
    if not meta:
        return meta
    if not meta.get("signals") and tilt is not None and getattr(tilt, "ok", False):
        meta["signals"] = getattr(tilt, "note", "") or ""
    if meta.get("exp") is None and exp:
        try:
            meta["exp"] = round(float(exp), 2)
        except (TypeError, ValueError):
            pass
    if note and not meta.get("why_extra"):
        meta["why_extra"] = note
    return meta


def _why_line(meta: dict) -> str:
    """«Почему берём»: живые цифры матча + ожидание модели. Коротко, 1 строка."""
    meta = meta or {}
    sport = meta.get("unit") or meta.get("sport") or "soccer"
    forms = _UNIT_WORDS.get(sport, ("", "", ""))
    parts: list[str] = []
    sig = " · ".join(x for x in (meta.get("signals") or "").split(" · ") if x.strip())
    if not sig:
        sig = (meta.get("why_extra") or "").strip()
    if sig:
        # длинную строку режем по границе блоков « · », а не посреди слова:
        # иначе в канале висело «давление 63/37 ·…, по модели ждём»
        if len(sig) > 62:
            cut = sig[:62]
            if " · " in cut:
                cut = cut.rsplit(" · ", 1)[0]
            sig = cut
        sig = sig.rstrip(" ·,….")
        parts.append(sig[0].lower() + sig[1:] if sig else sig)
    exp = meta.get("exp")
    if exp:
        try:
            e = float(exp)
        except (TypeError, ValueError):
            e = 0.0
        if e > 0:
            num = f"{e:.0f}" if e >= 10 else f"{e:.1f}"
            parts.append(f"по модели ждём {num} {_plural(e, forms)}".strip())
    if not parts:
        p = float(meta.get("p") or 0.0)
        if p > 0.02:
            parts.append(f"модель даёт {p * 100:.0f}%")
    return ", ".join(parts[:2])


def _short_text(meta: dict) -> str:
    """Карточка для подписчиков: команды, ставка, деньги и одна строка «почему».

    Полная версия с расчётами уходит владельцу бота в личку — в канале длинные
    полотна люди не читают, им нужна суть и причина.
    """
    if not meta:
        return ""
    sport = meta.get("unit") or meta.get("sport") or "soccer"
    icon = {"basketball": "🏀", "hockey": "🏒", "soccer": "⚽",
            "corners": "🚩", "tennis": "🎾"}.get(sport, "🎯")
    home, away = (meta.get("home") or "").strip(), (meta.get("away") or "").strip()
    h, a = meta.get("h"), meta.get("a")
    score = f"{h}:{a}" if h is not None and a is not None else "—"
    league = (meta.get("league_ru") or "").strip()
    # отрезок обязателен: без него две карточки одного матча (1-й и 2-й тайм)
    # выглядели в канале одинаково, и было не понять, на что ставка
    seg = (meta.get("segment") or meta.get("period_label") or "").strip()
    clock = (meta.get("clock") or "").strip()
    when = " · ".join(x for x in (league, seg,
                                  clock if _clock_is_time(clock) else "") if x)
    seg_h, seg_a = meta.get("seg_h"), meta.get("seg_a")
    if seg_h is not None and len(when) < 42:
        when = f"{when} · счёт отрезка {seg_h}:{seg_a}"

    p = float(meta.get("p") or 0.0)
    price = float(meta.get("market_price") or 0.0)      # реальная цена Pinnacle
    odds = price if price > 0 else ((1.0 / p) if p > 0.02 else 0.0)
    # Округляем цену ДО расчёта выплаты: иначе в карточке стоит «кф 1.74», а
    # выплата посчитана по 1.7355 (1 500 → 2 603 ₽ вместо 2 610 ₽), и подписчик
    # ловит нестыковку на ровном месте.
    odds = round(odds, 2)
    stake = float(meta.get("stake") or config.STAKE_RUB)
    payout = stake * odds if odds else 0.0
    gmark = {"A": "🟢 A · сильная", "B": "🟡 B · рабочая",
             "C": "🟠 C · наблюдение"}.get(meta.get("grade") or "", "")

    lines = [f"{icon} *{home} {score} {away}*".replace("  ", " ").strip()]
    if when:
        lines.append(when)
    variants = meta.get("variants") or []
    if len(variants) >= 2:
        real = float(meta.get("market_price") or 0.0)     # цена Pinnacle на ставку
        lines.append("")
        lines.append("📊 *ВАРИАНТЫ* (линии и кэфы — расчёт модели, берём от "
                     f"{float(config.MIN_ODDS):.2f})")
        for v in variants[:4]:
            vp = float(v.get("p") or 0.0)
            vo = float(v.get("odds") or 0.0)
            # Цифра в списке — всегда РАСЧЁТ модели, а не котировка конторы.
            # Так и подписываем, чтобы никто не принял 1.69 за реальную цену
            # (правило владельца: никаких выдуманных кэфов).
            tail = f" · по модели от {vo:.2f}" if vo else ""
            if vo and vo < float(config.MIN_ODDS) - 1e-9:
                tail += " — не ставим"
            if v.get("pick") and real > 0:
                tail += f" (в конторе {real:.2f})"
            lines.append(f"├ {v.get('label')} — {vp * 100:.0f}%{tail}"
                         + (" ✅" if v.get("pick") else ""))
    elif len(variants) == 1:
        # Владелец спросил, почему одна карточка с вариантами, а другая короткая.
        # Варианты показываем, когда их есть из чего выбирать: остальные давали
        # меньше 3% — писать такое в канал смысла нет. Скажем это прямо.
        lines.append("")
        lines.append("📊 _вариантов было мало: остальные давали меньше 3%_")
    lines.append(f"🎯 БЕРЁМ: {_short_bet(meta)}")
    if odds:
        word = "кф" if price > 0 else "по модели от"
        lines.append(f"💰 {word} {odds:.2f} · {p * 100:.0f}% · "
                     f"{stake:,.0f} ₽ → {payout:,.0f} ₽".replace(",", " "))
        if price > 0 and p > 0.02:
            fair = 1.0 / p
            gap = price / fair - 1.0
            if gap < -0.005:
                lines.append(f"📉 по модели выгодно от {fair:.2f} — сейчас ниже")
            elif gap > 0.005:
                lines.append(f"📉 выгоднее расчётного на {gap * 100:.0f}%")
    if gmark:
        lines.append(gmark)
    why = _why_line(meta)
    if why:
        lines.append(f"Почему: {why}")
    note = (meta.get("review_note") or "").strip()
    if note:
        lines.append(f"⚠️ {note}")
    return "\n".join(lines)


def _mk_meta(g: Game, sport: str, period: int, period_label: str,
             market: str, line: float, pick: str, p: float) -> dict:
    """Описание ставки для последующего подсчёта итога."""
    src = {k: g.ref.get(k) for k in ("league_key", "event_id", "game_id", "tournament")
           if g.ref.get(k) is not None}
    seg_nom = _segment_nom(sport, int(period))
    seg_h = seg_a = None
    if int(period) > 0:                      # счёт именно этого отрезка (если знаем)
        ps = (g.ref or {}).get("period_scores") or {}
        pair = ps.get(int(period)) or ps.get(str(int(period)))
        if pair:
            try:
                seg_h, seg_a = int(pair[0]), int(pair[1])
            except (TypeError, IndexError, ValueError):
                seg_h = seg_a = None
    return {"sport": sport, "game_id": g.id, "period": int(period),
            "period_label": period_label, "market": market,
            "line": float(line), "bet_text": pick, "p": float(p), "src": src,
            # контекст матча — из него собирается короткая карточка для подписчиков
            "home": g.home, "away": g.away, "h": g.home_score, "a": g.away_score,
            "clock": g.clock or "", "league_ru": g.league_ru or g.league,
            "segment": seg_nom, "seg_h": seg_h, "seg_a": seg_a,
            "stake": config.STAKE_RUB}


SEP = "━━━━━━━━━━━━━━━"


def _head(emoji: str, league: str, phase: str, tail: str,
          score: str, subs: list[str]) -> list[str]:
    """Шапка карточки: вид спорта, отрезок, счёт крупно, разрезы по отрезкам."""
    clock = f" · {tail}" if tail else ""
    out = [f"{emoji} *{league}* ┃ ⏱ {phase}{clock}", SEP, f"🔥 *{score}*"]
    out += subs
    return out


def _lead_line(g: Game) -> str:
    """Кто ведёт прямо сейчас — чтобы пост читался без разбора цифр."""
    hs, as_ = g.home_score or 0, g.away_score or 0
    if hs == as_:
        return "⚖️ Счёт ровный"
    if hs > as_:
        return f"🟢 Ведёт {g.home}, +{hs - as_}"
    return f"🟢 Ведёт {g.away}, +{as_ - hs}"


def _count_note(label: str) -> str:
    """Что именно считаем по этой ставке — простыми словами."""
    t = (label or "").lower()
    if "угловых" in t:
        return "сумма угловых за матч против линии"
    if "геймов" in t:
        return "сумма геймов обоих игроков за весь матч"
    if "счёт четверти, не матча" in t or "счёт периода, не матча" in t:
        return "очки только этого отрезка, не всего матча"
    if "обе команды вместе" in t:
        return "сумма двух команд за отрезок"
    if "индивидуальный тотал" in t:
        return "только одна команда, за отрезок"
    if "забьёт каждая" in t:
        return "обе команды должны отличиться за отрезок"
    if "обе команды наберут" in t:
        return "каждая команда должна набрать свою норму"
    if "тотал" in t and "больше" in t:
        return "сумма за отрезок против линии"
    if "гол в" in t or "ещё гол" in t:
        return "хотя бы один гол за отрезок"
    return ""


def _calc_block(items: list[str]) -> list[str]:
    """Расчёт «деревом» — читается быстрее, чем список жирных точек."""
    clean = [i[2:] if i.startswith("• ") else i for i in items]
    out = ["", "📊 *РАСЧЁТ*"]
    for i, t in enumerate(clean):
        out.append(("└ " if i == len(clean) - 1 else "├ ") + t)
    return out


def _money(v: float) -> str:
    """Рубли с пробелами: 1 980 ₽."""
    return f"{v:,.0f}".replace(",", " ") + " ₽"


def _signed_money(v: float) -> str:
    sign = "+" if v >= 0 else "−"
    return sign + _money(abs(v))


def _seg_mean(f, sport: str) -> float:
    """Ожидаемый тотал ОТРЕЗКА целиком (с уже набранным)."""
    if sport == "basketball":
        return float(getattr(f, "exp_points", 0.0) or 0.0)
    return float(getattr(f, "exp_goals", 0.0) or 0.0)


def _total_sd(f, sport: str) -> float:
    """Сигма тотала отрезка — как в модели, чтобы вероятности совпадали с расчётом."""
    sd = float(getattr(f, "sd_total", 0.0) or 0.0)
    if sd > 0:
        return sd
    if sport in ("hockey", "soccer"):
        return max(0.7, math.sqrt(max(0.05, _seg_mean(f, sport))))
    h = float(getattr(f, "home_exp", 0.0) or 0.0)
    a = float(getattr(f, "away_exp", 0.0) or 0.0)
    if h > 0 and a > 0:
        return max(1.5, 0.28 * math.hypot(h, a))
    return max(1.5, 0.20 * _seg_mean(f, sport))


TIERS = (("safe", "🟢 надёжный", 0.12), ("mid", "🟡 средний", 0.05), ("risk", "🔴 риск", 0.0))


def _nb_cdf(k: int, mean: float, sd: float) -> float:
    """P(X ≤ k) для счётного тотала: пуассон или отрицательное биномиальное.

    На голах (среднее 1.3) нормальное приближение завышает «больше» на 5–8 п.п. —
    поэтому считаем честно по дискретному распределению, подобранному под среднее и сигму.
    """
    if k < 0:
        return 0.0
    if k > 200:
        return 1.0
    mean = max(1e-6, mean)
    var = sd * sd
    if var <= mean * 1.02:                     # почти пуассон
        total, term = 0.0, math.exp(-mean)
        for i in range(k + 1):
            if i:
                term *= mean / i
            total += term
        return min(1.0, max(0.0, total))
    r = mean * mean / (var - mean)             # отрицательное биномиальное
    pp = r / (r + mean)
    q = 1.0 - pp
    total, term = 0.0, math.exp(r * math.log(pp))
    for i in range(k + 1):
        if i:
            term *= (i + r - 1.0) / i * q
        total += term
    return min(1.0, max(0.0, total))


def _prob_over(line: float, mean: float, sd: float, discrete: bool = False) -> float:
    """Вероятность «больше линии» — дискретно для голов и угловых."""
    if discrete:
        return min(0.99, max(0.01, 1.0 - _nb_cdf(int(math.floor(line)), mean, sd)))
    return min(0.99, max(0.01, 1.0 - _norm_cdf(line, mean, sd)))


def _prob_under(line: float, mean: float, sd: float, discrete: bool = False) -> float:
    if discrete:
        return min(0.99, max(0.01, _nb_cdf(int(math.floor(line)), mean, sd)))
    return min(0.99, max(0.01, _norm_cdf(line, mean, sd)))


def _is_count(sport: str) -> bool:
    """Голы и угловые — счётные величины: для них считаем дискретно."""
    return sport in ("soccer", "hockey")


def _q(p: float) -> float:
    """Обратная функция нормального распределения (квантиль)."""
    return statistics.NormalDist().inv_cdf(min(0.999, max(0.001, p)))


def _line_for(mean: float, sd: float, step: float, target: float, under: bool,
             discrete: bool = False) -> float:
    """Линия, при которой вероятность ставки равна target (с учётом шага линий)."""
    s = 1.0 if step < 1.0 else step          # у голов линии только x.5
    lo = 0.30 if step < 1.0 else 0.42        # у голов линии редкие: допускаем более жирные
    x = mean + sd * _q(target if under else 1.0 - target)
    for _ in range(12):
        line = (math.ceil(x / s) * s - 0.5) if under else (math.floor(x / s) * s + 0.5)
        p = _prob_under(line, mean, sd, discrete) if under else _prob_over(line, mean, sd, discrete)
        if p > _P_CAP:                       # кэф ниже минимума — отодвигаем линию дальше
            x += -s if under else s
            continue
        if p < lo:                           # слишком жирно — подтягиваем ближе
            x += s if under else -s
            continue
        return line
    return (math.ceil(x / s) * s - 0.5) if under else (math.floor(x / s) * s + 0.5)


def _legs_by_prob(mean: float, sd: float, step: float, stake: int,
                  specs: list[tuple[str, str, float]], under: bool = False,
                  discrete: bool = False) -> list[dict]:
    """Лестница линий: каждая ступень — своя вероятность и свой кэф (не ниже MIN_ODDS)."""
    out: list[dict] = []
    seen: set[float] = set()
    s = 1.0 if step < 1.0 else step
    for key, name, target in specs:
        line = _line_for(mean, sd, step, target, under, discrete)
        while line in seen:                 # ступени не должны совпадать
            line = line - s if under else line + s
        if line <= 0:
            continue
        p = _prob_under(line, mean, sd, discrete) if under else _prob_over(line, mean, sd, discrete)
        p = min(0.95, max(0.03, p))
        odds = 1.0 / p
        if odds < MIN_ODDS - 1e-9 or p < 0.28:
            continue                       # мелкий кэф или совсем лотерея
        name = ("🟢 надёжный" if p >= 0.60 else "🟡 средний" if p >= 0.52
                else "🟠 пожирнее" if p >= 0.45 else "🔴 риск")
        seen.add(line)
        out.append({"key": key, "name": name, "line": round(line, 1), "p": p,
                    "odds": odds, "payout": stake * odds,
                    "profit": stake * (odds - 1.0), "stake": stake})
    return out


OVER_SPECS_TWO = [("safe", "🟢 надёжный", 0.55), ("risk", "🔴 риск", 0.38)]
OVER_SPECS_THREE = [("safe", "🟢 надёжный", 0.64), ("mid", "🟡 средний", 0.55),
                    ("risk", "🔴 риск", 0.46)]


def _ladder(mean: float, sd: float, step: float, stake: int,
            discrete: bool = False) -> list[dict]:
    """Варианты линии на «больше»: у очков — три, у голов — две (линии там x.5)."""
    specs = OVER_SPECS_TWO if step < 1.0 else OVER_SPECS_THREE
    return _legs_by_prob(mean, sd, step, stake, specs, discrete=discrete)


def _ladder_from_lines(lines: list[float], mean: float, sd: float, stake: int,
                       discrete: bool = False, under: bool = False) -> list[dict]:
    """Лестница ровно по тем линиям, которые есть в конторе.

    Зачем: модель называет линию 50.5, а у конторы на этот отрезок стоят 47.5 и
    49.5. Цена не находилась, и карточка уходила с расчётным кэфом («по модели
    от 1.55») — то есть с цифрой, которой в конторе нет. Теперь вероятности
    считаются для линий конторы, и ставка встаёт на реальную цену.
    """
    out: list[dict] = []
    seen: set[float] = set()
    for raw in sorted({round(float(x), 1) for x in lines if x is not None}):
        if raw <= 0 or raw in seen:
            continue
        seen.add(raw)
        p = (_prob_under(raw, mean, sd, discrete) if under
             else _prob_over(raw, mean, sd, discrete))
        p = min(0.95, max(0.03, p))
        odds = 1.0 / p
        if odds < MIN_ODDS - 1e-9 or p < 0.28:
            continue
        name = ("🟢 надёжный" if p >= 0.60 else "🟡 средний" if p >= 0.52
                else "🟠 пожирнее" if p >= 0.45 else "🔴 риск")
        out.append({"key": f"mkt{raw}", "name": name, "line": raw, "p": p,
                    "odds": odds, "payout": stake * odds,
                    "profit": stake * (odds - 1.0), "stake": stake})
    return out


def _ladder_block(legs: list[dict], main_line: Optional[float] = None,
                  title: str = "тотал отрезка", under: bool = False) -> list[str]:
    """Блок «варианты на сумму» — три линии с вероятностью, кф и выплатой."""
    if not legs:
        return []
    stake = legs[0].get("stake") or config.STAKE_RUB
    out = ["", f"💵 *ВАРИАНТЫ НА {_money(stake)}* · {title}"]
    for i, leg in enumerate(legs):
        last = i == len(legs) - 1
        same = main_line is not None and abs(leg["line"] - main_line) < 1e-6
        tail = " ← как в ставке выше" if same else ""
        out.append(f"{'└' if last else '├'} {leg['name']} · {'меньше' if under else 'больше'} "
                   f"{leg['line']:.1f} · "
                   f"{pct(leg['p'])} · кф {leg['odds']:.2f} → *{_money(leg['payout'])}*{tail}")
    out.append("_кф и выплата — по вероятности модели; в конторе цифры будут чуть скромнее_")
    return out


def _prefer_strongest(pick: str, p_pick: float, short: str, pick_meta: dict,
                      cands: list, sport: str, already_shrunk: bool = False
                      ) -> tuple[str, float, str, dict]:
    """Ставка = самый вероятный вариант, по которому кэф не ниже MIN_ODDS.

    _apply_selection иногда подменяет рынок линией тотала (цель — вероятность
    около 60%), и в карточке оказывается ставка слабее варианта из списка
    (30.12: футбол — в «БЕРЁМ» тотал 1.5 с 43%, а ИТБ гостей 46%).
    Владелец попросил брать самый высокий процент — здесь это и правим.
    """
    cur = float((pick_meta or {}).get("p") or p_pick or 0.0)
    best = None
    for item in cands or []:
        try:
            label, pp, sh, m = item[0], float(item[1]), item[2], item[3]
        except (TypeError, ValueError, IndexError):
            continue
        if not already_shrunk:
            pp = _shrink(pp, sport)
        if pp > _P_CAP + 1e-9 or pp <= cur + 1e-6:
            continue
        if 1.0 / pp < MIN_ODDS - 1e-9:
            continue
        if best is None or pp > best[1]:
            best = (label, pp, sh, m)
    if not best:
        return pick, p_pick, short, pick_meta
    label, pp, sh, m = best
    merged = dict(m, p=pp, stake=config.STAKE_RUB,
                  legs=(pick_meta or {}).get("legs"),
                  grade=(pick_meta or {}).get("grade"),
                  signals=(pick_meta or {}).get("signals", ""),
                  exp=(pick_meta or {}).get("exp"))
    return label, pp, sh, merged


def _pick_block(pick: str, p: float, short: str,
                alts: list[tuple[str, float, str]],
                meta: Optional[dict] = None) -> list[str]:
    """Блок «БЕРЁМ» + список вариантов, из которых выбирали.

    Владелец 30.12 попросил показывать в посте все варианты с процентами, чтобы
    подписчик видел, из чего выбирали, а не одну строчку. Список кладём в мету
    (meta["variants"]) — из неё его рисует короткая карточка для канала.
    """
    raw_alts = list(alts or [])
    if meta is not None:
        rows = []
        if pick:
            sh = (str(short) if short else "").strip()
            rows.append((sh if len(sh) >= 10 else pick, float(p), True))
        for a in raw_alts:
            try:
                label = str(a[0])
                sh = (str(a[2]) if len(a) > 2 and a[2] else "").strip()
                # короткая метка («ИТБ Seattle Kraken 0.5») читается лучше полной
                # фразы, но совсем короткие («ТБ 1.5») оставляем развёрнутыми
                rows.append((sh if len(sh) >= 10 else label, float(a[1]), False))
            except (TypeError, ValueError, IndexError):
                continue
        rows.sort(key=lambda x: -x[1])          # сверху самый вероятный
        seen: set[str] = set()                  # одна и та же ставка не дважды
        uniq = []
        for l, pp, sel in rows:
            k = str(l).strip().lower()
            if k in seen:
                continue
            seen.add(k)
            uniq.append((l, pp, sel))
        rows = uniq
        meta["variants"] = [{"label": l,
                             "p": round(max(0.0, min(0.999, pp)), 4),
                             "pick": bool(sel),
                             "odds": round(1.0 / pp, 2) if pp > 0.02 else 0.0}
                            for l, pp, sel in rows if pp > 0.02][:5]
    alts = [a for a in raw_alts if a[1] > 0.02 and 1.0 / a[1] >= MIN_ODDS - 1e-9]
    if not pick:
        best = sorted(alts, key=lambda x: -x[1])[:2]
        lines = ["", "🎯 *БЕРЁМ: ПРОПУСК*",
                 "😐 Явного перевеса нет — этот отрезок лучше не ставить."]
        if best:
            lines.append("🧩 Если всё же играть: " + " ▫️ ".join(
                f"{l} — {pct(pp)}" for l, pp, *_ in best))
        return lines
    mark = "🟢" if p >= 0.60 else ("🟡" if p >= 0.53 else "🟠")
    lines = ["", f"🎯 *БЕРЁМ: {pick}*"]
    note = _count_note(pick)
    if note:
        lines.append(f"📌 Считаем: {note}")
    lines.append(f"💰 по модели от {_odds(p)} ┃ 🎲 {pct(p)} ┃ {mark} {_confidence_word(p)}")
    alt_txt = [f"{l} — {pct(pp)}" for l, pp, *_ in alts if pp >= 0.35][:2]
    if alt_txt:
        lines.append("🧩 Ещё на столе: " + " ▫️ ".join(alt_txt))
    return lines


def _clock_is_time(clock: str) -> bool:
    """«12:34» — да, «1-й период» — нет."""
    parts = (clock or "").strip().split(":")
    return len(parts) == 2 and all(p.strip().isdigit() for p in parts)


def _hockey_period_text(g: Game, f: SegmentForecast, period: int,
                        periods: dict[int, tuple[int, int]],
                        tilt: signals.Tilt = None, mb: Optional[dict] = None,
                        parts: int = 3,
                        market_lines: Optional[list[float]] = None) -> str:
    nom = _period_nom(period, "hockey")
    na, prep, gen = _period_forms(period, "hockey")
    gp = periods.get(period, (0, 0))
    subs = []
    pl = _by_periods_line(periods, "hockey", 3)
    if pl:
        subs.append(f"📈 {pl}")
    subs.append(_lead_line(g))
    if sum(gp):
        subs.append(f"⏱ В периоде {gp[0]}:{gp[1]}")
    if f.note:
        subs.append(f"ℹ️ _{f.note}_")
    tail = f"осталось {g.clock}" if (g.clock and _clock_is_time(g.clock) and not f.note) else ""
    score = g.score_str.replace(":", " : ")
    lines = _head("🏒", g.league_ru, nom, tail, f"{g.home} {score} {g.away}", subs)

    r = max(0.0, f.exp_remaining)
    p_any = (1 - math.exp(-r)) if f.scored else f.p_any_goal
    if f.scored:
        total_label = f"тотал {gen} больше {f.scored + 1.5:.1f}"
        p_total = 1 - math.exp(-r) * (1 + r)
    else:
        total_label = f"тотал {gen} больше 1.5"
        p_total = f.p_over_1_5
    goal_label = f"ещё гол до конца {gen}" if f.scored else f"гол в {prep}"
    if not sum(gp or (0, 0)):          # «обе забросят» — только пока период пустой
        cands_btts = ("забьёт каждая команда", f.p_btts, "ОЗ",
                      _mk_meta(g, "hockey", period, gen, "btts", 0.5,
                               "забьёт каждая команда", f.p_btts))
    else:
        cands_btts = None

    cands = [
        (total_label, p_total, f"ТБ {f.scored + 1.5:.1f}" if f.scored else "ТБ 1.5",
         _mk_meta(g, "hockey", period, gen, "total_over",
                  f.scored + 1.5 if f.scored else 1.5, total_label, p_total)),
        (goal_label, p_any, "",
         _mk_meta(g, "hockey", period, gen, "goal_in_period", sum(gp or (0, 0)),
                  goal_label, p_any)),
        ("гол в ближ. 5 мин", f.p_goal_next_5, "",
         _mk_meta(g, "hockey", period, gen, "goal_next5", 0.5, "гол в ближ. 5 мин", f.p_goal_next_5)),
    ]
    if cands_btts:
        cands.insert(2, cands_btts)
    # Индивидуальные тоталы команд (просьба владельца 30.12): «ИТБ 0.5 шайбы»
    # показываем, пока команда в этом периоде ещё не забила — иначе рынок уже
    # выигран заранее и это пустышка.
    seg_h, seg_a = (gp or (0, 0))
    rem_home = max(0.0, float(getattr(f, "home_exp", 0.0)) - seg_h)
    rem_away = max(0.0, float(getattr(f, "away_exp", 0.0)) - seg_a)
    if seg_h == 0 and rem_home > 0.01:
        it_home = 1 - math.exp(-rem_home)
        cands.append((f"индивидуальный тотал {g.home} больше 0.5 шайбы в {prep}",
                      it_home, f"ИТБ {g.home} 0.5",
                      _mk_meta(g, "hockey", period, gen, "it_home_over", 0.5,
                               f"индивидуальный тотал {g.home} больше 0.5 шайбы в {prep}",
                               it_home)))
    if seg_a == 0 and rem_away > 0.01:
        it_away = 1 - math.exp(-rem_away)
        cands.append((f"индивидуальный тотал {g.away} больше 0.5 шайбы в {prep}",
                      it_away, f"ИТБ {g.away} 0.5",
                      _mk_meta(g, "hockey", period, gen, "it_away_over", 0.5,
                               f"индивидуальный тотал {g.away} больше 0.5 шайбы в {prep}",
                               it_away)))
    # вероятности хоккея сжимаем по калибровке: и выбор ставки, и кэфы — от честной p
    hfloor = max(config.MIN_P_CARD, float(config.SPORT_MIN_P.get("hockey", 0.0)))  # 0.36 в режиме покрытия
    shrunk = []
    for label, pp, sh, m in cands:
        ps = _shrink(max(0.0, min(0.999, float(pp))), "hockey")
        shrunk.append((label, ps, sh, dict(m, p=ps)))
    good = [c for c in shrunk if hfloor <= c[1] <= _P_CAP]
    if good:
        best = max(good, key=lambda x: x[1])
        pick, p_pick, short, pick_meta = best[0], best[1], best[2], best[3]
    else:
        pick, p_pick, short, pick_meta = _pick([])      # пусто → карточка будет «ПРОПУСК»
    alts = sorted([c for c in shrunk if c[0] != pick and c[1] >= hfloor], key=lambda x: -x[1])

    pick, p_pick, short, pick_meta = _prefer_strongest(
        pick, p_pick, short, pick_meta, shrunk, "hockey", already_shrunk=True)
    lines += _pick_block(pick, p_pick, short, alts, pick_meta)
    legs = _ladder(_seg_mean(f, "hockey"), _total_sd(f, "hockey"), 0.5, config.STAKE_RUB, True)
    if market_lines:
        snapped = _ladder_from_lines(market_lines, _seg_mean(f, "hockey"),
                                     _total_sd(f, "hockey"), config.STAKE_RUB,
                                     discrete=True)
        if snapped:
            legs = snapped
    legs = _reodds([dict(l, p=_shrink(float(l["p"]), "hockey")) for l in legs],
                   config.STAKE_RUB)
    if pick_meta:
        pick_meta = dict(pick_meta, legs=legs, stake=config.STAKE_RUB)
        gp_now = sum(gp or (0, 0))
        note = (f"в периоде уже {gp_now} {_plural(gp_now, _UNIT_NOM['hockey'])}"
                if gp_now else "голов в периоде пока нет")
        _enrich(pick_meta, tilt, (f.exp_remaining if f.scored else f.exp_goals), note)
    lines += _ladder_block(legs, (pick_meta or {}).get("line"),
                           under=((pick_meta or {}).get("market") == "total_under"))
    items = []
    if f.scored:
        items.append(f"Ждём голов за остаток {gen}: ~{f.exp_remaining:.2f} "
                     f"(в периоде уже {sum(gp)})")
        items.append(f"Ещё гол до конца {gen}: {pct(p_any)}")
    else:
        items.append(f"Ждём голов в {prep}: {f.exp_goals:.2f}")
        items.append(f"Гол в {prep}: {pct(p_any)}")
        items.append(f"Тотал > 1.5: {pct(p_total)}")
    items += [
        f"Забьёт каждая команда: {pct(f.p_btts)}",
        f"⚡ Гол в ближ. 5 мин: {pct(f.p_goal_next_5)} · 10 мин: {pct(f.p_goal_next_10)}",
    ]
    lines += _calc_block(items)
    lines += ["", DISCLAIMER]
    return "\n".join(lines), pick_meta


def _hockey_period_goal_text(g: Game, f: SegmentForecast, period: int,
                             goals_in_period: tuple[int, int]) -> str:
    na, prep, gen = _period_forms(period, "hockey")
    r = max(0.0, f.exp_remaining)
    p_any = 1 - math.exp(-r)
    scored = goals_in_period[0] + goals_in_period[1]
    total_label = f"тотал {gen} больше {scored + 1.5:.1f}"
    p_total = 1 - math.exp(-r) * (1 + r)
    cands = [
        (total_label, p_total, f"ТБ {scored + 1.5:.1f}",
         _mk_meta(g, "hockey", period, gen, "total_over", scored + 1.5, total_label, p_total)),
        (f"ещё гол до конца {gen}", p_any, "",
         _mk_meta(g, "hockey", period, gen, "goal_in_period", scored,
                  f"ещё гол до конца {gen}", p_any)),
    ]
    pick, p_pick, short, pick_meta = _pick(cands)
    alts = sorted([c for c in cands if c[0] != pick], key=lambda x: -x[1])
    score = g.score_str.replace(":", " : ")
    lines = _head("🚨", g.league_ru, f"гол в {gen}", "",
                  f"{g.home} {score} {g.away}",
                  [f"⏱ В периоде {goals_in_period[0]}:{goals_in_period[1]}", _lead_line(g)])
    legs = _ladder(_seg_mean(f, "hockey"), _total_sd(f, "hockey"), 0.5, config.STAKE_RUB)
    legs, pick_meta, grade = _apply_selection(
        f, "hockey", legs, pick_meta, tilt, float(sum(periods.get(period, (0, 0)))),
        mb=mb, step=0.5,
        meta_factory=lambda line, p, market="total_over": _mk_meta(
            g, "hockey", period, gen, market, line,
            f"тотал {gen} {'меньше' if market == 'total_under' else 'больше'} {line:.1f}", p))
    pick, short = _sync_pick(pick, short, pick_meta)
    p_pick = float((pick_meta or {}).get("p") or p_pick)
    lines += _pick_block(pick, p_pick, short, alts, pick_meta)
    lines += _ladder_block(legs, (pick_meta or {}).get("line"),
                           under=((pick_meta or {}).get("market") == "total_under"))
    hmean = _seg_mean(f, "hockey")
    hsd = _total_sd(f, "hockey")
    lines += _calc_block(_selection_line(pick_meta) + _market_line(mb) + [
        f"Тотал периода > 1.5: {pct(_prob_over(1.5, hmean, hsd, True))} · "
        f"< 1.5: {pct(_prob_under(1.5, hmean, hsd, True))}",
        f"Ещё гол: {pct(p_any)} · ждём ещё ~{f.exp_remaining:.2f}",
        f"Тотал {gen} > {scored + 1.5:.1f}: {pct(p_total)}",
        f"⚡ Гол в ближ. 5 мин: {pct(f.p_goal_next_5)} · 10 мин: {pct(f.p_goal_next_10)}",
    ])
    lines += ["", DISCLAIMER]
    return "\n".join(lines), pick_meta


def _basketball_text(g: Game, f: QuarterForecast, period: int, periods: int,
                     update: bool = False, tilt: signals.Tilt = None,
                     mb: Optional[dict] = None,
                     market_lines: Optional[list[float]] = None) -> str:
    nom = _period_nom(period, "basketball", periods)
    na, prep, gen = _period_forms(period, "basketball", periods)
    subs = []
    pl = _by_periods_line(g.ref.get("period_scores") or {}, "basketball", min(periods, 4))
    if pl:
        subs.append(f"📈 {pl}")
    subs.append(_lead_line(g))
    if f.note:
        subs.append(f"ℹ️ _{f.note}_")
    tail = f"осталось {g.clock}" if (g.clock and not f.note) else ""
    score = g.score_str.replace(":", " : ")
    lines = _head("🏀", g.league_ru, nom, tail, f"{g.home} {score} {g.away}", subs)

    ps = g.ref.get("period_scores") or {}
    pts = ps.get(period) or (0, 0)
    if f.scored:
        exp_line = (f"• Ждём очков в {prep}: {f.exp_points:.0f} "
                    f"(хозяева {f.home_exp:.0f} / гости {f.away_exp:.0f}; "
                    f"уже {pts[0]}:{pts[1]} + ~{f.exp_remaining:.0f})")
    else:
        exp_line = (f"• Ждём очков в {prep}: {f.exp_points:.0f} "
                    f"(хозяева {f.home_exp:.0f} / гости {f.away_exp:.0f})")

    # «кто больше» — это счёт САМОЙ четверти (не исход матча!), пишем это явно
    if f.p_home_more >= f.p_away_more:
        winner_label = f"{g.home} больше очков, чем {g.away}, в {prep} (счёт четверти, не матча)"
        p_winner = f.p_home_more
    else:
        winner_label = f"{g.away} больше очков, чем {g.home}, в {prep} (счёт четверти, не матча)"
        p_winner = f.p_away_more
    total_label = f"тотал {gen} больше {f.line_low:.1f} (обе команды вместе)"
    both_label = f"обе команды наберут {f.team_line:.0f}+ в {prep}"
    home_it = f"индивидуальный тотал {g.home} больше {f.home_line:.1f} в {prep}"
    away_it = f"индивидуальный тотал {g.away} больше {f.away_line:.1f} в {prep}"

    cands = [
        (total_label, f.p_over_low, f"ТБ {f.line_low:.1f} (сумма двух)",
         _mk_meta(g, "basketball", period, gen, "total_over", f.line_low, total_label, f.p_over_low)),
        (home_it, f.p_home_over, f"ИТБ {g.home} {f.home_line:.1f}",
         _mk_meta(g, "basketball", period, gen, "it_home_over", f.home_line, home_it, f.p_home_over)),
        (away_it, f.p_away_over, f"ИТБ {g.away} {f.away_line:.1f}",
         _mk_meta(g, "basketball", period, gen, "it_away_over", f.away_line, away_it, f.p_away_over)),
        (winner_label, p_winner,
         (f"{g.home} больше в {prep}" if f.p_home_more >= f.p_away_more
          else f"{g.away} больше в {prep}"),
         _mk_meta(g, "basketball", period, gen,
                  "home_more" if f.p_home_more >= f.p_away_more else "away_more", 0.0,
                  winner_label, p_winner)),
        (both_label, f.p_both_min, f"обе наберут {f.team_line:.0f}+",
         _mk_meta(g, "basketball", period, gen, "both_min", f.team_line, both_label, f.p_both_min)),
    ]
    pick, p_pick, short, pick_meta = _pick(cands)
    alts = sorted([c for c in cands if c[0] != pick], key=lambda x: -x[1])

    legs = _ladder(_seg_mean(f, "basketball"), _total_sd(f, "basketball"), 1.0, config.STAKE_RUB)
    ps_now = (g.ref.get("period_scores") or {}).get(period) or (0, 0)
    legs, pick_meta, grade = _apply_selection(
        f, "basketball", legs, pick_meta, tilt, float(sum(ps_now)), mb=mb, step=1.0,
        market_lines=market_lines,
        meta_factory=lambda line, p, market="total_over": _mk_meta(
            g, "basketball", period, gen, market, line,
            f"тотал {gen} {'меньше' if market == 'total_under' else 'больше'} {line:.1f}"
            f" (обе команды вместе)", p))
    pick, short = _sync_pick(pick, short, pick_meta)
    if short.startswith(("ТБ", "ТМ")):
        short += " (сумма двух)"
    p_pick = float((pick_meta or {}).get("p") or p_pick)
    pick, p_pick, short, pick_meta = _prefer_strongest(
        pick, p_pick, short, pick_meta, cands, "basketball")
    lines += _pick_block(pick, p_pick, short, alts, pick_meta)
    lines += _ladder_block(legs, (pick_meta or {}).get("line"),
                           under=((pick_meta or {}).get("market") == "total_under"))
    clock = g.clock or ""
    window_label = (f"Очки за остаток ({clock})" if f.remaining_min < 5.0 and clock
                    else "Очки в ближ. 5 мин")
    lines += _calc_block(_selection_line(pick_meta) + _market_line(mb) + [
        exp_line,
        f"Тотал > {f.line_low:.1f}: "
        f"{pct(_prob_over(f.line_low, _seg_mean(f, 'basketball'), _total_sd(f, 'basketball')))} · "
        f"> {f.line_high:.1f}: "
        f"{pct(_prob_over(f.line_high, _seg_mean(f, 'basketball'), _total_sd(f, 'basketball')))}",
        f"Каждая наберёт {f.team_line:.0f}+: {pct(f.p_both_min)}",
        f"🏠 {g.home}: ждём {f.home_exp:.0f} · ИТБ {f.home_line:.1f} — {pct(f.p_home_over)}",
        f"✈️ {g.away}: ждём {f.away_exp:.0f} · ИТБ {f.away_line:.1f} — {pct(f.p_away_over)}",
        f"⚔️ Кто больше в {prep}: {g.home} {pct(f.p_home_more)} / {g.away} {pct(f.p_away_more)}",
        f"⚡ {window_label}: ~{f.exp_next_5:.0f} · P(≥{f.next_5_line:.0f}): {pct(f.p_next_5_over)}",
    ] + _basket_extra_lines(tilt, f, g))
    lines += ["", DISCLAIMER]
    return "\n".join(lines), pick_meta


def _basket_extra_lines(tilt: Optional[signals.Tilt], f, g: Game) -> list[str]:
    """Темп, фолы и трёшки — то, чего не видно в счёте, но что двигает тотал."""
    if not tilt or not tilt.ok:
        return []
    ex = tilt.extra or {}
    out: list[str] = []
    pace = ex.get("pace")
    if pace:
        out.append(f"🏃 Темп: {pace:.0f} владений/48 · норма 100 — "
                   f"{'быстрее' if pace >= 100 else 'медленнее'} модели")
    fouls = ex.get("fouls")
    if fouls:
        out.append(f"🧱 Фолы: {fouls[0]:.0f}:{fouls[1]:.0f} — "
                   f"{'много штрафных' if fouls[0] + fouls[1] >= 12 else 'игра чистая'}")
    threes = ex.get("threes_made")
    if threes:
        both = min(0.9, (threes[0] + threes[1] + 2) / 12.0)
        out.append(f"🎯 Трёхочковых: {threes[0]:.0f}:{threes[1]:.0f} · обе забьют 5+ — {pct(both)}")
    return out


def _soccer_half_text(g: Game, f: SegmentForecast, half: int, elapsed: float,
                      tilt: signals.Tilt = None, mb: Optional[dict] = None) -> str:
    h = "1-й" if half == 1 else "2-й"
    h_prep = "1-м" if half == 1 else "2-м"
    tail = g.clock or (f"{int(elapsed)}'" if elapsed else "")
    score = g.score_str.replace(":", " : ")
    lines = _head("⚽", g.league_ru, f"{h} тайм", tail,
                  f"{g.home} {score} {g.away}", [_lead_line(g)])

    p_any_rem = 1 - math.exp(-max(0.0, f.exp_remaining))
    # Если в тайме уже забито, ставки «гол в тайме» и «тотал больше 1.5» выиграны
    # заранее — это пустышка, а не прогноз (29.12 такая карточка вышла при 4:0 и
    # трёх голах во 2-м тайме). Сдвигаем линии на уже забитое: играем «ещё гол»
    # и «ещё минимум два гола до конца тайма».
    scored_now = int(f.scored or 0)
    rem = max(0.0, f.exp_remaining)
    p_two_more = 1 - math.exp(-rem) * (1 + rem)      # P(ещё минимум два гола)
    total_line = scored_now + 1.5
    p_total = p_two_more if scored_now else f.p_over_1_5
    total_label = f"тотал {half}-го тайма больше {total_line:.1f}"
    goal_label = "ещё гол до конца тайма" if scored_now else f"гол в {h_prep} тайме"
    hl = f"{half}-го тайма"
    cands = [
        (total_label, p_total, f"ТБ {total_line:.1f}",
         _mk_meta(g, "soccer", half, hl, "total_over", total_line, total_label, p_total)),
        (goal_label, p_any_rem, "",
         _mk_meta(g, "soccer", half, hl, "goal_in_period", scored_now, goal_label, p_any_rem)),
    ]
    if not scored_now:      # «обе забьют» в тайме осмысленно, только пока 0
        cands.append(("забьёт каждая команда", f.p_btts, "ОЗ",
                      _mk_meta(g, "soccer", half, hl, "btts", 0.5,
                               "забьёт каждая команда", f.p_btts)))
    # Индивидуальные тоталы команд в тайме (просьба владельца 30.12). Пока в
    # тайме пусто, ожидание на остаток делим между командами по их силе.
    if not scored_now and f.exp_goals > 0.05 and rem > 0.01:
        share_h = float(getattr(f, "home_exp", 0.0)) / float(f.exp_goals)
        share_a = float(getattr(f, "away_exp", 0.0)) / float(f.exp_goals)
        for team, share, market in ((g.home, share_h, "it_home_over"),
                                    (g.away, share_a, "it_away_over")):
            lam = max(0.0, rem * share)
            if lam <= 0.01:
                continue
            p_it = 1 - math.exp(-lam)
            label = f"индивидуальный тотал {team} больше 0.5 гола в {h_prep} тайме"
            cands.append((label, p_it, f"ИТБ {team} 0.5",
                          _mk_meta(g, "soccer", half, hl, market, 0.5, label, p_it)))
    pick, p_pick, short, pick_meta = _pick(cands)
    alts = sorted([c for c in cands if c[0] != pick], key=lambda x: -x[1])

    legs = _ladder(_seg_mean(f, "soccer"), _total_sd(f, "soccer"), 0.5, config.STAKE_RUB)
    scored_half = float(getattr(f, "scored", 0) or 0)
    legs, pick_meta, grade = _apply_selection(
        f, "soccer", legs, pick_meta, tilt, scored_half, mb=mb, step=0.5,
        meta_factory=lambda line, p, market="total_over": _mk_meta(
            g, "soccer", half, hl, market, line,
            f"тотал {half}-го тайма {'меньше' if market == 'total_under' else 'больше'} {line:.1f}",
            p),
        preserve_market=bool(scored_now))
    pick, short = _sync_pick(pick, short, pick_meta)
    p_pick = float((pick_meta or {}).get("p") or p_pick)
    pick, p_pick, short, pick_meta = _prefer_strongest(
        pick, p_pick, short, pick_meta, cands, "soccer")
    lines += _pick_block(pick, p_pick, short, alts, pick_meta)
    lines += _ladder_block(legs, (pick_meta or {}).get("line"),
                           under=((pick_meta or {}).get("market") == "total_under"))
    smean = _seg_mean(f, "soccer")
    ssd = _total_sd(f, "soccer")
    lines += _calc_block(_selection_line(pick_meta) + _market_line(mb) + [
        f"Ждём голов в {h_prep} тайме: {f.exp_goals:.2f} "
        f"(из них за оставшееся время: {f.exp_remaining:.2f})",
        f"Гол в тайме: {pct(f.p_any_goal)}",
        f"Тотал тайма > 1.5: {pct(_prob_over(1.5, smean, ssd, True))} · "
        f"< 1.5: {pct(_prob_under(1.5, smean, ssd, True))}",
        f"Забьёт каждая команда: {pct(f.p_btts)}",
        f"⚡ Гол в ближ. 5 мин: {pct(f.p_goal_next_5)} · 10 мин: {pct(f.p_goal_next_10)}",
    ])
    lines += ["", DISCLAIMER]
    return "\n".join(lines), pick_meta


def _soccer_goal_text(g: Game, f: SegmentForecast, half: int) -> str:
    h = "1-й" if half == 1 else "2-й"
    p_any_rem = 1 - math.exp(-max(0.0, f.exp_remaining))
    total_label = f"тотал {half}-го тайма больше {f.scored + 1.5:.1f}"
    hl = f"{half}-го тайма"
    # Вероятность считаем ДЛЯ СВОЕЙ линии: при уже забитом голе линия 2.5 — это
    # «ещё минимум два», а не «тотал тайма выше 1.5». Раньше сюда подставлялась
    # p для 1.5, и карточка обещала 60% на тотал 2.5 при ожидании 1.0 гола.
    rem_ = max(0.0, f.exp_remaining)
    p_total_line = (1 - math.exp(-rem_) * (1 + rem_)) if f.scored else f.p_over_1_5
    cands = [(total_label, p_total_line, f"ТБ {f.scored + 1.5:.1f}",
              _mk_meta(g, "soccer", half, hl, "total_over", f.scored + 1.5, total_label,
                       p_total_line)),
             ("ещё гол до конца тайма", p_any_rem, "",
              _mk_meta(g, "soccer", half, hl, "goal_in_period", int(f.scored or 0),
                       "ещё гол до конца тайма", p_any_rem))]
    pick, p_pick, short, pick_meta = _pick(cands)
    alts = sorted([c for c in cands if c[0] != pick], key=lambda x: -x[1])
    score = g.score_str.replace(":", " : ")
    subs = [_lead_line(g)]
    if int(f.scored or 0) > int(g.home_score or 0) + int(g.away_score or 0):
        subs.append("⏱ табло ещё не обновилось — гол был мгновением раньше")
    lines = _head("🚨", g.league_ru, f"гол в {h} тайме", "",
                  f"{g.home} {score} {g.away}", subs)
    lines += _pick_block(pick, p_pick, short, alts, pick_meta)
    legs = _ladder(_seg_mean(f, "soccer"), _total_sd(f, "soccer"), 0.5, config.STAKE_RUB)
    if pick_meta:
        pick_meta = dict(pick_meta, legs=legs, stake=config.STAKE_RUB)
        # «ждём 1.1 гола» относится к ОСТАВШЕМУСЯ времени, а не ко всему тайму:
        # без пояснения строка «уже 0, ждём 1.1» выглядела как противоречие
        h_prep = "1-м" if half == 1 else "2-м"
        rem_secs = _period_remaining_secs(g)
        rem_txt = f", осталось ~{max(1, int(rem_secs // 60))} мин" if rem_secs else ""
        _enrich(pick_meta, None, f.exp_remaining,
                f"в {h_prep} тайме уже {int(f.scored)}{rem_txt}")
    lines += _ladder_block(legs, (pick_meta or {}).get("line"),
                           under=((pick_meta or {}).get("market") == "total_under"))
    lines += _calc_block([
        f"Ждём ещё голов: ~{f.exp_remaining:.2f}",
        f"Ещё гол: {pct(p_any_rem)}",
        f"⚡ Гол в ближ. 5 мин: {pct(f.p_goal_next_5)} · 10 мин: {pct(f.p_goal_next_10)}",
    ])
    lines += ["", DISCLAIMER]
    return "\n".join(lines), pick_meta


# ---------------------------------------------------------------------------
# Прогнозы: сбор данных
# ---------------------------------------------------------------------------

def _period_remaining_secs(g: Game) -> Optional[int]:
    """Секунды до конца периода из часов вида «12:34» (ESPN отдаёт остаток)."""
    clock = (g.clock or "").strip()
    if ":" in clock:
        try:
            mm, ss = clock.split(":", 1)
            return int(mm) * 60 + int(ss)
        except ValueError:
            return None
    try:                     # ESPN иногда отдаёт «0.0» — период закончился
        if clock and float(clock) == 0.0:
            return 0
    except ValueError:
        pass
    return None


def _period_elapsed(g: Game, period: int, period_minutes: float, state: BotState) -> float:
    """Сколько минут периода прошло: по часам, иначе по стенным часам (КХЛ)."""
    rem = _period_remaining_secs(g)
    if rem is not None and 0 <= rem <= period_minutes * 60 + 60:
        return max(0.0, min(period_minutes, period_minutes - rem / 60.0))
    start = state.mark_period_start(g.id, period)
    return min(period_minutes, max(0.0, (time.time() - start) / 60.0))


async def _hockey_period_scores(app: Application, g: Game) -> dict[int, tuple[int, int]]:
    """Голы по периодам: из scoreboard (linescores), сводки ESPN или API КХЛ."""
    state: BotState = app.bot_data["state"]
    session: aiohttp.ClientSession = app.bot_data["http"]
    cur = (g.home_score or 0, g.away_score or 0)
    cached = state.get_periods(g.id)
    if cached and state.periods_total.get(g.id) == cur:
        return cached

    periods: dict[int, tuple[int, int]] = {}
    ref_ps = g.ref.get("period_scores") or {}
    if ref_ps:
        periods = {int(k): (int(v[0]), int(v[1])) for k, v in ref_ps.items()}
    elif g.source == "espn":
        try:
            summ = await fetch_nhl_summary(session, g.ref["event_id"])
            raw = summ.get("periods") or {}
            periods = {int(k): v for k, v in raw.items() if sum(v) > 0 or int(k) <= (g.period or 3)}
        except Exception as e:
            log.warning("nhl summary %s: %s", g.id, e)
    else:
        try:
            ps = await khl_client(app).period_scores(g.ref["game_id"], g.ref["tournament"])
            periods = {int(k): v for k, v in ps.items()}
        except Exception as e:
            log.warning("khl period_scores %s: %s", g.id, e)

    state.cache_periods(g.id, periods, cur)
    return periods


def _hockey_forecast(app: Application, g: Game, period: int, elapsed: float,
                     periods: dict[int, tuple[int, int]]) -> SegmentForecast:
    state: BotState = app.bot_data["state"]
    if g.source == "espn":
        h = STANDINGS.hockey(g.ref.get("home_id", ""))
        a = STANDINGS.hockey(g.ref.get("away_id", ""))
        league_avg = config.NHL_AVG_TOTAL
    else:
        h = state.khl_table.get(str(g.ref.get("home_cid", "")))
        a = state.khl_table.get(str(g.ref.get("away_cid", "")))
        league_avg = config.KHL_AVG_TOTAL

    return forecast_hockey_period(
        h[0] if h else None, h[1] if h else None, h[2] if h else 0,
        a[0] if a else None, a[1] if a else None, a[2] if a else 0,
        league_avg_total=league_avg,
        period=period,
        goals_in_period=periods.get(period, (0, 0)),
        current_score=(g.home_score or 0, g.away_score or 0),
        minutes_elapsed_in_period=elapsed,
    )


def _basketball_forecast(app: Application, g: Game, period: int, elapsed: float) -> QuarterForecast:
    lg = g.ref.get("league_key", "")
    h = STANDINGS.basketball(lg, g.ref.get("home_id", ""))
    a = STANDINGS.basketball(lg, g.ref.get("away_id", ""))
    periods = int(g.ref.get("periods") or 4)
    pm = float(g.ref.get("period_minutes") or 12.0) if period <= periods else 5.0
    ps = g.ref.get("period_scores") or {}
    pts = ps.get(period) or (0, 0)

    return forecast_basketball_period(
        h[0] if h else None, h[1] if h else None, h[2] if h else 0,
        a[0] if a else None, a[1] if a else None, a[2] if a else 0,
        league_avg_total=float(g.ref.get("avg_total") or 200.0),
        periods=periods,
        period=period,
        points_in_period=(int(pts[0]), int(pts[1])),
        current_score=(g.home_score or 0, g.away_score or 0),
        minutes_elapsed_in_period=elapsed,
        period_minutes=pm,
    )


def _soccer_elapsed(g: Game, half: int) -> float:
    secs = g.ref.get("clock_secs")
    if secs:
        match_min = float(secs) / 60.0
        return max(0.0, match_min if half == 1 else match_min - 45.0)
    # displayClock вида "23'" / "67'"
    digits = ""
    for ch in g.clock or "":
        if ch.isdigit():
            digits += ch
        elif digits:
            break
    if digits:
        match_min = float(int(digits))
        return max(0.0, match_min if half == 1 else match_min - 45.0)
    return 0.0


async def _soccer_half_forecast(app: Application, g: Game, half: int) -> tuple[Optional[SegmentForecast], float]:
    state: BotState = app.bot_data["state"]
    session: aiohttp.ClientSession = app.bot_data["http"]
    elapsed = _soccer_elapsed(g, half)
    goals_h1 = (0, 0)  # голы хозяев/гостей в текущем тайме
    try:
        summ = await fetch_soccer_summary(session, g.ref["league_key"], g.ref["event_id"])
        for gl in summ["goals"]:
            m = gl.get("minute")
            if m is None:
                continue
            gl_half = 1 if m <= 45 else 2
            if gl_half != half:
                continue
            if half == 1 and m > 45:
                continue
            if gl.get("team") == g.home:
                goals_h1 = (goals_h1[0] + 1, goals_h1[1])
            elif gl.get("team") == g.away:
                goals_h1 = (goals_h1[0], goals_h1[1] + 1)
    except Exception as e:
        log.warning("soccer summary %s: %s", g.id, e)

    # 30.12: табло ESPN показывало 0:0, а в протоколе гол уже был — счёт обновляется
    # с задержкой в несколько секунд. Протокол вернее, поэтому голов не убираем, но
    # расхождение видно в журнале, а в карточке появляется пояснение (см. ниже).
    total_now = int(g.home_score or 0) + int(g.away_score or 0)
    if sum(goals_h1) > total_now:
        log.info("футбол %s: протокол тайма %s, на табло %s — табло отстаёт",
                 g.id, sum(goals_h1), total_now)
        _note(f"футбол {g.id}: табло отстаёт от протокола "
              f"({sum(goals_h1)} гола в тайме, в счёте {total_now})")

    if g.source == "espn":
        h = STANDINGS.soccer(g.ref.get("league_key", ""), g.ref.get("home_id", ""))
        a = STANDINGS.soccer(g.ref.get("league_key", ""), g.ref.get("away_id", ""))
    else:
        h = a = None
    avg_total = float(g.ref.get("avg_total") or 2.8)

    f = forecast_soccer_half(
        h[0] if h else None, h[1] if h else None, h[2] if h else 0,
        a[0] if a else None, a[1] if a else None, a[2] if a else 0,
        avg_total=avg_total,
        half=half,
        goals_in_half=goals_h1,
        minutes_elapsed=elapsed,
        match_score=(g.home_score or 0, g.away_score or 0),
    )
    return f, elapsed


def khl_client(app: Application) -> KhlClient:
    return app.bot_data["khl"]


# ---------------------------------------------------------------------------
# Обработка матчей
# ---------------------------------------------------------------------------

_C_LOGGED: dict[str, float] = {}


def _reodds(legs: list[dict], stake: int) -> list[dict]:
    """Пересчитать кэфы, выплаты и профит от текущих вероятностей (после сжатия)."""
    out = []
    for l in legs:
        p = float(l.get("p") or 0.0)
        if p <= 0.02 or p >= 0.999:
            continue
        odds = 1.0 / p
        if odds < MIN_ODDS - 1e-9:
            continue
        out.append(dict(l, p=p, odds=odds, stake=stake,
                        payout=stake * odds, profit=stake * odds - stake))
    return out


# Полосы вероятности для честной калибровки. Ошибка модели не «сдвиг в одну
# сторону», а S-образная: середину (0.40-0.45) она завышает на 5-7 п.п., верх
# (0.60+) занижает. Одним множителем такое не лечится — в логе видно, как и
# k=0.83, и k=1.15 отклонялись по Brier. Поэтому правим каждую полосу отдельно.
_CALIB_BINS = ((0.0, 0.45), (0.45, 0.50), (0.50, 0.55),
               (0.55, 0.60), (0.60, 0.70), (0.70, 1.01))
_BAND_PRIOR = 20.0      # сколько «нейтральных» карточек подмешиваем к полосе
_BAND_CAP = 0.08        # больше 8 п.п. за раз не двигаем — это уже перебор


def _band_deltas(rows: list[dict]) -> list[tuple[float, float]]:
    """Поправки по полосам вероятности: [(центр полосы, дельта)]."""
    pts: list[tuple[float, float]] = []
    for lo, hi in _CALIB_BINS:
        sel = [r for r in rows if lo <= float(r.get("p") or 0.0) < hi]
        if len(sel) < 15:
            continue
        claim = sum(float(r.get("p") or 0.0) for r in sel) / len(sel)
        fact = sum(1 for r in sel if r.get("won")) / len(sel)
        delta = len(sel) * (fact - claim) / (len(sel) + _BAND_PRIOR)
        pts.append((claim, max(-_BAND_CAP, min(_BAND_CAP, delta))))
    if len(pts) < 2:
        return []
    # поправка обязана расти с вероятностью, иначе модель начнёт путать
    # сильные входы со слабыми (монотонность — главное свойство калибровки)
    for i in range(1, len(pts)):
        if pts[i][1] < pts[i - 1][1]:
            pts[i] = (pts[i][0], pts[i - 1][1])
    return pts


def _apply_bands(p: float, pts: list[tuple[float, float]]) -> float:
    """Применить поправки полос к вероятности p (линейная интерполяция)."""
    if not pts or not (0.02 < p < 0.98):
        return p
    if p <= pts[0][0]:
        d = pts[0][1]
    elif p >= pts[-1][0]:
        d = pts[-1][1]
    else:
        d = pts[-1][1]
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            if x0 <= p <= x1:
                d = y0 + (y1 - y0) * (p - x0) / max(1e-9, x1 - x0)
                break
    return max(0.01, min(0.99, p + d))


def _bands_calib(state: "BotState") -> dict[str, list[tuple[float, float]]]:
    """Поправки полос по видам — с проверкой на отложенных карточках.

    Считаем на первых 70 % карточек вида, проверяем на последних 30 %:
    применяем, только если Brier на проверке стал лучше.
    """
    q = _qepoch(state)
    rows: dict[str, list[dict]] = {}
    for r in state.stats.get("results") or []:
        if r.get("push"):
            continue
        if float(r.get("ts") or 0.0) < q:
            continue
        if not (0.02 < float(r.get("p") or 0.0) < 1.0):
            continue
        rows.setdefault(r.get("sport") or "?", []).append(r)
    out: dict[str, list[tuple[float, float]]] = {}
    for sport, rs in rows.items():
        if len(rs) < 60:
            continue
        rs = sorted(rs, key=lambda r: float(r.get("ts") or 0.0))
        cut = max(1, int(len(rs) * 0.7))
        train, test = rs[:cut], rs[cut:]
        if len(test) < 20:
            continue
        pts = _band_deltas(train)
        if not pts:
            continue
        base = sum((min(0.97, max(0.03, float(r.get("p") or 0.0)))
                    - (1.0 if r.get("won") else 0.0)) ** 2 for r in test) / len(test)
        fixed = sum((_apply_bands(float(r.get("p") or 0.0), pts)
                     - (1.0 if r.get("won") else 0.0)) ** 2 for r in test) / len(test)
        if fixed >= base - 1e-5:
            _note(f"калибровка полос {sport}: не улучшила Brier "
                  f"({base:.4f} → {fixed:.4f}) — не применяем")
            continue
        out[sport] = pts
        moves = ", ".join(f"{c * 100:.0f}%→{(c + d) * 100:.0f}%" for c, d in pts)
        _note(f"калибровка полос {sport}: применена, Brier {base:.4f} → {fixed:.4f} ({moves})")
    return out


def _shrink(p: float, sport: str) -> float:
    """Сжимаем уверенность модели по фактической калибровке вида спорта."""
    k = float(config.SPORT_SHRINK.get(sport, 1.0)) * float(_AUTO_K.get(sport, 1.0))
    if k < 0.999:
        p = 0.5 + (p - 0.5) * k
    bands = _AUTO_BANDS.get(sport)
    if bands:
        p = _apply_bands(p, bands)
    return max(0.0, min(1.0, p))


_AUTO_K: dict[str, float] = {}       # поправка уверенности по видам (обновляется в _bans)
_AUTO_BANDS: dict[str, list[tuple[float, float]]] = {}   # поправки полос по видам
_SPORT_WEAK: set[str] = set()        # виды с доказанно минусовым ROI — выше B не поднимаем


def _sport_quality(state: "BotState") -> dict[str, tuple[int, float]]:
    """ROI по видам из истории (после апгрейда): (карточек, ROI %)."""
    q = _qepoch(state)
    agg: dict[str, list[float]] = {}
    for r in state.stats.get("results") or []:
        if r.get("push"):
            continue
        if float(r.get("ts") or 0.0) < q:
            continue
        a = agg.setdefault(r.get("sport") or "?", [0.0, 0.0, 0.0])
        a[0] += 1.0
        a[1] += 1.0
        if r.get("won"):
            a[2] += float(r.get("odds") or 0.0)
    return {sp: (int(n), (ret - st) / st * 100.0 if st else 0.0)
            for sp, (n, st, ret) in agg.items()}


def _brier(rows: list[dict], k: float = 1.0) -> float:
    """Brier на карточках при множителе k: чем меньше, тем честнее вероятности."""
    if not rows:
        return 0.0
    s = 0.0
    for r in rows:
        p = min(0.97, max(0.03, float(r.get("p") or 0.0) * k))
        s += (p - (1.0 if r.get("won") else 0.0)) ** 2
    return s / len(rows)


def _pre_calib(state: BotState) -> dict[str, float]:
    """Поправка уверенности для прематча — только по прематч-карточкам.

    Логика та же, что у лайва: подгоняем множитель на первых 70% карточек вида
    и проверяем на последних 30%. Не улучшил Brier — не применяем. Смешивать
    прематч с лайвом в одну поправку нельзя: механика разная.
    """
    q = _qepoch(state)
    rows: dict[str, list[dict]] = {}
    for r in state.stats.get("results") or []:
        if r.get("push"):
            continue           # возврат — не проверка калибровки
        if not r.get("pre"):
            continue
        if float(r.get("ts") or 0.0) < q:
            continue
        if not (0.02 < float(r.get("p") or 0.0) < 1.0):
            continue
        rows.setdefault(r.get("sport") or "?", []).append(r)
    lo, hi = config.AUTO_CALIB_CLIP
    prior = float(config.AUTO_CALIB_PRIOR)
    out: dict[str, float] = {}
    for sport, rs in rows.items():
        n = len(rs)
        if n < config.AUTO_CALIB_MIN:
            continue
        rs = sorted(rs, key=lambda r: float(r.get("ts") or 0.0))
        cut = max(1, int(n * 0.7))
        train, test = rs[:cut], rs[cut:]
        claim = sum(float(r.get("p") or 0.0) for r in train) / len(train)
        fact = sum(1 for r in train if r.get("won")) / len(train)
        if claim <= 0.5:
            continue
        k_raw = (fact - 0.5) / (claim - 0.5)
        k = (len(train) * k_raw + prior * 1.0) / (len(train) + prior)
        k = max(lo, min(hi, k))
        if abs(k - 1.0) < 0.03 or len(test) < 25:
            continue
        if _brier(test, k) >= _brier(test, 1.0) - 1e-5:
            continue
        out[sport] = round(k, 3)
        _note(f"калибровка прематча {sport}: k={k:.2f} применена")
    return out


def _auto_calib(state: BotState) -> dict[str, float]:
    """Поправка уверенности по видам — с проверкой, что она работает.

    Множитель подгоняется на первых 70% карточек вида и проверяется на последних
    30%: применяем только если на проверке Brier улучшился. Иначе k = 1.0:
    на большом потоке видно, что «красивая» поправка часто не переносится,
    и тогда лучше не трогать модель.
    """
    q = _qepoch(state)
    rows: dict[str, list[dict]] = {}
    for r in state.stats.get("results") or []:
        if r.get("push"):
            continue
        if r.get("pre"):
            continue               # предматч считаем отдельно: другая механика
        if float(r.get("ts") or 0.0) < q:
            continue
        if not (0.02 < float(r.get("p") or 0.0) < 1.0):
            continue
        rows.setdefault(r.get("sport") or "?", []).append(r)
    lo, hi = config.AUTO_CALIB_CLIP
    prior = float(config.AUTO_CALIB_PRIOR)
    out: dict[str, float] = {}
    for sport, rs in rows.items():
        n = len(rs)
        if n < config.AUTO_CALIB_MIN:
            continue
        rs = sorted(rs, key=lambda r: float(r.get("ts") or 0.0))
        cut = max(1, int(n * 0.7))
        train, test = rs[:cut], rs[cut:]
        claim = sum(float(r.get("p") or 0.0) for r in train) / len(train)
        fact = sum(1 for r in train if r.get("won")) / len(train)
        if claim <= 0.5:
            continue
        k_raw = (fact - 0.5) / (claim - 0.5)
        k = (len(train) * k_raw + prior * 1.0) / (len(train) + prior)
        k = max(lo, min(hi, k))
        if abs(k - 1.0) < 0.03:
            continue
        if len(test) < 25:
            log.info("калибровка %s: мало карточек для проверки (%d) — не применяем",
                     sport, len(test))
            _note(f"калибровка {sport}: мало данных для проверки ({len(test)}) — без поправки")
            continue
        if len(test) >= 25:
            b_now, b_new = _brier(test, 1.0), _brier(test, k)
            if b_new >= b_now - 1e-5:          # на проверке не лучше — не трогаем
                log.info("калибровка %s: k=%.2f НЕ применяем (Brier %.4f → %.4f на проверке)",
                         sport, k, b_now, b_new)
                _note(f"калибровка {sport}: k={k:.2f} отклонена "
                      f"(Brier {b_now:.4f} → {b_new:.4f})")
                continue
            log.info("калибровка %s: заявляли %.0f%% → заходит %.0f%% → k=%.2f "
                     "(Brier %.4f → %.4f)", sport, claim * 100, fact * 100, k, b_now, b_new)
            _note(f"калибровка {sport}: k={k:.2f} применена "
                  f"(Brier {b_now:.4f} → {b_new:.4f})")
        out[sport] = k
    return out


def _qepoch(state: BotState) -> float:
    """Момент, с которого считаем качество рынков (после последнего апгрейда отбора).

    Старые карточки не должны банить рынки: до правок отбор был мягче, и его
    провалы к новым правилам отношения не имеют.
    """
    q = float(state.stats.get("qepoch") or 0.0)
    if not q:
        q = time.time()
        state.stats["qepoch"] = q
        _save_json(config.DATA_DIR / "stats.json", state.stats)
    return q


def _bans(state: BotState) -> set:
    """Рынки, которые сами себя дискредитировали: много карточек и минусовой ROI."""
    now = time.time()
    if now - state.bans_ts < 600:
        return state.bans
    q = _qepoch(state)
    agg: dict[tuple[str, str], list[float]] = {}
    for r in state.stats.get("results") or []:
        if r.get("push"):
            continue
        if float(r.get("ts") or 0.0) < q:
            continue
        key = (r.get("sport") or "?", r.get("market") or "?")
        a = agg.setdefault(key, [0.0, 0.0, 0.0])
        a[0] += 1
        a[1] += 1.0
        if r.get("won"):
            a[2] += float(r.get("odds") or 0.0)
    bans = set()
    for key, (n, st, ret) in agg.items():
        if n >= config.AUTO_BAN_MIN and st > 0 and (ret - st) / st * 100.0 < config.AUTO_BAN_ROI:
            bans.add(key)
            log.info("автобан рынка %s: %d карточек, ROI %+.0f%%", key, int(n),
                     (ret - st) / st * 100.0)
    state.bans = bans
    state.bans_ts = now
    _AUTO_K.clear()
    _AUTO_K.update(_auto_calib(state))
    _AUTO_BANDS.clear()
    _AUTO_BANDS.update(_bands_calib(state))
    _SPORT_WEAK.clear()
    for sp, (n, r) in _sport_quality(state).items():
        if n >= config.WEAK_SPORT_MIN and r < config.WEAK_SPORT_ROI:
            _SPORT_WEAK.add(sp)
            log.info("вид «в проверке»: %s · %d карточек · ROI %+.0f%% — выше B не поднимаем",
                     sp, n, r)
    return bans


def _published_today(state: BotState) -> int:
    """Сколько карточек ушло в канал за сегодня (с момента включения лимитов).

    Считаем по меткам публикаций, а не по старому дневному счётчику: он включал
    посты, вышедшие до появления лимитов, и канал мгновенно упирался в потолок.
    """
    day = settler.day_key()
    since = float(getattr(config, "CHANNEL_LIMITS_SINCE", 0.0) or 0.0)
    n = 0
    for ts in _pub_times(state):
        if ts < since:
            continue
        try:
            if settler.day_key(ts) == day:
                n += 1
        except TypeError:
            if settler.day_key() == day:
                n += 1
    return n


def _pub_times(state: BotState) -> list[float]:
    """Метки публикаций за сутки — по ним считаем часовой лимит."""
    now = time.time()
    ts = [float(t) for t in (state.stats.get("pub_ts") or []) if now - float(t) < 86400]
    state.stats["pub_ts"] = ts
    return ts


def _published_last_hour(state: BotState) -> int:
    now = time.time()
    return sum(1 for t in _pub_times(state) if now - t < 3600)


_CYCLE_COUNT = [0]        # сколько карточек ушло в этом цикле сканирования


def _reset_cycle_budget() -> None:
    """Обнулить счётчик цикла перед новым сканом."""
    _CYCLE_COUNT[0] = 0


def _burst_blocked(state: "BotState") -> bool:
    """Не даём вывалить пачку карточек разом.

    Так бывает после перезапуска: бот не помнит, что публиковал до падения, и
    «догоняет» все идущие отрезки сразу — 29.12 в канал ушло 24 карточки за
    30 секунд. Теперь есть бюджет на цикл и проверка частоты за 3 минуты.
    """
    now = time.time()
    recent = sum(1 for t in _pub_times(state) if now - t < 180)
    return recent >= int(getattr(config, "MAX_CARDS_PER_3MIN", 12) or 0)


def _channel_allowed(state: "BotState", meta: Optional[dict]) -> bool:
    """Стоит ли отдавать карточку в канал. В личку владельцу идёт всегда.

    Ночью играет 60+ матчей NCAA/NBA — без ограничения подписчики получают
    сотни постов за ночь. Канал получает не больше CHANNEL_MAX_PER_HOUR,
    причём слабые (C) — только если час ещё пустой.
    """
    if not getattr(config, "CHANNEL_LIMITS", False):
        return True                  # лимиты выключены: публикуем всё
    grade = (meta or {}).get("grade") or "C"
    hour = _published_last_hour(state)
    day = _published_today(state)
    if config.CHANNEL_MAX_PER_HOUR and hour >= config.CHANNEL_MAX_PER_HOUR:
        return False
    if config.CHANNEL_MAX_PER_DAY and day >= config.CHANNEL_MAX_PER_DAY:
        return False
    # планка растёт по мере расхода дневного бюджета — см. CHANNEL_P_TIERS
    p_meta = float((meta or {}).get("p") or 0.0)
    if p_meta and p_meta < _channel_floor(state):
        return False
    if grade == "C":
        return hour < min(4, config.CHANNEL_MAX_PER_HOUR)
    return True


def _channel_block_reason(state: "BotState", meta: Optional[dict]) -> str:
    """Почему карточка не пошла в канал — чтобы это было видно в журнале.

    Раньше на любой случай писалось «лимит N в час», и по журналу нельзя было
    понять, режем ли мы поток лимитом или карточка просто слабая.
    """
    if (meta or {}).get("no_channel"):
        return "рынок платит меньше расчётного"
    if not getattr(config, "CHANNEL_LIMITS", False):
        return "канал выключен"
    if _published_last_hour(state) >= config.CHANNEL_MAX_PER_HOUR:
        return f"лимит {config.CHANNEL_MAX_PER_HOUR} в час"
    if _published_today(state) >= config.CHANNEL_MAX_PER_DAY:
        return f"лимит {config.CHANNEL_MAX_PER_DAY} в сутки"
    p_meta = float((meta or {}).get("p") or 0.0)
    floor = _channel_floor(state)
    if p_meta and p_meta < floor:
        return f"планка дня {floor * 100:.0f}%, у карточки {p_meta * 100:.0f}%"
    return "слабых в этот час уже хватило"


def _channel_floor(state: "BotState") -> float:
    """Минимальная вероятность для канала: чем меньше осталось бюджета, тем выше."""
    base = float(getattr(config, "PUBLISH_MIN_P", 0.0) or 0.0)
    cap = max(1, int(getattr(config, "CHANNEL_MAX_PER_DAY", 60) or 60))
    share = _published_today(state) / cap
    extra = 0.0
    for upto, add in (getattr(config, "CHANNEL_P_TIERS", ()) or ()):
        if share >= float(upto):
            extra = float(add)
    return base + extra


def _bump_published(state: BotState) -> None:
    _CYCLE_COUNT[0] += 1
    day = settler.day_key()
    pub = state.stats.setdefault("published", {})
    pub[day] = int(pub.get(day, 0)) + 1
    _pub_times(state).append(time.time())
    _save_json(config.DATA_DIR / "stats.json", state.stats)   # чтобы лимит пережил перезапуск
    # чистим старое, чтобы файл не рос
    for k in sorted(pub)[:-14]:
        pub.pop(k, None)
    _save_json(config.DATA_DIR / "stats.json", state.stats)


def _cap_grade(meta: dict, grade: str) -> str:
    """Потолок оценки по виду: вид «в проверке» не получает A."""
    sport = (meta or {}).get("sport") or ""
    cap = (getattr(config, "SPORT_GRADE_CAP", {}) or {}).get(sport)
    if cap == "B" and grade == "A":
        return "B"
    return grade


def _final_grade(meta: dict) -> str:
    """Оценка карточки: считаем сами, если построитель её не поставил."""
    grade = _cap_grade(meta, (meta or {}).get("grade") or "")
    if grade in ("A", "B", "C"):
        return grade
    p = float((meta or {}).get("p") or 0.0)
    sport = (meta or {}).get("sport") or "soccer"
    floor = max(config.LABEL_MIN_P, float(config.SPORT_MIN_P.get(sport, 0.0)))
    if p < floor:
        return "C"
    edge = (meta or {}).get("edge")
    if edge is not None and float(edge) < config.MIN_EDGE:
        return "C"
    return "B" if p >= config.GOOD_P_CARD else "C"


_SPORT_RU = {"soccer": "футбол", "basketball": "баскетбол", "hockey": "хоккей",
             "tennis": "теннис"}


def _live_policy(sport: str, meta: Optional[dict]) -> Optional[dict]:
    """Правила вида для ЛАЙВА: какие оценки и с какой вероятности публикуем.

    None — вида нет в политике, значит в лайве он выключен (по факту минус).
    Прематч живёт по своим правилам (там ищем расхождение с ценой, а не процент).
    """
    table = getattr(config, "LIVE_POLICY", None)
    if table is None:
        return {"grades": ("A", "B"), "min_p": 0.0}      # политика не задана — как раньше
    if (meta or {}).get("prematch"):
        return {"grades": ("A", "B", "C"), "min_p": 0.0}
    return table.get(sport or "")


def _gate(app: Application, key: str, meta: dict, what: str) -> bool:
    """Общий фильтр публикации: оценка, автобан рынка, дневной лимит."""
    state: BotState = app.bot_data["state"]
    meta = meta or {}
    grade = _final_grade(meta)
    meta["grade"] = grade
    sport = meta.get("sport") or ""
    cap = (getattr(config, "SPORT_GRADE_CAP", {}) or {}).get(sport)
    if cap == "B":
        q = _sport_quality(state).get(sport)
        if q and q[0] >= 20:
            ru = {"soccer": "футбол", "basketball": "баскетбол",
                  "hockey": "хоккей", "tennis": "теннис"}.get(sport, sport)
            roi = f"{q[1]:+.0f}".replace("-", "−")
            card_word = "карточке" if q[0] % 10 == 1 and q[0] % 100 != 11 else "карточках"
            meta["review_note"] = (f"{ru} в проверке · ROI {roi}% "
                                   f"на {q[0]} {card_word} — берём осторожно")
    # Политика по видам спорта: что реально зарабатывает по факту (см. LIVE_POLICY).
    # 30.12 по 1869 итогам:
    #   баскетбол A — 701 карточка, +4.3 п.п., ROI +6.8%;   баскетбол B — 537, −3.0 п.п., ROI −4.9%
    #   хоккей     B — 186 карточек, +8.2 п.п., ROI +21.4% (тоталы периодов +15%, «ещё гол» +26%)
    #   футбол       — A: ROI −13.8%, B: ROI −3.8%  (минус во всех полосах)
    # Поэтому: баскетбол — только сильные (A), хоккей — как есть, футбол в лайве
    # не публикуем. Качество вместо количества: остаётся ~30% карточек с ROI +14%.
    table = getattr(config, "LIVE_POLICY", None)
    if table is not None and not meta.get("prematch"):
        # сначала исключения: у отдельного рынка может быть своя, более строгая
        # планка, чем у вида целиком (угловые — от 57%, хотя футбол от 55%)
        policy = (getattr(config, "LIVE_POLICY_EXCEPTIONS", {}) or {}).get(
            (sport, meta.get("unit") or meta.get("market") or ""))
        if policy is None:
            policy = table.get(sport)
        if policy is None:
            _log_skip(key, f"{_SPORT_RU.get(sport, sport)} в лайве выключен "
                           f"(по факту минус) · {key}")
            return False
        allowed = tuple(policy.get("grades") or ("A", "B"))
        if grade not in allowed:
            _log_skip(key, f"{_SPORT_RU.get(sport, sport)}: оценка {grade} не проходит "
                           f"(берём только {', '.join(allowed)}) · {key}")
            return False
        p_need = float(policy.get("min_p") or 0.0)
        if p_need and float(meta.get("p") or 0.0) < p_need:
            _log_skip(key, f"{_SPORT_RU.get(sport, sport)}: {float(meta.get('p') or 0) * 100:.0f}% "
                           f"ниже порога вида {p_need * 100:.0f}% · {key}")
            return False
    # Рынки, выключенные насовсем (см. SKIP_MARKETS в config.py).
    banned = getattr(config, "SKIP_MARKETS", set()) or set()
    if banned and (sport, str(meta.get("market") or "")) in banned:
        _log_skip(key, f"рынок выключен ({sport} · {meta.get('market')}): пропуск {what} · {key}")
        return False
    if not meta.get("p") or float(meta.get("p") or 0.0) <= 0.02:
        _log_skip(key, f"нечего ставить (нет рынка в диапазоне): пропуск {what} · {key}")
        return False
    # Сохранение состояния сломалось (сеть, ветка, лимиты) — новые карточки не
    # берём: иначе пост уйдёт в канал, а в сохранённом состоянии его не будет и
    # итог считать будет не по чему. Уже вышедшие карточки продолжаем закрывать.
    stall = _state_stall_minutes()
    if stall >= float(getattr(config, "STATE_STALL_BLOCK_MIN", 20)):
        _log_skip(key, f"состояние не сохраняется {int(stall)} мин — "
                       f"новые карточки не публикуем · {key}")
        return False
    # В канал и в личку идёт только «зелёное» и «жёлтое» — A и B.
    # Оценка C («наблюдение») не публикуется вовсе: 29.12 такие карточки
    # составляли больше половины потока и выглядели как шлак.
    if getattr(config, "SKIP_GRADE_C", False) and grade == "C":
        _log_skip(key, f"оценка C · наблюдение — не публикуем: {what} · {key} · "
                       f"{meta.get('signals') or 'нет данных'} · перевес {meta.get('edge')}")
        return False
    if not config.COVER_ALL and grade == "C":
        _log_skip(key, f"отбор C: пропуск {what} · {key} · "
                       f"{meta.get('signals') or 'нет данных'} · перевес {meta.get('edge')}")
        return False
    # Минимальный процент: ниже порога не публикуем вообще (решение 30.12).
    # Карточка с вероятностью 40% может быть выгодной по кэфу, но канал от неё
    # выглядит лотереей — владелец выбрал «чаще заходит, чем нет».
    _floor = float(getattr(config, "PUBLISH_MIN_P", 0.0) or 0.0)
    if str(meta.get("unit") or "") == "corners":
        # у угловых свой порог (решение владельца 31.12) — общий подъём их не двигает
        _floor = min(_floor, float(getattr(config, "CORNERS_MIN_P", 0.55)))
    _p = float(meta.get("p") or 0.0)
    if _floor and not (meta.get("prematch") or meta.get("pre")) and _p and _p < _floor:
        _log_skip(key, f"вероятность {_p * 100:.0f}% ниже порога "
                       f"{_floor * 100:.0f}% — не публикуем {what} · {key}")
        return False
    sport, market = meta.get("sport"), meta.get("market")
    # _bans() не только банит рынки: она обновляет авто-калибровку и список
    # «видов в проверке». Поэтому вызываем её всегда, даже при выключенном автобане
    # (внутри кэш на 10 минут, тяжёлых расчётов нет).
    banned = _bans(state)
    if config.AUTO_BAN_ENABLED and (sport, market) in banned:
        _log_skip(key, f"автобан рынка {sport}:{market} · пропуск {what} · {key}")
        return False
    edge = meta.get("edge")
    strong_a = (grade == "A" and edge is not None and float(edge) >= config.STRONG_EDGE)
    per_cycle = int(getattr(config, "MAX_CARDS_PER_CYCLE", 0) or 0)
    if per_cycle and _CYCLE_COUNT[0] >= per_cycle and not strong_a:
        _log_skip(key, f"бюджет цикла ({_CYCLE_COUNT[0]}/{per_cycle}): "
                       f"пропуск {what} · {key}")
        return False
    if _burst_blocked(state) and not strong_a:
        _log_skip(key, f"залп: слишком часто публикуем — пропуск {what} · {key}")
        return False
    hour = _published_last_hour(state)
    if config.MAX_CARDS_PER_HOUR and hour >= config.MAX_CARDS_PER_HOUR and not (
            strong_a or config.COVER_ALL):
        _log_skip(key, f"часовой лимит {hour}/{config.MAX_CARDS_PER_HOUR}: пропуск {what} · {key}")
        return False
    pub = _published_today(state)
    if config.MAX_CARDS_PER_DAY and pub >= config.MAX_CARDS_PER_DAY and not strong_a:
        _log_skip(key, f"дневной лимит {pub}/{config.MAX_CARDS_PER_DAY}: пропуск {what} · {key}")
        return False
    return True


def _state_stall_minutes() -> float:
    """Сколько минут состояние не уезжает в репозиторий (0 — не знаем).

    Отметку data/.state_ok пишет супервизор (keepalive.py) после каждого
    успешного сохранения. Если она старая — значит связь с репозиторием
    потеряна, и новые карточки публиковать нельзя: они не попадут в
    сохранённое состояние и останутся без итога. Пока отметки нет вовсе
    (локальный запуск, тесты) — не мешаем.
    """
    path = config.DATA_DIR / ".state_ok"
    if not path.exists():
        return 0.0
    try:
        return max(0.0, (time.time() - float(path.read_text().strip())) / 60.0)
    except Exception:
        return 0.0


_SKIPS_FILE = config.DATA_DIR / "skips.json"
_SKIPS_KEEP = 300
_SKIPS_SAVED = 0.0


_SKIPS_BUF: Optional[list] = None


def _skips_load() -> list[dict]:
    global _SKIPS_BUF
    if _SKIPS_BUF is None:
        try:
            data = json.loads(_SKIPS_FILE.read_text(encoding="utf-8"))
            _SKIPS_BUF = data if isinstance(data, list) else []
        except Exception:
            _SKIPS_BUF = []
    return _SKIPS_BUF


def _skips_add(key: str, msg: str) -> None:
    """Сохранить причину «почему молчали» — чтобы можно было ответить на вопрос.

    boot.log обрезается до последних 40 строк, и причины пропусков терялись
    (30.12 так и не удалось восстановить, почему по женской A-Лиге не вышло
    карточки). Теперь последние 300 причин лежат отдельным файлом.
    """
    global _SKIPS_SAVED
    rows = _skips_load()
    rows.append({"ts": time.time(), "key": key, "msg": msg})
    del rows[:-_SKIPS_KEEP]
    now = time.time()
    if now - _SKIPS_SAVED < 10:
        return                        # не чаще раза в 10 секунд пишем на диск
    _SKIPS_SAVED = now
    try:
        _SKIPS_FILE.parent.mkdir(parents=True, exist_ok=True)
        _SKIPS_FILE.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _log_skip(key: str, msg: str) -> None:
    """Пишем причину пропуска не чаще раза в 3 минуты на один отрезок."""
    now = time.time()
    _skips_add(key, msg)
    if now - _C_LOGGED.get(key, 0.0) < 180:
        return
    _C_LOGGED[key] = now
    log.info(msg)
    _note(msg)


_PERIOD_MARKET = {"goal_in_period": ("total", 0.5, "over")}


_PRICE_MISS_TS: dict[str, float] = {}


def _note_price_miss(sport: str, period) -> None:
    """Раз в полчаса пишем в журнал, что живого рынка на отрезок нет.

    Нужно, чтобы понять по факту: Pinnacle отдаёт живые тоталы периодов
    (в хоккее и баскетболе) или только тотал всего матча. Без этой строки
    в логах не отличить «нет цены» от «сломалось».
    """
    key = f"{sport}:{period}"
    now = time.time()
    if now - _PRICE_MISS_TS.get(key, 0.0) < 1800:
        return
    _PRICE_MISS_TS[key] = now
    _note(f"живой рынок: нет цены на период {period} · {sport} (Pinnacle)")


async def _apply_market(app: Application, meta: dict) -> Optional[float]:
    """Достаём реальный кф с рынка и запас по нему. None — рынок не нашли."""
    if not getattr(config, "MARKET_ODDS_ENABLED", False) or not meta:
        return None
    session: Optional[aiohttp.ClientSession] = app.bot_data.get("http")
    if session is None:
        return None
    sport = meta.get("sport") or ""
    market = meta.get("market") or ""
    period = meta.get("period")
    line = meta.get("line")
    if market in _PERIOD_MARKET:
        # «ещё гол» при уже забитых — это не тотал 0.5 периода: такой цены мы
        # не знаем и выдумывать не будем, пусть остаётся честное «по модели»
        try:
            if float(meta.get("line") or 0) > 0:
                return None
        except (TypeError, ValueError):
            pass
        kind, line, side = _PERIOD_MARKET[market]
    elif market in ("total_over", "total_under"):
        kind, side = "total", ("over" if market == "total_over" else "under")
    else:
        return None
    try:
        line = float(line) if line is not None else None
    except (TypeError, ValueError):
        line = None
    if kind == "total" and line is None:
        return None
    # предматчевые рынки и живые лежат в разных фидах Pinnacle: у идущего
    # матча предматчевый фид отдаёт уже закрытые линии, брать их нельзя
    live = not bool(meta.get("prematch"))
    try:
        found = await sources_odds.find_price(
            session, sport, meta.get("league_ru") or "", meta.get("home") or "",
            meta.get("away") or "", period, kind, line, side, live=live)
    except Exception as e:
        log.warning("рынок: %s", e)
        return None
    if not found and live and kind == "total" and getattr(config, "USE_XBET_PRICES", True):
        # Pinnacle нашу линию не котирует — спрашиваем вторую контору (1xBet),
        # но только если её цена сходится с Pinnacle по общей линии. Без сверки
        # не берём: у 1xBet нет названий рынков, можно взять чужой отрезок.
        ref = _market_ref_prices(meta.get("game_id"), period)
        if ref:
            try:
                second = await xbet.find_price(session, sport, meta.get("home") or "",
                                              meta.get("away") or "", line, side, ref)
            except Exception as e:
                second = None
                log.debug("1xbet: %s", e)
            if second:
                found = second
                log.info("цена из 1xBet (сверена с Pinnacle): %s %.2f на линии %s",
                         sport, second["price"], line)
    if not found:
        if live:
            _note_price_miss(sport, period)
        return None
    price = float(found["price"])
    meta["market_price"] = price
    try:
        p = float(meta.get("p") or 0.0)
    except (TypeError, ValueError):
        p = 0.0
    if p > 0:
        meta["market_edge"] = round(p * price - 1.0, 4)
    return price


def _odds_market_line(meta: dict) -> str:
    """Строка про цену: от какого кф ставка выгодна и что даёт рынок."""
    price = (meta or {}).get("market_price")
    if not price:
        return ""
    edge = (meta or {}).get("market_edge")
    tail = ""
    if edge is not None:
        tail = f" · запас {float(edge) * 100:+.0f}%".replace("-", "−")
    if (meta or {}).get("no_channel"):
        tail += " · в канал не даём"
    p = float((meta or {}).get("p") or 0.0)
    fair = f"{1.0 / p:.2f}" if p > 0.02 else "—"
    return f"📉 по модели выгодно от {fair}{tail}"


def _inject_market(text: str, meta: dict) -> str:
    """Ставим в карточку реальный кф Pinnacle и пересчитываем выплату по нему.

    Раньше в 💰 стоял расчётный («честный») кф модели: в конторе он почти всегда
    другой, и читатель шёл ставить по цифре, которой нет. Теперь в карточке цена
    рынка, а расчётная остаётся ориентиром «от какого кф брать».
    """
    extra = _odds_market_line(meta)
    if not extra or "📉 по модели выгодно" in text:
        return text
    price = float((meta or {}).get("market_price") or 0.0)
    edge = (meta or {}).get("market_edge")
    # Карточка есть, а в канал не идёт — значит контора даёт плохую цену. Надо
    # писать это прямо в посте: иначе владелец видит пост в личке и не понимает,
    # почему подписчики его не получили (30.12: КХЛ Адмирал — Сибирь, в конторе
    # 1.26 против расчётных 1.55).
    warn = ""
    if price > 0 and price < float(config.MIN_ODDS) - 1e-9:
        warn = (f"⛔ *НЕ СТАВИМ:* в конторе кф {price:.2f}, ниже нашего минимума "
                f"{float(config.MIN_ODDS):.2f}\n")
    elif price > 0 and edge is not None and float(edge) < float(config.MARKET_MIN_EDGE):
        warn = (f"⛔ *НЕ СТАВИМ:* в конторе кф {price:.2f}, запас "
                f"{float(edge) * 100:+.0f}% — цена хуже расчётной\n")
    if warn and not text.startswith("⛔"):
        text = warn + "\n" + text
    stake = float((meta or {}).get("stake") or config.STAKE_RUB)
    lines = text.split("\n")
    for i, ln in enumerate(lines):
        if not ln.startswith("💰"):
            continue
        if price > 0 and "по модели от" in ln:
            new_ln = re.sub(r"по модели от [\d.,]+",
                            f"кф {price:.2f} · Pinnacle", ln, count=1)
            if "→" in new_ln:      # пересчитываем выплату по реальной цене
                new_ln = re.sub(r"→ [\d\s\u00a0]+ ₽",
                                f"→ {stake * round(price, 2):,.0f} ₽".replace(",", " "),
                                new_ln, count=1)
            lines[i] = new_ln
        lines.insert(i + 1, extra)
        return "\n".join(lines)
    return text


def _stair_mismatch(meta: dict) -> str:
    """Цифры в ставке расходятся с её же лестницей линий -> возвращаем описание.

    Зачем: 30.12 в канал ушла карточка «тотал 1-го тайма больше 2.5 — 60 %», а в
    блоке выплат та же линия 2.5 стояла на 34 %. Причина — вероятность от одного
    рынка («ещё гол») приклеилась к ярлыку другого (тотал 2.5). Ловим это здесь,
    у самой публикации: все карточки проходят через одну точку.
    """
    m = (meta or {})
    if (m.get("market") or "") not in ("total_over", "total_under"):
        return ""
    try:
        line = round(float(m.get("line")), 1)
    except (TypeError, ValueError):
        return ""
    p_say = float(m.get("p") or 0)
    for leg in (m.get("legs") or []):
        try:
            if abs(float(leg.get("line")) - line) > 1e-6:
                continue
        except (TypeError, ValueError):
            continue
        p_leg = float(leg.get("p") or 0)
        if abs(p_leg - p_say) > 0.12:
            return (f"линия {line:g}: в ставке {p_say * 100:.0f} %, "
                    f"в её же лестнице {p_leg * 100:.0f} %")
        return ""
    return ""


async def _post_or_skip(app: Application, key: str, text: str, meta: dict,
                        what: str) -> bool:
    """Публикуем карточку и помечаем отрезок — или пропускаем и НЕ помечаем.

    Так слабый вход в начале отрезка не съедает весь отрезок: как только
    появляются данные (удары, броски, перевес), карточка выйдет на следующем скане.
    """
    state: BotState = app.bot_data["state"]
    # Единая точка проверки цифр: кривую карточку не публикуем ни в канал, ни в личку.
    _bad = _stair_mismatch(meta or {})
    if _bad:
        _note(f"НЕ ПУБЛИКУЮ {key}: {_bad}")
        _log_skip(key, f"цифры в карточке расходятся — {_bad} · {key}")
        return False
    # Единая точка: если на этот отрезок ставка уже вышла — вторую не даём.
    # Проверка стоит здесь, а не только в обработчиках, чтобы никакой путь
    # публикации не мог поменять ставку внутри четверти/периода/тайма/сета.
    if not (meta or {}).get("prematch") and _segment_closed(
            state, (meta or {}).get("game_id"), (meta or {}).get("period")):
        # Ставку не меняем, но если прошлая карточка этого отрезка так и не дошла
        # до канала — досылаем именно её (сохранённый текст), а не новую ставку.
        prev_card = _seg_card(state, (meta or {}).get("game_id"), (meta or {}).get("period"))
        if prev_card and not _has_channel_ref(prev_card):
            if await _catch_up_channel(app, prev_card):
                return False
        _log_skip(key, f"на этот отрезок ставка уже вышла — ставку не меняем · {key}")
        return False
    price = await _apply_market(app, meta)
    edge = (meta or {}).get("market_edge")
    if price and price < float(config.MIN_ODDS) - 1e-9:
        # правило «кф не ниже 1.50» считаем по реальной цене, а не по расчётной
        meta["no_channel"] = True
        _log_skip(key, f"рынок даёт кф {price:.2f} — ниже {config.MIN_ODDS:.2f}, "
                       f"только в личку {what} · {key}")
    if price and edge is not None and float(edge) < float(config.MARKET_MIN_EDGE):
        bad = f"рынок даёт кф {price:.2f}: запас {float(edge) * 100:+.0f}%"
        if float(edge) < float(getattr(config, "MARKET_SKIP_EDGE", -0.12)):
            _log_skip(key, f"{bad} — пропуск {what} · {key}")
            return False
        meta["no_channel"] = True     # подписчикам не даём, владельцу в личку — да
        _log_skip(key, f"{bad} — только в личку {what} · {key}")
    text = _inject_market(text, meta or {})
    if MIN_GRADE in ("A", "B") and not _gate(app, key, meta, what):
        return False
    state.mark(key)
    _segment_mark_meta(state, meta)   # отрезок закрыт: второй ставки на него не будет
    refs = await broadcast(app, text, meta)
    _need_sync()                    # сохраняем метку сразу, а не через 3 минуты
    mk = ""
    if (meta or {}).get("market_price"):
        e = (meta or {}).get("market_edge")
        mk = f" · рынок {float(meta['market_price']):.2f}"
        if e is not None:
            mk += f" · запас {float(e) * 100:+.0f}%"
    _note(f"карточка {what} · {key} · постов {len(refs)}"
          f"{' · в канал' if (meta or {}).get('channel') else ' · только в личку'}"
          f"{mk} · {(meta or {}).get('bet_text','')}")
    return True


async def handle_hockey(app: Application, g: Game) -> None:
    """Хоккей в лайве: прогноз на каждый период (1, 2, 3, овертайм)."""
    if g.state != "live":
        return
    state: BotState = app.bot_data["state"]
    period = g.period or 1
    if period > 4:
        period = 4
    pm = config.PERIOD_MINUTES if period <= 3 else config.OT_MINUTES
    periods = await _hockey_period_scores(app, g)
    elapsed = _period_elapsed(g, period, pm, state)
    goals_in_period = periods.get(period, (0, 0))
    if sum(goals_in_period) > 0 and elapsed < 4.0:
        elapsed = 4.0        # КХЛ не отдаёт часы: гол в периоде = период идёт не первую минуту
    rem = _period_remaining_secs(g)
    if rem is not None and rem <= 0:
        return  # период закончился / перерыв — карточку не публикуем, ждём следующий
    if "перерыв" in (g.status_text or "").lower():
        return  # КХЛ: перерыв между периодами
    if _segment_closed(state, g.id, period):
        return  # на этот период ставка уже вышла — держим её до конца отрезка

    # 1) вход в период -> прогноз на этот период
    if f"{g.id}:p{period}" not in state.sent:
        if rem is not None and rem < 180 and elapsed > 2.0:
            log.info("хоккей %s: пропуск догоняющей карточки (%s до конца)", g.id, g.clock)
            return
        ctx = await _match_ctx(app, g)
        tilt = await _tilt_for(app, g, ctx)
        if not tilt.ok and elapsed < 4:
            # КХЛ не отдаёт ни броски, ни часы: пока период идёт меньше 4 минут,
            # ставить не на чем. Раньше бот молчал, и было не понять — он смотрит
            # матч или уже забыл про него. Теперь это видно в журнале.
            _log_skip(f"{g.id}:p{period}",
                      f"хоккей: ждём данные — период идёт {elapsed:.1f} мин, "
                      f"бросков ещё нет · {g.id}:p{period}")
            return
        f = _hockey_forecast(app, g, period, elapsed, periods)
        if f:
            mb = _market_bias(g, f, "hockey", ctx, 1.0 / 3.0)
            mlines = await _market_line_list(app, g, period)
            text, meta = _hockey_period_text(g, f, period, periods, tilt, mb,
                                             market_lines=mlines)
            await _post_or_skip(app, f"{g.id}:p{period}", text, meta, "хоккея")
        state.goals_seen[(g.id, period)] = goals_in_period
        return

    # 2) шайба в текущем периоде -> короткое обновление
    prev = state.goals_seen.get((g.id, period))
    state.goals_seen[(g.id, period)] = goals_in_period
    if prev is None or sum(goals_in_period) <= sum(prev):
        return
    if _too_soon(state, g.id):
        return                      # только что писали по этому матчу — не спамим
    f = _hockey_forecast(app, g, period, elapsed, periods)
    if f:
        text, meta = _hockey_period_goal_text(g, f, period, goals_in_period)
        gkey = f"{g.id}:p{period}:g{sum(goals_in_period)}"
        if _gate(app, gkey, meta, "хоккея (после шайбы)"):
            state.mark(gkey)
            await broadcast(app, text, meta)


async def handle_basketball(app: Application, g: Game) -> None:
    """Баскетбол в лайве: прогноз на каждую четверть + обновление в середине."""
    if g.state != "live":
        return
    state: BotState = app.bot_data["state"]
    periods = int(g.ref.get("periods") or 4)
    period = g.period or 1
    if period > periods + 3:
        period = periods + 3
    pm = float(g.ref.get("period_minutes") or 12.0) if period <= periods else 5.0
    rem = _period_remaining_secs(g)
    elapsed = (max(0.0, pm - rem / 60.0) if rem is not None
               else _period_elapsed(g, period, pm, state))

    if rem is not None and rem <= 0:
        return  # период закончился / перерыв — ждём следующую четверть
    if _segment_closed(state, g.id, period):
        return  # на эту четверть ставка уже вышла — не меняем её до конца отрезка

    async def _try(key: str, update: bool) -> bool:
        f = _basketball_forecast(app, g, period, elapsed)
        if not f:
            return False
        ctx = await _match_ctx(app, g)
        tilt = await _tilt_for(app, g, ctx)
        mb = _market_bias(g, f, "basketball", ctx, 1.0 / max(2, periods))
        mlines = await _market_line_list(app, g, period)      # линии конторы
        text, meta = _basketball_text(g, f, period, periods, update=update,
                                      tilt=tilt, mb=mb, market_lines=mlines)
        return await _post_or_skip(app, key, text, meta, "баскетбола")

    # 1) вход в период -> прогноз
    entry_key = f"{g.id}:q{period}"
    if entry_key not in state.sent:
        if rem is not None and rem < 180 and elapsed > 3.0:
            log.info("баскетбол %s: пропуск догоняющей карточки (%s до конца)", g.id, g.clock)
            return
        if await _try(entry_key, update=False):
            return

    # 2) середина периода -> одно обновление
    mid_key = f"{g.id}:q{period}:mid"
    if rem is not None and 0 < rem <= pm * 60 / 2 and mid_key not in state.sent:
        await _try(mid_key, update=True)


def _tennis_text(m: sources_tennis.TennisMatch, f: TennisForecast,
                 update: bool = False) -> tuple[str, dict]:
    """Карточка на тотал геймов в теннисном матче."""
    done = m.sets[:-1] if (m.state == "in" and m.sets) else m.sets
    a = sum(1 for g1, g2 in done if g1 > g2)
    b = sum(1 for g1, g2 in done if g2 > g1)
    sets_line = " ▸ ".join(f"{g1}:{g2}" for g1, g2 in m.sets) or "0:0"
    subs = [f"📈 По сетам: {sets_line}", f"🎾 Геймов уже: {f.games_so_far}"]
    if m.detail:
        subs.append(f"⏱ {m.detail}")
    lines = _head("🎾", f"{m.tour} · {m.tournament}", f"{m.set_no}-й сет", "",
                  f"{m.p1} — {m.p2}", subs)

    legs = _ladder(f.exp_total, f.sd_total, 1.0, config.STAKE_RUB)
    legs = _reodds([dict(l, p=_shrink(float(l["p"]), "tennis")) for l in legs],
                   config.STAKE_RUB)
    if not legs:
        return "", {}
    main = legs[1] if len(legs) > 1 else legs[0]
    label = f"тотал геймов в матче больше {main['line']:.1f} (оба игрока вместе)"
    meta = {"sport": "tennis", "game_id": m.id, "period": 0, "period_label": "матча",
            "market": "total_over", "line": float(main["line"]), "bet_text": label,
            "p": float(main["p"]), "legs": legs, "stake": config.STAKE_RUB,
            "home": m.p1, "away": m.p2, "h": a, "a": b, "clock": "",
            "league_ru": f"{m.tour} · {m.tournament}", "segment": f"{m.set_no}-й сет",
            "grade": ("B" if float(main["p"]) >= config.GOOD_P_CARD else "C")}

    lines += _pick_block(label, main["p"], f"ТБ {main['line']:.1f} геймов", [], meta)
    lines += _ladder_block(legs, main["line"])
    lines += _calc_block([
        f"Сетов уже: {a}:{b} · идёт {m.set_no}-й со счётом {m.current_games[0]}:{m.current_games[1]}",
        f"Ждём геймов за остаток: ~{f.exp_remaining:.1f}",
        f"Ждём всего: ~{f.exp_total:.1f} против линии {main['line']:.1f}",
        f"Сетов до конца матча (в среднем): {f.sets_left:.1f} · матч до {m.best_of} сетов",
        "⚡ Модель: средние геймы сета 9.8 и текущий счёт по сетам",
    ])
    lines += ["", DISCLAIMER]
    return "\n".join(lines), meta


async def handle_tennis(app: Application, m: sources_tennis.TennisMatch) -> None:
    """Теннис: карточка на каждый сет и одно обновление в его середине."""
    if m.state != "in":
        return
    state: BotState = app.bot_data["state"]
    done = m.sets[:-1] if m.sets else []
    a = sum(1 for g1, g2 in done if g1 > g2)
    b = sum(1 for g1, g2 in done if g2 > g1)
    cur = sum(m.current_games)

    if _segment_closed(state, m.id, m.set_no):
        return  # на этот сет ставка уже вышла
    key = f"t:{m.id}:s{m.set_no}"
    if key not in state.sent:
        f = forecast_tennis_total(m.games_total, cur, a, b, m.best_of)
        text, meta = _tennis_text(m, f)
        if meta and _gate(app, key, meta, "тенниса"):
            state.mark(key)
            await broadcast(app, text, meta)
            _bump_published(state)
        return
    mid = f"{key}:mid"
    if cur >= 6 and mid not in state.sent:
        f = forecast_tennis_total(m.games_total, cur, a, b, m.best_of)
        text, meta = _tennis_text(m, f, update=True)
        if meta and _gate(app, mid, meta, "тенниса"):
            state.mark(mid)
            await broadcast(app, text, meta)
            _bump_published(state)


async def settle_tennis_cards(app: Application, matches: list) -> None:
    """Закрыть теннисные карточки, когда матч закончился."""
    state: BotState = app.bot_data["state"]
    by_id = {m.id: m for m in matches}
    for key in list(state.cards):
        card = state.cards[key]
        meta = card.get("meta") or {}
        if meta.get("sport") != "tennis":
            continue
        m = by_id.get(str(meta.get("game_id")))
        if m is None or m.state != "post" or not m.sets:
            continue
        p1_total = sum(g[0] for g in m.sets)
        p2_total = sum(g[1] for g in m.sets)
        total = p1_total + p2_total
        line_t = float(meta.get("line") or 0)
        push = total == line_t                       # целая линия — возврат
        won = total > line_t
        tail = settler.result_line(meta, p1_total, p2_total, won, push)
        short_tail = settler.short_result_line(meta, p1_total, p2_total, won, push)
        if not await _append_itog(app, card, tail, key, short_tail):
            continue
        _register_card_result(state, meta, won, total, card.get("ts"), key, push)
        state.drop_card(key)
        log.info("итог теннис: %s — %s (%d геймов)", key,
                 "возврат" if push else ("зашло" if won else "не зашло"), total)


async def handle_soccer(app: Application, g: Game) -> None:
    if g.state != "live":
        return
    state: BotState = app.bot_data["state"]

    half = g.period
    if half not in (1, 2):
        # вывести из часов
        secs = g.ref.get("clock_secs")
        if secs:
            half = 1 if float(secs) / 60.0 <= 45 else 2
        else:
            digits = ""
            for ch in g.clock or "":
                if ch.isdigit():
                    digits += ch
                elif digits:
                    break
            if not digits:
                return
            half = 1 if int(digits) <= 45 else 2

    if _segment_closed(state, g.id, half):
        return  # на этот тайм ставка уже вышла — второй не даём
    entry_key = f"{g.id}:h{half}"
    elapsed = _soccer_elapsed(g, half)

    if elapsed < 42 and entry_key not in state.sent:
        ctx = await _match_ctx(app, g)
        tilt = await _tilt_for(app, g, ctx)
        if not tilt.ok and elapsed < 10:
            # на первой минуте статистики нет — карточка была бы гаданием
            return
        f, elapsed = await _soccer_half_forecast(app, g, half)
        if f:
            mb = _market_bias(g, f, "soccer", ctx, 0.5)
            text, meta = _soccer_half_text(g, f, half, elapsed, tilt, mb)
            await _post_or_skip(app, entry_key, text, meta, "футбола")

    # гол в текущем тайме -> обновление
    cur = (g.home_score or 0, g.away_score or 0)
    prev = state.prev_score.get(g.id)
    state.prev_score[g.id] = cur
    if prev is not None and cur != prev:
        gkey = f"{g.id}:h{half}:g:{cur[0]}:{cur[1]}"
        if gkey not in state.sent and not _too_soon(state, g.id):
            f, _ = await _soccer_half_forecast(app, g, half)
            if f:
                text, meta = _soccer_goal_text(g, f, half)
                if _gate(app, gkey, meta, "футбола (после гола)"):
                    state.mark(gkey)
                    await broadcast(app, text, meta)

    # отдельный рынок: тотал угловых (одна карточка на матч, по высокому темпу)
    try:
        await _maybe_corners(app, g)
    except Exception as e:
        log.debug("угловые %s: %s", g.id, e)


# ---------------------------------------------------------------------------
# Цикл сканирования
# ---------------------------------------------------------------------------

def _soccer_pick(state: "BotState") -> list:
    """Какие футбольные лиги опрашивать в этом скане.

    Список лиг полный (206), но все сразу — это 206 запросов в минуту, ESPN
    начинает отвечать 403. Идём по кругу окнами и всегда добавляем те лиги, где
    прямо сейчас идёт матч, чтобы живой матч не выпал из поля зрения.
    """
    items = list(config.SOCCER_LEAGUES.items())
    size = int(getattr(config, "SOCCER_SCAN_WINDOW", 0) or 0)
    if size <= 0 or size >= len(items):
        return items
    st = state.stats if isinstance(getattr(state, "stats", None), dict) else None
    if st is None:                     # состояние ещё не создано — начинаем с нуля
        st = {}
        try:
            state.stats = st
        except Exception:
            pass
    try:
        start = int(st.get("soccer_rr") or 0) % len(items)
    except Exception:
        start = 0
    picked = [items[(start + i) % len(items)] for i in range(size)]
    st["soccer_rr"] = (start + size) % len(items)
    hot = set()
    for g in getattr(state, "last_games", []) or []:
        if getattr(g, "sport", "") == "soccer" and getattr(g, "state", "") == "live":
            lk = (getattr(g, "ref", {}) or {}).get("league_key")
            if lk:
                hot.add(lk)
    seen = {lg for lg, _ in picked}
    for lg, meta in items:
        if lg in hot and lg not in seen:
            picked.append((lg, meta))
            seen.add(lg)
    return picked


async def scan(app: Application) -> None:
    state: BotState = app.bot_data["state"]
    if state.lock.locked():
        return
    # сторожевой таймер: если процесс/сервер «спал», сигналы за это время потеряны
    now_ts = time.time()
    gap = now_ts - state.last_scan
    state.last_scan = now_ts
    if gap > 150:
        log.warning("пауза в работе %.0f мин — сканы не шли, события за это время пропущены", gap / 60)
    async with state.lock:
        session: aiohttp.ClientSession = app.bot_data["http"]
        khl = khl_client(app)

        if not STANDINGS.fresh():
            try:
                await STANDINGS.refresh(session)
                nh, ns, nb = STANDINGS.counts()
                log.info("таблицы обновлены: NHL %d, футбольных лиг %d, баскетбольных лиг %d", nh, ns, nb)
            except Exception as e:
                log.warning("standings: %s", e)

        # КХЛ: таблица раз в 12ч
        if time.time() - state.khl_table_ts > config.STANDINGS_TTL:
            try:
                state.khl_table = await khl.standings()
                state.khl_table_ts = time.time()
                log.info("таблица КХЛ: %d команд", len(state.khl_table))
            except Exception as e:
                log.warning("khl standings: %s", e)

        games: list[Game] = []

        sem = asyncio.Semaphore(config.LEAGUE_CONCURRENCY)

        async def _fetch_league(lg: str, meta: dict) -> list[Game]:
            async with sem:
                try:
                    return await fetch_soccer_games(session, lg, meta["name"], meta["avg_total"])
                except Exception as e:
                    log.warning("soccer %s: %s", lg, e)
                    return []

        async def _fetch_basketball(lg: str, meta: dict) -> list[Game]:
            async with sem:
                try:
                    return await fetch_basketball_games(session, lg, meta["name"], meta)
                except Exception as e:
                    log.warning("basketball %s: %s", lg, e)
                    return []

        # NHL + все футбольные и баскетбольные лиги параллельно
        tasks = [fetch_nhl_games(session)]
        _soc = _soccer_pick(state)
        tasks += [_fetch_league(lg, meta) for lg, meta in _soc]
        tasks += [_fetch_basketball(lg, meta) for lg, meta in config.BASKETBALL_LEAGUES.items()]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for r in results:
            if isinstance(r, Exception):
                log.warning("fetch: %s", r)
            elif isinstance(r, list):
                games += r

        # КХЛ — отдельно (нужен sessid, не больше 1 запроса/сек)
        try:
            games += await khl.calendar_today()
        except Exception as e:
            log.warning("khl calendar: %s", e)

        # Евролига — открытый API, ESPN её не отдаёт
        if getattr(config, "EUROLEAGUE_ENABLED", False):
            try:
                el_games = await sources_euroleague.fetch_games(session)
                games += el_games
                if el_games:
                    log.info("евролига: %d матчей", len(el_games))
            except Exception as e:
                log.warning("euroleague: %s", e)

        tennis: list = []
        if config.TENNIS_ENABLED:
            try:
                tennis = await sources_tennis.fetch_tennis_matches(session)
            except Exception as e:
                log.warning("tennis: %s", e)

        state.last_games = games
        live_n = sum(1 for g in games if g.state == "live")
        khl_n = sum(1 for g in games if g.source == "khl")
        log.info("скан: %d матчей, живых %d, теннис: %d (в игре %d)",
                 len(games), live_n, len(tennis), sum(1 for m in tennis if m.state == "in"))
        _note("скан: %d матчей, живых %d, кхл %d, теннис %d (в игре %d)" % (
            len(games), live_n, khl_n, len(tennis), sum(1 for m in tennis if m.state == "in")))

        # закрываем карточки, чьи отрезки закончились: дописываем итог в пост
        try:
            await settle_open_cards(app, games)
            await _settle_corners(app)
        except Exception:
            log.exception("settle")
        if tennis:
            try:
                await settle_tennis_cards(app, tennis)
            except Exception:
                log.exception("settle tennis")

        for m in tennis:
            try:
                await handle_tennis(app, m)
            except Exception:
                log.exception("tennis %s", getattr(m, "id", "?"))

        _reset_cycle_budget()
        _refresh_stake(state)          # 1 000 ₽ пока итогов мало, потом 1 500 ₽
        for g in games:
            try:
                if g.sport == "hockey":
                    await handle_hockey(app, g)
                elif g.sport == "basketball":
                    await handle_basketball(app, g)
                else:
                    await handle_soccer(app, g)
            except Exception:
                log.exception("handle %s", g.id)

        # самопроверка: снять показатели здоровья и, если что-то не так — сказать
        # владельцу в личку (не чаще раза в 45 минут). Никогда не роняет скан.
        try:
            await health.beat_and_report(app, state)
        except Exception:
            log.exception("health")


# ---------------------------------------------------------------------------
# Команды
# ---------------------------------------------------------------------------

async def on_channel_post(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Любой пост в канале, где бот админ, — заодно узнаём id канала."""
    msg = getattr(update, "channel_post", None) or getattr(update, "edited_channel_post", None)
    if msg is None:
        return
    chat = msg.chat
    _note(f"пост в канале {chat.id} «{getattr(chat, 'title', '') or chat.type}»")
    log.info("пост в канале %s (%s)", chat.id, chat.title)
    live = str(getattr(config, "CHANNEL", "") or "")
    if str(chat.id) == live or (getattr(chat, "username", "") and live.endswith(chat.username or "")):
        return                       # это основной канал, прематч сюда не привязываем
    # Канал угловых: владелец добавляет бота в новый канал и пишет там любой пост —
    # так бот узнаёт id. Привязываем только если это не канал прематча/лайва.
    if _prematch_chat():
        corners_now = _corners_chat()
        if not corners_now and str(chat.id) != str(_prematch_chat()):
            _bind_corners_chat(int(chat.id))
            _note(f"угловые: канал привязан — {chat.id} «{getattr(chat, 'title', '') or ''}»")
            owner = config.OWNER_CHAT_ID
            if owner:
                try:
                    await context.bot.send_message(
                        owner,
                        f"🚩 Канал угловых привязан: {getattr(chat, 'title', '') or chat.id}\n"
                        f"id `{chat.id}` — карточки на углы пойдут сюда и тебе в личку.\n"
                        f"Если это не тот канал — напиши, отвяжу.",
                        parse_mode="Markdown")
                except TelegramError:
                    pass
        return                       # канал прематча уже выбран
    _bind_prematch_chat(int(chat.id))
    _note(f"прематч: канал привязан — {chat.id} «{getattr(chat, 'title', '') or ''}»")
    owner = config.OWNER_CHAT_ID
    if owner:
        try:
            await context.bot.send_message(
                owner, f"✅ Прематч-канал привязан: {getattr(chat, 'title', '') or chat.id}\n"
                       f"id `{chat.id}` — карточки прематча теперь идут сюда и тебе в личку.",
                parse_mode="Markdown")
        except TelegramError:
            pass


async def on_my_chat_member(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Ловим момент, когда бота добавляют в канал/чат: пишем id в лог бота."""
    cm = getattr(update, "my_chat_member", None) or getattr(update, "chat_member", None)
    if cm is None:
        return
    chat = cm.chat
    status = getattr(cm.new_chat_member, "status", "")
    _note(f"бот в чате {chat.id} «{getattr(chat, 'title', '') or chat.type}» статус {status}")
    log.info("бот в чате %s (%s) статус %s", chat.id, chat.type, status)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    state: BotState = context.application.bot_data["state"]
    if update.effective_chat:
        state.subscribers.add(update.effective_chat.id)
        state.save_subs()
    await update.message.reply_text(
        "Привет! Я живые прогнозы на голы и очки.\n\n"
        "🏒 Хоккей (NHL, КХЛ): прогноз на *каждый период* — 1-й, 2-й, 3-й и овертайм.\n"
        "🏀 Баскетбол (NBA, WNBA, NBL, FIBA): прогноз на *каждую четверть*.\n"
        "⚽ Футбол (62 лиги): прогноз на 1-й и 2-й таймы.\n\n"
        "По каждому отрезку: тотал, «забьёт каждая / обе наберут», вероятность гола "
        "(очков) в ближайшие 5 и 10 минут.\n\n"
        "Команды:\n"
        "/games — текущие матчи\n"
        "/predict — прогнозы по живым матчам\n"
        "/stop — отключить уведомления\n\n"
        + DISCLAIMER.replace("_", ""),
        parse_mode="Markdown",
    )


async def cmd_stop(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    state: BotState = context.application.bot_data["state"]
    if update.effective_chat:
        state.subscribers.discard(update.effective_chat.id)
        state.save_subs()
    await update.message.reply_text("Уведомления отключены. /start — снова включить.")


def _game_line(g: Game) -> str:
    icon = {"hockey": "🏒", "basketball": "🏀"}.get(g.sport, "⚽")
    if g.state == "live":
        when = g.clock or "live"
        if g.sport == "soccer" and g.period in (1, 2):
            when = f"тайм {g.period}" + (f", {g.clock}" if g.clock else "")
        elif g.sport == "hockey" and g.period:
            label = "овертайм" if g.period >= 4 else f"период {g.period}"
            when = label + (f", {g.clock}" if g.clock else "")
        elif g.sport == "basketball" and g.period:
            pn = int(g.ref.get("periods") or 4)
            if g.period > pn:
                label = "овертайм"
            elif pn == 2:
                label = f"половина {g.period}"
            else:
                label = f"четверть {g.period}"
            when = label + (f", {g.clock}" if g.clock else "")
        return f"{icon} {g.league_ru}: {g.home} — {g.away} {g.score_str} · {when}"
    detail = g.status_text or ""
    return f"{icon} {g.league_ru}: {g.home} — {g.away} · {detail}"


async def cmd_games(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    state: BotState = context.application.bot_data["state"]
    games = state.last_games
    if not games:
        await update.message.reply_text("Данные ещё не загружены, подождите пару секунд.")
        return
    live = [g for g in games if g.state == "live"]
    pre = [g for g in games if g.state == "pre"][:8]
    post = [g for g in games if g.state == "post"][:6]
    lines = ["*Живые матчи:*"] if live else ["*Живых матчей сейчас нет.*"]
    lines += [_game_line(g) for g in live]
    if pre:
        lines.append("\n*Скоро:*")
        lines += [_game_line(g) for g in pre]
    if post:
        lines.append("\n*Завершённые:*")
        lines += [_game_line(g) for g in post]
    text = "\n".join(lines)
    await update.message.reply_text(_cut(text), parse_mode="Markdown")


async def cmd_predict(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    app = context.application
    state: BotState = app.bot_data["state"]
    live = [g for g in state.last_games if g.state == "live"]
    if not live:
        await update.message.reply_text(
            "Сейчас нет живых матчей. Загляните позже или посмотрите /games."
        )
        return
    chunks: list[str] = []
    for g in live:
        try:
            if g.sport == "hockey":
                period = min(g.period or 1, 4)
                pm = config.PERIOD_MINUTES if period <= 3 else config.OT_MINUTES
                periods = await _hockey_period_scores(app, g)
                elapsed = _period_elapsed(g, period, pm, state)
                f = _hockey_forecast(app, g, period, elapsed, periods)
                chunks.append(_hockey_period_text(g, f, period, periods)[0])
            elif g.sport == "basketball":
                periods_n = int(g.ref.get("periods") or 4)
                period = min(g.period or 1, periods_n + 3)
                pm = float(g.ref.get("period_minutes") or 12.0) if period <= periods_n else 5.0
                rem = _period_remaining_secs(g)
                elapsed = (max(0.0, pm - rem / 60.0) if rem is not None
                           else _period_elapsed(g, period, pm, state))
                f = _basketball_forecast(app, g, period, elapsed)
                chunks.append(_basketball_text(g, f, period, periods_n)[0])
            else:
                half = g.period if g.period in (1, 2) else 1
                f, elapsed = await _soccer_half_forecast(app, g, half)
                if f:
                    chunks.append(_soccer_half_text(g, f, half, elapsed)[0])
        except Exception as e:
            log.exception("predict %s", g.id)
            chunks.append(f"⚠ {g.home} — {g.away}: ошибка расчёта ({e})")
    text = "\n\n".join(chunks)
    # разбить на сообщения <= 3900
    while text:
        part = text[:3900]
        cut = part.rfind("\n\n") if len(text) > 3900 else len(part)
        if cut < 500:
            cut = len(part)
        await update.message.reply_text(part[:cut], parse_mode="Markdown")
        text = text[cut:].lstrip("\n")


async def cmd_max(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Статус публикации в мессенджер MAX."""
    if not config.MAX_TOKEN:
        await update.message.reply_text(
            "MAX пока не подключён.\n\n"
            "1. Создайте бота на business.max.ru (нужен верифицированный профиль "
            "ИП/юрлица/самозанятого) и скопируйте токен.\n"
            "2. Впишите в .env: MAX_BOT_TOKEN=...\n"
            "3. Добавьте бота в канал MAX администратором.\n"
            "4. Выполните: python3 max_setup.py wait — он покажет chat_id.\n"
            "5. Впишите MAX_CHAT_ID=... и перезапустите бота."
        )
        return
    if not config.MAX_CHAT_IDS:
        await update.message.reply_text(
            "Токен MAX есть, но chat_id не задан.\n"
            "Добавьте бота в канал MAX и выполните: python3 max_setup.py wait"
        )
        return
    await update.message.reply_text(
        "MAX подключён, публикую в: " + ", ".join(config.MAX_CHAT_IDS)
    )


async def cmd_prematch(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Показать или задать канал для предматчевых прогнозов."""
    owner = int(getattr(config, "OWNER_CHAT_ID", 0) or 0)
    chat_id = update.effective_chat.id if update.effective_chat else 0
    if owner and chat_id != owner:
        await update.message.reply_text("Команда только для владельца бота.")
        return
    arg = (context.args[0].strip() if context.args else "")
    if not arg:
        cur = _prematch_chat()
        await update.message.reply_text(
            f"Канал прематча: {cur or 'не задан (карточки идут только в личку)'}\n"
            "Задать: /prematch -1001234567890")
        return
    if not (arg.startswith("-100") or arg.lstrip("-").isdigit()):
        await update.message.reply_text("Нужен id канала числом, вида -1001234567890.")
        return
    _bind_prematch_chat(int(arg))
    _note(f"прематч: канал задан вручную — {arg}")
    await update.message.reply_text(f"✅ Канал прематча: {arg}. Пришлю туда ближайший прогноз.")


def _ban_candidates(state: BotState, min_n: int = 20, bad: float = -0.05) -> dict:
    """Что пора отключать: рынки, где факт хуже модели на 5+ п.п.

    Считаем по уже закрытым карточкам: сколько зашло против того, что обещала
    модель. Рынок с отрицательной разницей на 20+ карточках — кандидат в
    SKIP_MARKETS (так был найден баскетбольный «тотал меньше»: 43.5% против
    55.7% на 62 карточках).
    """
    res = list(((state.stats or {}).get("results")) or [])
    by_key: dict[tuple, list] = {}
    for r in res:
        if not r or r.get("push"):
            continue
        sport = str(r.get("sport") or "")
        market = str(r.get("market") or "")
        if not sport or not market:
            continue
        by_key.setdefault((sport, market), []).append(r)
    out = {"bad": [], "good": []}
    for key, rows in by_key.items():
        n = len(rows)
        if n < min_n:
            continue
        won = sum(1 for r in rows if r.get("won"))
        model = sum(float(r.get("p") or 0) for r in rows) / n
        diff = won / n - model
        row = {"sport": key[0], "market": key[1], "n": n, "fact": won / n,
               "model": model, "diff": diff}
        if diff <= bad:
            out["bad"].append(row)
        else:
            out["good"].append(row)
    out["bad"].sort(key=lambda x: x["diff"])
    out["good"].sort(key=lambda x: -x["diff"])
    return out


async def cmd_ban(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Что пора отключать: рынки, которые систематически хуже модели."""
    owner = int(getattr(config, "OWNER_CHAT_ID", 0) or 0)
    chat_id = getattr(getattr(update, "effective_chat", None), "id", 0)
    if owner and int(chat_id) != owner:
        await update.message.reply_text("Команда для владельца.")
        return
    state: BotState = context.application.bot_data["state"]
    data = _ban_candidates(state)
    banned = getattr(config, "SKIP_MARKETS", set()) or set()
    lines = ["🧹 *Что пора отключать*", ""]
    if data["bad"]:
        lines.append("*Хуже модели на 5+ п.п. — отключаем:*")
        for r in data["bad"]:
            mark = " (уже выключен)" if (r["sport"], r["market"]) in banned else ""
            lines.append(f"• {r['sport']} · {r['market']} — {r['n']} карточек, "
                         f"факт {r['fact'] * 100:.1f}% против модели {r['model'] * 100:.1f}% "
                         f"({r['diff'] * 100:+.1f} п.п.){mark}")
    else:
        lines.append("• Отключать сейчас нечего: ни один рынок не просел на 5+ п.п.")
    if data["good"]:
        lines.append("")
        lines.append("*Лучше модели — это оставляем:*")
        for r in data["good"][:5]:
            lines.append(f"• {r['sport']} · {r['market']} — {r['n']} карточек, "
                         f"{r['fact'] * 100:.1f}% против {r['model'] * 100:.1f}% "
                         f"({r['diff'] * 100:+.1f} п.п.)")
    lines += ["", f"_Всего закрытых карточек: {len((state.stats or {}).get('results') or [])}_"]
    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


async def cmd_why(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Почему бот молчал: последние причины пропусков (по одной строке на отрезок)."""
    owner = int(getattr(config, "OWNER_CHAT_ID", 0) or 0)
    chat_id = getattr(getattr(update, "effective_chat", None), "id", 0)
    if owner and int(chat_id) != owner:
        await update.message.reply_text("Команда для владельца.")
        return
    rows = _skips_load()[-12:]
    if not rows:
        await update.message.reply_text("Пропусков пока не было.")
        return
    lines = ["🤔 *Почему молчали* (последние причины, свежие сверху)", ""]
    for r in reversed(rows):
        try:
            stamp = time.strftime("%d.%m %H:%M", time.localtime(float(r.get("ts") or 0)))
        except Exception:
            stamp = "?"
        lines.append(f"`{stamp}` {r.get('msg')}")
    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Памятка «как читать прогнозы» — тот же текст, что закреплён в канале."""
    await update.message.reply_text(_cut(PIN_TEXT), parse_mode="Markdown")


async def cmd_channel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Показать статус канала; в группе/канале — показать chat_id этого чата."""
    chat = update.effective_chat
    if chat and chat.type in ("group", "supergroup", "channel"):
        await update.message.reply_text(
            f"id этого чата: `{chat.id}`\n"
            f"Настройка: добавьте в .env\n"
            f"TELEGRAM_CHANNEL={chat.id}\n"
            f"и перезапустите бота. Бот должен быть администратором "
            f"канала с правом публикации сообщений.",
            parse_mode="Markdown",
        )
        return
    if config.CHANNEL:
        only = " (только канал, личные уведомления выключены)" if config.CHANNEL_ONLY else ""
        await update.message.reply_text(
            f"Канал подключён: {config.CHANNEL}{only}.\n"
            f"Прогнозы будут публиковаться туда автоматически."
        )
    else:
        await update.message.reply_text(
            "Канал пока не настроен.\n\n"
            "1. Добавьте бота в канал администратором (право «Публикация сообщений»).\n"
            "2. Напишите /channel в канале — бот покажет id канала.\n"
            "3. Вставьте в .env строку:\n"
            "   TELEGRAM_CHANNEL=<id>\n"
            "4. Перезапустите бота."
        )


# ---------------------------------------------------------------------------
# Запуск
# ---------------------------------------------------------------------------

async def post_summary(app: Application, manual: bool = False) -> None:
    """Сводка дня в канал: сколько прогнозов закрыто, проходимость, ROI."""
    state: BotState = app.bot_data["state"]
    text = settler.summary_text(state.stats, epoch=_epoch(state),
                                qepoch=_qepoch(state))
    if config.CHANNEL:
        try:
            await app.bot.send_message(config.CHANNEL, text, parse_mode="Markdown")
            state.stats["last_summary"] = settler.day_key()
            _save_json(config.DATA_DIR / "stats.json", state.stats)
            log.info("сводка отправлена в канал")
            _note("сводка: отправлена")
        except TelegramError as e:
            log.warning("сводка в канал: %s", e)
            _note(f"сводка: ОШИБКА {e}")
    # прематч — отдельным постом в свой канал: у него своя статистика
    pre_text = _prematch_summary(state)
    pre_chat = _prematch_chat()
    if pre_text and pre_chat:
        try:
            await app.bot.send_message(pre_chat, pre_text, parse_mode="Markdown")
            log.info("сводка прематча отправлена в канал %s", pre_chat)
            _note("сводка прематча: отправлена в канал")
        except TelegramError as e:
            log.warning("сводка прематча: %s", e)
            _note(f"сводка прематча: ОШИБКА {e}")
    # угловые — своя сводка в свой канал: отдельный банк и отдельная проверка
    corners_chat = _corners_chat()
    if corners_chat:
        c_rows = state.stats.get("corners_results") or []
        try:
            c_text = settler.corners_summary(
                c_rows, epoch=_epoch(state), bank=float(config.BANK_RUB),
                stake=float(config.STAKE_RUB))
            await app.bot.send_message(corners_chat, c_text, parse_mode="Markdown")
            log.info("сводка угловых отправлена в канал %s", corners_chat)
            _note("сводка угловых: отправлена")
        except TelegramError as e:
            log.warning("сводка угловых: %s", e)
            _note(f"сводка угловых: ОШИБКА {e}")
    if manual:
        return


def _prematch_summary(state: BotState) -> str:
    """Текст итогов прематча: своя статистика, отдельно от лайва."""
    pre_days = state.stats.get("pre_days") or {}
    if not pre_days:
        return ""
    rows = [r for r in (state.stats.get("results") or []) if r.get("pre")]
    text = settler.summary_text({"days": pre_days, "results": rows},
                                title="ИТОГИ ПРЕМАТЧА", epoch=_epoch(state),
                                qepoch=_qepoch(state), mode="pre")
    # средний запас — то, чем прематч отличается от лайва
    edges = [float(r.get("edge") or 0.0) for r in rows if r.get("edge")]
    if edges:
        avg = sum(edges) / len(edges) * 100.0
        text += f"\n📉 Средний запас к рынку: *{avg:+.1f}%* (ставок: {len(edges)})"
    return text


async def post_fixtures(app: Application) -> None:
    """Утренний пост «что играют сегодня» в канал."""
    state: BotState = app.bot_data["state"]
    session: aiohttp.ClientSession = app.bot_data["http"]
    try:
        games = await fixtures.fetch_today(session)
    except Exception as e:
        log.warning("расписание: %s", e)
        _note(f"расписание: ОШИБКА {e}")
        return
    try:
        games = games + _extra_fixtures(state)
        games.sort(key=lambda g: (fixtures.SPORT_ORDER.get(g["sport"], 9), g["local"]))
    except Exception:
        log.exception("расписание: КХЛ/Евролига")
    text = fixtures.fixtures_text(games)
    if config.CHANNEL:
        try:
            await app.bot.send_message(config.CHANNEL, _cut(text), parse_mode="Markdown")
            state.stats["last_fixtures"] = settler.day_key()
            _save_json(config.DATA_DIR / "stats.json", state.stats)
            log.info("расписание отправлено в канал: %d матчей", len(games))
            _note(f"расписание: отправлено ({len(games)} матчей)")
        except TelegramError as e:
            log.warning("расписание в канал: %s", e)
            _note(f"расписание: ОШИБКА ОТПРАВКИ {e}")


async def _catchup_daily(app: Application) -> None:
    """Бот поднялся уже после времени сводки — доотправить её сразу, чтобы день не потерялся."""
    from datetime import datetime as _dt
    from zoneinfo import ZoneInfo
    state: BotState = app.bot_data["state"]
    tz = ZoneInfo(config.SUMMARY_TZ)
    now = _dt.now(tz)
    today = settler.day_key()
    try:
        sum_at = now.replace(hour=config.SUMMARY_HOUR, minute=config.SUMMARY_MINUTE,
                             second=0, microsecond=0)
        fix_at = now.replace(hour=config.SUMMARY_HOUR, minute=min(59, config.SUMMARY_MINUTE + 5),
                             second=0, microsecond=0)
    except ValueError:
        return
    _note(f"catch-up: now={now:%H:%M} sum={sum_at:%H:%M} last={state.stats.get('last_summary')} ch={bool(config.CHANNEL)}")
    if now >= sum_at and state.stats.get("last_summary") != today:
        log.info("доотправляю сводку за %s", today)
        await post_summary(app)
    if now >= fix_at and state.stats.get("last_fixtures") != today:
        log.info("доотправляю расписание за %s", today)
        await post_fixtures(app)


def _start_ts(g: Game) -> float:
    """Время начала матча (UTC-таймстемп). Нет даты — пробуем время из строки."""
    raw = str((g.ref or {}).get("date") or "")
    if raw:
        try:
            return datetime.datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
        except ValueError:
            pass
    m = re.match(r"(\d{1,2}):(\d{2})", str(g.clock or g.status_text or ""))
    if m:
        now = datetime.datetime.now(datetime.timezone.utc)
        return (now.replace(hour=int(m.group(1)), minute=int(m.group(2)),
                            second=0, microsecond=0) - datetime.timedelta(hours=3)).timestamp()
    return 0.0


PREMARKET_CHAT_FILE = "prematch_chat.txt"


def _need_sync() -> None:
    """Пометить, что состояние надо сохранить немедленно.

    Иначе метка «эта ставка уже опубликована» лежит только в памяти и в data/,
    а data/ уезжает в репозиторий раз в 3 минуты — при перезапуске бот забывал
    свежую карточку и выдавал по тому же матчу вторую такую же.
    """
    try:
        (config.DATA_DIR / ".need_sync").write_text(str(int(time.time())), encoding="utf-8")
    except OSError:
        pass


def _prematch_chat() -> str:
    """id канала для прематча: сначала секрет/переменная, потом файл в data/."""
    env = (getattr(config, "PREMARKET_CHANNEL", "") or "").strip()
    if env:
        return env
    try:
        val = (config.DATA_DIR / PREMARKET_CHAT_FILE).read_text(encoding="utf-8").strip()
        return val
    except OSError:
        return ""


def _bind_prematch_chat(chat_id: int) -> None:
    try:
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        (config.DATA_DIR / PREMARKET_CHAT_FILE).write_text(str(chat_id), encoding="utf-8")
    except OSError as e:
        log.warning("не смог записать канал прематча: %s", e)


def _prematch_text(p: "prematch.Pick") -> str:
    """Карточка предматчевой ставки: рынок, наша вероятность, запас."""
    icon = {"hockey": "🏒", "basketball": "🏀"}.get(p.sport, "⚽")
    msk = datetime.datetime.fromtimestamp(p.start_ts, datetime.timezone.utc) \
        + datetime.timedelta(hours=3)
    now_msk = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=3)
    if p.start_ts <= 0:
        when = "сегодня"
    elif msk.date() == now_msk.date():
        when = msk.strftime("%H:%M МСК")
    elif msk.date() == (now_msk + datetime.timedelta(days=1)).date():
        when = msk.strftime("завтра, %H:%M МСК")     # матч уже после полуночи
    else:
        when = msk.strftime("%d.%m, %H:%M МСК")
    stake = float(config.STAKE_RUB)
    payout = stake * round(p.price, 2)
    lines = [
        f"{icon} *ПРЕМАТЧ · {p.league_ru}*",
        "━━━━━━━━━━━━━━━",
        f"📍 {p.home} — {p.away}",
        f"⏰ начало {when}",
        "",
        f"🎯 *БЕРЁМ: {p.bet_text}*",
        f"💰 кф {p.price:.2f} · наша {p.p * 100:.0f}% · "
        f"{stake:,.0f} ₽ → {payout:,.0f} ₽".replace(",", " "),
        f"📊 рынок даёт {p.p_market * 100:.0f}% · запас {p.edge * 100:+.0f}%".replace("-", "−")
        + (" · цена собрана из ИТ Pinnacle" if p.market in ("btts", "both_over") else ""),
        f"🧮 {p.why}",
        *([f"📚 {p.extra['splits_text']}"] if p.extra.get("splits_text") else []),
        "",
        "_считаем по последним 10 играм на своей стороне, сверяем с реальным рынком_",
        "18+ Играй ответственно.",
    ]
    return "\n".join(lines)


async def _publish_prematch(app: Application, text: str) -> list[tuple[int, int, str, bool]]:
    """Прематч идёт в отдельный канал + владельцу в личку.

    Возвращает список отправленных постов, чтобы потом дописать в них итог.
    """
    entries: list[tuple[int, int, str, bool]] = []
    channel = _prematch_chat()
    if channel:
        try:
            msg = await app.bot.send_message(channel, _cut(text), parse_mode="Markdown")
            entries.append((int(msg.chat_id), int(msg.message_id), _cut(text), False))
        except TelegramError as e:
            _note(f"прематч: ОШИБКА канала {e}")
    owner = config.OWNER_CHAT_ID
    if owner:
        try:
            msg = await app.bot.send_message(owner, _cut(text), parse_mode="Markdown")
            entries.append((int(msg.chat_id), int(msg.message_id), _cut(text), False))
        except TelegramError as e:
            log.warning("прематч в личку: %s", e)
    return entries


async def _prematch_on_start(app: Application) -> None:
    """После старта: досылаем прематч в канал, если он уже привязан."""
    await asyncio.sleep(20)
    try:
        await prematch_catchup(app)
    except Exception as e:
        log.warning("прематч досыл на старте: %s", e)


async def prematch_catchup(app: Application) -> None:
    """Дослать в канал прематч-карточки, которые успели выйти только в личку.

    Канал мог быть не привязан в момент публикации (как было 29.12): карточки
    ушли владельцу, а в канал нет. Как только канал известен — доcылаем, но
    только по матчам, которые ещё не начались.
    """
    state: BotState = app.bot_data["state"]
    channel = _prematch_chat().strip()
    if not channel or not state.cards:
        return
    now = time.time()
    for key in list(state.cards):
        card = state.cards.get(key) or {}
        meta = card.get("meta") or {}
        if not meta.get("prematch"):
            continue
        start = float(meta.get("start_ts") or 0.0)
        if start and start < now:
            continue                    # матч уже идёт — досылать поздно
        refs = card.get("refs") or []
        if any(str(r[0]).strip() == channel for r in refs):
            continue                    # в канале уже есть
        text = card.get("text") or ""
        if not text:
            continue
        try:
            msg = await app.bot.send_message(channel, _cut(text), parse_mode="Markdown")
        except TelegramError as e:
            _note(f"прематч, досыл в канал: ОШИБКА {e}")
            continue
        state.add_card(key, meta, [(int(msg.chat_id), int(msg.message_id), _cut(text), False)])
        _need_sync()
        _note(f"прематч · досыл в канал · {meta.get('home')} — {meta.get('away')} · "
              f"{meta.get('bet_text')}")


_SPLIT_CACHE: dict[str, tuple[float, dict]] = {}
SPLIT_TTL = 1800.0            # полчаса: расписание команды меняется только после матча


async def _team_split(app: Application, g: Game, side: str) -> Optional[dict]:
    """Последние игры команды на своей стороне (дома/в гостях) — с кэшем.

    Владелец 31.12: прематч считаем по последним 10 домашним играм хозяев и
    последним 10 гостевым играм гостей, а не по таблице сезона.
    """
    session = app.bot_data.get("http")
    if session is None or g.source != "espn":
        return None
    team_id = str(g.ref.get("home_id" if side == "home" else "away_id") or "")
    if not team_id:
        return None
    lg = str(g.ref.get("league_key") or "")
    key = f"{g.sport}:{lg}:{team_id}:{side}"
    hit = _SPLIT_CACHE.get(key)
    if hit and time.time() - hit[0] < SPLIT_TTL:
        return hit[1]
    try:
        data = await sources_espn.fetch_team_split(
            session, g.sport, lg, team_id, side,
            int(getattr(config, "SPLIT_GAMES", 10)))
    except Exception as e:
        log.warning("срез %s: %s", key, e)
        return None
    if data:
        _SPLIT_CACHE[key] = (time.time(), data)
    return data


def _totals(st: Optional[tuple]) -> Optional[tuple]:
    """(среднее, среднее, игры) -> (сумма, сумма, игры). Нужно для таблиц баскетбола."""
    if not st or len(st) < 3:
        return st
    gf, ga, gp = float(st[0]), float(st[1]), int(st[2] or 0)
    if gp <= 0:
        return st
    return (gf * gp, ga * gp, gp)


def _split_line(g: Game, h: Optional[dict], a: Optional[dict]) -> str:
    """Строка для карточки: на каких играх считали и что они дали."""
    if not h or not a:
        return ""
    unit = {"basketball": "очк.", "hockey": "шайб"}.get(g.sport, "гол.")
    n = min(int(h.get("n") or 0), int(a.get("n") or 0))
    if n <= 0:
        return ""
    if n % 10 == 1 and n % 100 != 11:
        word = "игра"
    elif n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        word = "игры"
    else:
        word = "игр"
    return (f"последние {n} {word} на своей стороне: {g.home} дома "
            f"{h['gf']:.1f} забито / {h['ga']:.1f} пропущено, "
            f"{g.away} в гостях {a['gf']:.1f} / {a['ga']:.1f} {unit}")


async def prematch_scan(app: Application) -> None:
    """Раз в ~20 минут: смотрим предстоящие матчи и ищем запас против рынка."""
    if not getattr(config, "PREMARKET_ENABLED", False):
        return
    state: BotState = app.bot_data["state"]
    session: Optional[aiohttp.ClientSession] = app.bot_data.get("http")
    if session is None:
        return
    try:
        await prematch_catchup(app)      # вдруг канал привязали позже публикации
    except Exception as e:
        log.warning("прематч досыл: %s", e)
    if not state.last_games:
        return
    today_key = f"pm:{settler.day_key()}"
    _pmax = int(config.PREMARKET_MAX_PER_DAY or 0)
    if _pmax and int(state.sent.get(today_key) or 0) >= _pmax:
        return
    now = time.time()
    try:
        prematch.CALIB = _pre_calib(state)
    except Exception as e:
        log.warning("калибровка прематча: %s", e)
    horizon = float(config.PREMARKET_LOOKAHEAD_H) * 3600
    sports = tuple(getattr(config, "PREMARKET_SPORTS", ()))
    found: list["prematch.Pick"] = []
    refs_by_game: dict[str, dict] = {}      # id матча -> служебные id (для протокола)
    for g in state.last_games:
        if g.state != "pre" or g.sport not in sports:
            continue
        start = _start_ts(g)
        if not (0 < start - now < horizon):
            continue
        # 1) срез по последним играм на своей стороне (дома у хозяев, гостях у гостей)
        h_split = await _team_split(app, g, "home")
        a_split = await _team_split(app, g, "away")
        use_split = (h_split and a_split
                     and int(h_split.get("n") or 0) >= int(getattr(config, "SPLIT_MIN_GAMES", 4))
                     and int(a_split.get("n") or 0) >= int(getattr(config, "SPLIT_MIN_GAMES", 4)))
        if g.sport == "hockey":
            if g.source == "khl":
                h_stats = state.khl_table.get(str(g.ref.get("home_cid") or ""))
                a_stats = state.khl_table.get(str(g.ref.get("away_cid") or ""))
                avg = prematch.HOCKEY_TOTAL.get("КХЛ", 5.35)
            else:
                h_stats = STANDINGS.hockey(str(g.ref.get("home_id") or ""))
                a_stats = STANDINGS.hockey(str(g.ref.get("away_id") or ""))
                avg = prematch.HOCKEY_TOTAL.get("NHL", 6.15)
        elif g.sport == "basketball":
            lg = str(g.ref.get("league_key") or "")
            h_stats = STANDINGS.basketball(lg, str(g.ref.get("home_id") or ""))
            a_stats = STANDINGS.basketball(lg, str(g.ref.get("away_id") or ""))
            avg = float(g.ref.get("avg_total") or 220.0)
        else:
            lg = str(g.ref.get("league_key") or "")
            h_stats = STANDINGS.soccer(lg, str(g.ref.get("home_id") or ""))
            a_stats = STANDINGS.soccer(lg, str(g.ref.get("away_id") or ""))
            avg = float(g.ref.get("avg_total") or 2.7)
        boost = None
        if use_split:
            # prematch._strength делит забитое на число игр, поэтому в срез кладём
            # суммы, а не средние — иначе модель получает средние и делит их ещё раз.
            hn = float(h_split["n"])
            an = float(a_split["n"])
            h_stats = (h_split["gf"] * hn, h_split["ga"] * hn, int(hn))
            a_stats = (a_split["gf"] * an, a_split["ga"] * an, int(an))
            boost = 1.0                  # домашнее преимущество уже внутри среза
        elif g.sport == "basketball":
            # таблица баскетбола ESPN отдаёт очки В СРЕДНЕМ за игру, а модель ждёт
            # суммы с числом игр — приводим к одному виду (иначе модель = рынок).
            h_stats = _totals(h_stats)
            a_stats = _totals(a_stats)
        try:
            picks = await prematch.evaluate(session, g, g.sport, g.league_ru, g.home, g.away,
                                            start, g.id, avg, h_stats, a_stats,
                                            home_boost=boost)
        except Exception as e:
            log.warning("прематч %s: %s", g.id, e)
            continue
        refs_by_game[str(g.id)] = dict(g.ref or {})
        split_txt = _split_line(g, h_split, a_split) if use_split else ""
        for pk in picks:
            if split_txt:
                pk.extra["splits_text"] = split_txt
            if pk.key in state.sent:
                continue
            # Публикуем, если по цифрам есть запас. Порог низкий, потому что
            # направление теперь строго по срезу последних игр (не против него).
            if pk.edge < float(getattr(config, "PREMARKET_PUBLISH_EDGE", 0.02)):
                continue
            found.append(pk)
    found.sort(key=lambda x: -x.edge)
    sent_now = 0
    # один матч — одна предматчевая карточка в сутки: линия успевает съехать,
    # и без этого по одному матчу выходило по две ставки подряд
    per_game: dict[str, int] = {}
    for c in state.cards.values():
        m = c.get("meta") or {}
        if m.get("prematch"):
            gid = str(m.get("game_id"))
            per_game[gid] = per_game.get(gid, 0) + 1
    # один матч — одна предматчевая карточка. Раньше было 2, и по одному матчу
    # выходили «победа гостей» и «фора -0.5 на гостей» — по сути одна и та же
    # ставка двумя постами (правило владельца: дублей быть не должно).
    MAX_PER_GAME = 1
    used_family: dict[str, set[str]] = {}

    def _family(pk) -> str:
        """Семья рынка: тотал, фора хозяев, ИТ гостей и т.п. Одна ставка на семью."""
        k = pk.market
        if k in ("total_over", "total_under"):
            return "total"
        for pref in ("hand_", "it_", "win_"):
            if k.startswith(pref):
                return k[:len(pref)] + (k.split("_")[1] if len(k.split("_")) > 1 else "")
        return k
    for pk in found:
        _pmax = int(config.PREMARKET_MAX_PER_DAY or 0)
        if _pmax and int(state.sent.get(today_key) or 0) + sent_now >= _pmax:
            break
        if per_game.get(pk.game_id, 0) >= MAX_PER_GAME:   # не заваливаем один матч
            continue
        fam = used_family.setdefault(pk.game_id, set())
        if _family(pk) in fam:            # та же фора/тотал другой линией — не надо
            continue
        text = _prematch_text(pk)
        entries = await _publish_prematch(app, text)
        if not entries:
            continue
        market_map = {"total_over": "total_over", "total_under": "total_under",
                      "win_home": "home_more", "win_away": "away_more",
                      "it_home_over": "it_home_over", "it_away_over": "it_away_over",
                      "btts": "btts", "both_over": "both_over",
                      "hand_home": "hand_home", "hand_away": "hand_away"}
        meta = {"sport": pk.sport, "game_id": pk.game_id, "period": 0, "start_ts": pk.start_ts,
                "period_label": "матча", "market": market_map.get(pk.market, pk.market),
                "line": pk.line, "bet_text": pk.bet_text, "p": pk.p,
                "stake": float(config.STAKE_RUB), "home": pk.home, "away": pk.away,
                "league_ru": pk.league_ru, "grade": "A" if pk.edge >= 0.08 else "B",
                "pre": True, "market_price": pk.price, "market_edge": pk.edge,
                "prematch": True,
                # нужно, чтобы закрыть карточку по протоколу, если матч пропадёт из выдачи
                "src": {"event_id": str(pk.game_id),
                        "league_key": str((refs_by_game.get(str(pk.game_id)) or {}).get("league_key") or "")}}
        state.add_card(pk.key, meta, entries)
        state.mark(pk.key)
        _need_sync()
        per_game[pk.game_id] = per_game.get(pk.game_id, 0) + 1
        used_family.setdefault(pk.game_id, set()).add(_family(pk))
        sent_now += 1
        state.sent[today_key] = int(state.sent.get(today_key) or 0) + 1
        _note(f"прематч · {pk.league_ru} · {pk.home} — {pk.away} · {pk.bet_text} · "
              f"кф {pk.price:.2f} · запас {pk.edge * 100:+.0f}%")
    if sent_now:
        _save_json(config.DATA_DIR / "sent.json", state.sent)


def _extra_fixtures(state: BotState) -> list[dict]:
    """КХЛ и Евролига в формате расписания: ESPN их не отдаёт, берём из скана."""
    utc = datetime.timezone.utc
    msk = datetime.timezone(datetime.timedelta(hours=3))
    out: list[dict] = []
    for g in state.last_games:
        if g.source not in ("khl", "euroleague"):
            continue
        ts: float = 9e18
        raw = str((g.ref or {}).get("date") or "")
        if raw:
            try:
                ts = datetime.datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
            except ValueError:
                pass
        if ts >= 9e17:                     # нет даты — берём время начала из строки
            m = re.match(r"(\d{1,2}):(\d{2})", str(g.clock or ""))
            if not m:
                continue
            now = datetime.datetime.now(utc)
            ts = (now.replace(hour=int(m.group(1)), minute=int(m.group(2)),
                              second=0, microsecond=0) - datetime.timedelta(hours=3)).timestamp()
        out.append({
            "ts": datetime.datetime.fromtimestamp(ts, utc),
            "local": datetime.datetime.fromtimestamp(ts, msk),
            "home": g.home, "away": g.away,
            "state": {"live": "in", "post": "post"}.get(g.state, "pre"),
            "league": g.league_ru, "sport": g.sport,
        })
    return out


async def cmd_today(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Матчи на сегодня: ESPN-лиги + КХЛ + Евролига, время МСК."""
    app = context.application
    state: BotState = app.bot_data["state"]
    session: aiohttp.ClientSession = app.bot_data["http"]
    games: list[dict] = []
    try:
        games = await fixtures.fetch_today(session)
    except Exception as e:
        log.warning("расписание: %s", e)
    try:
        games = games + _extra_fixtures(state)
    except Exception:
        log.exception("расписание: КХЛ/Евролига")
    if not games:
        await update.message.reply_text("Не смог получить расписание — попробуйте через минуту.")
        return
    games.sort(key=lambda g: (fixtures.SPORT_ORDER.get(g["sport"], 9), g["local"]))
    await update.message.reply_text(_cut(fixtures.fixtures_text(games)), parse_mode="Markdown")


async def cmd_stats(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Показать статистику по закрытым прогнозам прямо в чате."""
    state: BotState = context.application.bot_data["state"]
    # «жив ли бот» — первым делом: если статистика молчит, сразу видно, что
    # скан не идёт, а не приходится гадать по времени последней карточки
    mins = int(max(0.0, time.time() - float(getattr(state, "last_scan", time.time()))) / 60)
    alive = "🟢 бот на связи" if mins < 5 else f"🟠 скан не идёт уже {mins} мин"
    await update.message.reply_text(
        f"{alive} · открытых карточек {len(state.cards)}")
    await _reply_safe(update, settler.summary_text(
        state.stats, title="ЛАЙВ · статистика", epoch=_epoch(state),
        qepoch=_qepoch(state)))
    pre = _prematch_summary(state)
    await _reply_safe(update, pre or "🎯 *ПРЕМАТЧ*\nЗакрытых предматчевых прогнозов "
                                    "пока нет — первая статистика появится после первых матчей.")


async def cmd_rez(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Разбор статистики: рынки, лиги, полосы вероятности, слабые часы."""
    state: BotState = context.application.bot_data["state"]
    text = settler.breakdown_text(state.stats.get("results") or [], epoch=_epoch(state))
    await _reply_safe(update, text)


async def cmd_cards(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Сколько карточек ждут своего итога."""
    state: BotState = context.application.bot_data["state"]
    n = len(state.cards)
    keys = "\n".join(f"• {k}" for k in list(state.cards)[-8:])
    await update.message.reply_text(
        f"Открытых карточек: {n}" + (f"\n{keys}" if keys else ""))


def _parse_post_link(link: str) -> Optional[list[int]]:
    """Ссылка на пост канала → [chat_id, message_id].

    Понимает приватные ссылки вида https://t.me/c/1004378952170/12345.
    Нужна, чтобы дописать итог ИМЕННО в старый пост, а не публиковать новый.
    """
    m = re.search(r"t\.me/c/(\d+)/(\d+)", str(link or ""))
    if not m:
        return None
    digits = m.group(1)
    # в ссылке бывает и «внутренний» номер канала (4378952170), и полный
    # (-1004378952170 без минуса) — приводим к одному виду
    if digits.startswith("100") and len(digits) >= 13:
        digits = digits[3:]
    return [-int("100" + digits), int(m.group(2))]


def _apply_repair(app: Application) -> None:
    """Догнать карточки, которые вышли в канал, но не попали в сохранённое состояние.

    Такое случилось 30.12: прогон 03:15–03:40 UTC не мог сохранить состояние,
    три карточки остались в канале без итога и вне статистики. Их посты уже не
    найти (id не сохранились), поэтому итог придёт отдельным сообщением
    (см. _post_orphan_itog), а сама карточка попадёт в статистику как обычная.

    Список лежит в data/repair.json: [{"key": ..., "meta": {...}, "ts": ...}].
    Файл одноразовый: после переноса в состояние он удаляется.
    """
    path = config.DATA_DIR / "repair.json"
    if not path.exists():
        return
    state: BotState = app.bot_data.get("state")
    if state is None:
        return
    try:
        rows = _load_json(path, []) or []
    except Exception as e:
        log.warning("repair.json не читается: %s", e)
        return
    added = 0
    for row in rows:
        key = str(row.get("key") or "").strip()
        meta = row.get("meta") or {}
        if not key or not meta or key in state.cards:
            continue
        # Пост карточки: итог надо дописать в него, а не публиковать новое
        # сообщение. Текст поста обязателен — иначе правка затрёт саму карточку
        # (Telegram заменяет текст целиком), поэтому без текста пост не берём.
        text = str(row.get("text") or "")
        refs: list[list[int]] = []
        if text:
            for r in row.get("refs") or []:
                try:
                    refs.append([int(r[0]), int(r[1])])
                except (TypeError, ValueError, IndexError):
                    continue
            got = _parse_post_link(row.get("link") or "")
            if got and got not in refs:
                refs.append(got)
        entries = [(cid, mid, text, False) for cid, mid in refs]
        state.add_card(key, meta, entries)
        if row.get("ts"):
            state.cards[key]["ts"] = float(row["ts"])
        added += 1
        if refs:
            log.info("восстановление: %s — итог допишем в пост %s/%s",
                     key, refs[0][0], refs[0][1])
        else:
            log.info("восстановление: %s — поста нет, итог уйдёт только владельцу", key)
    try:
        path.unlink()
    except OSError:
        pass
    if added:
        _note(f"восстановление: добавлено карточек без поста {added}")
        log.info("восстановление: добавил карточек %d", added)


async def _guarded_scan(context) -> None:
    """Скан под сторожем: зависший сетевой запрос не должен навсегда останавливать бота."""
    app: Application = context.application
    try:
        await ensure_epoch(app)
    except Exception:
        log.exception("отсечка")
    try:
        await asyncio.wait_for(scan(app), timeout=300)
    except asyncio.TimeoutError:
        log.warning("скан завис дольше 5 минут — прерываю и продолжаю")
        _note("скан: таймаут 5 мин, перезапуск цикла")
    except Exception:
        log.exception("скан упал")
        _note("скан: ошибка, см. логи")


async def _post_init(app: Application) -> None:
    app.bot_data["http"] = aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=25, sock_connect=8))
    _note("post_init: старт")
    app.bot_data["state"] = BotState()
    try:
        _apply_repair(app)          # карточки, потерянные при обрыве сохранения
    except Exception:
        log.exception("восстановление карточек")
    app.bot_data["khl"] = KhlClient(app.bot_data["http"])
    app.bot_data["max"] = (
        MaxPublisher(config.MAX_TOKEN, config.MAX_CHAT_IDS, app.bot_data["http"])
        if config.MAX_TOKEN else None
    )
    app.job_queue.run_repeating(
        _guarded_scan,
        interval=config.SCAN_INTERVAL,
        first=15,
        name="scan",
    )
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo(config.SUMMARY_TZ)
        app.job_queue.run_daily(
            lambda ctx: post_summary(ctx.application),
            time=datetime.time(hour=config.SUMMARY_HOUR, minute=config.SUMMARY_MINUTE, tzinfo=tz),
            name="summary",
        )
        app.job_queue.run_daily(
            lambda ctx: post_fixtures(ctx.application),
            time=datetime.time(hour=config.SUMMARY_HOUR, minute=min(59, config.SUMMARY_MINUTE + 5), tzinfo=tz),
            name="fixtures",
        )
        log.info("сводка дня: %02d:%02d %s", config.SUMMARY_HOUR, config.SUMMARY_MINUTE, config.SUMMARY_TZ)
        _note("post_init: планировщик ok")
        if getattr(config, "PREMARKET_ENABLED", False):
            app.job_queue.run_repeating(
                lambda ctx: prematch_scan(ctx.application),
                interval=int(config.PREMARKET_INTERVAL),
                first=150,
                name="prematch",
            )
            log.info("прематч: каждые %s с, канал %s", config.PREMARKET_INTERVAL,
                     _prematch_chat() or "не задан (только личка)")
            _note(f"прематч: включён, канал {_prematch_chat() or 'не задан'}")
        app.create_task(_prematch_on_start(app))
        app.create_task(_catchup_daily(app))
    except Exception as e:
        log.warning("не удалось поставить сводку дня: %s", e)
        _note(f"post_init: ОШИБКА планировщика {e}")
    await app.bot.set_my_commands([
        BotCommand("games", "текущие матчи"),
        BotCommand("predict", "прогнозы по живым матчам"),
        BotCommand("start", "включить уведомления"),
        BotCommand("stop", "выключить уведомления"),
        BotCommand("channel", "подключить канал"),
        BotCommand("max", "статус публикации в MAX"),
        BotCommand("today", "матчи на сегодня"),
        BotCommand("stats", "статистика и ROI"),
        BotCommand("why", "почему бот молчал по матчу"),
        BotCommand("ban", "что пора отключать"),
        BotCommand("cards", "открытые карточки"),
        BotCommand("help", "помощь"),
    ])
    if config.CHANNEL:
        log.info("канал: %s%s", config.CHANNEL, " (только канал)" if config.CHANNEL_ONLY else "")
    if config.MAX_TOKEN:
        if config.MAX_CHAT_IDS:
            log.info("MAX: %d чат(ов): %s", len(config.MAX_CHAT_IDS), ", ".join(config.MAX_CHAT_IDS))
        else:
            log.warning("MAX: токен есть, но MAX_CHAT_ID не задан — публикации не будет "
                        "(узнать chat_id: python3 max_setup.py wait)")
    log.info("бот запущен, интервал скана %s с", config.SCAN_INTERVAL)


async def _post_shutdown(app: Application) -> None:
    session: Optional[aiohttp.ClientSession] = app.bot_data.get("http")
    if session:
        await session.close()


def main() -> None:
    if not config.TOKEN:
        print(
            "Не задан TELEGRAM_BOT_TOKEN.\n"
            "Создайте файл .env рядом с ботом:\n"
            "  TELEGRAM_BOT_TOKEN=123456:ABC-your-token\n"
            "или экспортируйте переменную окружения.",
            file=sys.stderr,
        )
        sys.exit(2)
    app = (
        Application.builder()
        .token(config.TOKEN)
        .post_init(_post_init)
        .post_shutdown(_post_shutdown)
        .build()
    )
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("stop", cmd_stop))
    app.add_handler(CommandHandler("games", cmd_games))
    app.add_handler(CommandHandler("today", cmd_today))
    app.add_handler(CommandHandler("prematch", cmd_prematch))
    try:
        from telegram.ext import ChatMemberHandler
        app.add_handler(ChatMemberHandler(on_my_chat_member, ChatMemberHandler.MY_CHAT_MEMBER))
        app.add_handler(MessageHandler(filters.UpdateType.CHANNEL_POST, on_channel_post))
        app.add_handler(MessageHandler(filters.UpdateType.EDITED_CHANNEL_POST, on_channel_post))
    except Exception as e:
        log.warning("обработчики канала: %s", e)
    app.add_handler(CommandHandler("predict", cmd_predict))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("why", cmd_why))
    app.add_handler(CommandHandler("ban", cmd_ban))
    app.add_handler(CommandHandler("channel", cmd_channel))
    app.add_handler(CommandHandler("max", cmd_max))
    app.add_handler(CommandHandler("stats", cmd_stats))
    app.add_handler(CommandHandler("rez", cmd_rez))
    app.add_handler(CommandHandler("cards", cmd_cards))
    log.info("polling…")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
