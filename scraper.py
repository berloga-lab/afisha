#!/usr/bin/env python3
"""
Автоматический сборщик барахолок, ярмарок и рождественских рынков
для NRW и Мюнстерланда (приложение Афиша NRW — berloga-lab/afisha).
"""

import hashlib
import json
import os
import re
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

TZ = ZoneInfo("Europe/Berlin")
OUTPUT_FILE = "events.json"
GEO_CACHE_FILE = "geo_cache.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "de-DE,de;q=0.9,en;q=0.7",
}

MONTHS_RU = [
    "", "янв", "фев", "мар", "апр", "май", "июн",
    "июл", "авг", "сен", "окт", "ноя", "дек",
]
WEEKDAYS_RU = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]

# Проверенные рабочие URL по почтовым зонам NRW и Мюнстерланда:
# 48 = Senden, Münster, Coesfeld, Dülmen, Nottuln, Steinfurt, Rheine, Legden, Ahaus, Vreden, Telgte, Emsdetten
# 59 = Lüdinghausen, Nordkirchen, Ascheberg, Hamm, Werne, Unna, Ahlen, Beckum, Soest, Olfen, Selm
# 44 = Dortmund, Lünen, Bochum, Herne, Castrop-Rauxel
# 45 = Recklinghausen, Haltern am See, Marl, Essen, Gelsenkirchen, Bottrop, Herten, Gladbeck
# 46 = Dorsten, Borken, Bocholt, Oberhausen
SOURCES = [
    ("brauns", "flohmarkt", "https://www.braunsmaerkte.de/"),
    ("brauns", "flohmarkt", "https://www.braunsmaerkte.de/termine"),
    ("marktcom", "flohmarkt", "https://www.marktcom.de/termine/plz?q%5Bevent_plz_start%5D=48"),
    ("marktcom", "flohmarkt", "https://www.marktcom.de/termine/plz?q%5Bevent_plz_start%5D=59"),
    ("marktcom", "flohmarkt", "https://www.marktcom.de/termine/plz?q%5Bevent_plz_start%5D=44"),
    ("marktcom", "flohmarkt", "https://www.marktcom.de/termine/plz?q%5Bevent_plz_start%5D=45"),
    ("marktcom", "flohmarkt", "https://www.marktcom.de/termine/plz?q%5Bevent_plz_start%5D=46"),
    ("mft", "flohmarkt", "https://meine-flohmarkt-termine.de/de/plz-gebiet/48"),
    ("mft", "flohmarkt", "https://meine-flohmarkt-termine.de/de/plz-gebiet/59"),
    ("mft", "flohmarkt", "https://meine-flohmarkt-termine.de/de/plz-gebiet/44"),
    ("mft", "flohmarkt", "https://meine-flohmarkt-termine.de/de/plz-gebiet/45"),
    ("mft", "flohmarkt", "https://meine-flohmarkt-termine.de/de/plz-gebiet/46"),
    ("mft", "christmas", "https://meine-flohmarkt-termine.de/veranstaltungsarten/weihnachtsmarkt/plz-gebiet/48"),
    ("mft", "christmas", "https://meine-flohmarkt-termine.de/veranstaltungsarten/weihnachtsmarkt/plz-gebiet/59"),
    ("mft", "christmas", "https://meine-flohmarkt-termine.de/veranstaltungsarten/weihnachtsmarkt/plz-gebiet/44"),
    ("mft", "christmas", "https://meine-flohmarkt-termine.de/veranstaltungsarten/weihnachtsmarkt/plz-gebiet/45"),
]

# Встроенная база координат городов Мюнстерланда и NRW
CITY_COORDS = {
    "senden": (51.8528, 7.4847),
    "bösensell": (51.8842, 7.4820),
    "ottmarsbocholt": (51.8256, 7.5278),
    "venne": (51.8295, 7.5600),
    "lüdinghausen": (51.7711, 7.4416),
    "seppenrade": (51.7510, 7.3948),
    "nottuln": (51.9288, 7.3526),
    "appelhülsen": (51.9087, 7.4325),
    "havixbeck": (51.9765, 7.4126),
    "altenberge": (52.0445, 7.4648),
    "münster": (51.9607, 7.6261),
    "muenster": (51.9607, 7.6261),
    "hiltrup": (51.9039, 7.6414),
    "dülmen": (51.8308, 7.2793),
    "coesfeld": (51.9453, 7.1674),
    "billerbeck": (51.9792, 7.2950),
    "rosendahl": (52.0117, 7.2025),
    "legden": (52.0322, 7.0978),
    "gescher": (51.9567, 7.0072),
    "stadtlohn": (51.9922, 6.9144),
    "vreden": (52.0339, 6.8261),
    "ahaus": (52.0750, 7.0133),
    "gronau": (52.2125, 7.0417),
    "ochtrup": (52.2056, 7.1903),
    "heek": (52.1181, 7.0978),
    "schöppingen": (52.0964, 7.2356),
    "horstmar": (52.0806, 7.3086),
    "metelen": (52.1436, 7.2111),
    "laer": (52.0544, 7.3586),
    "nordkirchen": (51.7376, 7.5269),
    "ascheberg": (51.7897, 7.6203),
    "herbern": (51.7314, 7.6406),
    "olfen": (51.7082, 7.3789),
    "selm": (51.6939, 7.4622),
    "haltern am see": (51.7429, 7.1892),
    "haltern": (51.7429, 7.1892),
    "hamm": (51.6739, 7.8160),
    "werne": (51.6626, 7.6352),
    "lünen": (51.6167, 7.5286),
    "bergkamen": (51.6224, 7.6355),
    "kamen": (51.5917, 7.6653),
    "unna": (51.5349, 7.6889),
    "bönen": (51.5983, 7.7586),
    "werl": (51.5536, 7.9128),
    "warendorf": (51.9531, 7.9912),
    "telgte": (51.9822, 7.7852),
    "ostbevern": (52.0369, 7.8442),
    "everswinkel": (51.9242, 7.8473),
    "sendenhorst": (51.8439, 7.8277),
    "drensteinfurt": (51.7950, 7.7378),
    "ahlen": (51.7633, 7.8911),
    "beckum": (51.7558, 8.0408),
    "oelde": (51.8258, 8.1436),
    "ennigerloh": (51.8364, 8.0258),
    "sassenberg": (51.9886, 8.0408),
    "greven": (52.0919, 7.6083),
    "saerbeck": (52.1742, 7.6331),
    "ladbergen": (52.1375, 7.7375),
    "lengerich": (52.1869, 7.8519),
    "tecklenburg": (52.2194, 7.8128),
    "emsdetten": (52.1728, 7.5345),
    "steinfurt": (52.1489, 7.3366),
    "burgsteinfurt": (52.1489, 7.3366),
    "borghorst": (52.1183, 7.3922),
    "nordwalde": (52.0833, 7.4833),
    "rheine": (52.2797, 7.4368),
    "neuenkirchen": (52.2408, 7.3672),
    "wettringen": (52.2108, 7.3164),
    "ibbenbüren": (52.2775, 7.7166),
    "hörstel": (52.2975, 7.5861),
    "borken": (51.8437, 6.8581),
    "bocholt": (51.8388, 6.6153),
    "reken": (51.8322, 7.0439),
    "velen": (51.8944, 6.9894),
    "heiden": (51.8256, 6.9331),
    "raesfeld": (51.7717, 6.8383),
    "rhede": (51.8361, 6.7014),
    "recklinghausen": (51.6141, 7.1979),
    "herten": (51.5944, 7.1394),
    "marl": (51.6562, 7.0904),
    "dorsten": (51.6601, 6.9647),
    "oer-erkenschwick": (51.6422, 7.2512),
    "datteln": (51.6540, 7.3417),
    "waltrop": (51.6225, 7.3972),
    "castrop-rauxel": (51.5472, 7.3114),
    "herne": (51.5369, 7.2009),
    "bochum": (51.4818, 7.2162),
    "dortmund": (51.5136, 7.4653),
    "witten": (51.4439, 7.3532),
    "hagen": (51.3671, 7.4633),
    "schwerte": (51.4444, 7.5653),
    "iserlohn": (51.3755, 7.6947),
    "menden": (51.4381, 7.7958),
    "arnsberg": (51.3967, 8.0644),
    "essen": (51.4556, 7.0116),
    "gelsenkirchen": (51.5177, 7.0857),
    "bottrop": (51.5247, 6.9286),
    "gladbeck": (51.5713, 6.9827),
    "oberhausen": (51.4963, 6.8638),
    "mülheim an der ruhr": (51.4275, 6.8825),
    "mülheim": (51.4275, 6.8825),
    "duisburg": (51.4344, 6.7623),
    "dinslaken": (51.5647, 6.7336),
    "wesel": (51.6586, 6.6178),
    "wuppertal": (51.2562, 7.1508),
    "düsseldorf": (51.2277, 6.7735),
    "köln": (50.9375, 6.9603),
    "bonn": (50.7374, 7.0982),
    "bielefeld": (52.0302, 8.5325),
    "gütersloh": (51.9032, 8.3858),
    "paderborn": (51.7189, 8.7575),
    "soest": (51.5711, 8.1082),
    "lippstadt": (51.6766, 8.3463),
    "osnabrück": (52.2799, 8.0472),
}

# Ключевые слова для фильтрации мусора (вечеринки знакомств и т.п.)
SPAM_KEYWORDS = (
    "für singles", "singleparty", "singletreff", "silvesterparty",
    "frühstückstreffen", "dating", "speeddating", "ü30 party", "ü40 party",
)

INDOOR_KEYWORDS = (
    "überdacht", "teilweise überdacht", "halle", "hallen", "indoor",
    "messe", "kongress", "bürgerhaus", "stadthalle", "sporthalle",
    "turnhalle", "mehrzweckhalle", "westfalenhalle", "vestlandhalle",
    "parkhaus", "einkaufszentrum", "eventcenter", "mensa", "seestadthalle",
    "schützenhalle", "ladenpassage", "trödelhalle", "trödelscheune",
    "wetterunabhängig",
)

CHRISTMAS_KEYWORDS = (
    "weihnacht", "advent", "nikolaus", "christkind", "glühwein", "winterdorf",
)

FAIR_KEYWORDS = (
    "jahrmarkt", "volksfest", "kirmes", "stadtfest", "frühjahrsmarkt",
    "herbstmarkt", "neujahrsmarkt", "ostermarkt", "pfingstmarkt",
    "verkaufsoffen", "schützenfest", "weinfest", "streetfood",
    "krammarkt", "wintermarkt", "rummel",
)

FLOHMARKT_KEYWORDS = (
    "flohmarkt", "trödel", "antik", "secondhand", "second-hand", "second hand",
    "kinderbasar", "basar", "kleidermarkt", "börse", "mädelsflohmarkt",
    "nachtflohmarkt", "schallplatten", "spielzeug", "modellbahn",
    "filmbörse", "comic", "retro games", "kleiderwirbel", "mädchen klamotte",
)

GERMAN_DATE_RE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(20\d{2})\b")
TIME_RE = re.compile(r"\b(\d{1,2}[:.]\d{2})\s*(?:[-–—]|bis)\s*(\d{1,2}[:.]\d{2})\b", re.I)
PLZ_CITY_RE = re.compile(r"\b(\d{5})\s+([A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-/() ]{1,42})")


def load_geo_cache() -> dict:
    if os.path.exists(GEO_CACHE_FILE):
        try:
            with open(GEO_CACHE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def save_geo_cache(cache: dict) -> None:
    try:
        with open(GEO_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False, indent=2)
    except Exception as exc:
        print(f"[warn] Не удалось сохранить geo_cache: {exc}")


class Geocoder:
    def __init__(self, max_api_calls: int = 35):
        self.cache = load_geo_cache()
        self.api_calls = 0
        self.max_api_calls = max_api_calls
        self.dirty = False

    def lookup(self, city: str, plz: str = "", venue: str = ""):
        city_clean = re.sub(r"\s+", " ", (city or "").strip())
        city_base = re.split(r"[,(/]| - ", city_clean)[0].strip()

        street_hint = ""
        m_st = re.search(
            r"([A-ZÄÖÜ][a-zäöüß\-]+(?:straße|str\.|weg|platz|allee|ring|damm|chaussee)\s*\d+[a-z]?)",
            f"{venue or ''} {city_clean}",
            re.I,
        )
        if m_st:
            street_hint = m_st.group(1)

        # Если есть конкретная улица с номером — сначала пробуем геокодировать точный адрес
        if street_hint and self.api_calls < self.max_api_calls:
            street_key = f"st|{street_hint.lower()}|{plz}|{city_base.lower()}"
            if street_key in self.cache:
                val = self.cache[street_key]
                if val:
                    return tuple(val)
            else:
                query_st = f"{street_hint}, {plz} {city_base}, Germany".strip()
                query_st = re.sub(r"\s+", " ", query_st)
                try:
                    self.api_calls += 1
                    time.sleep(1.05)
                    resp = requests.get(
                        "https://nominatim.openstreetmap.org/search",
                        params={"format": "json", "limit": 1, "countrycodes": "de", "q": query_st},
                        headers={"User-Agent": "AfishaNRW-PersonalBot/1.0 (berloga-lab)"},
                        timeout=10,
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        if data:
                            lat = float(data[0]["lat"])
                            lng = float(data[0]["lon"])
                            if 50.3 <= lat <= 52.6 and 5.8 <= lng <= 9.5:
                                coords_st = (round(lat, 5), round(lng, 5))
                                self.cache[street_key] = list(coords_st)
                                self.dirty = True
                                return coords_st
                    self.cache[street_key] = None
                    self.dirty = True
                except Exception as exc:
                    print(f"[geo] Ошибка геокодинга улицы '{query_st}': {exc}")

        candidates = [city_clean.lower()]
        if "-" in city_clean:
            # Сначала проверяем часть после дефиса (например район Bösensell / Heessen), затем начало
            candidates.append(city_clean.split("-", 1)[-1].strip().lower())
            candidates.append(city_clean.split("-", 1)[0].strip().lower())
        candidates.append(city_base.lower())
        for candidate in candidates:
            if candidate in CITY_COORDS:
                return CITY_COORDS[candidate]
        low = city_clean.lower()
        for known, coords in CITY_COORDS.items():
            if len(known) >= 5 and known in low:
                return coords

        cache_key = f"{plz}|{city_base.lower()}" if plz else city_base.lower()
        if cache_key in self.cache:
            val = self.cache[cache_key]
            return tuple(val) if val else None

        if self.api_calls >= self.max_api_calls or not (city_base or plz):
            return None

        query = f"{plz} {city_base}, Germany".strip()
        query = re.sub(r"\s+", " ", query)
        try:
            self.api_calls += 1
            time.sleep(1.05)
            resp = requests.get(
                "https://nominatim.openstreetmap.org/search",
                params={"format": "json", "limit": 1, "countrycodes": "de", "q": query},
                headers={"User-Agent": "AfishaNRW-PersonalBot/1.0 (berloga-lab)"},
                timeout=10,
            )
            if resp.status_code == 200:
                data = resp.json()
                if data:
                    lat = float(data[0]["lat"])
                    lng = float(data[0]["lon"])
                    if 50.3 <= lat <= 52.6 and 5.8 <= lng <= 9.5:
                        self.cache[cache_key] = [round(lat, 5), round(lng, 5)]
                        self.dirty = True
                        return (round(lat, 5), round(lng, 5))
            self.cache[cache_key] = None
            self.dirty = True
        except Exception as exc:
            print(f"[geo] Ошибка геокодинга '{query}': {exc}")
        return None


def classify_category(text: str, default_cat: str) -> str:
    low = text.lower()
    if any(k in low for k in CHRISTMAS_KEYWORDS):
        return "christmas"
    if any(k in low for k in FLOHMARKT_KEYWORDS):
        return "flohmarkt"
    if any(k in low for k in FAIR_KEYWORDS):
        return "fair"
    return default_cat


def detect_indoor(text: str) -> bool:
    low = text.lower()
    if "freigelände" in low and "überdacht" not in low and "halle" not in low:
        return False
    return any(k in low for k in INDOOR_KEYWORDS)


def is_spam(text: str) -> bool:
    low = text.lower()
    return any(k in low for k in SPAM_KEYWORDS)


def format_date_ru(d: date) -> tuple[str, str]:
    wd = d.weekday()
    label = f"{d.day} {MONTHS_RU[d.month]} ({WEEKDAYS_RU[wd]})"
    if wd == 5:
        day_type = "sat"
    elif wd == 6:
        day_type = "sun"
    else:
        day_type = "weekday"
    return label, day_type


def parse_german_date(text: str):
    m = GERMAN_DATE_RE.search(text)
    if m:
        try:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            return None
    return None


def parse_time(text: str) -> str:
    m = TIME_RE.search(text)
    if m:
        return f"{m.group(1).replace('.', ':')} – {m.group(2).replace('.', ':')}"
    return "11:00 – 17:00"


def clean_city_name(raw_city: str) -> str:
    city = raw_city.strip(" ,.-|/:;*")
    # Убираем случайный хвост после названия города
    city = re.split(
        r"\s+(?:Veranstalter|Floh|Trödel|Antik|Weihnacht|Freigelände|überdacht|teilweise|"
        r"ab|am|im|in|bei|von|bis|Uhr|Sa\.|So\.|Mo\.|Di\.|Mi\.|Do\.|Fr\.)\b",
        city,
    )[0].strip(" ,.-|/:;*")
    # Отрезаем повторяющийся индекс или улицу после запятой
    parts = [p.strip() for p in city.split(",") if p.strip()]
    if parts:
        city = parts[0]
    # Если указан город с районом через дефис (например "Hamm-Heessen"), берём основной город
    if "-" in city and "(" not in city:
        head = city.split("-", 1)[0].strip()
        if head.lower() in CITY_COORDS:
            city = head
    return city[:40]


def make_event_id(city: str, ev_date: str, title: str) -> str:
    clean_t = re.sub(r"\W+", "", title.lower())[:30]
    raw = f"{city.lower().strip()}|{ev_date}|{clean_t}"
    return "ev-" + hashlib.md5(raw.encode("utf-8")).hexdigest()[:12]


def parse_marktcom(soup: BeautifulSoup, default_cat: str) -> list[dict]:
    """Специальный парсер для marktcom.de (/termine/plz?q[event_plz_start]=XX)."""
    results = []
    current_date = None

    # Идём последовательно по заголовкам дат и карточкам событий в DOM
    for el in soup.find_all(["h2", "h3", "h4", "li", "article", "div"]):
        # Проверяем, не заголовок ли это дня ("Märkte am Sonntag den 20.12.2026")
        if el.name in ("h2", "h3", "h4"):
            txt = el.get_text(" ", strip=True)
            if "märkte am" in txt.lower() or GERMAN_DATE_RE.search(txt):
                d = parse_german_date(txt)
                if d:
                    current_date = d
            continue

        # Ищем конкретную карточку события: содержит ссылку на /veranstaltung/
        # и сама по себе не слишком огромная (не обёртка всей страницы)
        links = el.find_all("a", href=re.compile(r"/veranstaltung/"))
        if len(links) != 1:
            continue
        text = re.sub(r"\s+", " ", el.get_text(" ", strip=True))
        if len(text) < 25 or len(text) > 1200:
            continue

        ev_date = parse_german_date(text) or current_date
        if not ev_date:
            continue

        def is_bad_title(t: str) -> bool:
            s = (t or "").strip()
            cleaned = re.sub(r"[\[\]*\s]+", "", s.lower())
            if len(cleaned) < 3 or cleaned in ("mehr", "details", "info", "karte", "mehrdetails"):
                return True
            if re.fullmatch(r"\[?\s*mehr\s*\]?", s, re.I):
                return True
            return False

        title = links[0].get_text(" ", strip=True)
        if is_bad_title(title):
            h = el.find(["h3", "h4", "h5", "strong"])
            title = h.get_text(" ", strip=True) if h else ""
        if is_bad_title(title):
            # Берём текст перед датой или названием города/индекса
            head_part = re.split(r"\b\d{5}\b|\b\d{1,2}\.\d{1,2}\.20\d{2}\b", text, maxsplit=1)[0]
            head_part = re.sub(r"\[\s*mehr\s*\]|\bmehr\b|\bdetails\b", "", head_part, flags=re.I)
            title = head_part.strip(" *|/:;-")
        title = re.sub(r"^\*\s*", "", title).strip()
        if is_bad_title(title):
            continue

        m_plz = PLZ_CITY_RE.search(text)
        if not m_plz:
            continue
        plz = m_plz.group(1)
        city = clean_city_name(m_plz.group(2))
        if not city:
            continue

        # Собираем точный адрес/площадку до организатора или даты
        venue_raw = re.split(
            r"\s+(?:Brauns|Krencky|Benu|K-Events|Höfges|Veranstalter|\d{2}\.\d{2}\.20\d{2})\b",
            text[m_plz.start():],
            maxsplit=1,
        )[0].strip(" ,.-")
        venue = venue_raw if venue_raw else f"{plz} {city}"

        results.append({
            "title": re.sub(r"\s*\[\s*mehr\s*\]\s*", " ", title).strip(" *|/:;-")[:120] or f"Flohmarkt {city}",
            "city": city,
            "plz": plz,
            "venue": venue[:130],
            "date": ev_date,
            "time": parse_time(text),
            "indoor": detect_indoor(text),
            "category": classify_category(f"{title} {text}", default_cat),
            "description": f"Источник: marktcom.de ({'крытая/частично крытая' if detect_indoor(text) else 'открытая площадка'})",
            "source": "marktcom",
            "raw_text": text,
        })

    # Резервный текстовый парсер, если DOM-структура не совпала (делим по строкам)
    if not results:
        lines = [re.sub(r"\s+", " ", ln).strip() for ln in soup.get_text("\n").splitlines()]
        lines = [ln for ln in lines if ln]
        c_date = None
        for i, ln in enumerate(lines):
            if "märkte am" in ln.lower():
                d = parse_german_date(ln)
                if d:
                    c_date = d
                continue
            m_plz = PLZ_CITY_RE.search(ln)
            if m_plz and c_date and len(ln) < 90:
                plz = m_plz.group(1)
                city = clean_city_name(m_plz.group(2))
                title = lines[i - 1] if i > 0 else ""
                title = re.sub(r"^\*\s*", "", title).strip()
                window = " ".join(lines[max(0, i - 1): min(len(lines), i + 6)])
                if len(title) >= 3 and "märkte am" not in title.lower() and city:
                    results.append({
                        "title": re.sub(r"\s*\[\s*mehr\s*\]\s*", " ", title).strip(" *|/:;-")[:120] or f"Flohmarkt {city}",
                        "city": city,
                        "plz": plz,
                        "venue": f"{plz} {city}",
                        "date": c_date,
                        "time": parse_time(window),
                        "indoor": detect_indoor(window),
                        "category": classify_category(f"{title} {window}", default_cat),
                        "description": "Источник: marktcom.de",
                        "source": "marktcom",
                        "raw_text": window,
                    })
    return results


def parse_mft(soup: BeautifulSoup, default_cat: str) -> list[dict]:
    """Специальный парсер для meine-flohmarkt-termine.de (/de/plz-gebiet/XX)."""
    results = []

    # 1. Пробуем DOM-блоки (строки списка событий)
    for block in soup.find_all(["article", "li", "tr", "div"]):
        text = re.sub(r"\s+", " ", block.get_text(" ", strip=True))
        if len(text) < 30 or len(text) > 550:
            continue
        # В одной карточке должна быть ровно одна дата события и один 5-значный индекс
        dates = GERMAN_DATE_RE.findall(text)
        if len(dates) != 1:
            continue
        m_plz = PLZ_CITY_RE.search(text)
        if not m_plz:
            continue

        ev_date = parse_german_date(text)
        if not ev_date:
            continue

        plz = m_plz.group(1)
        after_plz = text[m_plz.end() - len(m_plz.group(2)):]
        after_plz = re.split(r"\bVeranstalter\s*:", after_plz)[0].strip(" .,-")
        city = clean_city_name(after_plz)
        if not city:
            continue

        # Ищем заголовок события (ссылка или заголовок внутри блока)
        title = ""
        for tag in block.find_all(["h2", "h3", "h4", "strong", "a"]):
            cand = re.sub(r"\s+", " ", tag.get_text(" ", strip=True))
            if len(cand) >= 4 and not GERMAN_DATE_RE.fullmatch(cand) and plz not in cand:
                if cand.lower() not in ("details", "mehr", "info", "karte"):
                    title = cand
                    break

        if not title:
            # Берём текст между датой и индексом
            d_match = GERMAN_DATE_RE.search(text)
            between = text[d_match.end(): m_plz.start()].strip(" .,-|")
            title = between[:110]

        if len(title) < 4:
            continue

        venue = f"{plz} {after_plz}"[:130]
        results.append({
            "title": re.sub(r"\s*\[\s*mehr\s*\]\s*", " ", title).strip(" *|/:;-")[:120] or f"Flohmarkt {city}",
            "city": city,
            "plz": plz,
            "venue": venue,
            "date": ev_date,
            "time": parse_time(text),
            "indoor": detect_indoor(text),
            "category": classify_category(f"{title} {text}", default_cat),
            "description": "Источник: meine-flohmarkt-termine.de",
            "source": "meine-flohmarkt-termine",
            "raw_text": text,
        })

    # 2. Резервный построчный парсер по формату "Sa. 09.01.2027 ... 48308 Senden, ..."
    if not results:
        full_text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
        chunks = re.split(r"(?=\b(?:Mo|Di|Mi|Do|Fr|Sa|So)\.\s+\d{1,2}\.\d{1,2}\.20\d{2}\b)", full_text)
        for chunk in chunks:
            if len(chunk) < 25 or len(chunk) > 500:
                continue
            ev_date = parse_german_date(chunk)
            m_plz = PLZ_CITY_RE.search(chunk)
            if not ev_date or not m_plz:
                continue
            plz = m_plz.group(1)
            d_match = GERMAN_DATE_RE.search(chunk)
            title = chunk[d_match.end(): m_plz.start()].strip(" .,-|")
            after_plz = re.split(r"\bVeranstalter\s*:", chunk[m_plz.start() + 5:])[0].strip(" .,-")
            city = clean_city_name(after_plz)
            if len(title) >= 4 and city:
                results.append({
                    "title": re.sub(r"\s*\[\s*mehr\s*\]\s*", " ", title).strip(" *|/:;-")[:120] or f"Flohmarkt {city}",
                    "city": city,
                    "plz": plz,
                    "venue": f"{plz} {after_plz}"[:130],
                    "date": ev_date,
                    "time": parse_time(chunk),
                    "indoor": detect_indoor(chunk),
                    "category": classify_category(f"{title} {chunk}", default_cat),
                    "description": "Источник: meine-flohmarkt-termine.de",
                    "source": "meine-flohmarkt-termine",
                    "raw_text": chunk,
                })

    return results




GERMAN_MONTHS = {
    "januar": 1, "februar": 2, "märz": 3, "maerz": 3, "april": 4,
    "mai": 5, "juni": 6, "juli": 7, "august": 8,
    "september": 9, "oktober": 10, "november": 11, "dezember": 12,
}
GERMAN_NAMED_DATE_RE = re.compile(
    r"\b(\d{1,2})\.?\s+(Januar|Februar|März|Maerz|April|Mai|Juni|Juli|August|September|Oktober|November|Dezember)\s+(20\d{2})\b",
    re.I,
)
SLASH_PLZ_RE = re.compile(r"\b(\d{5})\b")


GERMAN_NAMED_NO_YEAR_RE = re.compile(
    r"\b(\d{1,2})\.?\s+(Januar|Februar|März|Maerz|April|Mai|Juni|Juli|August|September|Oktober|November|Dezember)\b",
    re.I,
)


def parse_any_german_date(text: str, ref_year: int = 2026):
    d = parse_german_date(text)
    if d:
        return d
    m = GERMAN_NAMED_DATE_RE.search(text)
    if m:
        month = GERMAN_MONTHS.get(m.group(2).lower())
        if month:
            try:
                return date(int(m.group(3)), month, int(m.group(1)))
            except ValueError:
                return None
    m2 = GERMAN_NAMED_NO_YEAR_RE.search(text)
    if m2:
        month = GERMAN_MONTHS.get(m2.group(2).lower())
        day_num = int(m2.group(1))
        if month:
            # Если месяц январь-март, а сейчас декабрь — это следующий год
            yr = ref_year + 1 if (ref_year == 2026 and month <= 3) else ref_year
            try:
                return date(yr, month, day_num)
            except ValueError:
                return None
    return None


def parse_brauns(soup: BeautifulSoup, default_cat: str) -> list[dict]:
    """Парсер для braunsmaerkte.de (главная и /termine): даты с названиями месяцев и формат 'Улица / PLZ Город'."""
    results = []
    # 1. Пробуем JSON-LD, если он есть на странице
    for script in soup.find_all("script", type="application/ld+json"):
        raw = script.string or script.get_text() or ""
        if not raw.strip():
            continue
        try:
            data = json.loads(raw)
        except Exception:
            continue
        objs = data if isinstance(data, list) else (data.get("@graph", [data]) if isinstance(data, dict) else [])
        for obj in objs:
            if not isinstance(obj, dict) or "event" not in str(obj.get("@type", "")).lower():
                continue
            title = str(obj.get("name", "")).strip()
            ev_date = parse_any_german_date(str(obj.get("startDate", "")))
            if not ev_date and obj.get("startDate"):
                m = re.search(r"\b(20\d{2})-(\d{2})-(\d{2})\b", str(obj.get("startDate", "")))
                if m:
                    ev_date = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            if not title or not ev_date:
                continue
            loc = obj.get("location") if isinstance(obj.get("location"), dict) else {}
            addr = loc.get("address") if isinstance(loc.get("address"), dict) else {}
            plz = str(addr.get("postalCode", "")).strip()
            city = clean_city_name(str(addr.get("addressLocality", "")).strip())
            street = str(addr.get("streetAddress", "")).strip()
            venue = ", ".join([p for p in [f"{plz} {city}".strip(), street] if p]) or city
            if city:
                results.append({
                    "title": re.sub(r"\s*\[\s*mehr\s*\]\s*", " ", title).strip(" *|/:;-")[:120] or f"Flohmarkt {city}",
                    "city": city,
                    "plz": plz,
                    "venue": venue[:130],
                    "date": ev_date,
                    "time": parse_time(str(obj.get("startDate", ""))),
                    "indoor": detect_indoor(f"{title} {venue}"),
                    "category": classify_category(f"{title} {venue}", default_cat),
                    "description": "Источник: braunsmaerkte.de",
                    "source": "brauns",
                    "raw_text": f"{title} {venue}",
                })
    if results:
        return results

    # 2. Разбор блоков на главной и /termine с поддержкой дат вида "13. Dezember 2026"
    current_date = None
    seen_local = set()

    for block in soup.find_all(["h2", "h3", "h4", "article", "li", "tr", "div"]):
        text = re.sub(r"\s+", " ", block.get_text(" ", strip=True))
        if len(text) < 15 or len(text) > 850:
            continue

        # Обновляем текущую дату в заголовках или блоках с датой
        d_in_block = parse_any_german_date(text)
        date_matches = GERMAN_DATE_RE.findall(text) + GERMAN_NAMED_DATE_RE.findall(text)
        if block.name in ("h2", "h3", "h4") and d_in_block:
            current_date = d_in_block
            continue
        if d_in_block and len(date_matches) == 1:
            current_date = d_in_block

        if not current_date:
            continue
        if len(date_matches) > 2:
            continue
        if "abgesagt" in text.lower():
            continue

        # На Brauns Märkte часто встречается "Bahnhofstraße 80 / 48308 Senden (Münster)-Bösensell"
        m_plz = PLZ_CITY_RE.search(text)
        plz = ""
        city = ""
        street_part = ""
        if m_plz:
            plz = m_plz.group(1)
            city = clean_city_name(m_plz.group(2))
            before_plz = text[: m_plz.start()].strip(" ,.-/")
            m_str = re.search(
                r"([A-ZÄÖÜ][a-zäöüß\-]+(?:straße|str\.|weg|platz|allee|ring|damm|chaussee)\s*\d*[a-z]?)",
                before_plz,
                re.I,
            )
            if m_str:
                street_part = m_str.group(1)
        else:
            m_5 = SLASH_PLZ_RE.search(text)
            if not m_5:
                continue
            plz = m_5.group(1)
            after_5 = text[m_5.end():].strip(" ,.-/")
            # Пробуем вытащить город после индекса или перед " / 48308"
            city = clean_city_name(after_5)
            if not city:
                before_5 = text[: m_5.start()].strip(" ,.-/")
                # Например: "Münsterstraße 183 / 59073 Hamm-Heessen"
                m_city_after = re.search(r"\b\d{5}\s+([A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-() ]{2,35})", text)
                if m_city_after:
                    city = clean_city_name(m_city_after.group(1))
                elif before_5:
                    city = clean_city_name(before_5.split(",")[-1])

        if not city or len(city) < 2:
            continue

        title = ""
        for h in block.find_all(["h2", "h3", "h4", "strong", "a"]):
            cand = re.sub(r"\s+", " ", h.get_text(" ", strip=True))
            cand = re.sub(r"^(?:Details|Mehr|Подробности)\s*>?$", "", cand, flags=re.I).strip()
            if len(cand) >= 4 and not parse_any_german_date(cand) and plz not in cand:
                title = cand
                break
        if not title or re.match(r"^(?:[A-ZÄÖÜ][a-zäöüß\-]+(?:straße|str\.|weg|platz|allee|ring|damm|chaussee))\s*\d*[a-z]?\s*,?$", title, re.I) or re.fullmatch(r"\[?\s*mehr\s*\]?", title, re.I):
            clean_head = re.split(r"\b(?:Details|Mehr|Подробности)\b", text, maxsplit=1)[0].strip(" ,.-")
            parts_c = [p.strip() for p in clean_head.split(",") if p.strip()]
            # Отбрасываем части, которые являются просто улицей или датой
            meaningful = [
                p for p in parts_c
                if not parse_any_german_date(p)
                and not re.match(r"^(?:[A-ZÄÖÜ][a-zäöüß\-]+(?:straße|str\.|weg|platz|allee|ring|damm|chaussee))\s*\d*[a-z]?$", p, re.I)
                and plz not in p
            ]
            if meaningful:
                title = meaningful[-1][:120]
            else:
                title = f"Markt / Trödelmarkt {city}"

        venue = ", ".join([p for p in [street_part, f"{plz} {city}".strip()] if p])[:130]
        local_key = (current_date.isoformat(), city.lower(), re.sub(r"\W+", "", title.lower())[:20])
        if local_key in seen_local:
            continue
        seen_local.add(local_key)

        results.append({
            "title": re.sub(r"\s*\[\s*mehr\s*\]\s*", " ", title).strip(" *|/:;-")[:120] or f"Flohmarkt {city}",
            "city": city,
            "plz": plz,
            "venue": venue,
            "date": current_date,
            "time": parse_time(text),
            "indoor": detect_indoor(text),
            "category": classify_category(f"{title} {text}", default_cat),
            "description": "Источник: braunsmaerkte.de",
            "source": "brauns",
            "raw_text": text,
        })

    # 3. Резервный построчный парсер, если карточки собраны в плоском календаре/таблице
    if not results:
        lines = [re.sub(r"\s+", " ", ln).strip() for ln in soup.get_text("\n").splitlines()]
        lines = [ln for ln in lines if ln]
        c_date = None
        for idx_l, ln in enumerate(lines):
            d_cand = parse_any_german_date(ln)
            if d_cand:
                c_date = d_cand
                continue
            if not c_date:
                continue
            m_plz = PLZ_CITY_RE.search(ln)
            if m_plz:
                plz = m_plz.group(1)
                city = clean_city_name(m_plz.group(2))
                if city:
                    title = lines[idx_l - 1] if idx_l > 0 else f"Markt / Trödelmarkt {city}"
                    title = re.sub(r"^(?:Details|Mehr|Подробности)\s*>?$", "", title, flags=re.I).strip()
                    if len(title) < 3:
                        title = f"Markt / Trödelmarkt {city}"
                    window = " ".join(lines[max(0, idx_l - 2): min(len(lines), idx_l + 4)])
                    key_l = (c_date.isoformat(), city.lower(), re.sub(r"\W+", "", title.lower())[:20])
                    if key_l not in seen_local:
                        seen_local.add(key_l)
                        results.append({
                            "title": re.sub(r"\s*\[\s*mehr\s*\]\s*", " ", title).strip(" *|/:;-")[:120] or f"Flohmarkt {city}",
                            "city": city,
                            "plz": plz,
                            "venue": f"{plz} {city}",
                            "date": c_date,
                            "time": parse_time(window),
                            "indoor": detect_indoor(window),
                            "category": classify_category(f"{title} {window}", default_cat),
                            "description": "Источник: braunsmaerkte.de",
                            "source": "brauns",
                            "raw_text": window,
                        })
    return results

def fetch_source(source_type: str, default_cat: str, url: str) -> list[dict]:
    try:
        resp = requests.get(url, headers=HEADERS, timeout=18)
        if resp.status_code != 200:
            print(f"[skip] {source_type} ({url}) -> HTTP {resp.status_code}")
            return []
        soup = BeautifulSoup(resp.text, "html.parser")
        if source_type == "marktcom":
            items = parse_marktcom(soup, default_cat)
        elif source_type == "brauns":
            items = parse_brauns(soup, default_cat)
        else:
            items = parse_mft(soup, default_cat)
        print(f"[ok]   {source_type} ({url}) -> найдено {len(items)}")
        if len(items) == 0:
            sample = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))[:220]
            print(f"       [debug] Начало страницы: {sample}")
        return items
    except Exception as exc:
        print(f"[err]  {source_type} ({url}) -> {exc}")
        return []


def load_existing_events() -> list[dict]:
    if not os.path.exists(OUTPUT_FILE):
        return []
    try:
        with open(OUTPUT_FILE, "r", encoding="utf-8") as f:
            return json.load(f).get("events", [])
    except Exception:
        return []


def apply_small_jitter(lat: float, lng: float, seed_str: str, index_at_spot: int) -> tuple[float, float]:
    """Если в одном городе несколько точек без точной улицы, чуть разносим маркеры на карте (~250м)."""
    if index_at_spot == 0:
        return round(lat, 5), round(lng, 5)
    h = int(hashlib.md5(seed_str.encode("utf-8")).hexdigest()[:8], 16)
    angle = (index_at_spot * 2.39996) + (h % 100) * 0.01
    radius = 0.0028 * (1 + (index_at_spot // 6) * 0.6)
    import math
    return round(lat + radius * math.cos(angle), 5), round(lng + radius * 1.4 * math.sin(angle), 5)


def main():
    now_dt = datetime.now(TZ)
    today = now_dt.date()
    max_date = today + timedelta(days=90)
    print(f"=== Старт обновления: {now_dt.strftime('%Y-%m-%d %H:%M %Z')} ===")

    raw_items = []
    for source_type, default_cat, url in SOURCES:
        raw_items.extend(fetch_source(source_type, default_cat, url))
        time.sleep(0.4)

    geocoder = Geocoder(max_api_calls=35)
    normalized = []
    seen_keys = set()
    spot_counts = {}

    for item in raw_items:
        ev_date = item["date"]
        if ev_date < today or ev_date > max_date:
            continue

        full_text = f"{item['title']} {item['venue']} {item.get('raw_text', '')}"
        if is_spam(full_text):
            continue

        city = item["city"].strip()
        if not city:
            continue

        coords = geocoder.lookup(city, item.get("plz", ""), item.get("venue", ""))
        if not coords:
            continue
        base_lat, base_lng = coords

        # Убираем дубликаты одного и того же события с разных порталов
        norm_title = re.sub(r"\W+", "", item["title"].lower())[:22]
        dedup_key = (city.lower(), ev_date.isoformat(), norm_title)
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        spot_key = (round(base_lat, 3), round(base_lng, 3))
        idx = spot_counts.get(spot_key, 0)
        spot_counts[spot_key] = idx + 1
        lat, lng = apply_small_jitter(base_lat, base_lng, item["title"] + ev_date.isoformat(), idx)

        date_label, day_type = format_date_ru(ev_date)

        normalized.append({
            "id": make_event_id(city, ev_date.isoformat(), item["title"]),
            "title": item["title"],
            "category": item["category"],
            "city": city,
            "venue": item["venue"],
            "date": ev_date.isoformat(),
            "dateLabel": date_label,
            "time": item["time"],
            "indoor": item["indoor"],
            "lat": lat,
            "lng": lng,
            "price": "",
            "description": item["description"],
            "dayType": day_type,
        })

    if geocoder.dirty:
        save_geo_cache(geocoder.cache)

    print(f"Итого новых актуальных событий с сайтов: {len(normalized)}")

    existing = load_existing_events()
    existing_future = []
    for ev in existing:
        try:
            d = date.fromisoformat(ev.get("date", ""))
        except ValueError:
            continue
        if d >= today:
            existing_future.append(ev)

    if len(normalized) >= 5:
        final_events = normalized
    else:
        print("[info] Мало новых событий — объединяем с актуальными из текущей базы.")
        by_id = {ev["id"]: ev for ev in existing_future}
        for ev in normalized:
            by_id[ev["id"]] = ev
        final_events = list(by_id.values())

    if not final_events and existing:
        final_events = existing

    final_events.sort(key=lambda e: (e.get("date", "9999-12-31"), e.get("city", "")))

    payload = {
        "updated_at": now_dt.strftime("%Y-%m-%d %H:%M %Z"),
        "region": "NRW & Münsterland",
        "events": final_events,
    }

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print(f"=== Готово! В {OUTPUT_FILE} записано событий: {len(final_events)} ===")


if __name__ == "__main__":
    main()
