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
from urllib.parse import urljoin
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

# Основные города Мюнстерланда и NRW (точные координаты без лишних запросов к API)
CITY_COORDS = {
    "senden": (51.8528, 7.4847),
    "bösensell": (51.8842, 7.4820),
    "ottmarsbocholt": (51.8256, 7.5278),
    "lüdinghausen": (51.7711, 7.4416),
    "seppenrade": (51.7510, 7.3948),
    "nottuln": (51.9288, 7.3526),
    "appelhülsen": (51.9087, 7.4325),
    "havixbeck": (51.9765, 7.4126),
    "münster": (51.9607, 7.6261),
    "muenster": (51.9607, 7.6261),
    "dülmen": (51.8308, 7.2793),
    "coesfeld": (51.9453, 7.1674),
    "nordkirchen": (51.7376, 7.5269),
    "ascheberg": (51.7897, 7.6203),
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
    "warendorf": (51.9531, 7.9912),
    "telgte": (51.9822, 7.7852),
    "everswinkel": (51.9242, 7.8473),
    "sendenhorst": (51.8439, 7.8277),
    "drensteinfurt": (51.7950, 7.7378),
    "ahlen": (51.7633, 7.8911),
    "beckum": (51.7558, 8.0408),
    "oelde": (51.8258, 8.1436),
    "greven": (52.0919, 7.6083),
    "emsdetten": (52.1728, 7.5345),
    "steinfurt": (52.1489, 7.3366),
    "rheine": (52.2797, 7.4368),
    "ibbenbüren": (52.2775, 7.7166),
    "billerbeck": (51.9792, 7.2950),
    "rosendahl": (52.0117, 7.2025),
    "gescher": (51.9567, 7.0072),
    "borken": (51.8437, 6.8581),
    "bocholt": (51.8388, 6.6153),
    "ahaus": (52.0750, 7.0133),
    "gronau": (52.2125, 7.0417),
    "reklinghausen": (51.6141, 7.1979),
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
    "essen": (51.4556, 7.0116),
    "gelsenkirchen": (51.5177, 7.0857),
    "bottrop": (51.5247, 6.9286),
    "gladbeck": (51.5713, 6.9827),
    "oberhausen": (51.4963, 6.8638),
    "mülheim an der ruhr": (51.4275, 6.8825),
    "duisburg": (51.4344, 6.7623),
    "wuppertal": (51.2562, 7.1508),
    "düsseldorf": (51.2277, 6.7735),
    "köln": (50.9375, 6.9603),
    "bielefeld": (52.0302, 8.5325),
    "gütersloh": (51.9032, 8.3858),
    "paderborn": (51.7189, 8.7575),
    "soest": (51.5711, 8.1082),
    "lippstadt": (51.6766, 8.3463),
    "osnabrück": (52.2799, 8.0472),
}

# Список страниц-источников по NRW и Мюнстерланду
SOURCES = [
    ("meine-flohmarkt-termine", "flohmarkt", "https://www.meine-flohmarkt-termine.de/flohmarkt/nordrhein-westfalen/"),
    ("meine-flohmarkt-termine", "flohmarkt", "https://www.meine-flohmarkt-termine.de/flohmarkt/plz-48/"),
    ("meine-flohmarkt-termine", "flohmarkt", "https://www.meine-flohmarkt-termine.de/flohmarkt/plz-59/"),
    ("meine-flohmarkt-termine", "flohmarkt", "https://www.meine-flohmarkt-termine.de/flohmarkt/plz-44/"),
    ("meine-flohmarkt-termine", "flohmarkt", "https://www.meine-flohmarkt-termine.de/flohmarkt/plz-45/"),
    ("marktcom", "flohmarkt", "https://www.marktcom.de/veranstaltungen/nordrhein-westfalen"),
    ("marktcom", "flohmarkt", "https://www.marktcom.de/flohmarkt/muenster"),
    ("marktcom", "flohmarkt", "https://www.marktcom.de/flohmarkt/dortmund"),
    ("marktcom", "flohmarkt", "https://www.marktcom.de/flohmarkt/hamm"),
    ("marktcom", "flohmarkt", "https://www.marktcom.de/flohmarkt/recklinghausen"),
    ("flohmarkt-termine-net", "flohmarkt", "https://www.flohmarkt-termine.net/nordrhein-westfalen/"),
    ("weihnachtsmaerkte", "christmas", "https://www.weihnachtsmarkt-deutschland.de/nordrhein-westfalen.html"),
]

INDOOR_KEYWORDS = (
    "halle", "hallen", "überdacht", "indoor", "messe", "kongress",
    "bürgerhaus", "stadthalle", "sporthalle", "turnhalle", "mehrzweckhalle",
    "westfalenhalle", "vestlandhalle", "parkhaus", "einkaufszentrum", "center",
    "seestadthalle", "schützenhalle",
)

CHRISTMAS_KEYWORDS = (
    "weihnacht", "advent", "nikolaus", "christkind", "glühwein", "krippe",
)

FLOHMARKT_KEYWORDS = (
    "flohmarkt", "trödel", "krammarkt", "antik", "secondhand", "second-hand",
    "kinderbasar", "basar", "kleidermarkt", "börse", "mädelsflohmarkt",
    "nachtflohmarkt", "schallplatten", "spielzeug",
)

GERMAN_DATE_RE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(20\d{2})\b")
ISO_DATE_RE = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")
TIME_RE = re.compile(r"\b(\d{1,2}[:.]\d{2})\s*(?:[-–—]|bis)\s*(\d{1,2}[:.]\d{2})\b", re.I)
PLZ_CITY_RE = re.compile(r"\b(\d{5})\s+([A-ZÄÖÜ][A-Za-zÄÖÜäöüß\- ]{2,35})")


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
    def __init__(self, max_api_calls: int = 25):
        self.cache = load_geo_cache()
        self.api_calls = 0
        self.max_api_calls = max_api_calls
        self.dirty = False

    def lookup(self, city: str, plz: str = "", venue: str = ""):
        city_clean = re.sub(r"\s+", " ", (city or "").strip())
        city_key = city_clean.lower()

        # 1. Быстрый встроенный словарь по точному или частичному совпадению
        if city_key in CITY_COORDS:
            return CITY_COORDS[city_key]
        for known, coords in CITY_COORDS.items():
            if len(known) >= 5 and known in city_key:
                return coords

        # 2. Локальный кэш
        cache_key = f"{plz}|{city_key}" if plz else city_key
        if cache_key in self.cache:
            val = self.cache[cache_key]
            return tuple(val) if val else None

        # 3. Nominatim API (с ограничением числа запросов за один запуск)
        if self.api_calls >= self.max_api_calls or not (city_clean or plz):
            return None

        query = f"{plz} {city_clean}, Germany".strip()
        try:
            self.api_calls += 1
            time.sleep(1.1)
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
                    # Проверяем, что точка в пределах NRW и ближайших окрестностей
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
    return default_cat


def detect_indoor(text: str) -> bool:
    low = text.lower()
    return any(k in low for k in INDOOR_KEYWORDS)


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


def parse_date_from_text(text: str):
    m = ISO_DATE_RE.search(text)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    m = GERMAN_DATE_RE.search(text)
    if m:
        try:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            pass
    return None


def parse_time_from_text(text: str) -> str:
    m = TIME_RE.search(text)
    if m:
        t1 = m.group(1).replace(".", ":")
        t2 = m.group(2).replace(".", ":")
        return f"{t1} – {t2}"
    return "11:00 – 17:00"


def make_event_id(city: str, ev_date: str, title: str) -> str:
    raw = f"{city.lower().strip()}|{ev_date}|{title.lower().strip()[:40]}"
    return "ev-" + hashlib.md5(raw.encode("utf-8")).hexdigest()[:12]


def extract_json_ld_events(soup: BeautifulSoup, source_name: str, default_cat: str):
    found = []
    for script in soup.find_all("script", type="application/ld+json"):
        raw = script.string or script.get_text() or ""
        if not raw.strip():
            continue
        try:
            payload = json.loads(raw)
        except Exception:
            continue

        items = []
        if isinstance(payload, list):
            items = payload
        elif isinstance(payload, dict):
            if "@graph" in payload and isinstance(payload["@graph"], list):
                items = payload["@graph"]
            elif "itemListElement" in payload and isinstance(payload["itemListElement"], list):
                for elem in payload["itemListElement"]:
                    if isinstance(elem, dict):
                        items.append(elem.get("item", elem))
            else:
                items = [payload]

        for item in items:
            if not isinstance(item, dict):
                continue
            item_type = str(item.get("@type", "")).lower()
            if "event" not in item_type:
                continue

            title = str(item.get("name", "")).strip()
            start_raw = str(item.get("startDate", "")).strip()
            ev_date = parse_date_from_text(start_raw)
            if not title or not ev_date:
                continue

            loc = item.get("location") or {}
            if isinstance(loc, list) and loc:
                loc = loc[0]
            if not isinstance(loc, dict):
                loc = {}
            addr = loc.get("address") or {}
            if isinstance(addr, str):
                addr = {"streetAddress": addr}
            elif not isinstance(addr, dict):
                addr = {}

            city = str(addr.get("addressLocality", "")).strip()
            plz = str(addr.get("postalCode", "")).strip()
            street = str(addr.get("streetAddress", "")).strip()
            loc_name = str(loc.get("name", "")).strip()
            venue = ", ".join([p for p in [loc_name, street] if p and p.lower() != city.lower()])
            if not venue:
                venue = city or "Уточняйте по адресу"

            geo = loc.get("geo") or {}
            lat = geo.get("latitude") if isinstance(geo, dict) else None
            lng = geo.get("longitude") if isinstance(geo, dict) else None
            try:
                lat = float(lat) if lat is not None else None
                lng = float(lng) if lng is not None else None
            except (TypeError, ValueError):
                lat, lng = None, None

            desc = BeautifulSoup(str(item.get("description", "")), "html.parser").get_text(" ", strip=True)
            desc = re.sub(r"\s+", " ", desc)[:220]

            found.append({
                "title": title[:120],
                "city": city,
                "plz": plz,
                "venue": venue[:140],
                "date": ev_date,
                "time": parse_time_from_text(f"{start_raw} {desc}"),
                "lat": lat,
                "lng": lng,
                "description": desc or f"Источник: {source_name}",
                "default_cat": default_cat,
                "source": source_name,
            })
    return found


def extract_html_cards(soup: BeautifulSoup, source_name: str, default_cat: str):
    """Универсальный разбор карточек/строк с немецкими датами и индексами (PLZ)."""
    found = []
    candidates = soup.select(
        "article, tr, .event, .termin, .markt, .card, .list-group-item, .entry, .result-item"
    )
    for block in candidates:
        text = re.sub(r"\s+", " ", block.get_text(" ", strip=True))
        if len(text) < 20 or len(text) > 700:
            continue

        ev_date = parse_date_from_text(text)
        if not ev_date:
            continue

        # Ищем заголовок
        heading = block.find(["h2", "h3", "h4", "strong", "a"])
        title = heading.get_text(" ", strip=True) if heading else ""
        if len(title) < 4:
            continue

        # Ищем индекс и город (например, 48155 Münster)
        plz, city = "", ""
        m_plz = PLZ_CITY_RE.search(text)
        if m_plz:
            plz = m_plz.group(1)
            city = m_plz.group(2).strip(" ,.-|/")
            # Отрезаем случайный хвост после города
            city = re.split(r"\s+(?:ab|am|im|in|bei|von|bis|Uhr|Sa|So|Mo|Di|Mi|Do|Fr)\b", city)[0].strip()

        if not city:
            low_text = text.lower()
            for known_city in CITY_COORDS:
                if len(known_city) >= 4 and re.search(rf"\b{re.escape(known_city)}\b", low_text):
                    city = known_city.title()
                    break

        if not city:
            continue

        # Пробуем вытащить место проведения
        venue = city
        if plz:
            venue = f"{plz} {city}"

        found.append({
            "title": title[:120],
            "city": city,
            "plz": plz,
            "venue": venue[:140],
            "date": ev_date,
            "time": parse_time_from_text(text),
            "lat": None,
            "lng": None,
            "description": f"Автообновление ({source_name})",
            "default_cat": default_cat,
            "source": source_name,
        })
    return found


def fetch_source(source_name: str, default_cat: str, url: str):
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        if resp.status_code != 200:
            print(f"[skip] {source_name} ({url}) -> HTTP {resp.status_code}")
            return []
        soup = BeautifulSoup(resp.text, "html.parser")
        items = extract_json_ld_events(soup, source_name, default_cat)
        if not items:
            items = extract_html_cards(soup, source_name, default_cat)
        print(f"[ok]   {source_name} ({url}) -> найдено {len(items)}")
        return items
    except Exception as exc:
        print(f"[err]  {source_name} ({url}) -> {exc}")
        return []


def load_existing_events():
    if not os.path.exists(OUTPUT_FILE):
        return []
    try:
        with open(OUTPUT_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data.get("events", [])
    except Exception:
        return []


def main():
    now_dt = datetime.now(TZ)
    today = now_dt.date()
    max_date = today + timedelta(days=90)
    print(f"=== Старт обновления: {now_dt.strftime('%Y-%m-%d %H:%M %Z')} ===")

    raw_items = []
    for source_name, default_cat, url in SOURCES:
        raw_items.extend(fetch_source(source_name, default_cat, url))
        time.sleep(0.5)

    geocoder = Geocoder(max_api_calls=25)
    normalized = []
    seen_keys = set()

    for item in raw_items:
        ev_date = item["date"]
        if ev_date < today or ev_date > max_date:
            continue

        city = item["city"].strip()
        if not city:
            continue

        lat, lng = item["lat"], item["lng"]
        if lat is None or lng is None:
            coords = geocoder.lookup(city, item.get("plz", ""), item.get("venue", ""))
            if not coords:
                continue
            lat, lng = coords

        # Проверяем географические рамки NRW и ближних соседей
        if not (50.3 <= lat <= 52.6 and 5.8 <= lng <= 9.5):
            continue

        title = item["title"].strip()
        dedup_key = (city.lower(), ev_date.isoformat(), re.sub(r"\W+", "", title.lower())[:25])
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        full_text = f"{title} {item['venue']} {item['description']}"
        category = classify_category(full_text, item["default_cat"])
        indoor = detect_indoor(full_text)
        date_label, day_type = format_date_ru(ev_date)

        normalized.append({
            "id": make_event_id(city, ev_date.isoformat(), title),
            "title": title,
            "category": category,
            "city": city,
            "venue": item["venue"],
            "date": ev_date.isoformat(),
            "dateLabel": date_label,
            "time": item["time"],
            "indoor": indoor,
            "lat": round(lat, 5),
            "lng": round(lng, 5),
            "price": "",
            "description": item["description"],
            "dayType": day_type,
        })

    if geocoder.dirty:
        save_geo_cache(geocoder.cache)

    print(f"Итого новых актуальных событий с сайтов: {len(normalized)}")

    # Подстраховка: сохраняем актуальные (не прошедшие) события из текущей базы,
    # чтобы приложение никогда не осталось пустым, если сайты временно закрылись.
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

    # Если вдруг все даты истекли, оставляем старую базу как есть, чтобы не обнулять экран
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
