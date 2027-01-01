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
# Расписание команды: по нему считаем последние 10 домашних игр хозяев и
# последние 10 гостевых игр гостей (просьба владельца 31.12).
ESPN_TEAM_SCHEDULE = ("https://site.api.espn.com/apis/site/v2/sports/{path}/"
                      "{lg}/teams/{team}/schedule")
SPLIT_GAMES = int(os.environ.get("SPLIT_GAMES", "10"))       # сколько игр берём
SPLIT_MIN_GAMES = int(os.environ.get("SPLIT_MIN_GAMES", "4"))  # меньше — не верим, берём таблицу

KHL_SITE = "https://www.khl.ru"
KHL_TOURNAMENT = 1436  # регулярный чемпионат 2026-27

# Лиги футбола: ключ ESPN -> русское имя, средний тотал матчей лиги.
# Все лиги, доступные на site.api.espn.com (проверены HTTP 200).
SOCCER_LEAGUES: dict[str, dict] = {
    # Все футбольные лиги, которые реально отдаёт ESPN: 229 штук, каждая
    # проверена 31.12 отдельным запросом (ESPN подтверждает слаг в ответе).
    # Молодёжные турниры и товарищеские матчи не берём — по ним нет ни
    # статистики, ни угловых.
    "afc.asian.cup": {"name": "Кубок Азии", "avg_total": 2.6},
    "afc.champions": {"name": "Лига чемпионов Азии", "avg_total": 2.6},
    "afc.champions_qual": {"name": "Лига чемпионов Азии · отбор", "avg_total": 2.6},
    "afc.cup": {"name": "Лига чемпионов Азии 2", "avg_total": 2.6},
    "afc.cup_qual": {"name": "Лига чемпионов Азии 2 · отбор", "avg_total": 2.6},
    "afc.cupq": {"name": "Кубок Азии · отбор", "avg_total": 2.6},
    "afc.saff.championship": {"name": "Кубок САФФ", "avg_total": 2.6},
    "afc.w.asian.cup": {"name": "Кубок Азии (жен.)", "avg_total": 2.6},
    "aff.championship": {"name": "Чемпионат АСЕАН", "avg_total": 2.6},
    "arg.1": {"name": "Лига Аргентины", "avg_total": 2.35},
    "arg.2": {"name": "Примера B Аргентины", "avg_total": 2.3},
    "arg.3": {"name": "Аргентина · Argentine Primera B", "avg_total": 2.6},
    "arg.copa": {"name": "Кубок Аргентины", "avg_total": 2.6},
    "arg.copa_de_la_superliga": {"name": "Кубок Суперлиги Аргентины", "avg_total": 2.6},
    "arg.supercopa": {"name": "Суперкубок Аргентины", "avg_total": 2.6},
    "arg.supercopa.internacional": {"name": "Аргентина · Argentine Supercopa Internacional", "avg_total": 2.6},
    "arg.trofeo_de_la_campeones": {"name": "Аргентина · Argentine Trofeo de Campeones", "avg_total": 2.6},
    "aus.1": {"name": "A-Лига Австралии", "avg_total": 2.9},
    "aus.w.1": {"name": "A-Лига Австралии (жен.)", "avg_total": 2.9},
    "aut.1": {"name": "Бундеслига Австрии", "avg_total": 2.9},
    "bel.1": {"name": "Лига Бельгии", "avg_total": 2.85},
    "bel.promotion.relegation": {"name": "Бельгия · Belgian Pro League Promotion/Relegation Playoffs", "avg_total": 2.6},
    "bol.1": {"name": "Лига Боливии", "avg_total": 2.6},
    "bol.copa": {"name": "Кубок Боливии", "avg_total": 2.6},
    "bol.ply.rel": {"name": "Боливия · Bolivian Liga Profesional Promotion/Relegation Playoffs", "avg_total": 2.6},
    "bra.1": {"name": "Серия А Бразилии", "avg_total": 2.5},
    "bra.2": {"name": "Серия B Бразилии", "avg_total": 2.3},
    "bra.camp.carioca": {"name": "Лига Кариока", "avg_total": 2.6},
    "bra.camp.gaucho": {"name": "Лига Гаушу", "avg_total": 2.6},
    "bra.camp.mineiro": {"name": "Лига Минейро", "avg_total": 2.6},
    "bra.camp.paulista": {"name": "Лига Паулиста", "avg_total": 2.6},
    "bra.copa_do_brazil": {"name": "Кубок Бразилии", "avg_total": 2.6},
    "bra.supercopa_do_brazil": {"name": "Суперкубок Бразилии", "avg_total": 2.6},
    "caf.champions": {"name": "Лига чемпионов КАФ", "avg_total": 2.6},
    "caf.championship": {"name": "Чемпионат африканских наций", "avg_total": 2.6},
    "caf.confed": {"name": "Кубок КАФ", "avg_total": 2.6},
    "caf.cosafa": {"name": "Кубок КОСАФА", "avg_total": 2.6},
    "caf.nations": {"name": "Кубок африканских наций", "avg_total": 2.6},
    "caf.nations_qual": {"name": "Кубок африканских наций · отбор", "avg_total": 2.6},
    "caf.w.nations": {"name": "Кубок африканских наций (жен.)", "avg_total": 2.6},
    "campeones.cup": {"name": "Кампеонес Кап", "avg_total": 2.6},
    "can.w.nsl": {"name": "Северная суперлига (жен.)", "avg_total": 2.6},
    "chi.1": {"name": "Чили", "avg_total": 2.55},
    "chi.1.promotion.relegation": {"name": "Чили · Chilean Primera División Promotion/Relegation Playoffs", "avg_total": 2.6},
    "chi.2": {"name": "Чили 2", "avg_total": 2.45},
    "chi.copa_chi": {"name": "Кубок Чили", "avg_total": 2.6},
    "chi.super_cup": {"name": "Суперкубок Чили", "avg_total": 2.6},
    "chn.1": {"name": "Суперлига Китая", "avg_total": 2.65},
    "chn.1.promotion.relegation": {"name": "Китай · Chinese Super League Promotion/Relegation Playoffs", "avg_total": 2.6},
    "col.1": {"name": "Лига Колумбии", "avg_total": 2.35},
    "col.copa": {"name": "Кубок Колумбии", "avg_total": 2.6},
    "col.superliga": {"name": "Суперлига Колумбии", "avg_total": 2.6},
    "concacaf.central.american.cup": {"name": "Кубок Центральной Америки", "avg_total": 2.6},
    "concacaf.champions": {"name": "Лига чемпионов КОНКАКАФ", "avg_total": 2.7},
    "concacaf.champions_cup": {"name": "Лига чемпионов КОНКАКАФ", "avg_total": 2.6},
    "concacaf.confederations_playoff": {"name": "КОНКАКАФ · Concacaf Cup", "avg_total": 2.6},
    "concacaf.gold": {"name": "Золотой кубок", "avg_total": 2.6},
    "concacaf.gold_qual": {"name": "КОНКАКАФ · Concacaf Gold Cup Qualifying", "avg_total": 2.6},
    "concacaf.leagues.cup": {"name": "Кубок лиг", "avg_total": 2.6},
    "concacaf.nations.league": {"name": "Лига наций КОНКАКАФ", "avg_total": 2.6},
    "concacaf.w.champions_cup": {"name": "Лига чемпионов КОНКАКАФ (жен.)", "avg_total": 2.6},
    "concacaf.w.gold": {"name": "Золотой кубок (жен.)", "avg_total": 2.6},
    "concacaf.womens.championship": {"name": "КОНКАКАФ · Concacaf W Championship", "avg_total": 2.6},
    "conmebol.america": {"name": "Кубок Америки", "avg_total": 2.6},
    "conmebol.america.femenina": {"name": "Кубок Америки (жен.)", "avg_total": 2.6},
    "conmebol.libertadores": {"name": "Кубок Либертадорес", "avg_total": 2.4},
    "conmebol.recopa": {"name": "Рекопа", "avg_total": 2.6},
    "conmebol.sudamericana": {"name": "Южноамериканский кубок", "avg_total": 2.6},
    "crc.1": {"name": "Лига Коста-Рики", "avg_total": 2.4},
    "cyp.1": {"name": "Чемпионат Кипра", "avg_total": 2.45},
    "den.1": {"name": "Суперлига Дании", "avg_total": 2.7},
    "den.2": {"name": "Дания 1-й дивизион", "avg_total": 2.65},
    "ecu.1": {"name": "Лига Эквадора", "avg_total": 2.35},
    "eng.1": {"name": "АПЛ", "avg_total": 2.9},
    "eng.2": {"name": "Чемпионшип", "avg_total": 2.55},
    "eng.3": {"name": "Лига 1 Англии", "avg_total": 2.5},
    "eng.4": {"name": "Лига 2 Англии", "avg_total": 2.6},
    "eng.5": {"name": "Национальная лига Англии", "avg_total": 2.6},
    "eng.charity": {"name": "Суперкубок Англии", "avg_total": 2.6},
    "eng.fa": {"name": "Кубок Англии", "avg_total": 2.6},
    "eng.fa_qual": {"name": "Кубок Англии · отбор", "avg_total": 2.6},
    "eng.league_cup": {"name": "Кубок лиги Англии", "avg_total": 2.6},
    "eng.trophy": {"name": "Трофей EFL", "avg_total": 2.6},
    "eng.w.1": {"name": "Суперлига Англии (жен.)", "avg_total": 2.9},
    "eng.w.fa": {"name": "Кубок Англии (жен.)", "avg_total": 2.6},
    "eng.w.league_cup": {"name": "Кубок лиги Англии (жен.)", "avg_total": 2.6},
    "eng.w.promotion.relegation": {"name": "Англия · English Women's Super League Promotion/Relegation Playoff", "avg_total": 2.6},
    "esp.1": {"name": "Ла Лига", "avg_total": 2.75},
    "esp.2": {"name": "Ла Лига 2", "avg_total": 2.45},
    "esp.copa_de_la_reina": {"name": "Кубок королевы", "avg_total": 2.6},
    "esp.copa_del_rey": {"name": "Королевский кубок", "avg_total": 2.6},
    "esp.joan_gamper": {"name": "Трофей Гампера", "avg_total": 2.6},
    "esp.super_cup": {"name": "Суперкубок Испании", "avg_total": 2.6},
    "esp.w.1": {"name": "Лига F Испании (жен.)", "avg_total": 2.8},
    "fifa.concacaf.olympicsq": {"name": "ФИФА · Men's Olympic Qualifying Playoff", "avg_total": 2.6},
    "fifa.conmebol.olympicsq": {"name": "ФИФА · CONMEBOL Pre-Olympic Tournament", "avg_total": 2.6},
    "fifa.cwc": {"name": "Клубный ЧМ", "avg_total": 2.7},
    "fifa.intercontinental.cup": {"name": "Межконтинентальный кубок (Индия)", "avg_total": 2.6},
    "fifa.intercontinental_cup": {"name": "Межконтинентальный кубок", "avg_total": 2.6},
    "fifa.olympics": {"name": "Олимпиада", "avg_total": 2.6},
    "fifa.shebelieves": {"name": "HerLENS Cup", "avg_total": 2.6},
    "fifa.w.champions_cup": {"name": "Клубный ЧМ (жен.)", "avg_total": 2.6},
    "fifa.w.concacaf.olympicsq": {"name": "ФИФА · Concacaf Women's Olympic Qualifying", "avg_total": 2.6},
    "fifa.w.olympics": {"name": "Олимпиада (жен.)", "avg_total": 2.6},
    "fifa.wcq.ply": {"name": "ФИФА · FIFA World Cup Qualifying - Playoff Tournament", "avg_total": 2.6},
    "fifa.world": {"name": "Чемпионат мира", "avg_total": 2.6},
    "fifa.worldq.afc": {"name": "Отбор ЧМ (АФК)", "avg_total": 2.6},
    "fifa.worldq.caf": {"name": "Отбор ЧМ (КАФ)", "avg_total": 2.6},
    "fifa.worldq.concacaf": {"name": "Отбор ЧМ (КОНКАКАФ)", "avg_total": 2.6},
    "fifa.worldq.conmebol": {"name": "Отбор ЧМ (КОНМЕБОЛ)", "avg_total": 2.5},
    "fifa.worldq.ofc": {"name": "Отбор ЧМ (ОФК)", "avg_total": 2.6},
    "fifa.worldq.uefa": {"name": "Отбор ЧМ (УЕФА)", "avg_total": 2.6},
    "fifa.wwc": {"name": "Чемпионат мира (жен.)", "avg_total": 2.6},
    "fifa.wwcq.ply": {"name": "ФИФА · FIFA Women's World Cup Qualifying - Playoff Tournament", "avg_total": 2.6},
    "fifa.wworldq.uefa": {"name": "Отбор ЧМ (жен., УЕФА)", "avg_total": 2.6},
    "fin.1": {"name": "Вейккауслига", "avg_total": 2.5},
    "fra.1": {"name": "Лига 1", "avg_total": 2.8},
    "fra.1.promotion.relegation": {"name": "Лига 1 · стыковые", "avg_total": 2.6},
    "fra.2": {"name": "Лига 2", "avg_total": 2.45},
    "fra.coupe_de_france": {"name": "Кубок Франции", "avg_total": 2.6},
    "fra.super_cup": {"name": "Суперкубок Франции", "avg_total": 2.6},
    "fra.w.1": {"name": "Франция · French Première Ligue", "avg_total": 2.6},
    "ger.1": {"name": "Бундеслига", "avg_total": 3.1},
    "ger.2": {"name": "2. Бундеслига", "avg_total": 2.75},
    "ger.2.promotion.relegation": {"name": "Германия · German Bundesliga 2. Promotion/Relegation Playoffs", "avg_total": 2.6},
    "ger.dfb_pokal": {"name": "Кубок Германии", "avg_total": 2.6},
    "ger.playoff.relegation": {"name": "Германия · German Bundesliga Promotion/Relegation Playoff", "avg_total": 2.6},
    "ger.super_cup": {"name": "Суперкубок Германии", "avg_total": 2.6},
    "global.arnold.clark_cup": {"name": "Кубок Арнольда Кларка", "avg_total": 2.6},
    "global.club_challenge": {"name": "Клубный вызов КОНМЕБОЛ-УЕФА", "avg_total": 2.6},
    "global.finalissima": {"name": "Финалиссима", "avg_total": 2.6},
    "global.gulf_cup": {"name": "Кубок Залива", "avg_total": 2.6},
    "global.pinatar_cup": {"name": "Кубок Пинатар", "avg_total": 2.6},
    "global.w.finalissima": {"name": "Мир · CONMEBOL-UEFA Women's Cup of Champions", "avg_total": 2.6},
    "gre.1": {"name": "Суперлига Греции", "avg_total": 2.4},
    "gua.1": {"name": "Лига Гватемалы", "avg_total": 2.4},
    "hon.1": {"name": "Гондурас · Honduran Liga Nacional", "avg_total": 2.6},
    "idn.1": {"name": "Лига 1 Индонезии", "avg_total": 2.55},
    "ind.1": {"name": "И-Лига Индии", "avg_total": 2.6},
    "ind.2": {"name": "Лига Индии", "avg_total": 2.6},
    "irl.1": {"name": "Премьер-лига Ирландии", "avg_total": 2.45},
    "isr.1": {"name": "Премьер-лига Израиля", "avg_total": 2.5},
    "ita.1": {"name": "Серия А", "avg_total": 2.75},
    "ita.2": {"name": "Серия B", "avg_total": 2.45},
    "ita.coppa_italia": {"name": "Кубок Италии", "avg_total": 2.6},
    "ita.super_cup": {"name": "Суперкубок Италии", "avg_total": 2.6},
    "jpn.1": {"name": "Джей-лига", "avg_total": 2.7},
    "jpn.world_challenge": {"name": "Джей-лига · вызов мира", "avg_total": 2.6},
    "ksa.1": {"name": "Саудовская лига", "avg_total": 2.75},
    "ksa.kings.cup": {"name": "Кубок короля (Саудовская Аравия)", "avg_total": 2.6},
    "mex.1": {"name": "Лига MX", "avg_total": 2.55},
    "mex.2": {"name": "Мексика · Экспансьон", "avg_total": 2.55},
    "mex.campeon": {"name": "Кампеон де Кампеонес", "avg_total": 2.6},
    "mex.w.1": {"name": "Лига MX (жен.)", "avg_total": 2.6},
    "mlt.1": {"name": "Чемпионат Мальты", "avg_total": 2.4},
    "ned.1": {"name": "Эредивизи", "avg_total": 3.0},
    "ned.2": {"name": "Эрстедивизи", "avg_total": 2.8},
    "ned.3.promotion.relegation": {"name": "Нидерланды · Dutch Tweede Divisie Promotion/Relegation Playoffs", "avg_total": 2.6},
    "ned.cup": {"name": "Кубок Нидерландов", "avg_total": 2.6},
    "ned.playoff.relegation": {"name": "Нидерланды · Dutch Eredivisie Promotion/Relegation Playoffs", "avg_total": 2.6},
    "ned.supercup": {"name": "Суперкубок Нидерландов", "avg_total": 2.6},
    "ned.w.1": {"name": "Эредивизи (жен.)", "avg_total": 2.6},
    "ned.w.knvb_cup": {"name": "Нидерланды · Dutch KNVB Beker Vrouwen", "avg_total": 2.6},
    "nga.1": {"name": "Премьер-лига Нигерии", "avg_total": 2.4},
    "nor.1": {"name": "Элитсериен", "avg_total": 2.8},
    "nor.1.promotion.relegation": {"name": "Норвегия · Norwegian Eliteserien Promotion/Relegation Playoffs", "avg_total": 2.6},
    "par.1": {"name": "Лига Парагвая", "avg_total": 2.4},
    "par.1.supercopa": {"name": "Суперкубок Парагвая", "avg_total": 2.6},
    "per.1": {"name": "Лига Перу", "avg_total": 2.4},
    "por.1": {"name": "Лига Португалии", "avg_total": 2.6},
    "por.1.promotion.relegation": {"name": "Португалия · Portuguese Primeira Liga Promotion/Relegation Playoffs", "avg_total": 2.6},
    "por.taca.portugal": {"name": "Кубок Португалии", "avg_total": 2.6},
    "rou.1": {"name": "Лига 1 Румынии", "avg_total": 2.4},
    "rsa.1": {"name": "Премьер-лига ЮАР", "avg_total": 2.3},
    "rus.1": {"name": "РПЛ", "avg_total": 2.5},
    "rus.1.promotion.relegation": {"name": "РПЛ · стыковые", "avg_total": 2.6},
    "sco.1": {"name": "Премьершип Шотландии", "avg_total": 2.7},
    "sco.1.promotion.relegation": {"name": "Шотландия · Scottish Premiership Promotion/Relegation Playoffs", "avg_total": 2.6},
    "sco.2": {"name": "Чемпионшип Шотландии", "avg_total": 2.55},
    "sco.2.promotion.relegation": {"name": "Шотландия · Scottish Championship Promotion/Relegation Playoffs", "avg_total": 2.6},
    "sco.challenge": {"name": "Кубок вызова Шотландии", "avg_total": 2.6},
    "sco.cis": {"name": "Кубок лиги Шотландии", "avg_total": 2.6},
    "sco.tennents": {"name": "Кубок Шотландии", "avg_total": 2.6},
    "sco.tennents_qual": {"name": "Шотландия · Scottish Cup Qualifying", "avg_total": 2.6},
    "sgp.1": {"name": "Премьер-лига Сингапура", "avg_total": 2.7},
    "slv.1": {"name": "Лига Сальвадора", "avg_total": 2.35},
    "sui.1": {"name": "Суперлига Швейцарии", "avg_total": 2.8},
    "swe.1": {"name": "Алльсвенскан", "avg_total": 2.75},
    "swe.1.promotion.relegation": {"name": "Швеция · Swedish Allsvenskan Promotion/Relegation Playoffs", "avg_total": 2.6},
    "tha.1": {"name": "Премьер-лига Таиланда", "avg_total": 2.7},
    "tur.1": {"name": "Суперлига Турции", "avg_total": 2.7},
    "tur.2": {"name": "Первая лига Турции", "avg_total": 2.6},
    "uefa.champions": {"name": "Лига чемпионов", "avg_total": 2.95},
    "uefa.champions_qual": {"name": "Лига чемпионов · отбор", "avg_total": 2.6},
    "uefa.euro": {"name": "Чемпионат Европы", "avg_total": 2.6},
    "uefa.europa": {"name": "Лига Европы", "avg_total": 2.85},
    "uefa.europa.conf": {"name": "Лига Конференций", "avg_total": 2.8},
    "uefa.europa.conf_qual": {"name": "Лига Конференций · отбор", "avg_total": 2.6},
    "uefa.europa_qual": {"name": "Лига Европы · отбор", "avg_total": 2.6},
    "uefa.euroq": {"name": "Чемпионат Европы · отбор", "avg_total": 2.6},
    "uefa.nations": {"name": "Лига наций УЕФА", "avg_total": 2.6},
    "uefa.super_cup": {"name": "Суперкубок УЕФА", "avg_total": 2.9},
    "uefa.w.europa": {"name": "УЕФА · UEFA Women's Europa Cup", "avg_total": 2.6},
    "uefa.w.nations": {"name": "УЕФА · UEFA Women's Nations League", "avg_total": 2.6},
    "uefa.wchampions": {"name": "Лига чемпионов УЕФА (жен.)", "avg_total": 2.9},
    "uefa.wchampions_qual": {"name": "Лига чемпионов (жен.) · отбор", "avg_total": 2.6},
    "uefa.weuro": {"name": "УЕФА · UEFA Women's European Championship", "avg_total": 2.6},
    "uru.1": {"name": "Лига Уругвая", "avg_total": 2.35},
    "uru.2": {"name": "Уругвай 2", "avg_total": 2.3},
    "usa.1": {"name": "MLS", "avg_total": 2.9},
    "usa.ncaa.m.1": {"name": "США · NCAA Men's Soccer", "avg_total": 2.6},
    "usa.ncaa.w.1": {"name": "США · NCAA Women's Soccer", "avg_total": 2.6},
    "usa.nwsl": {"name": "США · NWSL", "avg_total": 2.6},
    "usa.nwsl.cup": {"name": "США · NWSL Challenge Cup", "avg_total": 2.6},
    "usa.open": {"name": "США · U.S. Open Cup", "avg_total": 2.6},
    "usa.usl.1": {"name": "США · USL Чемпионшип", "avg_total": 2.6},
    "usa.usl.l1": {"name": "США · USL Лига 1", "avg_total": 2.6},
    "usa.usl.l1.cup": {"name": "США · USL Кубок", "avg_total": 2.6},
    "usa.w.usl.1": {"name": "США · USL Суперлига", "avg_total": 2.6},
    "ven.1": {"name": "Лига Венесуэлы", "avg_total": 2.4},
    "wal.1": {"name": "Премьершип Уэльса", "avg_total": 2.5},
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
# Лиг в списке 206 и все рабочие, но 206 запросов в минуту ESPN не держит
# (начинает отвечать 403). Поэтому идём по кругу окнами: в каждом скане
# проверяем SOCCER_SCAN_WINDOW лиг + все, где прямо сейчас идёт матч.
# При окне 70 каждая лига проверяется раз в ~3 минуты.
SOCCER_SCAN_WINDOW = int(os.environ.get("SOCCER_SCAN_WINDOW", "70"))
# Таблицы (средние голы команд) тоже качаем окнами: 221 лига за один заход
# — это бан от ESPN. Окно двигается при каждом обновлении таблиц.
STANDINGS_LEAGUES_MAX = int(os.environ.get("STANDINGS_LEAGUES_MAX", "60"))

# --- Евролига (баскетбол): открытый API Евролиги, ключи не нужны -----------
# --- Реальные коэффициенты с рынка (Pinnacle, без ключей) ------------------
# В карточке показываем цену рынка; если рынок платит меньше нашего расчётного
# кэфа — карточку не даём (запаса нет, подписчика не вводим в заблуждение).
MARKET_ODDS_ENABLED = True
# --- Предматчевые прогнозы (отдельный канал + личка) ----------------------
PREMARKET_ENABLED = True
PREMARKET_CHANNEL = os.environ.get("PREMARKET_CHANNEL", "")   # id нового канала (-100...)
# Канал для футбольных угловых: отдельный, чтобы не мешать лайву по голам.
# Если переменная пустая — id берётся из data/corners_chat.txt (бот запишет сам,
# когда владелец напишет что-нибудь в этом канале).
CORNERS_CHANNEL = os.environ.get("CORNERS_CHANNEL", "").strip()
PREMARKET_SPORTS = ("soccer", "hockey", "basketball")
PREMARKET_BLEND = 0.35         # вес своей модели против рынка (рынок сильнее)
PREMARKET_MIN_EDGE = 0.02      # минимальный запас против рыночной цены
PREMARKET_PUBLISH_EDGE = 0.02  # с какого запаса публикуем (ставим по цифрам, не против них)
PREMARKET_MIN_ODDS = float(os.environ.get("PREMARKET_MIN_ODDS", "1.60"))  # дешевле не берём (владелец 31.12)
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
# Ставить на линии, которые реально есть в конторе. Раньше модель называла линию
# 50.5, у конторы были 47.5/49.5 — цена не находилась, и карточка уходила с
# расчётным кэфом. Теперь вероятности считаются для линий конторы.
SNAP_TO_MARKET_LINES = True
# Второй источник кэфов (1xBet) — только как подстраховка Pinnacle. Цена оттуда
# берётся, лишь когда её можно сверить с Pinnacle по общей линии (см. xbet.py).
USE_XBET_PRICES = True
# Что публикуем в лайве — по факту, а не по замыслу. Посчитано 30.12 на 1869
# итогах (факт против модели и ROI при ставке 1 500 ₽):
#   баскетбол A — 701 карточка, +4.3 п.п., ROI  +6.8%
#   баскетбол B — 537 карточек, −3.0 п.п., ROI  −4.9%   → не публикуем
#   хоккей B    — 186 карточек, +8.2 п.п., ROI +21.4%   → оставляем (лучший вид)
#     из них «ещё гол в периоде» — 42 карточки, +14.4 п.п., ROI +25.6%
#     тоталы периодов            — 160 карточек, +5.1 п.п., ROI +15.3%
#   футбол      — A: 40 карточек, ROI −13.8%; B: 171, ROI −3.8% → в лайве снимаем
# Итог политики: ~30% карточек, факт 67.0% против модели 59.9% (+7.1 п.п.),
# ROI +13.9%. Видов нет в таблице — в лайве не публикуем.
# 30.12 16:15 — владелец вернул футбол в лайв: «это один из трёх основных видов,
# а прежние цифры были из периода, когда бот ещё не был настроен». Поэтому с
# этой отсечки футбол снова играем, но статистику считаем ЗАНОВО и смотрим на неё
# отдельно — старая история остаётся в файле, просто в новый отсчёт не входит.
LIVE_POLICY = {
    "basketball": {"grades": ("A",), "min_p": 0.55},
    "hockey": {"grades": ("A", "B"), "min_p": 0.55},
    "soccer": {"grades": ("A", "B"), "min_p": 0.55},
}
# Сколько карточек набирает политика — для контроля: было 1869 за трое суток,
# станет ~525 (≈175 в сутки, но с правилом «одна ставка на отрезок» будет меньше).
# Исключения из политики: рынки, которые тестируем отдельно, даже если вид
# выключен. Угловые — свой рынок со своей статистикой (темп матча), поэтому
# футбол в лайве снят, а угловые проверяем: иначе мы никогда не узнаем, работают
# ли они. Условия жёстче обычных, чтобы тест не стоил денег.
LIVE_POLICY_EXCEPTIONS = {
    ("soccer", "corners"): {"grades": ("A", "B"), "min_p": 0.55},
}
CORNERS_MIN_EXP = 12.0      # ждём темп на 12+ угловых за матч (было 11)
CORNERS_MIN_P = 0.55        # порог углов: вариант 3 владельца (31.12), было 57%

# Владелец 01.01 (по разбору всей истории): порог ЛАЙВА поднят с 55% до 60%.
# Цифры: p>=0.60 и кф 1.50-2.00 — 691 ставка, 67.9%, ROI +6.7%; вне этого
# коридора 971 ставка и −3.4%. Прематч этим порогом не задеваем (у него свой
# отбор по запасу), угловые живут по своему порогу CORNERS_MIN_P.
PUBLISH_MIN_P = 0.60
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

# Ставка на карточку. 31.12 владелец выбрал вариант 3: пока по новому отсчёту
# не набралось 200 закрытых итогов — ставим 1 000 ₽, потом возвращаем 1 500 ₽.
# Значение STAKE_RUB бот пересчитывает сам в начале каждого скана (см. _refresh_stake).
STAKE_RUB = int(os.environ.get("STAKE_RUB", "1000"))   # ставка, которая идёт в карточки
STAKE_RUB_SMALL = int(os.environ.get("STAKE_RUB_SMALL", "1000"))   # пока итогов мало
STAKE_RUB_FULL = int(os.environ.get("STAKE_RUB_FULL", "1500"))     # после 200 итогов
STAKE_BACK_RESULTS = int(os.environ.get("STAKE_BACK_RESULTS", "200"))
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
