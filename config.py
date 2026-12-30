"""Конфигурация бота: токен, лиги, параметры модели."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key, val = key.strip(), val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


_load_dotenv(BASE_DIR / ".env")

TOKEN: str = os.environ.get("TELEGRAM_BOT_TOKEN", "")

# Канал для публикации прогнозов: @username или числовой id (например -100...)
CHANNEL: str = os.environ.get("TELEGRAM_CHANNEL", "").strip()
# Да = слать прогнозы только в канал (личные подписки игнорируются)
CHANNEL_ONLY: bool = os.environ.get("TELEGRAM_CHANNEL_ONLY", "").strip().lower() in ("1", "true", "yes")

# Кому уходит ПОЛНАЯ карточка с расчётом (личка владельца бота).
# В канал — короткая версия, сюда — всегда полная, даже при CHANNEL_ONLY.
OWNER_CHAT_ID: int = int(os.environ.get("OWNER_CHAT_ID", "7535779326") or 0)

# --- MAX (мессенджер) ------------------------------------------------------
# Bot API: https://platform-api2.max.ru, токен только в заголовке Authorization.
# Бот создаётся на business.max.ru (нужен верифицированный профиль ИП/юрлица/самозанятого).
MAX_TOKEN: str = os.environ.get("MAX_BOT_TOKEN", "").strip()
# Один или несколько chat_id каналов/чатов через запятую
MAX_CHAT_IDS: list[str] = [
    c.strip() for c in os.environ.get("MAX_CHAT_ID", "").replace(";", ",").split(",") if c.strip()
]
MAX_ENABLED: bool = bool(MAX_TOKEN and MAX_CHAT_IDS)

# --- Источники -------------------------------------------------------------
ESPN_HOCKEY_SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/hockey/nhl/scoreboard"
ESPN_HOCKEY_SUMMARY = "https://site.api.espn.com/apis/site/v2/sports/hockey/nhl/summary?event={id}"
ESPN_HOCKEY_STANDINGS = "https://site.api.espn.com/apis/v2/sports/hockey/nhl/standings"
ESPN_SOCCER_SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/soccer/{lg}/scoreboard"
ESPN_SOCCER_SUMMARY = "https://site.api.espn.com/apis/site/v2/sports/soccer/{lg}/summary?event={id}"
ESPN_SOCCER_STANDINGS = "https://site.api.espn.com/apis/v2/sports/soccer/{lg}/standings"
ESPN_BASKETBALL_SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/basketball/{lg}/scoreboard"
ESPN_BASKETBALL_SUMMARY = "https://site.api.espn.com/apis/site/v2/sports/basketball/{lg}/summary?event={id}"
ESPN_BASKETBALL_STANDINGS = "https://site.api.espn.com/apis/v2/sports/basketball/{lg}/standings"

KHL_SITE = "https://www.khl.ru"
KHL_TOURNAMENT = 1436  # регулярный чемпионат 2026-27

# Лиги футбола: ключ ESPN -> русское имя, средний тотал матчей лиги.
# Все лиги, доступные на site.api.espn.com (проверены HTTP 200).
SOCCER_LEAGUES: dict[str, dict] = {
    # --- Топ-5 и Еврокубки ---
    "eng.1": {"name": "АПЛ", "avg_total": 2.90},
    "esp.1": {"name": "Ла Лига", "avg_total": 2.75},
    "ita.1": {"name": "Серия А", "avg_total": 2.75},
    "ger.1": {"name": "Бундеслига", "avg_total": 3.10},
    "fra.1": {"name": "Лига 1", "avg_total": 2.80},
    "uefa.champions": {"name": "Лига чемпионов", "avg_total": 2.95},
    "uefa.europa": {"name": "Лига Европы", "avg_total": 2.85},
    "uefa.europa.conf": {"name": "Лига Конференций", "avg_total": 2.80},
    # --- Европа: чемпионаты ---
    "por.1": {"name": "Лига Португалии", "avg_total": 2.60},
    "ned.1": {"name": "Эредивизи", "avg_total": 3.00},
    "tur.1": {"name": "Суперлига Турции", "avg_total": 2.70},
    "bel.1": {"name": "Лига Бельгии", "avg_total": 2.85},
    "sco.1": {"name": "Премьершип Шотландии", "avg_total": 2.70},
    "gre.1": {"name": "Суперлига Греции", "avg_total": 2.40},
    "sui.1": {"name": "Суперлига Швейцарии", "avg_total": 2.80},
    "aut.1": {"name": "Бундеслига Австрии", "avg_total": 2.90},
    "den.1": {"name": "Суперлига Дании", "avg_total": 2.70},
    "nor.1": {"name": "Элитсериен", "avg_total": 2.80},
    "swe.1": {"name": "Алльсвенскан", "avg_total": 2.75},
    "fin.1": {"name": "Вейккауслига", "avg_total": 2.50},
    "rou.1": {"name": "Лига 1 Румынии", "avg_total": 2.40},
    "isr.1": {"name": "Премьер-лига Израиля", "avg_total": 2.50},
    "irl.1": {"name": "Премьер-лига Ирландии", "avg_total": 2.45},
    "wal.1": {"name": "Премьершип Уэльса", "avg_total": 2.50},
    "mlt.1": {"name": "Чемпионат Мальты", "avg_total": 2.40},
    "cyp.1": {"name": "Чемпионат Кипра", "avg_total": 2.45},
    # --- Вторые дивизионы ---
    "eng.2": {"name": "Чемпионшип", "avg_total": 2.55},
    "eng.3": {"name": "Лига 1 Англии", "avg_total": 2.50},
    "esp.2": {"name": "Ла Лига 2", "avg_total": 2.45},
    "ita.2": {"name": "Серия B", "avg_total": 2.45},
    "ger.2": {"name": "2. Бундеслига", "avg_total": 2.75},
    "fra.2": {"name": "Лига 2", "avg_total": 2.45},
    "ned.2": {"name": "Эрстедивизи", "avg_total": 2.80},
    "tur.2": {"name": "Первая лига Турции", "avg_total": 2.60},
    "bra.2": {"name": "Серия B Бразилии", "avg_total": 2.30},
    "arg.2": {"name": "Примера B Аргентины", "avg_total": 2.30},
    "sco.2": {"name": "Чемпионшип Шотландии", "avg_total": 2.55},
    # --- Россия ---
    "rus.1": {"name": "РПЛ", "avg_total": 2.50},
    # --- Америка ---
    "usa.1": {"name": "MLS", "avg_total": 2.90},
    "mex.1": {"name": "Лига MX", "avg_total": 2.55},
    "bra.1": {"name": "Серия А Бразилии", "avg_total": 2.50},
    "arg.1": {"name": "Лига Аргентины", "avg_total": 2.35},
    "col.1": {"name": "Лига Колумбии", "avg_total": 2.35},
    "uru.1": {"name": "Лига Уругвая", "avg_total": 2.35},
    "par.1": {"name": "Лига Парагвая", "avg_total": 2.40},
    "ecu.1": {"name": "Лига Эквадора", "avg_total": 2.35},
    "bol.1": {"name": "Лига Боливии", "avg_total": 2.60},
    "per.1": {"name": "Лига Перу", "avg_total": 2.40},
    "ven.1": {"name": "Лига Венесуэлы", "avg_total": 2.40},
    "crc.1": {"name": "Лига Коста-Рики", "avg_total": 2.40},
    "gua.1": {"name": "Лига Гватемалы", "avg_total": 2.40},
    "slv.1": {"name": "Лига Сальвадора", "avg_total": 2.35},
    # --- Азия и Океания ---
    "jpn.1": {"name": "Джей-лига", "avg_total": 2.70},
    "chn.1": {"name": "Суперлига Китая", "avg_total": 2.65},
    "tha.1": {"name": "Премьер-лига Таиланда", "avg_total": 2.70},
    "idn.1": {"name": "Лига 1 Индонезии", "avg_total": 2.55},
    "sgp.1": {"name": "Премьер-лига Сингапура", "avg_total": 2.70},
    "ind.1": {"name": "И-Лига Индии", "avg_total": 2.60},
    "aus.1": {"name": "A-Лига Австралии", "avg_total": 2.90},
    "nga.1": {"name": "Премьер-лига Нигерии", "avg_total": 2.40},
    # --- Непопулярные лиги и кубки (днём по МСК тоже играют) ---
    "chi.1": {"name": "Чили", "avg_total": 2.55},
    "chi.2": {"name": "Чили 2", "avg_total": 2.45},
    "uru.2": {"name": "Уругвай 2", "avg_total": 2.30},
    "mex.2": {"name": "Мексика · Экспансьон", "avg_total": 2.55},
    "den.2": {"name": "Дания 1-й дивизион", "avg_total": 2.65},
    "uefa.nations": {"name": "Лига наций УЕФА", "avg_total": 2.60},
    "fifa.cwc": {"name": "Клубный ЧМ", "avg_total": 2.70},
    "uefa.super_cup": {"name": "Суперкубок УЕФА", "avg_total": 2.90},
    "conmebol.libertadores": {"name": "Кубок Либертадорес", "avg_total": 2.40},
    "concacaf.champions": {"name": "Лига чемпионов КОНКАКАФ", "avg_total": 2.70},
    "aus.w.1": {"name": "A-Лига Австралии (жен.)", "avg_total": 2.90},
    "eng.w.1": {"name": "Суперлига Англии (жен.)", "avg_total": 2.90},
    "esp.w.1": {"name": "Лига F Испании (жен.)", "avg_total": 2.80},
    "uefa.wchampions": {"name": "Лига чемпионов УЕФА (жен.)", "avg_total": 2.90},
    # --- Сборные ---
    "fifa.world": {"name": "Чемпионат мира", "avg_total": 2.60},
    "fifa.worldq.afc": {"name": "Отбор ЧМ (АФК)", "avg_total": 2.60},
    "fifa.worldq.conmebol": {"name": "Отбор ЧМ (КОНМЕБОЛ)", "avg_total": 2.50},
}

# Баскетбольные лиги (все, что отдаёт ESPN без ключа).
# avg_total — средний тотал очков за матч; period_minutes — длина периода (четверти/половины).
BASKETBALL_LEAGUES: dict[str, dict] = {
    "nba": {"name": "NBA", "avg_total": 228.0, "period_minutes": 12.0, "periods": 4},
    "wnba": {"name": "WNBA", "avg_total": 160.0, "period_minutes": 10.0, "periods": 4},
    "nbl": {"name": "NBL Австралии", "avg_total": 180.0, "period_minutes": 10.0, "periods": 4},
    "fiba": {"name": "FIBA", "avg_total": 158.0, "period_minutes": 10.0, "periods": 4},
}

# NCAA (мужской и женский колледж-баскетбол) выключен по просьбе владельца:
# за ночь играет 60+ матчей, канал забивался колледж-баскетболом и тонул
# футбол с хоккеем. Вернуть — поставить True (больше ничего менять не нужно).
BASKETBALL_NCAA_ENABLED = False
NCAA_LEAGUES: dict[str, dict] = {
    "mens-college-basketball": {"name": "NCAA (муж.)", "avg_total": 146.0, "period_minutes": 20.0, "periods": 2},
    "womens-college-basketball": {"name": "NCAA (жен.)", "avg_total": 136.0, "period_minutes": 10.0, "periods": 4},
}
# G-Лига (фарм-лига NBA) тоже выключена: названия клубов вида «College Park
# Skyhawks», «Capital City Go-Go» читаются как колледж, но матчей много и они
# так же забивают канал. Вернуть — BASKETBALL_GLEAGUE_ENABLED = True.
BASKETBALL_GLEAGUE_ENABLED = False
GLEAGUE_LEAGUES: dict[str, dict] = {
    "nba-development": {"name": "G-Лига", "avg_total": 224.0, "period_minutes": 12.0, "periods": 4},
}

if BASKETBALL_NCAA_ENABLED:
    BASKETBALL_LEAGUES.update(NCAA_LEAGUES)
if BASKETBALL_GLEAGUE_ENABLED:
    BASKETBALL_LEAGUES.update(GLEAGUE_LEAGUES)

# Сколько лиг опрашивать параллельно (ESPN)
LEAGUE_CONCURRENCY = 10

# --- Евролига (баскетбол): открытый API Евролиги, ключи не нужны -----------
# --- Реальные коэффициенты с рынка (Pinnacle, без ключей) ------------------
# В карточке показываем цену рынка; если рынок платит меньше нашего расчётного
# кэфа — карточку не даём (запаса нет, подписчика не вводим в заблуждение).
MARKET_ODDS_ENABLED = True
# --- Предматчевые прогнозы (отдельный канал + личка) ----------------------
PREMARKET_ENABLED = True
PREMARKET_CHANNEL = os.environ.get("PREMARKET_CHANNEL", "")   # id нового канала (-100...)
PREMARKET_SPORTS = ("soccer", "hockey", "basketball")
PREMARKET_BLEND = 0.35         # вес своей модели против рынка (рынок сильнее)
PREMARKET_MIN_EDGE = 0.03      # минимальный запас против рыночной цены
PREMARKET_MIN_GAP = 0.02
PREMARKET_MAX_EDGE = 0.12      # больше — считаем ошибкой модели, а не запасом       # наша вероятность должна быть выше рыночной на 2 п.п.
PREMARKET_MAX_PER_DAY = 0      # 0 — лимита нет: идёт всё, что проходит порог
PREMARKET_LOOKAHEAD_H = 14.0   # за сколько часов до матча начинаем считать
PREMARKET_INTERVAL = 1200      # как часто проверять (сек)

MARKET_MIN_EDGE = -0.03      # запас хуже −3% — в канал не идём (видит только владелец)
MARKET_SKIP_EDGE = -0.12     # запас хуже −12% — карточку не даём совсем

EUROLEAGUE_ENABLED = True
EUROLEAGUE_META = {"name": "Евролига", "avg_total": 160.0,
                   "period_minutes": 10.0, "periods": 4}

# --- Параметры модели хоккея (все периоды) --------------------------------
NHL_AVG_TOTAL = 6.10        # средний тотал матча NHL
KHL_AVG_TOTAL = 5.20        # средний тотал матча КХЛ
PERIOD_MINUTES = 20.0       # длина периода по часам
OT_MINUTES = 5.0            # овертайм (регулярка)
OT_EXP_GOALS = 0.85         # ожидаемый тотал голов в овертайме (3 на 3)
# доля голов по периодам матча (сумма = 1.0)
PERIOD_SHARES: dict[int, float] = {1: 0.33, 2: 0.34, 3: 0.33}
P2_SHARE = 0.34             # совместимость: доля 2-го периода
P1_SHARE = 0.33             # совместимость: доля 1-го периода
P2_MINUTES = 20.0           # совместимость
BOOST_TRAILING = 1.06       # отстающая команда атакует активнее
BOOST_LEADING = 0.98        # ведущая команда

# --- Параметры модели баскетбола ------------------------------------------
# доля очков по периодам (последняя четверть чуть результативнее)
BASKETBALL_PERIOD_SHARES: dict[int, float] = {1: 0.245, 2: 0.250, 3: 0.250, 4: 0.255}
BASKETBALL_SD_RATIO = 0.28  # сигма очков команды за период ≈ 0.28 * среднего
BASKETBALL_SD_FLOOR = 1.5
BASKETBALL_BTTS_LINE = 0.80  # линия «каждая команда наберёт» = 80% от среднего команды за период

# --- Параметры модели футбола (таймы) -------------------------------------
FIRST_HALF_SHARE = 0.42
SECOND_HALF_SHARE = 0.58
HALF_MINUTES = 45.0

# --- Служебное -------------------------------------------------------------
# Во сколько по Москве публиковать сводку дня (итоги, проходимость, ROI)
# ниже этого кэфа ставки не берём вовсе (мелкие кэфы съедают прибыль)
MIN_ODDS = float(os.environ.get("MIN_ODDS", "1.50"))

# --- Жёсткие фильтры качества ------------------------------------------------
# Разбор статистики 27.12: 311 карточек, 52% проходимости при среднем кэфе 1.91
# (это ровно «монетка»: 1/1.91 = 52%). Модель калибрована, но перевеса над линией
# нет — значит ценность даёт не объём, а отбор. Отсюда пороги ниже.
# РЕЖИМ ПОКРЫТИЯ: бот публикует всё, что умеет посчитать по каждому отрезку,
# а оценка A/B/C остаётся как метка качества для тестов. Отсев по вероятности
# больше не выбрасывает матчи — статистика сама покажет, какие оценки играть.
COVER_ALL = True
# Публикуем только «зелёное» и «жёлтое» (оценки A и B). Карточки с оценкой
# C («наблюдение») не идут ни в канал, ни в личку: по факту 29.12 их было
# больше половины потока, и канал выглядел как шлак.
SKIP_GRADE_C = True
# Сколько минут может не сохраняться состояние, прежде чем перестать брать
# новые карточки. Иначе пост уходит в канал, а в сохранённом состоянии его нет —
# и итог посчитать не по чему (30.12 так остались без расчёта три карточки).
STATE_STALL_BLOCK_MIN = 20
# Минимальная вероятность ставки для публикации (решение владельца 30.12).
# По данным 27–30.12: порог 55% оставляет 1011 карточек из 1762, факт по ним
# 63.9% против 61.2% заявленных. Канал выглядит как прогнозы, а не лотерея.
# Ниже порога карточка не идёт ни в канал, ни в личку. Прематч не задет: там
# карточки по своей природе 40–55%, и порог 55% обнулил бы канал «Ботяня».
# Одна ставка на отрезок. Владелец 30.12: бот дал на 1-ю четверть «больше 50.5»,
# через три минуты темп упал — и он же дал «меньше». Подписчики поставили на
# первое, увидели второе и ушли. Теперь: как только на четверть (период, тайм,
# сет) вышла ставка, до конца этого отрезка бот больше ничего по нему не даёт —
# ни другую линию, ни другую сторону, ни индивидуальный тотал.
ONE_BET_PER_PERIOD = True
PUBLISH_MIN_P = 0.55
MIN_P_CARD = 0.36        # нижняя граница, с которой ставка вообще осмысленна
LABEL_MIN_P = 0.50       # с этой вероятности ставим метку «не андердог»
GOOD_P_CARD = 0.55       # «рабочая» вероятность: отсюда карточка считается сильной
STRONG_P_CARD = 0.60     # A — только с этой вероятности (тест показал: A 60% против B 44%)
# Вид, у которого по факту минус, выше B не поднимаем (проверка на живых данных).
# Потолок оценки по виду: вид с систематическим завышением вероятности не
# получает A, даже если конкретная карточка выглядит сильной.
# футбол: заявляли ~53%, заходит 42% (99 карточек, ROI −19%) — выше B не поднимаем.
SPORT_GRADE_CAP = {"soccer": "B"}

WEAK_SPORT_MIN = 60      # с какого числа карточек вида включается проверка
WEAK_SPORT_ROI = -10.0   # ROI в процентах, ниже которого вид уходит «в проверку»
MIN_EDGE = 0.02          # минимальный перевес против линии конторы
# Насколько контора должна ждать БОЛЬШЕ модели, чтобы мы перевернулись на «меньше».
# Было 0.10 — и матчи с разницей 8-9 п.п. уходили в пропуск, хотя сторона «меньше»
# уже проходит все фильтры (проверено на NHL Чикаго — Филадельфия 27.12).
UNDER_FLIP_EDGE = 0.08
STRONG_EDGE = 0.05       # сильный перевес — пропускает карточку сверх дневного лимита
# Потолки публикаций. Владелец 30.12: «никаких ограничений по количеству —
# что прошло порог, то и публикуем». Счётчики выключены: 0 значит «лимита нет».
# Режет поток только порог вероятности (PUBLISH_MIN_P) и качество рынка.
MAX_CARDS_PER_HOUR = 0      # 0 — лимита в час нет
MAX_CARDS_PER_CYCLE = 0     # 0 — в каждом цикле уходит всё, что прошло порог
MAX_CARDS_PER_DAY = 0       # 0 — лимита в сутки нет
# Единственный ограничитель — технический, против флуда Telegram (больше
# 20 сообщений в минуту канал не примет и бот получит блокировку). Такая
# карточка не пропадает: живой отрезок сканируется каждую минуту, и на
# следующем проходе она выйдет. Сильные (A) не ждут никогда.
MAX_CARDS_PER_3MIN = 12

# Сколько карточек в КАНАЛ (подписчикам) максимум. Остальное по-прежнему
# считается и уходит владельцу в личку — подписчиков не заливаем ночным
# баскетболом: 60 матчей NCAA × 4 четверти = сотни постов за ночь.
# Владелец попросил отдавать в канал ВСЁ, что бот считает (большой поток —
# это материал для калибровки). Ограничители остались на случай флуда Telegram,
# но по умолчанию выключены.
CHANNEL_LIMITS = False      # False — потолка для канала нет, идёт всё по порогу
CHANNEL_MAX_PER_HOUR = 0    # не используется, пока CHANNEL_LIMITS = False
CHANNEL_MAX_PER_DAY = 0     # не используется, пока CHANNEL_LIMITS = False
# Чем ближе к дневному лимиту, тем выше планка для канала (доля бюджета, добавка
# к порогу вероятности). Так бюджет не съедают слабые карточки утром, а
# вечерние сильные ещё проходят. В личку владельцу это не относится — там всё.
CHANNEL_P_TIERS = ((0.5, 0.05), (0.8, 0.10))
# Дневной лимит канала считаем с этого момента (30.12 12:00 МСК): до него
# лимитов не было и в счётчике лежали сотни уже вышедших постов — из-за
# этого канал мгновенно упирался в потолок и всё уходило только в личку.
CHANNEL_LIMITS_SINCE = 1798621200.0
# Рынки, которые выключаем насовсем: баскетбольный «тотал меньше» за 62 карточки
# дал 43.5% против модели 55.7% (−12 п.п.) — единственный устойчиво минусовой.
SKIP_MARKETS = {("basketball", "total_under")}
AUTO_BAN_ENABLED = False    # на время набора статистики рынки не отключаем
# Калибровка модели по факту: во сколько раз сжимаем уверенность (1.0 = не трогаем).
# Хоккей дал 31/65 = 48% при заявленных ~52% (ROI -9%) — сжимаем.
SPORT_SHRINK = {"hockey": 0.75, "basketball": 1.00, "soccer": 1.00,
                "tennis": 0.95, "corners": 0.95}
# Своя планка вероятности по видам. Хоккей провалился (28.12: 2/13, −2.9σ),
# но держать его на 0.58 нельзя — тогда КХЛ замолкает совсем: типичные вероятности
# периода 0.55-0.60 после сжатия. Компромисс: 0.52 плюс сжатие 0.75.
SPORT_MIN_P: dict[str, float] = {}   # в режиме покрытия своих планок нет
# Авто-калибровка: по накопленным результатам считаем, насколько модель
# завышает/занижает по каждому виду, и подмешиваем поправку к вероятности.
AUTO_CALIB_MIN = 40      # меньше этого числа карточек поправку не применяем
AUTO_CALIB_PRIOR = 30    # сглаживание: столько «нейтральных» карточек подмешиваем
AUTO_CALIB_CLIP = (0.80, 1.15)   # чтобы одна шумная выборка не перекосила модель
# Автобан рынка: если по нему уже набралось AUTO_BAN_MIN карточек ПОСЛЕ апгрейда
# (старые карточки не считаем) и ROI ниже AUTO_BAN_ROI, рынок отключается сам.
AUTO_BAN_MIN = 40
AUTO_BAN_ROI = -8.0

# какие карточки публикуем: A — берём точно, B — рабочие, C — пропуск
MIN_GRADE = os.environ.get("MIN_GRADE", "B")

TENNIS_ENABLED = os.environ.get("TENNIS_ENABLED", "1") == "1"

STAKE_RUB = int(os.environ.get("STAKE_RUB", "1500"))   # «эталонная» ставка для расчёта выигрыша в карточках
# Банк, от которого считаем деньги в отчётах (владелец: 100 000 ₽).
# Ставка 1 500 ₽ = 1.5% банка — умеренно; в карточке показываем выплату по ставке.
BANK_RUB = int(os.environ.get("BANK_RUB", "100000"))

SUMMARY_HOUR = int(os.environ.get("SUMMARY_HOUR", "10"))
SUMMARY_MINUTE = int(os.environ.get("SUMMARY_MINUTE", "0"))
SUMMARY_TZ = os.environ.get("SUMMARY_TZ", "Europe/Moscow")

SCAN_INTERVAL = 60          # секунд между опросами источников (много лиг)
STANDINGS_TTL = 12 * 3600   # кэш таблиц (сек)
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "ApplesWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
