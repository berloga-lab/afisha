#!/usr/bin/env python3
"""
Автоматический сборщик барахолок, ярмарок, городских праздников и рождественских рынков
для приложения MarktRadar (berloga-lab/afisha).
"""

import hashlib
import html
import json
import math
import os
import re
import time
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, unquote, urljoin, urlparse
from zoneinfo import ZoneInfo

import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter

TZ = ZoneInfo("Europe/Berlin")
OUTPUT_FILE = "events.json"
GEO_CACHE_FILE = "geo_cache.json"
DISCOVERED_SOURCES_FILE = "discovered_sources.json"
OSM_MARKETS_CACHE_FILE = "osm_markets_cache.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "de-DE,de;q=0.9,ru;q=0.8,en;q=0.7",
}

_THREAD_LOCAL = threading.local()


def get_http_session() -> requests.Session:
    sess = getattr(_THREAD_LOCAL, "session", None)
    if sess is None:
        sess = requests.Session()
        adapter = HTTPAdapter(pool_connections=10, pool_maxsize=10)
        sess.mount("http://", adapter)
        sess.mount("https://", adapter)
        sess.headers.update(HEADERS)
        _THREAD_LOCAL.session = sess
    return sess


def http_get(url: str, timeout: int = 18, headers: dict = None, params: dict = None):
    sess = get_http_session()
    resp = sess.get(url, headers=headers, params=params, timeout=timeout)
    ctype = (resp.headers.get("Content-Type") or "").lower()
    if (
        ("text/" in ctype or "html" in ctype or "xml" in ctype or not ctype)
        and "charset=" not in ctype
        and (resp.encoding or "").lower() in ("iso-8859-1", "latin-1", "")
        and resp.content
    ):
        try:
            resp.content.decode("utf-8")
            resp.encoding = "utf-8"
        except UnicodeDecodeError:
            if resp.apparent_encoding:
                resp.encoding = resp.apparent_encoding
    return resp


def http_post(url: str, data=None, timeout: int = 45, headers: dict = None):
    sess = get_http_session()
    return sess.post(url, data=data, headers=headers, timeout=timeout)


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlng / 2) ** 2
    )
    return r * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))

MONTHS_RU = [
    "", "янв", "фев", "мар", "апр", "май", "июн",
    "июл", "авг", "сен", "окт", "ноя", "дек",
]
WEEKDAYS_RU = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]

# Приоритетные индексные зоны Северного Рейна-Вестфалии (NRW) — повышенная глубина пагинации
NRW_PLZ_PREFIXES = [
    "48", "59", "44", "45", "46", "47", "58",
    "40", "41", "42", "50", "51", "52", "53",
    "32", "33", "57", "49",
]
NRW_PLZ_SET = set(NRW_PLZ_PREFIXES)

# Крупные агломерации и миллионники Германии — повышенная глубина пагинации наравне с NRW
MAJOR_DE_PLZ_SET = {
    "10", "12", "13", "14",  # Berlin & Umland
    "20", "22",              # Hamburg
    "80", "81",              # München
    "60", "70", "04", "01",  # Frankfurt, Stuttgart, Leipzig, Dresden
}

# Районы Берлина, которые в агрегаторах иногда попадают в поле city отдельно от Berlin
BERLIN_DISTRICTS = {
    "schöneberg", "schoeneberg", "charlottenburg", "spandau", "steglitz",
    "zehlendorf", "dahlem", "kreuzberg", "neukölln", "neukoelln", "tempelhof",
    "pankow", "prenzlauer berg", "köpenick", "koepenick", "treptow",
    "lichtenberg", "marzahn", "hellersdorf", "reinickendorf", "wedding",
    "mitte", "friedrichshain", "weißensee", "weissensee", "wilmersdorf",
    "tiergarten", "moabit", "lichterfelde", "wannsee", "tegel", "friedenau",
    "marienfelde", "mariendorf", "britz", "rudow", "adlershof", "karlshorst",
}

# Неиспользуемые 2-значные индексы Германии
INVALID_DE_PLZ2 = {"00", "05", "11", "43", "62"}

# Все 94 действующие 2-значные индексные зоны Германии (01–99)
ALL_DE_PLZ_PREFIXES = [f"{i:02d}" for i in range(1, 100) if f"{i:02d}" not in INVALID_DE_PLZ2]

# Точечные 3-значные зоны вокруг Зендена (Мюнстер, Дюльмен, Зенден, Косфельд, Людингхаузен, Хальтерн)
LOCAL_PLZ3_PREFIXES = ["481", "482", "483", "486", "487", "593", "457"]

STATIC_SOURCES = [
    ("brauns", "flohmarkt", "https://www.braunsmaerkte.de/termine"),
]

# Региональные туристические и событийные порталы НРВ
# Примечание: weihnachtsmarkt-deutschland.de отдаёт заглушку «Frühstückstreff», а muensterland.com блокирует CI (HTTP 503).
# Формат: (домен, [(категория_по_умолчанию, url, только_в_зимний_сезон, это_страница_рождества), ...])
REGIONAL_SOURCES = [
    ("nrw-tourismus.de", [
        ("christmas", "https://www.nrw-tourismus.de/weihnachtsmaerkte/eisbahn", True, True),
        ("christmas", "https://www.nrw-tourismus.de/weihnachtsmaerkte/aussergewoehnliche-kulisse", True, True),
        ("christmas", "https://www.nrw-tourismus.de/weihnachtsmaerkte/fachwerkromantik", True, True),
        ("christmas", "https://www.nrw-tourismus.de/weihnachtsmaerkte", True, True),
    ]),
    ("regiofreizeit.de", [
        ("christmas", "https://www.regiofreizeit.de/aktuelles/weihnachtsmaerkte-2026", True, True),
    ]),
    ("datteln-erleben.de", [
        ("christmas", "https://www.datteln-erleben.de/artikel/weihnachtsmaerkte-2026-im-vest", True, True),
    ]),
    ("berlin.de", [
        ("christmas", "https://www.berlin.de/weihnachtsmarkt/", True, True),
    ]),
    ("visitberlin.de", [
        ("christmas", "https://www.visitberlin.de/de/weihnachtsmaerkte-berlin", True, True),
    ]),
]

# Всегерманский сезонный каталог рождественских ярмарок (christkindlmaerkte.com, все 16 федеральных земель, окт–янв)
DE_XMAS_STATE_SLUGS = [
    "niedersachsen",
    "nordrhein-westfalen",
    "bayern",
    "baden-wuerttemberg",
    "hessen",
    "rheinland-pfalz",
    "schleswig-holstein",
    "sachsen",
    "thueringen",
    "brandenburg",
    "sachsen-anhalt",
    "mecklenburg-vorpommern",
    "saarland",
    "berlin",
    "hamburg",
    "bremen",
]

# Источники по Нидерландам (проверенные рабочие каталоги барахолок, ярмарок и рождественских рынков по всем 12 провинциям)
NL_SOURCES = [
    # Рождественские ярмарки NL (все 12 провинций на uitzinnig.nl + kerstmarkten.net + Восточные Нидерланды + Валкенбюрг)
    ("nl_market", "christmas", "https://www.kerststadvalkenburg.nl/", "Valkenburg"),
    ("nl_market", "christmas", "https://www.kerstmarkten.net/nederland/", ""),
    ("nl_market", "christmas", "https://www.kerstmarkten.net/kerstmarkten/", ""),
    ("nl_market", "christmas", "https://www.das-andere-holland.de/weihnachten/weihnachtsmarkte-in-holland", ""),
    ("nl_market", "christmas", "https://www.uitzinnig.nl/overijssel/kerstmarkten.aspx", ""),
    ("nl_market", "christmas", "https://www.uitzinnig.nl/gelderland/kerstmarkten.aspx", ""),
    ("nl_market", "christmas", "https://www.uitzinnig.nl/limburg/kerstmarkten.aspx", ""),
    ("nl_market", "christmas", "https://www.uitzinnig.nl/noord-brabant/kerstmarkten.aspx", ""),
    ("nl_market", "christmas", "https://www.uitzinnig.nl/utrecht/kerstmarkten.aspx", ""),
    ("nl_market", "christmas", "https://www.uitzinnig.nl/noord-holland/kerstmarkten.aspx", ""),
    ("nl_market", "christmas", "https://www.uitzinnig.nl/zuid-holland/kerstmarkten.aspx", ""),
    ("nl_market", "christmas", "https://www.uitzinnig.nl/drenthe/kerstmarkten.aspx", ""),
    ("nl_market", "christmas", "https://www.uitzinnig.nl/groningen/kerstmarkten.aspx", ""),
    ("nl_market", "christmas", "https://www.uitzinnig.nl/friesland/kerstmarkten.aspx", ""),
    ("nl_market", "christmas", "https://www.uitzinnig.nl/flevoland/kerstmarkten.aspx", ""),
    ("nl_market", "christmas", "https://www.uitzinnig.nl/zeeland/kerstmarkten.aspx", ""),
    # Ярмарки, брадерии и круглогодичные маркеты по всем провинциям NL (uitzinnig.nl)
    ("nl_market", "fair", "https://www.uitzinnig.nl/markten-en-fairs.aspx", ""),
    ("nl_market", "fair", "https://www.uitzinnig.nl/overijssel/markten-en-fairs.aspx", ""),
    ("nl_market", "fair", "https://www.uitzinnig.nl/gelderland/markten-en-fairs.aspx", ""),
    ("nl_market", "fair", "https://www.uitzinnig.nl/limburg/markten-en-fairs.aspx", ""),
    ("nl_market", "fair", "https://www.uitzinnig.nl/noord-brabant/markten-en-fairs.aspx", ""),
    ("nl_market", "fair", "https://www.uitzinnig.nl/utrecht/markten-en-fairs.aspx", ""),
    ("nl_market", "fair", "https://www.uitzinnig.nl/noord-holland/markten-en-fairs.aspx", ""),
    ("nl_market", "fair", "https://www.uitzinnig.nl/zuid-holland/markten-en-fairs.aspx", ""),
    ("nl_market", "fair", "https://www.uitzinnig.nl/drenthe/markten-en-fairs.aspx", ""),
    ("nl_market", "fair", "https://www.uitzinnig.nl/groningen/markten-en-fairs.aspx", ""),
    ("nl_market", "fair", "https://www.uitzinnig.nl/friesland/markten-en-fairs.aspx", ""),
    ("nl_market", "fair", "https://www.uitzinnig.nl/flevoland/markten-en-fairs.aspx", ""),
    ("nl_market", "fair", "https://www.uitzinnig.nl/zeeland/markten-en-fairs.aspx", ""),
    ("nl_market", "farmers", "https://www.uitzinnig.nl/streekmarkten.aspx", ""),
    ("nl_market", "craft", "https://www.uitzinnig.nl/kunstmarkten.aspx", ""),
    # Барахолки и организаторы NL
    ("nl_market", "flohmarkt", "https://www.rommelmarkten.nl/", ""),
    ("nl_market", "flohmarkt", "https://www.rommelmarkten.nl/provincie/overijssel/", ""),
    ("nl_market", "flohmarkt", "https://www.rommelmarkten.nl/provincie/gelderland/", ""),
    ("nl_market", "flohmarkt", "https://www.rommelmarkten.nl/provincie/limburg/", ""),
    ("nl_market", "flohmarkt", "https://www.rommelmarkten.nl/provincie/noord-brabant/", ""),
    ("nl_market", "flohmarkt", "https://www.rommelmarkten.nl/provincie/drenthe/", ""),
    ("nl_market", "flohmarkt", "https://www.rommelmarkten.nl/provincie/utrecht/", ""),
    ("nl_market", "flohmarkt", "https://www.rommelmarkten.nl/provincie/noord-holland/", ""),
    ("nl_market", "flohmarkt", "https://www.rommelmarkten.nl/provincie/zuid-holland/", ""),
    ("nl_market", "flohmarkt", "https://www.vlooienmarktenkalender.nl/", ""),
    ("nl_market", "flohmarkt", "https://donevents.nl/marktkalender/", ""),
    ("nl_market", "flohmarkt", "https://www.animo-vlooienmarkten.nl/", ""),
    ("nl_market", "flohmarkt", "https://www.snuffelmarkt.nl/", ""),
    ("nl_market", "flohmarkt", "https://www.mikado-markten.nl/", ""),
    ("nl_market", "flohmarkt", "https://www.org-buro-vitalis.nl/agenda/", ""),
    ("nl_market", "flohmarkt", "https://www.bb-evenementen.nl/", ""),
    # Общие агрегаторы NL (обрабатываются со строгим тематическим фильтром)
    ("nl_market_strict", "flohmarkt", "https://kraam-huren.nl/standplaats.html", ""),
    ("nl_market_strict", "flohmarkt", "https://zwartemarkten.nl/zwartemarkt.html", ""),
    ("nl_market_strict", "fair", "https://najaarsmarkten.nl/", ""),
    ("nl_market_strict", "craft", "https://kunstmarkten.nl/", ""),
    ("nl_market_strict", "flohmarkt", "https://boekenmarkten.nl/", ""),
    ("nl_market_strict", "flohmarkt", "https://antiekmarkten.nl/", ""),
    ("nl_market_strict", "flohmarkt", "https://kofferbakmarkten.nl/", ""),
]

# Проверенные вручную события по Нидерландам (источники: iamsterdam.com, rodi.nl, bartsboekje.com, yourlittleblackbook.me).
# Прошедшие даты скрапер отбрасывает сам. Формат: (город, название, площадка, категория, крытое, время, начало, конец, источник)
MANUAL_NL_EVENTS = [
    # Overijssel & Twente (рядом с Enschede / Senden)
    ("Enschede", "Winters Enschede", "Oude Markt, Enschede", "christmas", False, "11:00 – 21:00", "2026-11-26", "2027-01-04", "das-andere-holland.de"),
    ("Zwolle", "Festival WinterWarmte Zwolle", "Grote Kerkplein, Zwolle", "christmas", False, "12:00 – 21:00", "2026-12-16", "2026-12-24", "visitoost.nl"),
    ("Tubbergen", "Kerstmarkt Tubbergen", "Centrum, Tubbergen", "christmas", False, "14:00 – 19:00", "2026-12-19", "2026-12-19", "das-andere-holland.de"),
    ("Kloosterhaar", "Kerstmarkt Kloosterhaar", "Kloosterhaar", "christmas", False, "13:00 – 18:00", "2026-12-19", "2026-12-19", "uitzinnig.nl"),
    ("Almelo", "Winters Almelo", "Centrum, Almelo", "christmas", False, "13:00 – 16:00", "2026-12-19", "2026-12-20", "das-andere-holland.de"),
    ("Kampen", "Kerst in Oud Kampen", "Oud Kampen", "christmas", False, "16:00 – 21:00", "2026-12-19", "2026-12-20", "das-andere-holland.de"),
    ("Denekamp", "Kerst- & Knobelmarkt Denekamp", "Nicolaasplein, Denekamp", "christmas", False, "15:00 – 17:00", "2026-12-20", "2026-12-20", "das-andere-holland.de"),
    ("Weerselo", "Weerselose Kerstmarkt Tweede Kerstdag", "Weerselo", "christmas", True, "09:00 – 16:00", "2026-12-26", "2026-12-26", "uitzinnig.nl"),
    ("Slagharen", "Winter Slagharen", "Zwarte Dijk 37, Slagharen", "christmas", False, "10:00 – 18:00", "2026-12-12", "2027-01-03", "das-andere-holland.de"),
    # Gelderland
    ("Zutphen", "Kerstmarkt in de Laarstraat", "Laarstraat, Zutphen", "christmas", False, "11:00 – 17:00", "2026-12-20", "2026-12-20", "uitzinnig.nl"),
    ("Ermelo", "Kerstmarkt Ermelo", "Centrum, Ermelo", "christmas", False, "10:00 – 17:00", "2026-12-19", "2026-12-19", "das-andere-holland.de"),
    ("Rozendaal", "Wintermarkt Kasteel Rosendael", "Kasteel Rosendael, Rozendaal", "christmas", False, "11:00 – 17:00", "2026-12-19", "2026-12-20", "das-andere-holland.de"),
    ("Nijmegen", "Winterweken & Winterburg Nijmegen", "Centrum, Nijmegen", "christmas", False, "11:00 – 20:00", "2026-12-12", "2027-01-03", "das-andere-holland.de"),
    ("Heilig Landstichting", "Feest van Licht Museumpark Orientalis", "Profetenlaan 2, Heilig Landstichting", "christmas", False, "12:00 – 20:00", "2026-12-15", "2027-01-03", "das-andere-holland.de"),
    ("Zoelmond", "Winterfair Zoelmond by Light", "Zoelmond", "christmas", False, "16:00 – 21:00", "2026-12-19", "2026-12-19", "uitzinnig.nl"),
    ("Laren", "Kerstopenstelling Huis Verwolde", "Huis Verwolde, Laren", "christmas", True, "11:00 – 17:00", "2026-12-24", "2026-12-24", "uitzinnig.nl"),
    ("Arnhem", "Winter in het Nederlands Openluchtmuseum", "Hoeferlaan 4, Arnhem", "christmas", False, "10:00 – 18:00", "2026-12-05", "2027-01-10", "das-andere-holland.de"),
    # Drenthe, Groningen, Flevoland
    ("Havelte", "Dickens Brinkfestijn Havelte", "Brink, Havelte", "christmas", False, "13:30 – 18:30", "2026-12-19", "2026-12-19", "reischeck.nl"),
    ("Eext", "Kerstmarkt Eext", "Brink, Eext", "christmas", False, "11:00 – 18:00", "2026-12-19", "2026-12-20", "reischeck.nl"),
    ("Bourtange", "Kerstmarkt Vesting Bourtange", "Vesting Bourtange", "christmas", False, "11:00 – 21:00", "2026-12-19", "2026-12-20", "uitzinnig.nl"),
    ("Sappemeer", "Kerstmarkt Kunstruimte De Smederij", "Sappemeer", "christmas", True, "11:00 – 17:00", "2026-12-17", "2026-12-20", "uitzinnig.nl"),
    ("Luttelgeest", "WinterDroom in Pantropica", "Oosterringweg 34, Luttelgeest", "christmas", True, "09:30 – 21:30", "2026-12-01", "2027-01-03", "kerstmarkten.net"),
    ("Biddinghuizen", "Nederlands IJsbeelden Festival", "Strandgaperweg 20, Biddinghuizen", "christmas", True, "10:00 – 17:00", "2026-12-12", "2027-03-07", "kerstmarkten.net"),
    # Limburg & Noord-Brabant
    ("Maastricht", "Magisch Maastricht", "Vrijthof, Maastricht", "christmas", False, "10:00 – 22:00", "2026-11-27", "2026-12-27", "anwb.nl"),
    ("Geleen", "Out of the Bloom Kerstmarkt", "Geleen", "christmas", True, "12:00 – 18:00", "2026-12-19", "2026-12-19", "uitzinnig.nl"),
    ("Den Bosch", "De Brabantse Winter", "Brabanthallen, Den Bosch", "christmas", True, "11:00 – 21:00", "2026-12-18", "2027-01-03", "kerstmarkten.net"),
    ("Drunen", "Dickensfestijn Drunen", "Centrum, Drunen", "christmas", False, "11:00 – 18:00", "2026-12-19", "2026-12-20", "uitzinnig.nl"),
    ("Vught", "Kerstmarkt IJzeren Man Vught", "IJzeren Man, Vught", "christmas", False, "11:00 – 19:00", "2026-12-19", "2026-12-20", "uitzinnig.nl"),
    ("Den Hout", "Houtse Kerstmarkt", "Houtse Heuvel, Den Hout", "christmas", False, "13:00 – 18:00", "2026-12-20", "2026-12-20", "uitzinnig.nl"),
    ("Etten-Leur", "Het Grote Kerstweekend van Etten-Leur", "Centrum, Etten-Leur", "christmas", False, "11:00 – 20:00", "2026-12-18", "2026-12-20", "kerstmarkten.net"),
    ("Eindhoven", "Kerstmarkt & Kerstactiviteiten WoensXL", "Winkelcentrum Woensel, Eindhoven", "christmas", False, "11:00 – 18:00", "2026-12-19", "2026-12-24", "uitzinnig.nl"),
    ("Rosmalen", "Kerstmarkt & Verlichte Tractorrit Rosmalen", "Kruisstraat, Rosmalen", "christmas", False, "14:00 – 21:00", "2026-12-19", "2026-12-19", "kerstmarkten.net"),
    # Utrecht, Noord- & Zuid-Holland
    ("Zeist", "Kerstmarkt & Winter Wonderland Zeist", "Centrum, Zeist", "christmas", False, "11:00 – 18:00", "2026-12-20", "2026-12-20", "reischeck.nl"),
    ("Nieuwegein", "Kaarslicht in Vreeswijk", "Vreeswijk, Nieuwegein", "christmas", False, "16:00 – 21:00", "2026-12-16", "2026-12-16", "uitzinnig.nl"),
    ("Den Haag", "Royal Christmas Fair Den Haag", "Lange Voorhout, Den Haag", "christmas", False, "12:00 – 21:00", "2026-12-03", "2026-12-23", "anwb.nl"),
    ("Dordrecht", "Dordtse Decemberdagen", "Centrum, Dordrecht", "christmas", False, "11:00 – 21:00", "2026-12-16", "2027-01-03", "uitzinnig.nl"),
    ("Amsterdam", "Christmas Village Museumplein", "Museumplein", "christmas", False, "11:00 – 22:00", "2026-12-03", "2026-12-27", "iamsterdam.com"),
    ("Amsterdam", "Duurzame Kerstmarkt De Ceuvel", "De Ceuvel, Amsterdam-Noord", "christmas", False, "11:00 – 18:00", "2026-12-19", "2026-12-20", "bartsboekje.com"),
    ("Amsterdam", "Pure Markt Wintermarkt", "Park Frankendael, Amsterdam-Oost", "flohmarkt", False, "11:00 – 17:00", "2026-12-20", "2026-12-20", "iamsterdam.com"),
    ("Amsterdam", "KerstbraderIJ De VerbroederIJ", "De Kromhouthal, Amsterdam-Noord", "christmas", True, "14:00 – 19:00", "2026-12-20", "2026-12-20", "rodi.nl"),
    ("Amsterdam", "Funky Xmas Market / Sunday Market", "Westergasfabriek", "christmas", False, "10:00 – 17:00", "2026-12-20", "2026-12-20", "yourlittleblackbook.me"),
    ("Amsterdam", "Maker Market XL", "Centrale Markthal", "fair", True, "11:00 – 19:00", "2026-12-19", "2026-12-23", "iamsterdam.com"),
    ("Amsterdam", "Wintermarkt Leidseplein", "Leidseplein", "christmas", False, "11:00 – 22:00", "2026-11-13", "2027-01-03", "rodi.nl"),
    ("Naarden", "Kerstmarkt Naarden", "Ruijsdaelplein, Utrechtse Poort", "christmas", False, "13:00 – 19:00", "2026-12-19", "2026-12-19", "iamsterdam.com"),
    ("Purmerend", "Winters Purmerend", "Centrum", "christmas", False, "11:00 – 21:00", "2026-11-27", "2027-01-03", "rodi.nl"),
    ("Leiden", "Kerstmarkt Leiden", "Centrum", "christmas", False, "11:00 – 20:00", "2026-12-17", "2026-12-20", "yourlittleblackbook.me"),
    ("Rotterdam", "Rotterdamse Oogst Kerstmarkt", "Rotterdam", "christmas", False, "11:00 – 18:00", "2026-12-19", "2026-12-19", "yourlittleblackbook.me"),
]

# Источники по Бельгии (Фландрия, Валлония, Брюссель: барахолки, броканты, ярмарки и рождественские рынки)
BE_SOURCES = [
    # Барахолки и броканты (Фландрия + Брюссель + Валлония)
    ("be_market", "flohmarkt", "https://www.rommelmarkten.be/", ""),
    ("be_market", "flohmarkt", "https://www.rommelmarkten.be/antwerpen/", ""),
    ("be_market", "flohmarkt", "https://www.rommelmarkten.be/limburg/", ""),
    ("be_market", "flohmarkt", "https://www.rommelmarkten.be/oost-vlaanderen/", ""),
    ("be_market", "flohmarkt", "https://www.rommelmarkten.be/west-vlaanderen/", ""),
    ("be_market", "flohmarkt", "https://www.rommelmarkten.be/vlaams-brabant/", ""),
    ("be_market", "flohmarkt", "https://www.rommelmarkten.be/brussel/", "Brussel"),
    ("be_market", "flohmarkt", "https://www.rommelmarkt.be/", ""),
    ("be_market", "flohmarkt", "https://www.brocantes.be/", ""),
    ("be_market_strict", "flohmarkt", "https://www.quefaire.be/brocantes/", ""),
    # Сезонные, ремесленные и фермерские рынки Бельгии
    ("be_market", "christmas", "https://www.kerstmarkten.net/belgie/", ""),
    ("be_market_strict", "christmas", "https://www.quefaire.be/marches-de-noel/", ""),
    ("be_market_strict", "craft", "https://www.quefaire.be/marches-artisanaux/", ""),
    ("be_market_strict", "flohmarkt", "https://www.uitinvlaanderen.be/agenda/q/rommelmarkt", ""),
    ("be_market_strict", "christmas", "https://www.uitinvlaanderen.be/agenda/q/kerstmarkt", ""),
    ("be_market_strict", "farmers", "https://www.uitinvlaanderen.be/agenda/q/boerenmarkt", ""),
    ("be_market_strict", "craft", "https://www.uitinvlaanderen.be/agenda/q/ambachtenmarkt", ""),
]

# Источники по Люксембургу (столица, Эш-сюр-Альзетт и окрестности)
LU_SOURCES = [
    ("lu_market_strict", "fair", "https://www.vdl.lu/fr/visiter/loisirs-et-divertissement/fetes-foires-et-marches", "Luxembourg"),
    ("lu_market_strict", "farmers", "https://www.vdl.lu/fr/visiter/loisirs-et-divertissement/fetes-foires-et-marches/marches-de-la-ville", "Luxembourg"),
    ("lu_market", "christmas", "https://www.vdl.lu/fr/visiter/loisirs-et-divertissement/fetes-foires-et-marches/winterlights", "Luxembourg"),
    ("lu_market", "christmas", "https://www.kerstmarkten.net/luxemburg/", ""),
    ("lu_market_strict", "fair", "https://agenda.esch.lu/", "Esch-sur-Alzette"),
]

# Проверенные крупные сезонные ярмарки по Бельгии и Люксембургу (прошедшие даты отсекаются автоматически)
# Формат: (страна, город, название, площадка, категория, крытое, время, начало, конец, источник, url)
MANUAL_BE_LU_EVENTS = [
    # Бельгия
    ("BE", "Brussel", "Plaisirs d'Hiver / Winterpret Brussel", "Grand-Place & Place Sainte-Catherine, Brussel", "christmas", False, "12:00 – 22:00", "2026-11-27", "2027-01-03", "plaisirsdhiver.be", "https://www.plaisirsdhiver.be/"),
    ("BE", "Antwerpen", "Winter in Antwerpen", "Groenplaats & Grote Markt, Antwerpen", "christmas", False, "12:00 – 22:00", "2026-12-05", "2027-01-03", "visitantwerpen.be", "https://www.visitantwerpen.be/"),
    ("BE", "Gent", "Gentse Winterfeesten", "Sint-Baafsplein & Korenmarkt, Gent", "christmas", False, "12:00 – 22:00", "2026-12-10", "2027-01-03", "gentsewinterfeesten.be", "https://gentsewinterfeesten.be/"),
    ("BE", "Brugge", "Wintergloed Brugge", "Grote Markt & Simon Stevinplein, Brugge", "christmas", False, "11:00 – 22:00", "2026-11-20", "2027-01-03", "visitbruges.be", "https://www.visitbruges.be/"),
    ("BE", "Liège", "Village de Noël de Liège", "Place Saint-Lambert & Place du Marché, Liège", "christmas", False, "11:00 – 22:00", "2026-11-27", "2026-12-30", "villagedenoel.be", "https://www.villagedenoel.be/"),
    ("BE", "Hasselt", "Winterland Hasselt", "Kolonel Dusartplein, Hasselt", "christmas", False, "11:00 – 22:00", "2026-11-14", "2027-01-03", "winterland.be", "https://www.winterland.be/"),
    ("BE", "Leuven", "Leuvense Kerstmarkt", "Ladeuzeplein & Hooverplein, Leuven", "christmas", False, "11:00 – 22:00", "2026-12-09", "2026-12-20", "leuvensekerstmarkt.be", "https://www.leuvensekerstmarkt.be/"),
    ("BE", "Oostende", "Winter in het Park", "Leopoldpark, Oostende", "christmas", False, "11:00 – 22:00", "2026-11-27", "2027-01-03", "visitoostende.be", "https://www.visitoostende.be/"),
    ("BE", "Namur", "Marché de Noël de Namur", "Place d'Armes & Place de l'Ange, Namur", "christmas", False, "11:00 – 21:00", "2026-11-27", "2026-12-31", "namur.be", "https://www.namur.be/"),
    ("BE", "Durbuy", "Marché de Noël de Durbuy", "Parc Roi Baudouin, Durbuy", "christmas", False, "11:00 – 21:00", "2026-11-20", "2027-01-03", "durbuy.be", "https://www.durbuy.be/"),
    ("BE", "Mons", "Mons Cœur en Neige", "Grand-Place, Mons", "christmas", False, "11:00 – 21:00", "2026-12-05", "2027-01-03", "visitmons.be", "https://www.visitmons.be/"),
    ("BE", "Charleroi", "Village de Noël de Charleroi", "Place de la Digue, Charleroi", "christmas", False, "12:00 – 22:00", "2026-11-27", "2027-01-03", "charleroi.be", "https://www.charleroi.be/"),
    # Люксембург
    ("LU", "Luxembourg", "Lëtzebuerger Chrëschtmaart", "Place d'Armes, Luxembourg", "christmas", False, "11:00 – 21:00", "2026-11-20", "2027-01-03", "vdl.lu", "https://www.vdl.lu/fr/visiter/loisirs-et-divertissement/fetes-foires-et-marches/winterlights"),
    ("LU", "Luxembourg", "Wantermaart — Place de la Constitution", "Place de la Constitution, Luxembourg", "christmas", False, "11:00 – 21:00", "2026-11-20", "2027-01-03", "vdl.lu", "https://www.vdl.lu/fr/visiter/loisirs-et-divertissement/fetes-foires-et-marches/winterlights"),
    ("LU", "Luxembourg", "Niklosmaart — Place de Paris", "Place de Paris, Luxembourg", "christmas", False, "11:00 – 21:00", "2026-11-20", "2027-01-03", "vdl.lu", "https://www.vdl.lu/fr/visiter/loisirs-et-divertissement/fetes-foires-et-marches/winterlights"),
    ("LU", "Esch-sur-Alzette", "Escher Chrëschtmaart", "Place de l'Hôtel de Ville, Esch-sur-Alzette", "christmas", False, "12:00 – 20:00", "2026-11-20", "2026-12-22", "esch.lu", "https://agenda.esch.lu/"),
    ("LU", "Differdange", "Marché de Noël de Differdange", "Place du Marché, Differdange", "christmas", False, "12:00 – 20:00", "2026-12-04", "2026-12-20", "differdange.lu", "https://differdange.lu/"),
]


# Официальные городские афиши (Veranstaltungskalender) вокруг Зендена, Косфельда, Дюльмена и Мюнстерланда
MUNICIPAL_SOURCES = [
    ("Coesfeld", "48653", [
        "https://www.coesfeld.de/veranstaltungen",
        "https://www.coesfeld.de/veranstaltungen/wiederkehrend",
    ]),
    ("Senden", "48308", [
        "https://www.senden-westfalen.de/veranstaltungskalender",
        "https://www.senden-westfalen.de/veranstaltungen",
    ]),
    ("Dülmen", "48249", [
        "https://www.duelmen.de/veranstaltungen",
    ]),
    ("Lüdinghausen", "59348", [
        "https://www.luedinghausen.de/veranstaltungen",
    ]),
    ("Nottuln", "48301", [
        "https://www.nottuln.de/kultur-freizeit/veranstaltungskalender",
    ]),
    ("Billerbeck", "48727", [
        "https://www.billerbeck.de/veranstaltungen",
    ]),
    ("Havixbeck", "48329", [
        "https://www.havixbeck.de/veranstaltungen",
    ]),
    ("Haltern am See", "45721", [
        "https://www.haltern-am-see.de/veranstaltungen",
    ]),
    ("Münster", "48143", [
        "https://www.stadt-muenster.de/tourismus/veranstaltungen",
    ]),
    ("Warendorf", "48231", [
        "https://www.warendorf.de/veranstaltungen",
    ]),
    ("Ascheberg", "59387", [
        "https://www.ascheberg.de/veranstaltungen",
    ]),
    ("Nordkirchen", "59394", [
        "https://www.nordkirchen.de/veranstaltungen",
    ]),
    ("Olfen", "59399", [
        "https://www.olfen.de/veranstaltungen",
    ]),
    ("Selm", "59379", [
        "https://www.selm.de/veranstaltungen",
    ]),
    ("Sendenhorst", "48324", [
        "https://www.sendenhorst.de/veranstaltungen",
    ]),
    ("Telgte", "48291", [
        "https://www.telgte.de/tourismus-kultur/veranstaltungen/",
    ]),
    ("Everswinkel", "48351", [
        "https://www.everswinkel.de/veranstaltungen",
    ]),
    ("Drensteinfurt", "48317", [
        "https://www.drensteinfurt.de/freizeit-tourismus/veranstaltungskalender/",
    ]),
    ("Datteln", "45711", [
        "https://www.datteln.de/eventkalender/kalender",
    ]),
    ("Greven", "48268", [
        "https://www.greven.net/veranstaltungen",
    ]),
    ("Castrop-Rauxel", "44575", [
        "https://www.castrop-rauxel.de/veranstaltungskalender",
    ]),
    ("Dorsten", "46282", [
        "https://www.dorsten.de/veranstaltungen",
    ]),
]

KNOWN_DOMAINS = {
    "braunsmaerkte.de", "betep.de", "krencky24.de", "marktcom.de",
    "meine-flohmarkt-termine.de", "meine-kinderflohmarkt-termine.de", "meine-kunsthandwerker-termine.de", "meine-kunsthandwerkertermine.de",
    "weihnachtsmarkt-deutschland.de", "christkindlmaerkte.com",
    "coesfeld.de", "senden-westfalen.de", "duelmen.de", "duelmen-marketing.de", "luedinghausen.de",
    "nottuln.de", "billerbeck.de", "havixbeck.de", "haltern-am-see.de",
    "stadt-muenster.de", "warendorf.de",
    "ascheberg.de", "nordkirchen.de", "olfen.de", "selm.de",
    "sendenhorst.de", "telgte.de", "everswinkel.de", "drensteinfurt.de",
    "datteln.de", "greven.net", "greven-marketing.de", "castrop-rauxel.de", "dorsten.de",
    "muensterland.com", "nrw-tourismus.de", "alle-weihnachtsmaerkte.de", "regiofreizeit.de", "datteln-erleben.de",
    "berlin.de", "visitberlin.de",
    "meukisleuk.nl", "vlooienmarktenkalender.nl", "rommelmarkten.nl",
    "dagjeweg.nl", "kerstmarkten.net",
    "kerststadvalkenburg.nl", "visitzuidlimburg.nl", "snuffelmarkt.nl",
    "donevents.nl", "org-buro-vitalis.nl", "animo-vlooienmarkten.nl",
    "bb-evenementen.nl", "mikado-markten.nl",
    "uitzinnig.nl", "kraam-huren.nl", "zwartemarkten.nl", "das-andere-holland.de",
    "najaarsmarkten.nl", "kunstmarkten.nl", "boekenmarkten.nl", "antiekmarkten.nl", "kofferbakmarkten.nl",
    "rommelmarkten.be", "rommelmarkt.be", "brocantes.be", "brocabrac.fr", "quefaire.be", "uitinvlaanderen.be",
    "plaisirsdhiver.be", "visitantwerpen.be", "gentsewinterfeesten.be", "visitbruges.be", "villagedenoel.be",
    "winterland.be", "leuvensekerstmarkt.be", "visitoostende.be", "namur.be", "durbuy.be", "visitmons.be", "charleroi.be",
    "vdl.lu", "visitluxembourg.com", "esch.lu", "differdange.lu",
    "facebook.com", "instagram.com", "youtube.com", "youtu.be", "wikipedia.org",
    "amazon.de", "amazon.nl", "amazon.com", "ebay.de", "kleinanzeigen.de",
    "google.com", "google.de", "google.nl", "goo.gl", "maps.app.goo.gl",
    "bing.com", "duckduckgo.com", "pinterest.de", "pinterest.com",
    "apple.com", "apps.apple.com", "play.google.com",
    "twitter.com", "x.com", "tiktok.com", "linkedin.com", "whatsapp.com", "t.me", "vimeo.com",
    "openstreetmap.org", "booking.com", "airbnb.com", "tripadvisor.de", "tripadvisor.nl", "tripadvisor.com",
    "eventim.de", "ticketmaster.de", "ticketmaster.nl", "paypal.com", "paypal.me",
    "wordpress.org", "wordpress.com", "cookiebot.com", "onetrust.com", "usercentrics.eu",
    "cloudflare.com", "w3.org", "creativecommons.org", "trustpilot.com",
    "doubleclick.net", "googleadservices.com", "googlesyndication.com",
    "komoot.de", "komoot.com", "fruehstueckstreff.de", "marktundkunst.com",
}

DISCOVERY_QUERIES = [
    ("de-de", "DE", "Flohmarkt Trödelmarkt Termine 48308 Senden Münsterland"),
    ("de-de", "DE", "Trödelmarkt Termine Dülmen Coesfeld Lüdinghausen aktuell"),
    ("de-de", "DE", "Weihnachtsmarkt Termine NRW Münsterland Ruhrgebiet"),
    ("nl-nl", "NL", "rommelmarkt vlooienmarkt agenda Limburg Valkenburg Maastricht"),
    ("nl-nl", "NL", "kerstmarkt kerststad Valkenburg Maastricht agenda"),
    ("nl-nl", "NL", "rommelmarkt vlooienmarkt Enschede Gelderland agenda"),
    ("nl-nl", "NL", "kerstmarkt Valkenburg Maastricht Heerlen Roermond Venlo 2026"),
    ("de-de", "DE", "Weihnachtsmarkt Koblenz Limburg Trier Marburg Eifel 2026"),
]

# База координат городов и районов НРВ (250+ населённых пунктов)
CITY_COORDS = {
    # Münsterland & Kreis Coesfeld / Warendorf / Steinfurt / Borken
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
    "rooxel": (51.9547, 7.5342),
    "gievenbeck": (51.9639, 7.5750),
    "wolbeck": (51.9175, 7.7214),
    "dülmen": (51.8308, 7.2793),
    "duelmen": (51.8308, 7.2793),
    "buldern": (51.8594, 7.3756),
    "rorup": (51.8847, 7.2264),
    "merfeld": (51.8350, 7.1850),
    "hiddingsel": (51.8117, 7.3550),
    "coesfeld": (51.9453, 7.1674),
    "goxel": (51.9255, 7.1360),
    "lette": (51.8944, 7.1750),
    "billerbeck": (51.9792, 7.2950),
    "rosendahl": (52.0117, 7.2025),
    "osterwick": (52.0200, 7.2100),
    "darfeld": (52.0167, 7.2667),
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
    "wadersloh": (51.7392, 8.2511),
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
    "westerkappeln": (52.3156, 7.8806),
    "lotte": (52.2764, 7.9169),
    "mettingen": (52.3167, 7.7833),
    "recke": (52.3703, 7.7186),
    "hopsten": (52.3806, 7.6014),
    "lienen": (52.1456, 7.9736),
    "borken": (51.8437, 6.8581),
    "bocholt": (51.8388, 6.6153),
    "reken": (51.8322, 7.0439),
    "velen": (51.8944, 6.9894),
    "heiden": (51.8256, 6.9331),
    "raesfeld": (51.7717, 6.8383),
    "rhede": (51.8361, 6.7014),
    "isselbrug": (51.8375, 6.4792),
    "isselburg": (51.8375, 6.4792),
    "südlohn": (51.9436, 6.8658),

    # Ruhrgebiet & Kreis Recklinghausen / Unna / Wesel
    "haltern am see": (51.7429, 7.1892),
    "haltern": (51.7429, 7.1892),
    "hamm": (51.6739, 7.8160),
    "werne": (51.6626, 7.6352),
    "lünen": (51.6167, 7.5286),
    "bergkamen": (51.6224, 7.6355),
    "kamen": (51.5917, 7.6653),
    "unna": (51.5349, 7.6889),
    "bönen": (51.5983, 7.7586),
    "holzwickede": (51.5019, 7.6194),
    "fröndenberg": (51.4767, 7.7656),
    "recklinghausen": (51.6141, 7.1979),
    "herten": (51.5944, 7.1394),
    "marl": (51.6562, 7.0904),
    "dorsten": (51.6601, 6.9647),
    "oer-erkenschwick": (51.6422, 7.2512),
    "datteln": (51.6540, 7.3417),
    "waltrop": (51.6225, 7.3972),
    "castrop-rauxel": (51.5472, 7.3114),
    "herne": (51.5369, 7.2009),
    "wanne-eickel": (51.5317, 7.1631),
    "bochum": (51.4818, 7.2162),
    "wattenscheid": (51.4811, 7.1333),
    "dortmund": (51.5136, 7.4653),
    "witten": (51.4439, 7.3532),
    "hattingen": (51.3992, 7.1856),
    "sprockhövel": (51.3683, 7.2494),
    "essen": (51.4556, 7.0116),
    "gelsenkirchen": (51.5177, 7.0857),
    "buer": (51.5794, 7.0539),
    "bottrop": (51.5247, 6.9286),
    "kirchhellen": (51.6033, 6.9219),
    "gladbeck": (51.5713, 6.9827),
    "oberhausen": (51.4963, 6.8638),
    "mülheim an der ruhr": (51.4275, 6.8825),
    "mülheim": (51.4275, 6.8825),
    "duisburg": (51.4344, 6.7623),
    "dinslaken": (51.5647, 6.7336),
    "voerde": (51.5989, 6.6869),
    "wesel": (51.6586, 6.6178),
    "hamminkeln": (51.7322, 6.5919),
    "schermbeck": (51.6947, 6.8769),
    "hünxe": (51.6422, 6.7675),
    "moers": (51.4516, 6.6263),
    "kamp-lintfort": (51.5000, 6.5333),
    "rheinberg": (51.5467, 6.6006),
    "neukirchen-vluyn": (51.4436, 6.5578),
    "xanten": (51.6611, 6.4539),
    "alpen": (51.5758, 6.5122),
    "sonsbeck": (51.6108, 6.3764),

    # Niederrhein & Rheinland
    "düsseldorf": (51.2277, 6.7735),
    "ratingen": (51.2964, 6.8494),
    "hilden": (51.1683, 6.9353),
    "langenfeld": (51.1086, 6.9489),
    "monheim am rhein": (51.0928, 6.8886),
    "monheim": (51.0928, 6.8886),
    "erkrath": (51.2239, 6.9147),
    "mettmann": (51.2503, 6.9767),
    "velbert": (51.3397, 7.0419),
    "heiligenhaus": (51.3267, 6.9711),
    "wülfrath": (51.2817, 7.0358),
    "haan": (51.1931, 7.0131),
    "neuss": (51.2042, 6.6879),
    "dormagen": (51.0964, 6.8403),
    "grevenbroich": (51.0883, 6.5875),
    "kaarst": (51.2278, 6.6272),
    "meerbusch": (51.2667, 6.6667),
    "korschenbroich": (51.1833, 6.5167),
    "jüchen": (51.1000, 6.5000),
    "rommerskirchen": (51.0333, 6.6833),
    "mönchengladbach": (51.1805, 6.4428),
    "krefeld": (51.3388, 6.5853),
    "viersen": (51.2556, 6.3919),
    "willich": (51.2631, 6.5492),
    "kempen": (51.3658, 6.4194),
    "nettetal": (51.3167, 6.2833),
    "tönisvorst": (51.3208, 6.4931),
    "kleve": (51.7894, 6.1381),
    "emmerich am rhein": (51.8353, 6.2453),
    "emmerich": (51.8353, 6.2453),
    "rees": (51.7586, 6.3983),
    "goch": (51.6839, 6.1619),
    "kevelaer": (51.5833, 6.2500),
    "geldern": (51.5197, 6.3325),
    "straelen": (51.4453, 6.2656),
    "kalkar": (51.7389, 6.2928),
    "wuppertal": (51.2562, 7.1508),
    "solingen": (51.1652, 7.0671),
    "remscheid": (51.1787, 7.1897),
    "köln": (50.9375, 6.9603),
    "koeln": (50.9375, 6.9603),
    "leverkusen": (51.0459, 7.0192),
    "bergisch gladbach": (50.9916, 7.1368),
    "rösrath": (50.8969, 7.1828),
    "overath": (50.9325, 7.2842),
    "kürten": (51.0500, 7.2667),
    "odenthal": (51.0333, 7.1167),
    "burscheid": (51.0833, 7.1167),
    "leichlingen": (51.1083, 7.0167),
    "wermelskirchen": (51.1392, 7.2219),
    "hückeswagen": (51.1489, 7.3408),
    "radevormwald": (51.2028, 7.3583),
    "gummersbach": (51.0261, 7.5653),
    "wiehl": (50.9456, 7.5439),
    "waldbröl": (50.8789, 7.6156),
    "wipperfürth": (51.1167, 7.4000),
    "engelskirchen": (50.9889, 7.4069),
    "brühl": (50.8286, 6.9039),
    "hürth": (50.8775, 6.8761),
    "frechen": (50.9103, 6.8111),
    "pulheim": (51.0000, 6.8000),
    "bergheim": (50.9553, 6.6394),
    "kerpen": (50.8719, 6.6961),
    "erftstadt": (50.8167, 6.7667),
    "wesseling": (50.8208, 6.9786),
    "bedburg": (51.0000, 6.5667),
    "elsdorf": (50.9333, 6.5667),
    "bonn": (50.7374, 7.0982),
    "siegburg": (50.7994, 7.2044),
    "troisdorf": (50.8161, 7.1556),
    "sankt augustin": (50.7700, 7.1867),
    "hennef": (50.7756, 7.2842),
    "königswinter": (50.6744, 7.1914),
    "bad honnef": (50.6450, 7.2269),
    "bornheim": (50.7592, 6.9917),
    "alfter": (50.7356, 7.0094),
    "rheinbach": (50.6256, 6.9489),
    "meckenheim": (50.6231, 7.0247),
    "swisttal": (50.7083, 6.9333),
    "lohmar": (50.8414, 7.2161),
    "niederkassel": (50.8167, 7.0333),
    "euskirchen": (50.6614, 6.7872),
    "bad münstereifel": (50.5539, 6.7633),
    "mechernich": (50.5931, 6.6522),
    "zülpich": (50.6919, 6.6514),
    "weilerswist": (50.7583, 6.8333),
    "aachen": (50.7753, 6.0839),
    "düren": (50.8022, 6.4828),
    "langerwehe": (50.8167, 6.3583),
    "merode": (50.7988, 6.3644),
    "jülich": (50.9222, 6.3583),
    "eschweiler": (50.8186, 6.2628),
    "stolberg": (50.7667, 6.2333),
    "alsdorf": (50.8753, 6.1619),
    "würselen": (50.8247, 6.1275),
    "herzogenrath": (50.8694, 6.0964),
    "baesweiler": (50.9056, 6.1833),
    "heinsberg": (51.0631, 6.0964),
    "erkelenz": (51.0800, 6.3156),
    "hückelhoven": (51.0608, 6.2197),
    "geilenkirchen": (50.9653, 6.1194),
    "wegberg": (51.1422, 6.2789),
    "monschau": (50.5553, 6.2414),
    "simmerath": (50.6000, 6.3000),

    # Sauerland, Siegerland & Märkischer Kreis
    "hagen": (51.3671, 7.4633),
    "schwerte": (51.4444, 7.5653),
    "wetter": (51.3883, 7.3961),
    "herdecke": (51.4000, 7.4333),
    "gevelsberg": (51.3256, 7.3389),
    "ennepetal": (51.3000, 7.3500),
    "schwelm": (51.2867, 7.2972),
    "iserlohn": (51.3755, 7.6947),
    "menden": (51.4381, 7.7958),
    "hemer": (51.3833, 7.7667),
    "lüdenscheid": (51.2197, 7.6275),
    "altena": (51.3000, 7.6667),
    "plettenberg": (51.2167, 7.8833),
    "werdohl": (51.2583, 7.7611),
    "halver": (51.1833, 7.5000),
    "kierspe": (51.1333, 7.5833),
    "meinerzhagen": (51.1072, 7.6439),
    "balve": (51.3333, 7.8667),
    "neuenrade": (51.2833, 7.7833),
    "werl": (51.5536, 7.9128),
    "wickede": (51.4956, 7.8658),
    "ense": (51.4667, 7.9667),
    "soest": (51.5711, 8.1082),
    "lippstadt": (51.6766, 8.3463),
    "geseke": (51.6389, 8.5083),
    "erwitte": (51.6167, 8.3333),
    "warstein": (51.4439, 8.3522),
    "rüthen": (51.4928, 8.4350),
    "bad sassendorf": (51.5833, 8.1667),
    "möhnesee": (51.4833, 8.1333),
    "arnsberg": (51.3967, 8.0644),
    "neheim": (51.4547, 7.9625),
    "sundern": (51.3267, 8.0056),
    "meschede": (51.3503, 8.2836),
    "brilon": (51.3964, 8.5681),
    "winterberg": (51.1950, 8.5300),
    "schmallenberg": (51.1475, 8.2856),
    "olsberg": (51.3556, 8.4861),
    "marsberg": (51.4569, 8.8519),
    "siegen": (50.8838, 8.0209),
    "kreuztal": (50.9608, 7.9917),
    "netphen": (50.9153, 8.1014),
    "freudenberg": (50.8981, 7.8744),
    "hilchenbach": (50.9967, 8.1089),
    "wilnsdorf": (50.8222, 8.0972),
    "neunkirchen (siegerland)": (50.7931, 7.9972),
    "burbach": (50.7444, 8.0861),
    "bad berleburg": (51.0494, 8.3958),
    "bad laasphe": (50.9289, 8.4119),
    "olpe": (51.0294, 7.8489),
    "attendorn": (51.1272, 7.9036),
    "lennestadt": (51.1239, 8.0681),
    "finnentrop": (51.1744, 7.9739),
    "wenden": (50.9667, 7.8667),
    "drolshagen": (51.0250, 7.7750),

    # Ostwestfalen-Lippe (32, 33)
    "bielefeld": (52.0302, 8.5325),
    "gütersloh": (51.9032, 8.3858),
    "rheda-wiedenbrück": (51.8417, 8.3000),
    "rietberg": (51.8017, 8.4319),
    "verl": (51.8833, 8.5167),
    "schloß holte-stukenbrock": (51.9000, 8.6167),
    "harsewinkel": (51.9619, 8.2333),
    "versmold": (52.0419, 8.1519),
    "halle (westf.)": (52.0603, 8.3600),
    "halle": (52.0603, 8.3600),
    "steinhagen": (52.0056, 8.4167),
    "werther": (52.0750, 8.4167),
    "borgholzhausen": (52.1000, 8.3000),
    "herford": (52.1144, 8.6733),
    "bünde": (52.1986, 8.5911),
    "löhne": (52.2000, 8.7000),
    "enger": (52.1389, 8.5667),
    "spenge": (52.1417, 8.4833),
    "vlotho": (52.1667, 8.8583),
    "hiddenhausen": (52.1667, 8.6167),
    "kirchlengern": (52.2000, 8.6333),
    "minden": (52.2895, 8.9145),
    "bad oeynhausen": (52.2039, 8.7969),
    "porta westfalica": (52.2417, 8.9250),
    "lübbecke": (52.3083, 8.6222),
    "espelkamp": (52.3772, 8.6328),
    "petershagen": (52.3833, 8.9667),
    "rahden": (52.4333, 8.6167),
    "detmold": (51.9385, 8.8732),
    "bad salzuflen": (52.0875, 8.7506),
    "lemgo": (52.0278, 8.9000),
    "lage": (51.9917, 8.7917),
    "horn-bad meinberg": (51.8917, 8.9417),
    "blomberg": (51.9431, 9.0903),
    "oerlinghausen": (51.9667, 8.6667),
    "leopoldshöhe": (52.0167, 8.7000),
    "paderborn": (51.7189, 8.7575),
    "delbrück": (51.7667, 8.5667),
    "salzkotten": (51.6714, 8.6042),
    "büren": (51.5536, 8.5586),
    "bad lippspringe": (51.7833, 8.8167),
    "hövelhof": (51.8222, 8.6556),
    "höxter": (51.7747, 9.3811),
    "warburg": (51.4886, 9.1464),
    "bad driburg": (51.7333, 9.0167),
    "brakel": (51.7167, 9.1833),
    "steinheim": (51.8667, 9.0833),
    "osnabrück": (52.2799, 8.0472),
    # Пограничные города вокруг круга (Нижняя Саксония, Гессен, Рейнланд-Пфальц)
    "nordhorn": (52.4356, 7.0706),
    "lingen": (52.5233, 7.3183),
    "meppen": (52.6889, 7.2917),
    "cloppenburg": (53.0000, 8.0417),
    "vechta": (52.7289, 8.2869),
    "diepholz": (52.6083, 8.3714),
    "melle": (52.2036, 8.3364),
    "bad essen": (52.1667, 8.3500),
    "hameln": (52.1031, 9.3586),
    "holzminden": (51.8294, 9.4508),
    "korbach": (51.2733, 8.8733),
    "willingen": (51.2942, 8.6083),
    "frankfurt": (50.1109, 8.6821),
    "wiesbaden": (50.0826, 8.2400),
    "mainz": (49.9929, 8.2473),
    "koblenz": (50.3569, 7.5890),
    "limburg an der lahn": (50.3828, 8.0650),
    "montabaur": (50.4375, 7.8264),
    "neuwied": (50.4286, 7.4614),
    "andernach": (50.4397, 7.4017),
    "bad neuenahr-ahrweiler": (50.5436, 7.1158),
    "mayen": (50.3281, 7.2236),
    "daun": (50.1956, 6.8322),
    "bitburg": (49.9742, 6.5269),
    "prüm": (50.2075, 6.4244),

    # Вся Германия: Берлин, Бранденбург, Саксония, Саксония-Анхальт, Тюрингия (01–19, 39, 98–99)
    "berlin": (52.5200, 13.4050),
    "potsdam": (52.3906, 13.0645),
    "cottbus": (51.7563, 14.3329),
    "brandenburg an der havel": (52.4125, 12.5316),
    "frankfurt (oder)": (52.3471, 14.5506),
    "oranienburg": (52.7544, 13.2369),
    "falkensee": (52.5583, 13.0919),
    "bernau bei berlin": (52.6797, 13.5872),
    "eberswalde": (52.8331, 13.8228),
    "neuruppin": (52.9222, 12.8003),
    "königs wusterhausen": (52.2994, 13.6250),
    "werder (havel)": (52.3781, 12.9350),
    "werder": (52.3781, 12.9350),
    "teltow": (52.4025, 13.2636),
    "kleinmachnow": (52.4036, 13.2208),
    "stahnsdorf": (52.3886, 13.2144),
    "ludwigsfelde": (52.3017, 13.2606),
    "luckenwalde": (52.0889, 13.1711),
    "beelitz": (52.2333, 12.9764),
    "strausberg": (52.5808, 13.8814),
    "fürstenwalde": (52.3578, 14.0636),
    "bad saarow": (52.2925, 14.0636),
    "erkner": (52.4239, 13.7506),
    "hennigsdorf": (52.6378, 13.2036),
    "hohen neuendorf": (52.6733, 13.2819),
    "velten": (52.6889, 13.1806),
    "nauen": (52.6056, 12.8764),
    "rathenow": (52.6053, 12.3361),
    "wandlitz": (52.7539, 13.4556),
    "schwedt": (53.0631, 14.2831),
    "prenzlau": (53.3144, 13.8633),
    "templin": (53.1206, 13.5019),
    "angermünde": (53.0189, 13.9989),
    "senftenberg": (51.5244, 14.0067),
    "lübben": (51.9411, 13.8964),
    "lübbenau": (51.8686, 13.9686),
    "zossen": (52.2167, 13.4489),
    "wildau": (52.3239, 13.6339),
    "zeuthen": (52.3497, 13.6317),
    "schönefeld": (52.3883, 13.5044),
    "rüdersdorf": (52.4731, 13.7881),
    "altlandsberg": (52.5644, 13.7267),
    "löwenberger land": (52.8936, 13.1517),
    "liebenberg": (52.8949, 13.2574),
    "kyritz": (52.9433, 12.3983),
    "perleberg": (53.0764, 11.8628),
    "zeitz": (51.0478, 12.1383),
    "alsfeld": (50.7511, 9.2711),
    "obernburg": (49.8403, 9.1464),
    "wehr": (47.6286, 7.9036),
    "dresden": (51.0504, 13.7373),
    "leipzig": (51.3397, 12.3731),
    "chemnitz": (50.8278, 12.9214),
    "zwickau": (50.7189, 12.4922),
    "plauen": (50.4950, 12.1383),
    "görlitz": (51.1528, 14.9872),
    "bautzen": (51.1814, 14.4239),
    "freiberg": (50.9119, 13.3428),
    "meißen": (51.1636, 13.4775),
    "pirna": (50.9617, 13.9403),
    "riesa": (51.3081, 13.2939),
    "hoyerswerda": (51.4331, 14.2486),
    "magdeburg": (52.1205, 11.6276),
    "halle (saale)": (51.4828, 11.9697),
    "dessau-roßlau": (51.8386, 12.2456),
    "dessau": (51.8386, 12.2456),
    "stendal": (52.6050, 11.8586),
    "wernigerode": (51.8350, 10.7853),
    "halberstadt": (51.8958, 11.0467),
    "quedlinburg": (51.7894, 11.1422),
    "wittenberg": (51.8661, 12.6497),
    "naumburg": (51.1522, 11.8097),
    "weißenfels": (51.2011, 11.9669),
    "erfurt": (50.9848, 11.0299),
    "jena": (50.9271, 11.5892),
    "gera": (50.8772, 12.0825),
    "weimar": (50.9795, 11.3235),
    "gotha": (50.9489, 10.7019),
    "eisenach": (50.9747, 10.3244),
    "suhl": (50.6106, 10.6939),
    "nordhausen": (51.5050, 10.7911),
    "altenburg": (50.9850, 12.4333),
    "rostock": (54.0924, 12.0991),
    "schwerin": (53.6355, 11.4012),
    "neubrandenburg": (53.5569, 13.2611),
    "stralsund": (54.3091, 13.0818),
    "greifswald": (54.0865, 13.3923),
    "wismar": (53.8925, 11.4650),
    "güstrow": (53.7939, 12.1764),

    # Гамбург, Шлезвиг-Гольштейн, Бремен, Нижняя Саксония (20–31, 37–38)
    "hamburg": (53.5511, 9.9937),
    "kiel": (54.3233, 10.1228),
    "lübeck": (53.8655, 10.6866),
    "flensburg": (54.7937, 9.4469),
    "neumünster": (54.0714, 9.9844),
    "norderstedt": (53.7064, 10.0014),
    "elmshorn": (53.7544, 9.6536),
    "pinneberg": (53.6594, 9.8008),
    "itzehoe": (53.9247, 9.5164),
    "rendsburg": (54.3044, 9.6644),
    "husum": (54.4778, 9.0522),
    "schleswig": (54.5150, 9.5697),
    "bad oldesloe": (53.8117, 10.3742),
    "bremen": (53.0793, 8.8017),
    "bremerhaven": (53.5396, 8.5809),
    "hannover": (52.3759, 9.7320),
    "braunschweig": (52.2689, 10.5268),
    "oldenburg": (53.1435, 8.2146),
    "wolfsburg": (52.4227, 10.7865),
    "göttingen": (51.5413, 9.9158),
    "hildesheim": (52.1508, 9.9511),
    "salzgitter": (52.1504, 10.3593),
    "wilhelmshaven": (53.5299, 8.1125),
    "delmenhorst": (53.0506, 8.6317),
    "lüneburg": (53.2464, 10.4115),
    "celle": (52.6241, 10.0805),
    "garbsen": (52.4183, 9.5981),
    "langenhagen": (52.4394, 9.7400),
    "emden": (53.3675, 7.2061),
    "cuxhaven": (53.8593, 8.6879),
    "stade": (53.6008, 9.4764),
    "buxtehude": (53.4769, 9.7011),
    "aurich": (53.4711, 7.4836),
    "leer": (53.2308, 7.4533),
    "peine": (52.3208, 10.2336),
    "gifhorn": (52.4886, 10.5464),
    "wolfenbüttel": (52.1622, 10.5369),
    "goslar": (51.9060, 10.4292),
    "nienburg": (52.6406, 9.2072),
    "jever": (53.5736, 7.9014),
    "norden": (53.5964, 7.2056),
    "norddeich": (53.6194, 7.1594),
    "wittmund": (53.5781, 7.7819),
    "esens": (53.6472, 7.6119),
    "papenburg": (53.0772, 7.3922),
    "westerstede": (53.2558, 7.9261),
    "bad zwischenahn": (53.1844, 8.0067),
    "carolinensiel": (53.6914, 7.8014),
    "greetsiel": (53.5017, 7.0956),
    "verden": (52.9231, 9.2356),
    "uelzen": (52.9647, 10.5656),
    "soltau": (52.9875, 9.8406),
    "northeim": (51.7067, 10.0014),
    "einbeck": (51.8167, 9.8667),
    "osterode": (51.7286, 10.2519),
    "helmstedt": (52.2281, 11.0106),
    "bad pyrmont": (51.9861, 9.2614),
    "rinteln": (52.1869, 9.0794),
    "stadthagen": (52.3247, 9.2069),
    "bückeburg": (52.2608, 9.0489),
    "wunstorf": (52.4264, 9.4258),
    "worpswede": (53.2211, 8.9286),
    "wildeshausen": (52.8981, 8.4317),
    "sulingen": (52.6819, 8.8031),
    "lohne": (52.6656, 8.2389),
    "duderstadt": (51.5125, 10.2597),
    "uslar": (51.6594, 9.6353),

    # Гессен, Рейнланд-Пфальц, Саар (34–36, 54–56, 60–67)
    "frankfurt am main": (50.1109, 8.6821),
    "kassel": (51.3127, 9.4797),
    "darmstadt": (49.8728, 8.6512),
    "offenbach am main": (50.0956, 8.7761),
    "offenbach": (50.0956, 8.7761),
    "hanau": (50.1264, 8.9283),
    "gießen": (50.5841, 8.6784),
    "marburg": (50.8022, 8.7668),
    "fulda": (50.5558, 9.6808),
    "rüsselsheim": (49.9950, 8.4119),
    "bad homburg": (50.2268, 8.6182),
    "oberursel": (50.2028, 8.5769),
    "wetzlar": (50.5556, 8.5017),
    "rodgau": (50.0253, 8.8842),
    "dreieich": (50.0189, 8.6961),
    "bad hersfeld": (50.8683, 9.7067),
    "trier": (49.7499, 6.6371),
    "ludwigshafen": (49.4774, 8.4452),
    "kaiserslautern": (49.4401, 7.7491),
    "worms": (49.6341, 8.3507),
    "speyer": (49.3173, 8.4412),
    "neustadt an der weinstraße": (49.3501, 8.1361),
    "landau in der pfalz": (49.1989, 8.1186),
    "bad kreuznach": (49.8414, 7.8672),
    "bad münster am stein-ebernburg": (49.8114, 7.8439),
    "bad münster am stein": (49.8114, 7.8439),
    "bad muenster am stein": (49.8114, 7.8439),
    "bad münster": (49.8114, 7.8439),
    "bad muenster": (49.8114, 7.8439),
    "frankenthal": (49.5333, 8.3536),
    "pirmasens": (49.2000, 7.6056),
    "zweibrücken": (49.2494, 7.3608),
    "idar-oberstein": (49.7089, 7.3186),
    "bingen am rhein": (49.9669, 7.8950),
    "alzey": (49.7478, 8.1161),
    "saarbrücken": (49.2402, 6.9969),
    "neunkirchen (saar)": (49.3447, 7.1797),
    "homburg": (49.3208, 7.3386),
    "völklingen": (49.2508, 6.8572),
    "sankt ingbert": (49.2775, 7.1144),
    "saarlouis": (49.3133, 6.7522),
    "merzig": (49.4425, 6.6386),

    # Баден-Вюртемберг (68–79, 88–89)
    "stuttgart": (48.7758, 9.1829),
    "mannheim": (49.4875, 8.4660),
    "karlsruhe": (49.0069, 8.4037),
    "freiburg im breisgau": (47.9990, 7.8421),
    "freiburg": (47.9990, 7.8421),
    "heidelberg": (49.3988, 8.6724),
    "heilbronn": (49.1427, 9.2109),
    "ulm": (48.4011, 9.9876),
    "pforzheim": (48.8922, 8.6946),
    "reutlingen": (48.4914, 9.2043),
    "esslingen am neckar": (48.7428, 9.3071),
    "esslingen": (48.7428, 9.3071),
    "ludwigsburg": (48.8973, 9.1916),
    "tübingen": (48.5216, 9.0576),
    "konstanz": (47.6779, 9.1732),
    "villingen-schwenningen": (48.0622, 8.4939),
    "aalen": (48.8378, 10.0933),
    "sindelfingen": (48.7133, 9.0028),
    "böblingen": (48.6856, 9.0153),
    "offenburg": (48.4735, 7.9447),
    "baden-baden": (48.7606, 8.2398),
    "rastatt": (48.8572, 8.2031),
    "bruchsal": (49.1244, 8.5981),
    "göppingen": (48.7031, 9.6528),
    "waiblingen": (48.8303, 9.3169),
    "leonberg": (48.8014, 9.0131),
    "schwäbisch gmünd": (48.7994, 9.7981),
    "schwäbisch hall": (49.1122, 9.7375),
    "ravensburg": (47.7819, 9.6135),
    "friedrichshafen": (47.6542, 9.4815),
    "lörrach": (47.6156, 7.6614),
    "singen": (47.7628, 8.8400),
    "biberach an der riß": (48.0981, 9.7889),
    "albstadt": (48.2119, 9.0239),

    # Бавария (80–87, 89, 90–97)
    "münchen": (48.1351, 11.5820),
    "muenchen": (48.1351, 11.5820),
    "nürnberg": (49.4521, 11.0767),
    "augsburg": (48.3705, 10.8978),
    "regensburg": (49.0134, 12.1016),
    "ingolstadt": (48.7665, 11.4258),
    "würzburg": (49.7913, 9.9534),
    "fürth": (49.4771, 10.9887),
    "erlangen": (49.5897, 11.0120),
    "bamberg": (49.8988, 10.9028),
    "bayreuth": (49.9456, 11.5713),
    "landshut": (48.5442, 12.1469),
    "aschaffenburg": (49.9737, 9.1581),
    "kempten": (47.7286, 10.3158),
    "rosenheim": (47.8561, 12.1289),
    "neu-ulm": (48.3939, 10.0086),
    "schweinfurt": (50.0492, 10.2194),
    "passau": (48.5667, 13.4319),
    "freising": (48.4028, 11.7489),
    "straubing": (48.8813, 12.5739),
    "dachau": (48.2603, 11.4342),
    "hof": (50.3167, 11.9167),
    "kaufbeuren": (47.8800, 10.6225),
    "memmingen": (47.9837, 10.1853),
    "weiden in der oberpfalz": (49.6767, 12.1561),
    "amberg": (49.4403, 11.8633),
    "ansbach": (49.3006, 10.5719),
    "coburg": (50.2612, 10.9627),
    "schwabach": (49.3292, 11.0208),
    "erding": (48.3067, 11.9069),
    "deggendorf": (48.8408, 12.9606),
    "forchheim": (49.7197, 11.0581),
    "kulmbach": (50.1069, 11.4547),
    "lindau": (47.5461, 9.6843),
    "garmisch-partenkirchen": (47.4917, 11.0955),
}

NL_CITY_COORDS = {
    # Города вокруг Амстердама и Рандстада
    "amstelveen": (52.3081, 4.8722),
    "diemen": (52.3394, 4.9622),
    "uithoorn": (52.2411, 4.8242),
    "weesp": (52.3069, 5.0422),
    "zandvoort": (52.3711, 4.53),
    "beverwijk": (52.4833, 4.6564),
    "ijmuiden": (52.46, 4.6125),
    "velsen": (52.46, 4.6125),
    "heiloo": (52.6025, 4.7014),
    "castricum": (52.5472, 4.6592),
    "edam": (52.5128, 5.0481),
    "volendam": (52.495, 5.0714),
    "monnickendam": (52.4586, 5.0386),
    "naarden": (52.2953, 5.1608),
    "bussum": (52.2736, 5.1636),
    "muiden": (52.3317, 5.0711),
    "aalsmeer": (52.2594, 4.7608),
    "badhoevedorp": (52.3411, 4.7867),
    "abcoude": (52.2736, 4.9769),
    "ouderkerk aan de amstel": (52.2967, 4.9061),
    "zaandijk": (52.4725, 4.8089),
    "krommenie": (52.4983, 4.76),
    "assendelft": (52.4769, 4.7344),
    "wormerveer": (52.49, 4.7969),
    "heemskerk": (52.5106, 4.6711),
    "schagen": (52.7878, 4.7994),
    "lisse": (52.2619, 4.5572),
    "hillegom": (52.29, 4.5792),
    "noordwijk": (52.2381, 4.4467),
    "katwijk": (52.2039, 4.4003),
    "wassenaar": (52.1428, 4.4017),
    "voorburg": (52.0711, 4.3569),
    "rijswijk": (52.0364, 4.3253),
    "leidschendam": (52.0842, 4.3922),
    "maassluis": (51.9225, 4.2503),
    "capelle aan den ijssel": (51.9297, 4.5783),
    "barendrecht": (51.8561, 4.5342),
    "ridderkerk": (51.8719, 4.6014),
    "papendrecht": (51.8319, 4.6892),
    "sliedrecht": (51.8217, 4.7783),
    "vianen": (51.9908, 5.0975),
    "houten": (52.0281, 5.1681),
    "bunnik": (52.0678, 5.1944),
    "de bilt": (52.1092, 5.1778),
    "soest": (52.1736, 5.2917),
    "baarn": (52.2125, 5.2889),
    "laren": (52.2597, 5.2253),
    "huizen": (52.2989, 5.2386),
    "enkhuizen": (52.7036, 5.2903),
    "medemblik": (52.7714, 5.1058),
    "bloemendaal": (52.4025, 4.6208),
    "heemstede": (52.35, 4.6167),
    "ijsselstein": (52.0197, 5.0453),
    "oudewater": (52.0258, 4.8675),
    "montfoort": (52.045, 4.9528),
    "breukelen": (52.1744, 5.0033),
    "maarssen": (52.1383, 5.0383),
    "mijdrecht": (52.2058, 4.8594),
    "landsmeer": (52.4325, 4.9158),
    "broek in waterland": (52.4375, 5.0),
    "marken": (52.4569, 5.1069),
    "zeewolde": (52.3306, 5.5361),
    "wijk aan zee": (52.4944, 4.6039),
    # Zuid-Limburg & Valkenburg (62xx–63xx)
    "valkenburg": (50.8652, 5.8316),
    "valkenburg aan de geul": (50.8652, 5.8316),
    "maastricht": (50.8514, 5.6910),
    "heerlen": (50.8882, 5.9795),
    "kerkrade": (50.8659, 6.0625),
    "landgraaf": (50.9081, 6.0286),
    "sittard": (51.0017, 5.8694),
    "geleen": (50.9711, 5.8292),
    "sittard-geleen": (51.0017, 5.8694),
    "gulpen": (50.8153, 5.8906),
    "vaals": (50.7706, 6.0181),
    "simpelveld": (50.8344, 5.9822),
    "eijsden": (50.7778, 5.7111),
    "meerssen": (50.8856, 5.7528),
    "beek": (50.9394, 5.7961),
    "stein": (50.9686, 5.7664),
    "brunssum": (50.9456, 5.9708),
    "hoensbroek": (50.9228, 5.9286),
    "voerendaal": (50.8789, 5.9306),
    "schin op geul": (50.8553, 5.8722),
    "houthem": (50.8719, 5.7969),
    # Noord- & Midden-Limburg
    "roermond": (51.1942, 5.9875),
    "weert": (51.2517, 5.7069),
    "venlo": (51.3704, 6.1724),
    "venray": (51.5256, 5.9747),
    "echt": (51.1061, 5.8706),
    "thorn": (51.1614, 5.8417),
    # Overijssel & Gelderland (приграничные с НРВ)
    "enschede": (52.2215, 6.8937),
    "hengelo": (52.2659, 6.7931),
    "almelo": (52.3567, 6.6625),
    "oldenzaal": (52.3133, 6.9292),
    "losser": (52.2611, 7.0042),
    "haaksbergen": (52.1567, 6.7417),
    "winterswijk": (51.9722, 6.7194),
    "doetinchem": (51.9653, 6.2889),
    "zutphen": (52.1383, 6.2017),
    "deventer": (52.2550, 6.1639),
    "apeldoorn": (52.2112, 5.9699),
    "arnhem": (51.9851, 5.8987),
    "nijmegen": (51.8126, 5.8372),
    "zwolle": (52.5168, 6.0830),
    # Noord-Brabant, Utrecht, Noord- & Zuid-Holland, Zeeland, Noord-NL
    "eindhoven": (51.4416, 5.4697),
    "tilburg": (51.5719, 5.0672),
    "breda": (51.5719, 4.7683),
    "'s-hertogenbosch": (51.6978, 5.3037),
    "den bosch": (51.6978, 5.3037),
    "helmond": (51.4793, 5.6570),
    "utrecht": (52.0907, 5.1214),
    "amersfoort": (52.1561, 5.3878),
    "amsterdam": (52.3676, 4.9041),
    "haarlem": (52.3874, 4.6462),
    "alkmaar": (52.6324, 4.7534),
    "rotterdam": (51.9244, 4.4777),
    "den haag": (52.0705, 4.3007),
    "'s-gravenhage": (52.0705, 4.3007),
    "leiden": (52.1601, 4.4970),
    "delft": (52.0116, 4.3571),
    "dordrecht": (51.8133, 4.6901),
    "gouda": (52.0115, 4.7105),
    "groningen": (53.2194, 6.5665),
    "leeuwarden": (53.2012, 5.7999),
    "assen": (52.9925, 6.5649),
    "middelburg": (51.4988, 3.6109),
    "goes": (51.5046, 3.8889),
    "vlissingen": (51.4426, 3.5736),
    # Дополнительные города и посёлки Лимбурга, Брабанта, Гелдерланда, Оверэйссела и Голландии
    "margraten": (50.8236, 5.8203),
    "cadier en keer": (50.8317, 5.7667),
    "slenaken": (50.7714, 5.8619),
    "mechelen": (50.7950, 5.9267),
    "wittem": (50.8139, 5.9125),
    "wijlre": (50.8319, 5.8964),
    "klimmen": (50.8758, 5.8819),
    "nuth": (50.9167, 5.8833),
    "schinnen": (50.9431, 5.8889),
    "ulsestraten": (50.9033, 5.7819),
    "bunde": (50.8964, 5.7333),
    "elsloo": (50.9497, 5.7681),
    "born": (51.0317, 5.8094),
    "maasbracht": (51.1478, 5.8856),
    "stevensweert": (51.1319, 5.8472),
    "heel": (51.1806, 5.8958),
    "heythuysen": (51.2489, 5.8986),
    "nederweert": (51.2856, 5.7486),
    "panningen": (51.3289, 5.9817),
    "helden": (51.3183, 5.9986),
    "horst": (51.4539, 6.0531),
    "sevenum": (51.4125, 6.0361),
    "tegelen": (51.3417, 6.1361),
    "belfeld": (51.3167, 6.1167),
    "arcen": (51.4750, 6.1833),
    "bergen": (51.5994, 6.0339),
    "gennep": (51.6964, 5.9736),
    "boxmeer": (51.6467, 5.9472),
    "cuijk": (51.7278, 5.8792),
    "oss": (51.7650, 5.5181),
    "uden": (51.6606, 5.6194),
    "veghel": (51.6169, 5.5481),
    "boxtel": (51.5911, 5.3278),
    "best": (51.5083, 5.3917),
    "veldhoven": (51.4200, 5.4050),
    "valkenswaard": (51.3500, 5.4583),
    "weert": (51.2517, 5.7069),
    "someren": (51.3847, 5.7125),
    "asten": (51.4031, 5.7472),
    "deurne": (51.4639, 5.7944),
    "gemert": (51.5556, 5.6833),
    "rosmalen": (51.7167, 5.3667),
    "waalwijk": (51.6878, 5.0708),
    "oosterhout": (51.6450, 4.8597),
    "roosendaal": (51.5308, 4.4653),
    "bergen op zoom": (51.4944, 4.2872),
    "wijchen": (51.8067, 5.7256),
    "beuningen": (51.8600, 5.7683),
    "elst": (51.9211, 5.8483),
    "zevenaar": (51.9300, 6.0717),
    "didam": (51.9383, 6.1283),
    "ulft": (51.8933, 6.3817),
    "lichtenvoorde": (51.9867, 6.5717),
    "groenlo": (52.0433, 6.6167),
    "aalten": (51.9250, 6.5800),
    "eibergen": (52.1000, 6.6500),
    "neede": (52.1333, 6.6167),
    "borculo": (52.1167, 6.5217),
    "lochem": (52.1600, 6.4133),
    "goor": (52.2333, 6.5867),
    "rijssen": (52.3067, 6.5183),
    "nijverdal": (52.3650, 6.4633),
    "wierden": (52.3583, 6.5917),
    "vriezenveen": (52.4083, 6.6217),
    "tubbergen": (52.4067, 6.7833),
    "denekamp": (52.3750, 7.0050),
    "ootmarsum": (52.4067, 6.8967),
    "borne": (52.3000, 6.7500),
    "delden": (52.2617, 6.7117),
    "hardenberg": (52.5758, 6.6194),
    "ommen": (52.5211, 6.4222),
    "raalte": (52.3856, 6.2750),
    "kampen": (52.5550, 5.9111),
    "harderwijk": (52.3417, 5.6208),
    "nunspeet": (52.3750, 5.7867),
    "ermelo": (52.3000, 5.6250),
    "putten": (52.2583, 5.6083),
    "barneveld": (52.1400, 5.5850),
    "ede": (52.0403, 5.6649),
    "wageningen": (51.9692, 5.6654),
    "veenendaal": (52.0286, 5.5589),
    "tiel": (51.8867, 5.4283),
    "culemborg": (51.9550, 5.2250),
    "gorinchem": (51.8367, 4.9717),
    "zeist": (52.0906, 5.2333),
    "nieuwegein": (52.0292, 5.0806),
    "woerden": (52.0850, 4.8833),
    "hilversum": (52.2292, 5.1669),
    "almere": (52.3508, 5.2647),
    "lelystad": (52.5185, 5.4714),
    "purmerend": (52.5050, 4.9597),
    "zaandam": (52.4420, 4.8292),
    "hoofddorp": (52.3025, 4.6889),
    "heerhugowaard": (52.6681, 4.8419),
    "hoorn": (52.6425, 5.0597),
    "den helder": (52.9563, 4.7608),
    "alphen aan den rijn": (52.1292, 4.6556),
    "zoetermeer": (52.0575, 4.4931),
    "schiedam": (51.9192, 4.3889),
    "vlaardingen": (51.9125, 4.3417),
    "spijkenisse": (51.8450, 4.3292),
    "emmen": (52.7858, 6.8976),
    "hoogeveen": (52.7283, 6.4783),
    "meppel": (52.6958, 6.1944),
    "heerenveen": (52.9592, 5.9186),
    "sneek": (53.0325, 5.6589),
    "drachten": (53.1125, 6.0989),
    "stadskanaal": (52.9883, 6.9500),
    "winschoten": (53.1442, 7.0347),
    "nijkerk": (52.2225, 5.4856),
    "den hoorn": (53.0281, 4.7506),
    "tolkamer": (51.8528, 6.0989),
    "musselkanaal": (52.9317, 7.0156),
    "geldrop": (51.4222, 5.5583),
    "heinenoord": (51.8256, 4.4706),
    "deurningen": (52.3008, 6.8350),
    "schiphol": (52.3105, 4.7683),
    "rijnsburg": (52.1900, 4.4422),
    "voorschoten": (52.1264, 4.4489),
    "zaltbommel": (51.8108, 5.2492),
    "leusden": (52.1325, 5.4306),
    "driebergen": (52.0531, 5.2797),
    "doorn": (52.0350, 5.3464),
    "bunschoten": (52.2442, 5.3742),
    "staphorst": (52.6442, 6.2114),
    "dalfsen": (52.5078, 6.2583),
    "weerselo": (52.3522, 6.8542),
    "kloosterhaar": (52.4958, 6.6714),
    "havelte": (52.7717, 6.2383),
    "eext": (53.0211, 6.7336),
    "bourtange": (53.0067, 7.1917),
    "luttelgeest": (52.7478, 5.8472),
    "biddinghuizen": (52.4556, 5.6939),
    "slagharen": (52.6258, 6.5578),
    "rozendaal": (52.0056, 5.9631),
    "heilig landstichting": (51.8128, 5.8944),
    "zoelmond": (51.9467, 5.3028),
    "sappemeer": (53.1642, 6.7875),
    "drunen": (51.6881, 5.1342),
    "vught": (51.6561, 5.2869),
    "den hout": (51.6625, 4.8128),
    "etten-leur": (51.5706, 4.6361),
    "vreeswijk": (52.0044, 5.0933),
    "renkum": (51.9767, 5.7306),
    "rhenen": (51.9589, 5.5681),
    "vlodrop": (51.1325, 6.0825),
    "nunhem": (51.2422, 5.9481),
    "ouddorp": (51.8117, 3.9347),
    "leiderdorp": (52.1603, 4.5289),
    "eemnes": (52.2533, 5.2633),
    "franeker": (53.1872, 5.5439),
    "pijnacker": (52.0189, 4.4325),
    "steenwijk": (52.7875, 6.1206),
    "veere": (51.5481, 3.6664),
    "hulst": (51.2803, 4.0531),
    "zierikzee": (51.6497, 3.9164),
    "nieuwleusen": (52.5839, 6.2836),
    "harmelen": (52.0914, 4.9617),
    "de lutte": (52.3133, 6.9861),
    "enter": (52.2939, 6.5789),
    "hellendoorn": (52.3886, 6.4494),
    "diepenheim": (52.2006, 6.5553),
    "geesteren": (52.4214, 6.7375),
    "hattem": (52.4744, 6.0697),
    "vaassen": (52.2886, 5.9694),
    "doesburg": (52.0156, 6.1333),
    "bemmel": (51.8919, 5.8964),
    "huissen": (51.9369, 5.9403),
    "voorthuizen": (52.1869, 5.6050),
    "otterlo": (52.1003, 5.7744),
    "eersel": (51.3569, 5.3139),
    "roden": (53.1375, 6.4256),
    "lemmer": (52.8453, 5.7103),
    "den dungen": (51.6639, 5.3711),
    "hilvarenbeek": (51.4856, 5.1375),
    "beekse bergen": (51.5228, 5.1444),
}

# Резервные координаты по 2-значному префиксу нидерландского индекса (10xx–99xx)
NL_PLZ2_COORDS = {
    "10": (52.37, 4.90), "11": (52.31, 4.95), "12": (52.23, 5.17), "13": (52.35, 5.26),
    "14": (52.45, 4.90), "15": (52.45, 4.80), "16": (52.65, 5.06), "17": (52.80, 4.80),
    "18": (52.63, 4.75), "19": (52.48, 4.65), "20": (52.39, 4.65), "21": (52.30, 4.68),
    "22": (52.16, 4.49), "23": (52.16, 4.50), "24": (52.13, 4.66), "25": (52.07, 4.30),
    "26": (52.01, 4.36), "27": (52.06, 4.49), "28": (52.01, 4.71), "29": (51.90, 4.60),
    "30": (51.92, 4.48), "31": (51.92, 4.35), "32": (51.84, 4.33), "33": (51.81, 4.69),
    "34": (52.03, 5.05), "35": (52.09, 5.12), "36": (52.17, 5.05), "37": (52.10, 5.25),
    "38": (52.16, 5.39), "39": (52.03, 5.35), "40": (51.89, 5.43), "41": (51.95, 5.22),
    "42": (51.84, 4.97), "43": (51.50, 3.61), "44": (51.50, 3.89), "45": (51.33, 3.83),
    "46": (51.49, 4.29), "47": (51.53, 4.47), "48": (51.57, 4.77), "49": (51.65, 4.86),
    "50": (51.57, 5.07), "51": (51.68, 5.07), "52": (51.70, 5.30), "53": (51.77, 5.52),
    "54": (51.66, 5.62), "55": (51.42, 5.40), "56": (51.44, 5.47), "57": (51.48, 5.66),
    "58": (51.55, 5.95), "59": (51.37, 6.17), "60": (51.19, 5.99), "61": (51.00, 5.85),
    "62": (50.85, 5.69), "63": (50.87, 5.83), "64": (50.89, 5.98), "65": (51.81, 5.84),
    "66": (51.86, 5.75), "67": (52.04, 5.66), "68": (51.99, 5.90), "69": (51.93, 6.07),
    "70": (51.97, 6.29), "71": (51.97, 6.65), "72": (52.14, 6.30), "73": (52.21, 5.97),
    "74": (52.26, 6.20), "75": (52.22, 6.89), "76": (52.36, 6.66), "77": (52.58, 6.62),
    "78": (52.79, 6.90), "79": (52.72, 6.45), "80": (52.52, 6.08), "81": (52.39, 6.28),
    "82": (52.52, 5.47), "83": (52.78, 5.95), "84": (52.96, 5.92), "85": (52.90, 5.65),
    "86": (53.03, 5.66), "87": (53.05, 5.50), "88": (53.18, 5.55), "89": (53.20, 5.80),
    "90": (53.25, 5.85), "91": (53.32, 6.00), "92": (53.11, 6.10), "93": (53.14, 6.42),
    "94": (52.99, 6.56), "95": (52.99, 6.95), "96": (53.14, 7.03), "97": (53.22, 6.57),
    "98": (53.25, 6.35), "99": (53.35, 6.75),
}


BE_CITY_COORDS = {
    # Брюссель и коммуны
    "brussel": (50.8503, 4.3517),
    "bruxelles": (50.8503, 4.3517),
    "brussels": (50.8503, 4.3517),
    "anderlecht": (50.8366, 4.3082),
    "schaarbeek": (50.8676, 4.3737),
    "schaerbeek": (50.8676, 4.3737),
    "elsene": (50.8270, 4.3694),
    "ixelles": (50.8270, 4.3694),
    "ukkel": (50.8035, 4.3338),
    "uccle": (50.8035, 4.3338),
    "etterbeek": (50.8362, 4.3895),
    "jette": (50.8759, 4.3245),
    "vorst": (50.8118, 4.3183),
    "forest": (50.8118, 4.3183),
    "molenbeek": (50.8546, 4.3386),
    "woluwe": (50.8430, 4.4250),
    "evere": (50.8720, 4.4034),
    "auderghem": (50.8172, 4.4269),
    # Фландрия
    "antwerpen": (51.2194, 4.4025),
    "anvers": (51.2194, 4.4025),
    "gent": (51.0543, 3.7174),
    "gand": (51.0543, 3.7174),
    "brugge": (51.2093, 3.2247),
    "bruges": (51.2093, 3.2247),
    "leuven": (50.8798, 4.7005),
    "louvain": (50.8798, 4.7005),
    "mechelen": (51.0259, 4.4776),
    "malines": (51.0259, 4.4776),
    "hasselt": (50.9307, 5.3325),
    "genk": (50.9655, 5.5022),
    "kortrijk": (50.8279, 3.2649),
    "courtrai": (50.8279, 3.2649),
    "oostende": (51.2154, 2.9287),
    "ostende": (51.2154, 2.9287),
    "aalst": (50.9378, 4.0410),
    "sint-niklaas": (51.1647, 4.1390),
    "roeselare": (50.9465, 3.1227),
    "turnhout": (51.3225, 4.9447),
    "tongeren": (50.7805, 5.4648),
    "wieze": (50.9889, 4.0725),
    "wingene": (51.0575, 3.2775),
    "zwevezele": (51.0369, 3.2089),
    "gullegem": (50.8442, 3.2022),
    "lauwe": (50.7939, 3.1869),
    "gesves": (50.4022, 5.0750),
    "thieusies": (50.5217, 4.0312),
    "laeken": (50.8808, 4.3492),
    "jemeppe-sur-sambre": (50.4647, 4.6667),
    "havré": (50.4592, 4.0447),
    "tongres": (50.7805, 5.4648),
    "sint-truiden": (50.8168, 5.1864),
    "lommel": (51.2300, 5.3135),
    "maaseik": (51.0965, 5.7924),
    "maasmechelen": (50.9647, 5.6960),
    "bilzen": (50.8716, 5.5180),
    "lanaken": (50.8920, 5.6470),
    "beringen": (51.0494, 5.2267),
    "heusden-zolder": (51.0361, 5.2800),
    "tessenderlo": (51.0675, 5.0886),
    "leopoldsburg": (51.1167, 5.2667),
    "pelt": (51.2167, 5.4333),
    "peer": (51.1333, 5.4500),
    "bree": (51.1414, 5.5969),
    "borgloon": (50.8022, 5.3442),
    "voeren": (50.7586, 5.7644),
    "knokke-heist": (51.3458, 3.2856),
    "knokke": (51.3458, 3.2856),
    "blankenberge": (51.3131, 3.1322),
    "nieuwpoort": (51.1301, 2.7514),
    "de panne": (51.0989, 2.5892),
    "koksijde": (51.1183, 2.6378),
    "bredene": (51.2339, 2.9767),
    "de haan": (51.2731, 3.0350),
    "middelkerke": (51.1856, 2.8211),
    "ieper": (50.8511, 2.8857),
    "ypres": (50.8511, 2.8857),
    "poperinge": (50.8550, 2.7267),
    "veurne": (51.0725, 2.6625),
    "diksmuide": (51.0333, 2.8650),
    "torhout": (51.0656, 3.1008),
    "tielt": (51.0006, 3.3269),
    "waregem": (50.8889, 3.4275),
    "menen": (50.7956, 3.1219),
    "oudenaarde": (50.8439, 3.6083),
    "dendermonde": (51.0286, 4.1011),
    "lokeren": (51.1036, 3.9936),
    "beveren": (51.2133, 4.2569),
    "temse": (51.1258, 4.2139),
    "deinze": (50.9833, 3.5275),
    "eeklo": (51.1850, 3.5656),
    "geraardsbergen": (50.7728, 3.8825),
    "ninove": (50.8386, 4.0219),
    "ronse": (50.7458, 3.5997),
    "wetteren": (51.0067, 3.8861),
    "zele": (51.0669, 4.0406),
    "zottegem": (50.8694, 3.8108),
    "lier": (51.1311, 4.5703),
    "geel": (51.1656, 4.9892),
    "mol": (51.1919, 5.1167),
    "herentals": (51.1769, 4.8364),
    "boom": (51.0919, 4.3667),
    "brasschaat": (51.2925, 4.4917),
    "kapellen": (51.3144, 4.4292),
    "schoten": (51.2519, 4.5025),
    "mortsel": (51.1703, 4.4567),
    "kontich": (51.1347, 4.4450),
    "bornem": (51.0964, 4.2347),
    "willebroek": (51.0606, 4.3600),
    "heist-op-den-berg": (51.0761, 4.7289),
    "westerlo": (51.0897, 4.9150),
    "hoogstraten": (51.4006, 4.7608),
    "diest": (50.9844, 5.0508),
    "tienen": (50.8075, 4.9381),
    "aarschot": (50.9858, 4.8364),
    "vilvoorde": (50.9281, 4.4244),
    "halle": (50.7339, 4.2344),
    "zaventem": (50.8836, 4.4731),
    "overijse": (50.7742, 4.5356),
    "tervuren": (50.8242, 4.5139),
    "grimbergen": (50.9344, 4.3717),
    "asse": (50.9103, 4.1981),
    # Валлония и Остбельгиен
    "liège": (50.6326, 5.5797),
    "liege": (50.6326, 5.5797),
    "luik": (50.6326, 5.5797),
    "namur": (50.4674, 4.8720),
    "namen": (50.4674, 4.8720),
    "charleroi": (50.4108, 4.4446),
    "mons": (50.4542, 3.9567),
    "bergen": (50.4542, 3.9567),
    "tournai": (50.6056, 3.3879),
    "doornik": (50.6056, 3.3879),
    "verviers": (50.5891, 5.8624),
    "eupen": (50.6279, 6.0365),
    "sankt vith": (50.2817, 6.1269),
    "st. vith": (50.2817, 6.1269),
    "malmedy": (50.4269, 6.0278),
    "spa": (50.4922, 5.8644),
    "stavelot": (50.3947, 5.9311),
    "kelmis": (50.7167, 6.0128),
    "raeren": (50.6758, 6.1125),
    "welkenraedt": (50.6606, 5.9711),
    "bütgenbach": (50.4258, 6.2044),
    "büllingen": (50.4067, 6.2583),
    "durbuy": (50.3522, 5.4564),
    "dinant": (50.2611, 4.9122),
    "arlon": (49.6836, 5.8167),
    "bastogne": (50.0036, 5.7186),
    "marche-en-famenne": (50.2269, 5.3442),
    "rochefort": (50.1614, 5.2219),
    "ciney": (50.2961, 5.1003),
    "la roche-en-ardenne": (50.1833, 5.5756),
    "houffalize": (50.1325, 5.7897),
    "vielsalm": (50.2856, 5.9158),
    "saint-hubert": (50.0267, 5.3742),
    "bouillon": (49.7936, 5.0669),
    "florenville": (49.7000, 5.3106),
    "virton": (49.5678, 5.5333),
    "libramont": (49.9214, 5.3772),
    "neufchâteau": (49.8403, 5.4350),
    "wavre": (50.7172, 4.6014),
    "waterloo": (50.7147, 4.3991),
    "nivelles": (50.5978, 4.3283),
    "louvain-la-neuve": (50.6683, 4.6144),
    "ottignies": (50.6656, 4.5681),
    "braine-l'alleud": (50.6839, 4.3694),
    "tubize": (50.6906, 4.2019),
    "jodoigne": (50.7250, 4.8689),
    "la louvière": (50.4778, 4.1878),
    "mouscron": (50.7447, 3.2144),
    "ath": (50.6292, 3.7783),
    "soignies": (50.5792, 4.0711),
    "binche": (50.4114, 4.1656),
    "chimay": (50.0494, 4.3164),
    "enghien": (50.6933, 4.0394),
    "lessines": (50.7122, 3.8314),
    "péruwelz": (50.5086, 3.5897),
    "saint-ghislain": (50.4483, 3.8189),
    "fleurus": (50.4833, 4.5494),
    "thuin": (50.3397, 4.2869),
    "huy": (50.5189, 5.2328),
    "seraing": (50.6003, 5.5017),
    "herstal": (50.6644, 5.6300),
    "visé": (50.7375, 5.6939),
    "waremme": (50.6978, 5.2553),
    "hannut": (50.6722, 5.0789),
    "gembloux": (50.5614, 4.6961),
    "andenne": (50.4889, 5.0956),
    "couvin": (50.0522, 4.4961),
    "philippeville": (50.1964, 4.5436),
    "beauraing": (50.1092, 4.9564),
}

BE_CITY_CANONICAL = {
    "brussel": "Brussel",
    "bruxelles": "Brussel",
    "brussels": "Brussel",
    "antwerpen": "Antwerpen",
    "anvers": "Antwerpen",
    "gent": "Gent",
    "gand": "Gent",
    "brugge": "Brugge",
    "bruges": "Brugge",
    "liège": "Liège",
    "liege": "Liège",
    "luik": "Liège",
    "namur": "Namur",
    "namen": "Namur",
    "mons": "Mons",
    "bergen": "Mons",
    "tournai": "Tournai",
    "doornik": "Tournai",
    "leuven": "Leuven",
    "louvain": "Leuven",
    "mechelen": "Mechelen",
    "malines": "Mechelen",
    "kortrijk": "Kortrijk",
    "courtrai": "Kortrijk",
    "oostende": "Oostende",
    "ostende": "Oostende",
    "tongeren": "Tongeren",
    "tongres": "Tongeren",
    "ieper": "Ieper",
    "ypres": "Ieper",
    "sankt vith": "Sankt Vith",
    "st. vith": "Sankt Vith",
    "sint-niklaas": "Sint-Niklaas",
    "sint-truiden": "Sint-Truiden",
    "knokke-heist": "Knokke-Heist",
    "de panne": "De Panne",
    "de haan": "De Haan",
    "la louvière": "La Louvière",
    "louvain-la-neuve": "Louvain-la-Neuve",
    "marche-en-famenne": "Marche-en-Famenne",
    "la roche-en-ardenne": "La Roche-en-Ardenne",
    "braine-l'alleud": "Braine-l'Alleud",
    "heist-op-den-berg": "Heist-op-den-Berg",
    "heusden-zolder": "Heusden-Zolder",
}

BE_PLZ2_COORDS = {
    **{f"{i:02d}": (50.85, 4.35) for i in range(10, 13)},
    **{f"{i:02d}": (50.68, 4.55) for i in range(13, 15)},
    **{f"{i:02d}": (50.88, 4.45) for i in range(15, 20)},
    **{f"{i:02d}": (51.20, 4.65) for i in range(20, 30)},
    **{f"{i:02d}": (50.88, 4.78) for i in range(30, 35)},
    **{f"{i:02d}": (50.96, 5.42) for i in range(35, 40)},
    **{f"{i:02d}": (50.60, 5.68) for i in range(40, 50)},
    **{f"{i:02d}": (50.42, 4.86) for i in range(50, 57)},
    **{f"{i:02d}": (50.42, 4.35) for i in range(60, 66)},
    **{f"{i:02d}": (49.95, 5.52) for i in range(66, 70)},
    **{f"{i:02d}": (50.52, 3.85) for i in range(70, 80)},
    **{f"{i:02d}": (51.05, 3.08) for i in range(80, 90)},
    **{f"{i:02d}": (51.04, 3.82) for i in range(90, 100)},
}

LU_CITY_COORDS = {
    "luxembourg": (49.6116, 6.1319),
    "luxemburg": (49.6116, 6.1319),
    "luxembourg-ville": (49.6116, 6.1319),
    "lëtzebuerg": (49.6116, 6.1319),
    "esch-sur-alzette": (49.4958, 5.9806),
    "esch-alzette": (49.4958, 5.9806),
    "esch/alzette": (49.4958, 5.9806),
    "belval": (49.5017, 5.9469),
    "esch-belval": (49.5017, 5.9469),
    "differdange": (49.5242, 5.8914),
    "differdingen": (49.5242, 5.8914),
    "dudelange": (49.4806, 6.0875),
    "düdelingen": (49.4806, 6.0875),
    "ettelbruck": (49.8475, 6.1042),
    "ettelbrück": (49.8475, 6.1042),
    "diekirch": (49.8678, 6.1558),
    "wiltz": (49.9689, 5.9319),
    "echternach": (49.8117, 6.4214),
    "vianden": (49.9350, 6.2089),
    "clervaux": (50.0547, 6.0314),
    "clerf": (50.0547, 6.0314),
    "grevenmacher": (49.6806, 6.4419),
    "remich": (49.5450, 6.3669),
    "mondorf-les-bains": (49.5050, 6.2811),
    "mondorf": (49.5050, 6.2811),
    "schengen": (49.4706, 6.3667),
    "mersch": (49.7489, 6.1061),
    "redange": (49.7647, 5.8894),
    "redingen": (49.7647, 5.8894),
    "capellen": (49.6450, 5.9903),
    "mamer": (49.6275, 6.0233),
    "strassen": (49.6206, 6.0733),
    "bertrange": (49.6111, 6.0500),
    "bartringen": (49.6111, 6.0500),
    "hesperange": (49.5681, 6.1514),
    "hesperingen": (49.5681, 6.1514),
    "bettembourg": (49.5186, 6.1028),
    "bettemburg": (49.5186, 6.1028),
    "pétange": (49.5583, 5.8806),
    "petange": (49.5583, 5.8806),
    "petingen": (49.5583, 5.8806),
    "sanem": (49.5481, 5.9289),
    "schifflange": (49.5064, 6.0128),
    "schifflingen": (49.5064, 6.0128),
    "kayl": (49.4892, 6.0397),
    "rumelange": (49.4597, 6.0306),
    "rümelingen": (49.4597, 6.0306),
    "bascharage": (49.5675, 5.9089),
    "käerjeng": (49.5675, 5.9089),
    "steinfort": (49.6614, 5.9175),
    "walferdange": (49.6583, 6.1322),
    "walferdingen": (49.6583, 6.1322),
    "steinsel": (49.6769, 6.1239),
    "niederanven": (49.6514, 6.2619),
    "sandweiler": (49.6139, 6.2222),
    "junglinster": (49.7153, 6.2531),
    "larochette": (49.7836, 6.2189),
    "troisvierges": (50.1211, 6.0003),
    "weiswampach": (50.1372, 6.0750),
    "wasserbillig": (49.7153, 6.5011),
    "wormeldange": (49.6114, 6.4056),
    "beaufort": (49.8358, 6.2917),
    "bourscheid": (49.9083, 6.0675),
    "rambrouch": (49.8303, 5.8497),
    "useldange": (49.7694, 5.9822),
    "kehlen": (49.6683, 6.0358),
    "kopstal": (49.6644, 6.0731),
}

LU_CITY_CANONICAL = {
    "luxembourg": "Luxembourg",
    "luxemburg": "Luxembourg",
    "luxembourg-ville": "Luxembourg",
    "lëtzebuerg": "Luxembourg",
    "esch-sur-alzette": "Esch-sur-Alzette",
    "esch-alzette": "Esch-sur-Alzette",
    "esch/alzette": "Esch-sur-Alzette",
    "esch-belval": "Belval",
    "differdingen": "Differdange",
    "düdelingen": "Dudelange",
    "ettelbrück": "Ettelbruck",
    "clerf": "Clervaux",
    "mondorf": "Mondorf-les-Bains",
    "mondorf-les-bains": "Mondorf-les-Bains",
    "redingen": "Redange",
    "bartringen": "Bertrange",
    "hesperingen": "Hesperange",
    "bettemburg": "Bettembourg",
    "petange": "Pétange",
    "petingen": "Pétange",
    "schifflingen": "Schifflange",
    "rümelingen": "Rumelange",
    "walferdingen": "Walferdange",
}

LU_PLZ1_COORDS = {
    "1": (49.6116, 6.1319),
    "2": (49.6116, 6.1319),
    "3": (49.5150, 6.0700),
    "4": (49.5100, 5.9500),
    "5": (49.5600, 6.3200),
    "6": (49.7200, 6.3500),
    "7": (49.7300, 6.1300),
    "8": (49.6600, 5.9700),
    "9": (49.9300, 6.0800),
}

# DE, NL, BE и LU хранятся раздельно, чтобы города-тёзки (напр. Soest, Halle, Bergen) не путали страны
# Единый реестр стран: чтобы подключить новую страну (CZ, SK, PL, AT и т.д.), достаточно добавить запись сюда
COUNTRY_CONFIG = {
    "DE": {
        "name": "Germany",
        "bounds": (47.20, 55.10, 5.80, 15.10),
        "city_coords": CITY_COORDS,
        "canonical_cities": {},
        "default_osm_title": "Wochenmarkt",
        "xmas_city_prefix": "Weihnachtsmärkte",
        "min_fallback": 100,
    },
    "NL": {
        "name": "Netherlands",
        "bounds": (50.70, 53.70, 3.20, 7.30),
        "city_coords": NL_CITY_COORDS,
        "canonical_cities": None,  # используется NL_CANONICAL_CITY_CASE
        "default_osm_title": "Weekmarkt",
        "xmas_city_prefix": "Kerstmarkten",
        "min_fallback": 15,
    },
    "BE": {
        "name": "Belgium",
        "bounds": (49.45, 51.55, 2.50, 6.45),
        "city_coords": BE_CITY_COORDS,
        "canonical_cities": BE_CITY_CANONICAL,
        "default_osm_title": "Wekelijkse markt",
        "xmas_city_prefix": "Kerstmarkten",
        "min_fallback": 5,
    },
    "LU": {
        "name": "Luxembourg",
        "bounds": (49.42, 50.22, 5.70, 6.56),
        "city_coords": LU_CITY_COORDS,
        "canonical_cities": LU_CITY_CANONICAL,
        "default_osm_title": "Marché hebdomadaire",
        "xmas_city_prefix": "Marchés de Noël",
        "min_fallback": 2,
    },
}

_BARE_AGGREGATOR_HOSTS = {
    "meine-flohmarkt-termine.de",
    "krencky24.de",
    "marktcom.de",
    "christkindlmaerkte.com",
    "rommelmarkten.nl",
    "vlooienmarktenkalender.nl",
    "rommelmarkten.be",
    "quefaire.be",
    "rodi.nl",
    "bartsboekje.com",
    "yourlittleblackbook.me",
}


def _is_bare_aggregator_url(u: str) -> bool:
    if not u:
        return True
    parsed = urlparse("https://" + u.removeprefix("https://").removeprefix("http://"))
    host = parsed.netloc.lower().removeprefix("www.")
    return host in _BARE_AGGREGATOR_HOSTS and not parsed.path.strip("/")


# Облегчённые контуры границ Бенилюкса для мгновенной и точной привязки OSM-точек без тяжёлого area-запроса Overpass
_COUNTRY_POLYGONS = {
    "LU": [
        (50.183, 6.025), (50.130, 6.138), (50.015, 6.140), (49.930, 6.235),
        (49.875, 6.320), (49.812, 6.445), (49.718, 6.531), (49.610, 6.425),
        (49.540, 6.375), (49.470, 6.368), (49.500, 6.250), (49.480, 6.090),
        (49.448, 6.030), (49.480, 5.950), (49.518, 5.885), (49.546, 5.818),
        (49.635, 5.890), (49.750, 5.830), (49.880, 5.740), (50.020, 5.850),
        (50.110, 5.910),
    ],
    "BE": [
        (51.365, 3.350), (51.230, 3.700), (51.240, 4.100), (51.380, 4.250),
        (51.460, 4.440), (51.450, 4.820), (51.340, 5.100), (51.300, 5.380),
        (51.250, 5.580), (51.180, 5.770), (51.100, 5.820), (50.970, 5.730),
        (50.875, 5.660), (50.765, 5.690), (50.765, 5.830), (50.755, 6.021),
        (50.700, 6.130), (50.610, 6.170), (50.480, 6.220), (50.400, 6.390),
        (50.250, 6.260), (50.130, 6.138), (50.183, 6.025), (50.110, 5.910),
        (50.020, 5.850), (49.880, 5.740), (49.750, 5.830), (49.635, 5.890),
        (49.546, 5.818), (49.495, 5.470), (49.700, 5.050), (50.000, 4.400),
        (50.320, 3.800), (50.550, 3.250), (50.750, 2.750), (51.080, 2.540),
        (51.350, 2.900),
    ],
    "NL": [
        (53.550, 4.700), (53.550, 6.950), (53.330, 6.990), (53.235, 7.210),
        (53.180, 7.210), (53.005, 7.215), (52.870, 7.090), (52.630, 7.055),
        (52.470, 6.700), (52.440, 6.950), (52.380, 7.065), (52.270, 7.040),
        (52.170, 6.900), (52.080, 6.720), (51.965, 6.810), (51.890, 6.620),
        (51.870, 6.400), (51.880, 6.230), (51.855, 6.120), (51.815, 5.960),
        (51.710, 6.020), (51.550, 6.150), (51.440, 6.210), (51.350, 6.220),
        (51.190, 6.110), (51.135, 6.160), (51.100, 6.080), (51.060, 5.950),
        (50.940, 6.030), (50.868, 6.085), (50.810, 6.035), (50.755, 6.021),
        (50.765, 5.830), (50.765, 5.690), (50.875, 5.660), (50.970, 5.730),
        (51.100, 5.820), (51.180, 5.770), (51.250, 5.580), (51.300, 5.380),
        (51.340, 5.100), (51.450, 4.820), (51.460, 4.440), (51.380, 4.250),
        (51.240, 4.100), (51.230, 3.700), (51.345, 3.360), (51.550, 3.200),
        (52.500, 3.800),
    ],
}


def _point_in_poly(lat: float, lng: float, poly: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        yi, xi = poly[i]
        yj, xj = poly[j]
        if ((yi > lat) != (yj > lat)) and (lng < (xj - xi) * (lat - yi) / (yj - yi + 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _detect_osm_country(lat: float, lng: float, tags: dict, fallback_cc: str) -> str:
    tag_cc = str(tags.get("addr:country", "")).strip().upper()
    if tag_cc in COUNTRY_CONFIG:
        return tag_cc
    plz_raw = str(tags.get("addr:postcode", "")).strip().upper()
    web_raw = str(tags.get("website") or tags.get("contact:website") or "").lower()
    if re.fullmatch(r"\d{4}\s?[A-Z]{2}", plz_raw):
        return "NL"
    if plz_raw.startswith("L-"):
        return "LU"
    if re.search(r"\.nl(?:/|$)", web_raw):
        return "NL"
    if re.search(r"\.lu(?:/|$)", web_raw):
        return "LU"
    if re.search(r"\.be(?:/|$)", web_raw):
        return "BE"
    if re.search(r"\.de(?:/|$)", web_raw):
        return "DE"
    for cc_poly in ("LU", "BE", "NL"):
        if _point_in_poly(lat, lng, _COUNTRY_POLYGONS[cc_poly]):
            return cc_poly
    if re.fullmatch(r"\d{5}", plz_raw) and is_valid_de_plz(plz_raw):
        return "DE"
    de_b = COUNTRY_CONFIG["DE"]["bounds"]
    if de_b[0] <= lat <= de_b[1] and de_b[2] <= lng <= de_b[3]:
        return "DE"
    return fallback_cc

NRW_PLZ3_COORDS = {
    "320": (52.11, 8.67), "321": (52.09, 8.75), "322": (52.20, 8.59),
    "323": (52.31, 8.62), "324": (52.29, 8.91), "325": (52.20, 8.80),
    "326": (52.03, 8.90), "327": (51.94, 8.87), "328": (51.89, 9.05),
    "330": (51.72, 8.76), "331": (51.72, 8.65), "333": (51.90, 8.39),
    "334": (51.84, 8.35), "336": (52.03, 8.53), "337": (52.03, 8.53),
    "338": (52.00, 8.42),
    "402": (51.23, 6.77), "404": (51.26, 6.79), "405": (51.20, 6.73),
    "406": (51.24, 6.67), "407": (51.15, 6.94), "408": (51.28, 6.86),
    "410": (51.18, 6.44), "411": (51.16, 6.41), "412": (51.17, 6.44),
    "413": (51.20, 6.35), "414": (51.20, 6.69), "415": (51.10, 6.72),
    "417": (51.26, 6.39), "418": (51.08, 6.25),
    "421": (51.26, 7.15), "422": (51.27, 7.20), "423": (51.24, 7.18),
    "424": (51.18, 7.35), "425": (51.34, 7.04), "426": (51.17, 7.07),
    "427": (51.16, 7.02), "428": (51.18, 7.19), "429": (51.14, 7.22),
    "441": (51.51, 7.47), "442": (51.49, 7.49), "443": (51.55, 7.45),
    "445": (51.58, 7.42), "446": (51.54, 7.20), "447": (51.48, 7.22),
    "448": (51.48, 7.16),
    "451": (51.46, 7.01), "452": (51.43, 7.04), "453": (51.49, 7.03),
    "454": (51.43, 6.88), "455": (51.39, 7.20), "456": (51.61, 7.20),
    "457": (51.66, 7.15), "458": (51.52, 7.09), "459": (51.57, 6.98),
    "460": (51.49, 6.86), "461": (51.52, 6.86), "462": (51.54, 6.93),
    "463": (51.84, 6.86), "464": (51.66, 6.62), "465": (51.58, 6.72),
    "470": (51.43, 6.76), "471": (51.49, 6.76), "472": (51.39, 6.75),
    "474": (51.46, 6.61), "475": (51.75, 6.25), "476": (51.55, 6.30),
    "477": (51.34, 6.59), "478": (51.34, 6.55), "479": (51.33, 6.38),
    "481": (51.96, 7.63), "482": (51.83, 7.28), "483": (51.88, 7.55),
    "484": (52.26, 7.44), "485": (52.18, 7.20), "486": (51.95, 7.17),
    "487": (51.98, 7.25),
    "494": (52.27, 7.72), "495": (52.21, 7.83),
    "501": (50.92, 6.66), "502": (50.94, 6.81), "503": (50.83, 6.87),
    "506": (50.94, 6.96), "507": (50.98, 6.94), "508": (50.94, 6.91),
    "509": (50.91, 6.93), "510": (50.97, 7.01), "511": (50.93, 7.04),
    "513": (51.05, 7.02), "514": (50.99, 7.14), "515": (50.92, 7.35),
    "516": (51.05, 7.52), "517": (51.02, 7.42),
    "520": (50.78, 6.08), "521": (50.82, 6.14), "522": (50.79, 6.24),
    "523": (50.80, 6.48), "524": (50.94, 6.30), "525": (51.05, 6.15),
    "531": (50.74, 7.10), "532": (50.73, 7.13), "533": (50.70, 6.98),
    "536": (50.67, 7.20), "537": (50.80, 7.20), "538": (50.82, 7.15),
    "539": (50.62, 6.75),
    "570": (50.88, 8.02), "572": (50.92, 8.02), "573": (51.08, 7.95),
    "574": (51.03, 7.85), "575": (50.80, 7.95),
    "580": (51.37, 7.46), "581": (51.36, 7.52), "582": (51.35, 7.36),
    "583": (51.33, 7.33), "584": (51.44, 7.35), "585": (51.22, 7.63),
    "586": (51.38, 7.69), "587": (51.42, 7.78), "588": (51.24, 7.82),
    "590": (51.67, 7.82), "591": (51.59, 7.68), "592": (51.76, 7.95),
    "593": (51.72, 7.56), "594": (51.55, 7.95), "595": (51.62, 8.22),
    "597": (51.40, 8.06), "598": (51.35, 8.20), "599": (51.35, 8.55),
}

# Резервные координаты по всем 94 2-значным индексным зонам Германии (01–99)
DE_PLZ2_COORDS = {
    "01": (51.05, 13.74), "02": (51.18, 14.42), "03": (51.76, 14.33), "04": (51.34, 12.37),
    "06": (51.48, 11.97), "07": (50.88, 11.80), "08": (50.72, 12.49), "09": (50.83, 12.92),
    "10": (52.52, 13.40), "12": (52.45, 13.45), "13": (52.58, 13.38), "14": (52.39, 13.06),
    "15": (52.35, 14.05), "16": (52.75, 13.45), "17": (53.56, 13.26), "18": (54.09, 12.10),
    "19": (53.64, 11.40), "20": (53.55, 9.99), "21": (53.45, 9.95), "22": (53.59, 10.05),
    "23": (53.87, 10.69), "24": (54.32, 10.12), "25": (53.90, 9.45), "26": (53.14, 8.21),
    "27": (53.30, 8.85), "28": (53.08, 8.80), "29": (52.75, 10.15), "30": (52.38, 9.73),
    "31": (52.15, 9.85), "32": (52.11, 8.67), "33": (51.90, 8.53), "34": (51.31, 9.48),
    "35": (50.65, 8.68), "36": (50.65, 9.68), "37": (51.54, 9.92), "38": (52.27, 10.53),
    "39": (52.12, 11.63), "40": (51.23, 6.77), "41": (51.18, 6.44), "42": (51.26, 7.15),
    "44": (51.51, 7.47), "45": (51.46, 7.01), "46": (51.54, 6.86), "47": (51.43, 6.76),
    "48": (51.96, 7.63), "49": (52.28, 8.05), "50": (50.94, 6.96), "51": (50.99, 7.14),
    "52": (50.78, 6.08), "53": (50.74, 7.10), "54": (49.75, 6.64), "55": (49.99, 8.25),
    "56": (50.36, 7.59), "57": (50.88, 8.02), "58": (51.37, 7.46), "59": (51.67, 7.82),
    "60": (50.11, 8.68), "61": (50.23, 8.62), "63": (50.08, 9.00), "64": (49.87, 8.65),
    "65": (50.08, 8.24), "66": (49.24, 7.00), "67": (49.48, 8.20), "68": (49.49, 8.47),
    "69": (49.40, 8.67), "70": (48.78, 9.18), "71": (48.82, 9.15), "72": (48.50, 9.05),
    "73": (48.74, 9.65), "74": (49.14, 9.21), "75": (48.89, 8.69), "76": (49.01, 8.40),
    "77": (48.47, 7.94), "78": (48.00, 8.65), "79": (47.99, 7.84), "80": (48.14, 11.58),
    "81": (48.13, 11.58), "82": (47.95, 11.35), "83": (47.86, 12.13), "84": (48.40, 12.30),
    "85": (48.40, 11.55), "86": (48.37, 10.90), "87": (47.73, 10.32), "88": (47.78, 9.61),
    "89": (48.40, 9.99), "90": (49.45, 11.08), "91": (49.40, 10.85), "92": (49.44, 11.95),
    "93": (49.01, 12.10), "94": (48.65, 13.15), "95": (49.95, 11.57), "96": (49.90, 10.90),
    "97": (49.79, 9.95), "98": (50.61, 10.69), "99": (50.98, 11.03),
}

RU_TO_DE_CITY = {
    "кёльн": "Köln",
    "кельн": "Köln",
    "дюссельдорф": "Düsseldorf",
    "мюнстер": "Münster",
    "билефельд": "Bielefeld",
    "мёнхенгладбах": "Mönchengladbach",
    "дортмунд": "Dortmund",
    "ахен": "Aachen",
    "бонн": "Bonn",
    "вупперталь": "Wuppertal",
    "эссен": "Essen",
    "бергиш-гладбах": "Bergisch Gladbach",
    "бохум": "Bochum",
    "дормаген": "Dormagen",
    "зиген": "Siegen",
    "кастроп-рауксель": "Castrop-Rauxel",
    "леверкузен": "Leverkusen",
    "ален": "Ahlen",
    "арнсберг": "Arnsberg",
    "ботроп": "Bottrop",
    "верне": "Werne",
    "гельзенкирхен": "Gelsenkirchen",
    "гревен": "Greven",
    "дорстен": "Dorsten",
    "дуйсбург": "Duisburg",
    "золинген": "Solingen",
    "кирххеллен": "Kirchhellen",
    "крефельд": "Krefeld",
    "моншау": "Monschau",
    "нойс": "Neuss",
    "ойскирхен": "Euskirchen",
    "райне": "Rheine",
    "рекклингхаузен": "Recklinghausen",
    "ремшайд": "Remscheid",
    "фельберт": "Velbert",
    "хаген": "Hagen",
    "хаттинген": "Hattingen",
    "херне": "Herne",
    "шверте": "Schwerte",
    "ахаус": "Ahaus",
    "ашеберг": "Ascheberg",
    "бад-зальцуфлен": "Bad Salzuflen",
    "бад-мюнстерайфель": "Bad Münstereifel",
    "боркен": "Borken",
    "бохольт": "Bocholt",
    "брюль": "Brühl",
    "варендорф": "Warendorf",
    "велен": "Velen",
    "винтерберг": "Winterberg",
    "виттен": "Witten",
    "гронау": "Gronau",
    "гютерсло": "Gütersloh",
    "даттельн": "Datteln",
    "детмольд": "Detmold",
    "динслакен": "Dinslaken",
    "дюрен": "Düren",
    "зигбург": "Siegburg",
    "зост": "Soest",
    "изерлон": "Iserlohn",
    "кевелар": "Kevelaer",
    "косфельд": "Coesfeld",
    "ленгерих": "Lengerich",
    "люденшайд": "Lüdenscheid",
    "люнен": "Lünen",
    "марль": "Marl",
    "меттман": "Mettmann",
    "минден": "Minden",
    "мюльхайм-ан-дер-рур": "Mülheim an der Ruhr",
    "мёрс": "Moers",
    "оберхаузен": "Oberhausen",
    "падерборн": "Paderborn",
    "расфельд": "Raesfeld",
    "ратинген": "Ratingen",
    "тельгте": "Telgte",
    "тросдорф": "Troisdorf",
    "унна": "Unna",
    "фирзен": "Viersen",
    "хальтерн-ам-зе": "Haltern am See",
    "хамм": "Hamm",
    "херфорд": "Herford",
    "штадтлон": "Stadtlohn",
    "штольберг": "Stolberg",
    "дюльмен": "Dülmen",
    "зельм": "Selm",
    "зенден": "Senden",
    "зенденхорст": "Sendenhorst",
    "людингхаузен": "Lüdinghausen",
    "нордкирхен": "Nordkirchen",
    "ноттульн": "Nottuln",
    "ольфен": "Olfen",
    "остбеверн": "Ostbevern",
    "охтруп": "Ochtrup",
    "реда-виденбрюкк": "Rheda-Wiedenbrück",
    "реде": "Rhede",
    "рекен": "Reken",
    "розендаль": "Rosendahl",
    "теккленбург": "Tecklenburg",
    "штайнфурт": "Steinfurt",
    "эмсдеттен": "Emsdetten",
    "эверсвинкель": "Everswinkel",
    "хавиксбекк": "Havixbeck",
    "биллербек": "Billerbeck",
    "альтенберге": "Altenberge",
    "дренштайнфурт": "Drensteinfurt",
    "иббенбюрен": "Ibbenbüren",
    "липпштадт": "Lippstadt",
    "везель": "Wesel",
    "ксантен": "Xanten",
    "клеве": "Kleve",
    "валкенбюрг": "Valkenburg",
    "валкенбург": "Valkenburg",
    "маастрихт": "Maastricht",
    "херлен": "Heerlen",
    "керкраде": "Kerkrade",
    "ситтард": "Sittard",
    "рурмонд": "Roermond",
    "венло": "Venlo",
    "энсхеде": "Enschede",
    "хенгело": "Hengelo",
    "арнем": "Arnhem",
    "неймеген": "Nijmegen",
    "эйндховен": "Eindhoven",
    "тилбург": "Tilburg",
    "бреда": "Breda",
    "утрехт": "Utrecht",
    "амстердам": "Amsterdam",
    "роттердам": "Rotterdam",
    "гаага": "Den Haag",
}

HARD_SPAM_KEYWORDS = (
    "abgesagt", "winterpause", "fällt aus", "ausverkauft", "verschoben",
    "geannuleerd", "afgelast", "vervalt", "annulé", "annulée", "reporté",
    "urlaub", "weihnachtsurlaub", "betriebsferien", "geschlossen", "ruhetag",
    "kein flohmarkt", "kein trödel",
    "ü60", "seniorentreff", "schrottwichteln",
    "nachtwächter", "musikschule", "instagram-algorithmus",
    "weihnachtsfeier im drk", "kulturnacht", "stadt-dialog", "ehrenamtsbörse", "kunst im rahaus", "kunst im rathaus",
    "für singles", "singleparty", "singletreff", "single-dinner", "silvesterparty",
    "frühstückstreffen", "dating", "speeddating", "ü30 party", "ü40 party",
    "ratssitzung", "ausschuss", "sitzung des", "sprechstunde", "blutspende",
    "müllabfuhr", "schadstoffmobil", "impftermin",
    # Нерелевантные события DE/NL (катки, цирки, забеги, кино, концерты, мастер-классы, виджеты)
    "koopzondag", "best of idfa", "filmfestival", "cabaret", "comedy",
    "state of trance", "nieuwjaarsconcert", "workshop", "lampion maken",
    "versiering maken", "maak je eigen", "crea kidz", "schaatsclinic",
    "discoschaatsen", "kleuterschaatsen", "peuterschaatsen", "schaatsen in",
    "schaatsen bij", "ijsbaan", "schaatsbaan", " on ice", "ijsparadijs",
    "banenmarkt", "banenexpo", "banenbeurs", "geboorte event", "burnout poli",
    "buurtavond", "puzzelruil", "legpuzzelruil", "postzegelveiling",
    "paint tea", "carnavalsdisco", "carnavalsontbijt", "kikkerdag", "dag van de techniek",
    "midwinterhoorn", "borduurwerk", "privacy en cookies", "lijkt deze rommelmarkt",
    "paraview", "camperbeurs", "vakantiebeurs", "trouwbeurs", "woonbeurs",
    "motorbeurs", "huishoudbeurs", "fiets en wandelbeurs", "spirit beurs",
    "belly & baby", "master pullz", "pokedorkz", "cardmania", "cardview", "carddayz",
    "cardfanz", "bricktopia", "maakdagen", "rolschaatsen", "christmas carols",
    "tussen kunst en kerst", "verkoopexpositie", "winterlicht", "lichtkunstfestival",
    "kerstlunch", "knutseltafel", "kinderkledingruil", "kledingruil", "boekenruil",
    "clothing swap", "community swap", "winterglow vissen",
    "nieuwjaarsduik", "frisse duik", "anime gaming", "cosplay",
    "muizenjacht", "kerstvakantie in", "winterzirkus",
    "treintjes kijken", "swingend de kerst", "mehr erfahren",
    "weihnachtscircus", "kerstcircus", "eisvergnügen", "grömitzer eiszeit",
    "personen kijken momenteel", "persoon kijkt momenteel", "ijsbanen en schaatsbanen",
    "plaats dan hier", "zin om een markt", "gratis uitjes", "kerststallenroutes",
    "borgen in groningen", "santa run", "santa fun run", "fun run", "kerstwandeling", "kerstsamenzang",
    "heel veel aanbod", "mode bewonderen", "markeer zondag", "uw banner hier", "bewerbung für einen standplatz",
    "tentoonstelling", "new voices", "mondriaaan", "militaire muziek", "zet alvast in je agenda",
    "intratuin", "tuincentrum", "amsterdam light festival",
    "flohmarktladen", "regalvermietung", "shop-verkauf", "weihnachtsausstellung",
    "woon en tuinwinkel", "kerstwinkel", "bezoek onze",
    "winterfestival", "kever winterfestijn", "con-con", "carnavalssoos",
    "animation festival", "trouwbeleving",
    "annuler", "learn to skate", "groepsschaatslessen", "schaatslessen",
    "sleepover", "superjump", "mindful christmas", "christmas challenge",
    "atelier carte", "singles in", "kaffeetrinken", "wedding experience",
    "valentine special", "lovebee",
)

# Слова, которые считаются спамом ТОЛЬКО если в заголовке нет явного названия ярмарки/рынка
# (чтобы реальные ярмарки вроде «Auricher Weihnachtszauber» с катком Eisbahn или службой Gottesdienst не отбрасывались)
CONTEXT_SPAM_KEYWORDS = (
    "eisbahn", "frühstück", "lesung",
    "vorverkauf", "kartenvorverkauf", "ticketverkauf", "restkarten",
    "gottesdienst", "heilige messe", "eucharistiefeier", "rosenkranzgebet", "beichtgelegenheit",
    "schaatsen",
)

SPAM_KEYWORDS = HARD_SPAM_KEYWORDS + CONTEXT_SPAM_KEYWORDS

EXPLICIT_MARKET_TITLE_RE = re.compile(
    r"\b(?:weihnachtsmarkt|weihnachtszauber|weihnachtsdorf|weihnachtswelt|weihnachtstreff|"
    r"weihnachtszeit|weihnachtsstadt|weihnachtswäldchen|christkindl?e?s?markt|christkindchenmarkt|"
    r"adventsmarkt|adventszauber|adventsdorf|wintermarkt|winterdorf|winterzauber|winterwelt|"
    r"winterzeit|wintertraum|dülmener\s+winter|berkel-?winter|nikolausmarkt|nikolausdorf|"
    r"glühweindorf|glühweintreff|glühweinhütte|hüttenzauber|"
    r"lichtermarkt|krippenmarkt|sternlesmarkt|sternenmarkt|flohmarkt|trödelmarkt|trödel|"
    r"hallenflohmarkt|nachtflohmarkt|antikmarkt|kinderbasar|babybasar|kinderflohmarkt|kindertrödel|"
    r"bauernmarkt|hofmarkt|wochenmarkt|frischemarkt|regionalmarkt|erzeugermarkt|boerenmarkt|streekmarkt|"
    r"kunsthandwerkermarkt|handwerkermarkt|kreativmarkt|designmarkt|töpfermarkt|keramikmarkt|kunstmarkt|makersmarkt|"
    r"kerstmarkt|kerstfair|rommelmarkt|vlooienmarkt|snuffelmarkt|jaarmarkt|jahrmarkt|krammarkt|stadtfest|braderie)\b",
    re.I,
)

INDOOR_KEYWORDS = (
    "überdacht", "teilweise überdacht", "halle", "hallen", "indoor",
    "messe", "kongress", "bürgerhaus", "stadthalle", "sporthalle",
    "turnhalle", "mehrzweckhalle", "westfalenhalle", "vestlandhalle",
    "parkhaus", "einkaufszentrum", "eventcenter", "mensa", "seestadthalle",
    "schützenhalle", "ladenpassage", "trödelhalle", "trödelscheune",
    "wetterunabhängig", "overdekt", "binnen", "sporthal", "evenementenhal",
    "beurshal", "megaland", "mecc", "ijsselhallen", "brabanthallen", "jaarbeurs",
    "couvert", "couverte", "intérieur", "interieur", "beursgebouw", "luxexpo",
    "крытой", "в залах", "павильон",
)

CHRISTMAS_KEYWORDS = (
    "weihnacht", "advent", "nikolaus", "christkind", "christmarkt", "glühwein",
    "winterdorf", "winterzauber", "winterwelt", "winterzeit", "dülmener winter", "berkel-winter",
    "hüttenzauber", "lichtermarkt", "sternenmarkt", "krippenmarkt",
    "wintermarkt", "kerstmarkt", "kerststad", "kerstbraderie", "kerstsfeer",
    "kerstwereld", "kersteditie", "kerstfabriek", "veldkerst", "kerstparade",
    "kerstfair", "kerstdorp", "kerstweekend", "kerstopenstelling", "kerstshoppen",
    "kerst in ", "kerst op ", "kerst bij ",
    "winterfair", "winterwonderland", "winter wonderland", "winterdroom", "wintertraum",
    "winterpaleis", "winterparadijs", "winterplein", "winterspektakel",
    "winterwarmte", "winterwärme", "winterliches", "winters ", "winterburg",
    "winterweken", "winterwochen", "brabantse winter", "decemberdagen",
    "magisch maastricht", "dickens", "kaarslicht", "ijsbeelden",
    "marché de noël", "marche de noel", "marchés de noël", "village de noël", "village de noel",
    "plaisirs d'hiver", "winterpret", "winterland", "winterlights", "wintergloed",
    "gentse winterfeesten", "chrëschtmaart", "chreschtmaart", "wantermaart", "niklosmaart",
    "christmas", "x-mas", "xmas", "рождествен", "новогодн",
)

FAIR_KEYWORDS = (
    "jahrmarkt", "volksfest", "kirmes", "stadtfest", "frühjahrsmarkt",
    "herbstmarkt", "neujahrsmarkt", "ostermarkt", "pfingstmarkt",
    "verkaufsoffen", "schützenfest", "weinfest", "streetfood",
    "krammarkt", "rummel",
    "karneval", "fasching", "fastnacht", "weiberfastnacht", "rosenmontag", "rosenmontagszug", "rosenmontagsumzug", "karnevalsumzug", "faschingsumzug", "fastnachtsumzug", "karnevalszug", "carnavalsoptocht", "lichtjesoptocht", "optocht", "osterfeuer",
    "frühlingsfest", "herbstfest", "sommerfest", "open air", "open-air",
    "jaarmarkt", "braderie", "stadsfeest", "kermis", "carnaval", "vrijmarkt", "koningsdag",
    "boerenmarkt", "lentemarkt", "lentefair", "lente fair", "voorjaarsfair",
    "gezinsmarkt", "sunday market", "avondmarkt", "streekmarkt",
    "fantasymarkt", "zadenmarkt", "cadeaumarkt", "museum market",
    "foodfestival", "bierfestival", "whiskyfest", "tea festival",
    "chocolade festival", "festival markt", "japanse markt",
    "fête foraine", "fete foraine", "kermesse", "ducasse", "schueberfouer", "oktavmäertchen",
    "design gipfel", "designfestival", "designmarkt", "kreativmarkt",
)

FLOHMARKT_KEYWORDS = (
    "flohmarkt", "trödel", "antik", "secondhand", "second-hand", "second hand",
    "kinderbasar", "basar", "kleidermarkt", "börse", "mädelsflohmarkt",
    "nachtflohmarkt", "hallenflohmarkt", "hoftrödel", "garagenflohmarkt",
    "schallplatten", "spielzeug", "modellbahn",
    "filmbörse", "comic", "retro games", "kleiderwirbel", "mädchen klamotte", "mädchenklamotte", "mädelsklamotte", "frauenflohmarkt", "keine neuware", "vlooien-", "verzamelmarkt",
    "rommelmarkt", "vlooienmarkt", "vooienmarkt", "kofferbakmarkt", "kofferbak",
    "curiosa", "brocante", "verzamelbeurs", "tweedehands",
    "boekenmarkt", "boekenbeurs", "boekverkoop", "platenbeurs", "platenmarkt",
    "vinyl", "snuffelmarkt", "vintage", "bazaar", "kledingbeurs",
    "neuzelbeurs", "carbootsale", "car boot", "bric à brac", "bric-a-brac",
    "collectors", "mineralenbeurs", "ansichtkaartenbeurs", "makersmarkt", "maker market",
    "creamarkt", "creabeurs", "ruilclub", "ruilbeurs", "stadjersmarkt", "antiek",
    "ij-hallen", "zwartemarkt", "zwarte markt",
    "modelspoor", "modelauto", "treinenbeurs", "muntenbeurs", "coin fair",
    "militariabeurs", "kaartenbeurs", "kristalbeurs", "handwerkbeurs",
    "miniaturenbeurs", "spellenbeurs", "lucifersbeurs",
    "vide-grenier", "vide-greniers", "vide grenier", "vide-dressing", "vide dressing",
    "marché aux puces", "marche aux puces", "floumaart", "antiquités", "antiquites", "bouquinistes",
)

STRICT_FLOH_TITLE_WORDS = (
    "flohmarkt", "floh- und trödelmarkt", "trödelmarkt", "trödel",
    "kleidermarkt", "mädelsflohmarkt", "mädchenklamotte", "mädelsklamotte", "frauenflohmarkt", "keine neuware", "nachtflohmarkt", "vlooien-", "verzamelmarkt",
    "hallenflohmarkt", "modellbahn", "schallplatten", "filmbörse",
    "rommelmarkt", "kerstrommelmarkt", "vlooienmarkt", "vooienmarkt",
    "kofferbakmarkt", "brocante", "snuffelmarkt", "antiekmarkt", "vintage",
    "neuzelbeurs", "boekenbeurs", "platenmarkt", "platenbeurs", "vinylmarkt",
    "kledingbeurs", "carbootsale", "bazaar", "ij-hallen",
    "vide-grenier", "vide-greniers", "vide grenier", "vide-dressing", "marché aux puces", "marche aux puces", "floumaart",
)

KIDS_KEYWORDS = (
    "kinderflohmarkt", "kindertrödel", "kindertroedel", "kinderbasar",
    "babybasar", "babyflohmarkt", "baby- und kind", "baby- & kind",
    "baby und kind", "baby & kind", "kindersachen", "kinderkleider",
    "kinderbekleidung", "kinderkleidung", "kinder- und baby", "kinder & baby",
    "kinder-flohmarkt", "kinder-trödel", "kinder-basar", "kinder-kleider",
    "spielzeugbasar", "spielzeugflohmarkt",
    "bambiniflohmarkt", "bambinibasar", "zwergenbasar", "zwergenmarkt",
    "mäusebasar", "kiddybörse", "kidsflohmarkt", "kidsbasar",
    "rund ums kind", "alles fürs kind", "alles für das kind",
    "kinderkledingbeurs", "kinderkledingmarkt", "kinderbeurs", "kinderrommelmarkt",
    "kindervlooienmarkt", "babybeurs", "speelgoedbeurs", "speelgoedmarkt", "tweedehandsbeurs gezinsbond",
    "bourse aux jouets", "bourse puériculture", "bourse puericulture", "puériculture", "vêtements enfants",
    "детск",
)

MODEL_EXCLUDE_FOR_KIDS = (
    "modellbahn", "modelleisenbahn", "modellbau", "modelspoor", "modellauto", "modellspielzeug",
)

FARMERS_WEEKLY_KEYWORDS = (
    "wochenmarkt", "frischemarkt", "weekmarkt", "warenmarkt",
    "wöchentlicher", "wöchentliche", "wöchentlich", "wekelijkse", "wekelijks",
    "marché hebdomadaire", "marche hebdomadaire", "wochenmaart", "marché matinal",
)

FARMERS_KEYWORDS = (
    "bauernmarkt", "bauern- und", "hofmarkt", "hofladen", "regionalmarkt",
    "erzeugermarkt", "landmarkt", "frischemarkt", "wochenmarkt", "weekmarkt",
    "warenmarkt", "ökomarkt", "biomarkt", "bio-markt", "genussmarkt",
    "schlemmermarkt", "feinschmeckermarkt", "spargelmarkt", "erdbeermarkt",
    "apfelmarkt", "erntedankmarkt", "erntemarkt", "fischmarkt", "käsemarkt",
    "boerenmarkt", "streekmarkt", "streekproductenmarkt", "oogstmarkt",
    "boerderijmarkt", "biologische markt", "versmarkt", "pure markt",
    "marché fermier", "marche fermier", "marché du terroir", "marche du terroir",
    "marché bio", "marche bio", "marché hebdomadaire", "marche hebdomadaire",
    "producteurs locaux", "bauerenmaart", "wochenmaart",
    "фермер",
)

CRAFT_KEYWORDS = (
    "kunsthandwerkermarkt", "kunsthandwerk", "handwerkermarkt", "handwerker-markt",
    "kreativmarkt", "kreativ-markt", "kreativmesse", "kreativbörse",
    "designmarkt", "design-markt", "design gipfel", "designfestival",
    "töpfermarkt", "toepfermarkt", "keramikmarkt", "kunstmarkt", "künstlermarkt",
    "kunst- und handwerk", "kunst & handwerk", "kunst und handwerk",
    "kunst & creatie", "kunst en creatie", "kunst- en creatie",
    "makersmarkt", "maker market", "makers market", "creamarkt", "creabeurs",
    "handgemacht", "handmade", "handgemaakt", "handwerkbeurs", "ambachtsmarkt",
    "manufakturmarkt", "geschenkemarkt", "kunstkaufhaus", "stoffmarkt", "nähmarkt",
    "marché artisanal", "marche artisanal", "marché d'artisans", "marché des créateurs",
    "marche des createurs", "ambachtenmarkt", "kunstambacht", "marché potier", "handwierk",
    "ремесл",
)

MUNICIPAL_RELEVANT_WORDS = (
    "weihnachtsmarkt", "weihnachtsdorf", "weihnachtszauber", "weihnachtswelt",
    "weihnachtstreff", "weihnachtszeit", "weihnachtsstadt", "weihnachtswäldchen",
    "weihnachtsalm", "adventsmarkt", "adventszauber", "adventsdorf", "nikolausmarkt", "nikolausdorf",
    "christkindlmarkt", "winterdorf", "winterzauber", "winterwelt", "winterzeit",
    "wintertraum", "dülmener winter", "berkel-winter", "hüttenzauber",
    "lichtermarkt", "lichterfest", "sternenmarkt", "krippenmarkt", "glühwein",
    "kunsthandwerkermarkt", "kunstmarkt", "designmarkt", "design gipfel",
    "jahrmarkt", "volksfest", "kirmes", "stadtfest", "stadtjubiläum", "frühjahrsmarkt",
    "herbstmarkt", "neujahrsmarkt", "ostermarkt", "pfingstmarkt",
    "verkaufsoffen", "schützenfest", "weinfest", "streetfood",
    "krammarkt", "wintermarkt", "rummel", "karneval", "rosenmontag",
    "frühlingsfest", "herbstfest", "sommerfest", "osterfeuer",
) + FLOHMARKT_KEYWORDS + KIDS_KEYWORDS + FARMERS_KEYWORDS + CRAFT_KEYWORDS

BAD_MUNICIPAL_TITLE_RE = re.compile(
    r"^(?:startseite|veranstaltung|veranstaltungen|veranstaltungskalender|event|events|"
    r"termin|termine|übersicht|kalender|aktuelles|märkte|marktplatz|"
    r"ehrenamt|tourismus\s*&\s*freizeit|kunst\s+im\s+rathaus|"
    r"ausstellung\b.*|vernissage\b.*|lesung\b.*|vortrag\b.*|führung\b.*|stadtführung\b.*|"
    r"konzert\b.*|theater\b.*|kabarett\b.*|comedy\b.*|kino\b.*|film\b.*|"
    r"workshop\b.*|kurs\b.*|seminar\b.*|blutspende\b.*|sprechstunde\b.*|"
    r"stadt\s+\S+|rathaus\s+\S+|kulturbahnhof\b.*|musikschule\b.*|religio\b.*|"
    r"weitere\s+adventssamstage|[\d\s\-/+()]{6,}|"
    r"\d{1,2}\.?\s+(?:januar|februar|märz|maerz|april|mai|juni|juli|august|september|oktober|november|dezember)(?:\s+\w{3,4})?)$",
    re.I,
)

NON_STREET_WORDS = {
    "verkaufsplatz", "parkplatz", "ausstellungsplatz", "standplatz",
    "flohmarktplatz", "veranstaltungsplatz", "rundweg", "fußweg",
    "radweg", "schleichweg", "ausweg", "umweg",
}

EVENT_WORDS_NOT_STREET = (
    "flohmarkt", "trödel", "weihnacht", "christkindl", "adventskalender", "jahrmarkt", "basar", "börse", "kirmes", "stadtfest",
)

MARKET_TITLE_WORDS = (
    "markt", "floh", "trödel", "basar", "börse", "messe", "fest",
    "kirmes", "advent", "weihnacht", "nikolaus", "klamotte", "antik",
    "vinyl", "bücher", "kleider", "kinder", "design", "gipfel",
    "preußenstadion", "stadion", "konzert", "singen", "karneval", "ярмар", "рынок", "барахол",
)

GERMAN_DATE_RE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(20\d{2})\b")
FULL_DATE_RANGE_RE = re.compile(
    r"\b(\d{1,2})\.(\d{1,2})\.(20\d{2})\s*(?:[–—-]|\bbis\b|\bt/m\b|\btot(?:\s+en\s+met)?\b)\s*(\d{1,2})\.(\d{1,2})\.(20\d{2})\b",
    re.I,
)
NL_DASH_RANGE_RE = re.compile(
    r"\b(\d{1,2})-(\d{1,2})-(20\d{2})\s*(?:[–—-]|\bbis\b|\bt/m\b|\btot(?:\s+en\s+met)?\b)\s*(\d{1,2})-(\d{1,2})-(20\d{2})\b",
    re.I,
)
DATE_RANGE_SHORT_RE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.?\s*(?:[–—-]|\bbis\b)\s*(\d{1,2})\.(\d{1,2})\.?(?:\s*(20\d{2}))?\b", re.I)
TIME_RE = re.compile(r"(?<!\d\.)\b([0-2]?\d[:.][0-5]\d)(?!\.\d)\s*(?:[-–—]|bis|до)\s*([0-2]?\d[:.][0-5]\d)(?!\.\d)\b", re.I)
TIME_UHR_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*Uhr\s*(?:[-–—]|bis)\s*(\d{1,2})(?::(\d{2}))?\s*Uhr\b", re.I)
TIME_SHORT_UHR_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*[-–—]\s*(\d{1,2})(?::(\d{2}))?\s*Uhr\b", re.I)
BEGINN_ENDE_TIME_RE = re.compile(r"\bbeginn\s*(\d{1,2})[:.](\d{2})\s*[/\-–—\s]+ende\s*(\d{1,2})[:.](\d{2})\b", re.I)
SINGLE_TIME_UHR_RE = re.compile(r"\b(?:ab\s+)?(\d{1,2})[:.](\d{2})\s*Uhr\b|\b(?:ab\s+)(\d{1,2})\s*Uhr\b", re.I)
BARE_TIME_LINE_RE = re.compile(r"^\s*(?:ab\s+|von\s+)?(\d{1,2})[:.](\d{2})(?:\s*(?:[-–—]|bis)\s*(\d{1,2})[:.](\d{2}))?(?:\s*Uhr)?[.,]?\s*$", re.I)
PLZ_CITY_RE = re.compile(r"\b(\d{5})[\s,\-–]+([A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-/() ]{1,45})")

STREET_RE = re.compile(
    r"\b((?:(?:[Aa]n\s+der|[Aa]m|[Aa]uf\s+der|[Aa]uf\s+dem|[Ii]m|[Ii]n\s+der|[Uu]nter\s+den|[Vv]or\s+dem|[Zz]u\s+den|[Zz]um|[Zz]ur)\s+)?"
    r"(?:[A-ZÄÖÜ][a-zäöüß\-]+\s+)?"
    r"[A-ZÄÖÜ][a-zäöüß\-]*(?:[Ss]traße|[Ss]trasse|[Ss]tr\.|[Ww]eg|[Pp]latz|[Aa]llee|[Rr]ing|[Dd]amm|[Cc]haussee|[Gg]asse|(?<![äÄ])[Uu]fer|[Bb]rücke|[Bb]ruecke|[Zz]iegelei)\b"
    r"(?:\s+[1-9]\d{0,3}(?!\d)[a-zA-Z]?(?!\w))?)"
)

STREET_WITH_NUM_RE = re.compile(
    r"\b((?:(?:[Aa]n\s+der|[Aa]m|[Aa]uf\s+der|[Aa]uf\s+dem|[Ii]m|[Ii]n\s+der)\s+)?"
    r"(?:[A-ZÄÖÜ][a-zäöüß\-]+\s+)?"
    r"[A-ZÄÖÜ][a-zäöüß\-]{2,}(?:kamp|garten|feld|berg|heide|tor|hof|park|pfad|steig|stiege|bogen|winkel|gürtel|promenade)"
    r"\s+[1-9]\d{0,3}(?!\d)[a-zA-Z]?(?!\w))"
)

LANDMARK_RE = re.compile(
    r"\b(Marktplatz|Kirchplatz|Rathausplatz|Schlossplatz|Domplatz|Prinzipalmarkt|Aegidiimarkt|"
    r"Überwasserkirche|Lambertikirchplatz|Mühlenhof|Alter\s+Markt|Roncalliplatz|Heumarkt|Neumarkt|"
    r"Rudolfplatz|Hansaplatz|CentrO|Preußenstadion|Franz-Rohls-Platz|Jakobikirche|St\.\s*Lamberti|"
    r"Anna\s+Katharina|Walkenbrückentor|Bürgerhalle|"
    r"Stadthalle\s+(?!Samstag\b|Sonntag\b|Montag\b|Dienstag\b|Mittwoch\b|Donnerstag\b|Freitag\b|die\b|der\b|das\b|und\b|mit\b|in\b|im\b|am\b|an\b|auf\b|Wand\b|alle\b)[A-ZÄÖÜ][a-zäöüß\-]+|"
    r"Westfalenhalle[n]?|Vestlandhalle|Zentralhallen|Halle\s+Münsterland|Jahrhunderthalle|"
    r"Sauerlandhalle|Eissporthalle|Halle\s+Gartlage|Veltins\s+Arena|Grotenburg[-\s]Stadion|"
    r"Trabrennbahn|Pferderennbahn|Rennbahn|Autokino|MediaPark|Kurpark|Schützenplatz|Schützenhalle|"
    r"Festplatz|Kirmesplatz|Ruhr[-\s]Universität|Ruhr\s+Uni|Messehalle|Areal\s+Böhler|"
    r"Schloss\s+Bad\s+[A-ZÄÖÜ][a-zäöüß\-]+|"
    r"Schloss\s+(?!alle\b|Bad\b|und\b|mit\b|in\b|im\b|am\b|an\b|auf\b|die\b|der\b|das\b|Weihnachtsmarkt\b|Weihnachts\w*\b|Romantischer\b)[A-ZÄÖÜ][a-zäöüß\-]+|"
    r"Burg\s+(?!alle\b|und\b|mit\b|in\b|im\b|am\b|an\b|auf\b|die\b|der\b|das\b)[A-ZÄÖÜ][a-zäöüß\-]+|"
    r"Möbel\s+Roller|Möbel\s+Ostermann|POCO|IKEA|Edeka\s+Center|Kaufland|Marktkauf|Globus|toom|OBI|Bauhaus|Hagebaumarkt|Hornbach|Real)\b",
    re.I,
)

BAD_TITLE_RE = re.compile(
    r"^\[?\s*(alle\s+)?(mehr(\s+(informatie|info|erfahren))?|details|info|karte|weiterlesen|bekijk(\s+(meer|evenement|details))?|toon\s+info|meer(\s+info)?|favorite_border|city|veranstaltung|veranstaltungen|подробности|privacy|facebook|newsletter|la\s+newsletter\b.*|plus\s+de\s+filtres|tous\s+les\s+(?:lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche)s?|nach\s+weihnachten\s+geöffnet\b.*|geöffnet\s+nach\s+weihnachten\b.*|distance|province|belgique|bruxelles|adresse|vendredi|samedi|dimanche|décembre|decembre|janvier|février|fevrier|mars|avril|vandaag|vandaag\s+gesloten|dans\s+la\s+même\s+catégorie|que\s+faire\s+à\s+proximité\??|suivez\s+quefaire\.be.*|\[email\s+protected\])\s*\]?$",
    re.I,
)
JUNK_BETEP_RE = re.compile(
    r"\(?\s*сайт организатора[^)]*\)?|\(?\s*откроется в новой вкладке\s*\)?",
    re.I,
)

GERMAN_MONTHS = {
    "januar": 1, "februar": 2, "märz": 3, "maerz": 3, "april": 4,
    "mai": 5, "juni": 6, "juli": 7, "august": 8,
    "september": 9, "oktober": 10, "november": 11, "dezember": 12,
    # Нидерландские названия и сокращения месяцев
    "januari": 1, "jan": 1,
    "februari": 2, "feb": 2,
    "maart": 3, "mrt": 3,
    "apr": 4,
    "mei": 5,
    "juni": 6, "jun": 6,
    "juli": 7, "jul": 7,
    "augustus": 8, "aug": 8,
    "sep": 9, "sept": 9,
    "oktober": 10, "okt": 10,
    "nov": 11,
    "december": 12, "dec": 12, "dez": 12, "mär": 3, "mrz": 3,
    # Французские названия и сокращения месяцев (BE / LU)
    "janvier": 1, "janv": 1,
    "février": 2, "fevrier": 2, "févr": 2, "fevr": 2,
    "mars": 3,
    "avril": 4, "avr": 4,
    "juin": 6,
    "juillet": 7, "juil": 7,
    "août": 8, "aout": 8,
    "septembre": 9,
    "octobre": 10,
    "novembre": 11,
    "décembre": 12, "decembre": 12, "déc": 12,
}

NL_WEEKDAY_RE = re.compile(
    r"\b(?:maandag|dinsdag|woensdag|donderdag|vrijdag|zaterdag|zondag|ma|di|wo|do|vr|za|zo)\b",
    re.I,
)
NL_SLASH_DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(20\d{2})\b")
ISO_DATE_RE = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")
_MONTH_NAMES_PAT = "|".join(sorted(GERMAN_MONTHS.keys(), key=len, reverse=True))
GERMAN_NAMED_DATE_RE = re.compile(
    r"\b(\d{1,2})\.?\s+(" + _MONTH_NAMES_PAT + r")\.?\s+(20\d{2})\b",
    re.I,
)
GERMAN_NAMED_NO_YEAR_RE = re.compile(
    r"\b(\d{1,2})\.?\s+(" + _MONTH_NAMES_PAT + r")\.?\b",
    re.I,
)
NL_DASH_DATE_RE = re.compile(r"\b(\d{1,2})-(\d{1,2})-(20\d{2})\b")
NL_SHORT_DASH_DATE_RE = re.compile(r"\b([0-3]\d)-([01]\d)(?!-\d|\.)\b")
NL_VANDAAG_UNTIL_RE = re.compile(
    r"\bvandaag\s*(?:t/m|tot\s+en\s+met|tot)\s*(\d{1,2})\.?\s+(" + _MONTH_NAMES_PAT + r")\.?(?:\s*['’]?(20\d{2}))?\b",
    re.I,
)
NL_CROSS_MONTH_RANGE_RE = re.compile(
    r"\b(\d{1,2})(?:er|\.)?\s+(" + _MONTH_NAMES_PAT + r")\.?(?:\s*(20\d{2}))?\s*(?:t/m|tot\s+en\s+met|tot|bis|au|jusqu['’]au|[–—-])\s*(\d{1,2})(?:er|\.)?\s+(" + _MONTH_NAMES_PAT + r")\.?(?:\s*(20\d{2}))?\b",
    re.I,
)
NL_SAME_MONTH_RANGE_RE = re.compile(
    r"\b(\d{1,2})(?:er|\.)?\s*(?:t/m|tot\s+en\s+met|tot|bis|au|et|en|und|\+|[–—-])\s*(\d{1,2})(?:er|\.)?\s+(" + _MONTH_NAMES_PAT + r")\.?(?:\s*['’]?(20\d{2}|\d{2}))?\b",
    re.I,
)
NL_PLZ_CITY_RE = re.compile(r"\b(\d{4}\s?[A-Z]{2})[\s,\-–]+([A-Z][A-Za-zÀ-ÿ\-/() ']{1,42})")
NL_STREET_RE = re.compile(
    r"\b([A-ZÀ-ÿ][a-zà-ÿ\-]+(?:straat|laan|plein|weg|kade|singel|gracht|dreef|pad|hof|baan)(?:\s*\d{1,4}[a-zA-Z]?)?)\b"
)
NL_LANDMARK_RE = re.compile(
    r"\b(Gemeentegrot|Fluweelengrot|MergelRijk|Wilhelminagrot|Kerststad\s+Valkenburg|"
    r"Vrijthof|Marktplein|MECC\s+Maastricht|MECC|Brabanthallen|Jaarbeurs|IJsselhallen|Megaland)\b",
    re.I,
)
BE_PLZ_CITY_RE = re.compile(r"\b(?!20[23]\d\b)([1-9]\d{3})\s+([A-ZÀ-ÿ][A-Za-zÀ-ÿ\'\- ]{1,38})")
LU_PLZ_CITY_RE = re.compile(r"\b(?:L-)?(?!20[23]\d\b)([1-9]\d{3})\s+([A-ZÀ-ÿ][A-Za-zÀ-ÿ\'\- ]{1,38})")
FR_NL_STREET_RE = re.compile(
    r"\b((?:Rue|Avenue|Place|Boulevard|Chaussée|Chaussee|Quai|Grand-Place|Parvis|Allée|Esplanade)\s+[A-ZÀ-ÿa-zà-ÿ0-9\'\- ]{3,40}|"
    r"[A-ZÀ-ÿ][a-zà-ÿ\-]+(?:straat|laan|plein|weg|steenweg|kaai|dreef|markt|baan|kade|gracht)(?:\s*\d{1,4}[a-zA-Z]?)?)\b"
)
BE_LU_LANDMARK_RE = re.compile(
    r"\b(Grand-Place|Grote\s+Markt|Groenplaats|Sint-Baafsplein|Korenmarkt|Place\s+Saint-Lambert|"
    r"Place\s+d['’]Armes|Place\s+de\s+la\s+Constitution|Place\s+de\s+Paris|Place\s+Sainte-Catherine|"
    r"Kolonel\s+Dusartplein|Ladeuzeplein|Jeu\s+de\s+Balle|Vossenplein|Luxexpo|Brussels\s+Expo|Flanders\s+Expo|Antwerp\s+Expo)\b",
    re.I,
)

RU_MONTHS = {
    "января": 1, "янв": 1,
    "февраля": 2, "фев": 2,
    "марта": 3, "мар": 3,
    "апреля": 4, "апр": 4,
    "мая": 5, "май": 5,
    "июня": 6, "июн": 6,
    "июля": 7, "июл": 7,
    "августа": 8, "авг": 8,
    "сентября": 9, "сен": 9,
    "октября": 10, "окт": 10,
    "ноября": 11, "ноя": 11,
    "декабря": 12, "дек": 12,
}
RU_DATE_RANGE_RE = re.compile(
    r"\b(\d{1,2})\s+(" + "|".join(RU_MONTHS.keys()) + r")\.?\s*[–—-]\s*(\d{1,2})\s+(" + "|".join(RU_MONTHS.keys()) + r")\.?(?:\s*(20\d{2}))?\b",
    re.I,
)

CITY_STOP_RE = re.compile(
    r"\s+(?:Veranstalter|Verkaufsplatz|Parkplatz|Ausstellungsplatz|Floh|Trödel|Hallentrödel|"
    r"Volksflohmarkt|Rathaus-Flohmarkt|Antik|Weihnacht|Weiberkram|Geisweider|"
    r"Freigelände|überdacht|teilweise|Brauns|Krencky|Benu|K-Events|Höfges|Melan|DHD|"
    r"CTS-Märkte|Geide-Märkte|Rieder-Märkte|Adler-Märkte|Nori-Meier|Jomos|HECO|Zensen|"
    r"Werbe-|Verein|Hotel|Agentur|Events?|Märkte|Maerkte|Markt|GmbH|UG|GbR|Inh\.|Team|"
    r"Service|Promotion|Messe|Locatie|Binnen|Meer|Eintritt|Kostenlos|Kostenfrei|"
    r"Flohmartkt|Flohmarkthalle|Flohmärkte|Wöchentlicher|Serientermin|Marktorga|Fundgrube|"
    r"Festspielhaus|Trödelteam|Schatzkistchen|Rosenheinrich|Jeder|Jeden|Geöffnet|NICHT|"
    r"HANSEN|Gero|Friedt|Enkler|Rietz|Sehrt|Timke|Herzog|Showtechnik|Lübker|person|Udo|"
    r"Schäfer|Singh|Hofmann|Schweicher|Eventmanagement|Marktveranstaltung|Didis|"
    r"Frauenklamotte|Durus|Weiss|American|Bassi|Beauty|Veranstaltungsagentur|Keine|Firma|Marktagentur|Live|Fa\.|"
    r"ab|am|im|in|bei|von|bis|Uhr|Sa\.|So\.|Mo\.|Di\.|Mi\.|Do\.|Fr\.)\b",
    re.I,
)
# Хвосты, начинающиеся с основы слова (Flohmarkt, Frauenflohmarkt, Nord-Flohmarkt, Trödelmärkte, Schwarzmaerkte, Veranstaltungs-...).
# В CITY_STOP_RE такие слова не ловились: после альтернативы стоит \\b, а «Floh» внутри «Flohmarkt» границы слова не даёт.
CITY_STEM_RE = re.compile(
    r"\s+\S*(?:floh|trödel|troedel|schwarzm|veranstalt|antikm|weihnachtsm|plakatier)\S*.*$",
    re.I,
)
_CITY_PREFIX_WORDS = {
    "bad", "sankt", "st.", "neu", "groß", "gross", "klein", "hann.", "lutherstadt",
    "bergisch", "schwäbisch", "königs", "hohen", "ober", "unter", "nieder", "alt",
    "hansestadt", "heilbad", "ostseebad", "nordseebad", "seebad", "kloster", "markt",
    "kurort", "luftkurort", "flecken", "universitätsstadt",
}
_CITY_CONNECTORS = {
    "am", "an", "im", "in", "ob", "bei", "vor", "vorm", "vom", "zum", "zur", "der", "die", "den", "dem",
    "auf", "unter", "über", "ot", "(", "-", "/",
}
# безобидные вторые слова (части названия/района), которые не режем
_CITY_KEEP_SECOND = {"land", "tiengen", "nahe", "süd", "nord", "ost", "west", "mitte", "altstadt", "stadt"}


def _is_city_connector(tok: str) -> bool:
    low = tok.lower()
    return low in _CITY_CONNECTORS or len(low) == 1 or bool(re.match(r"^[a-zäöü]{1,2}\.", low))


def collapse_city_tail(city: str, aggressive: bool = False) -> str:
    """Отсекает хвост-организатора после названия города («Bad Dürkheim Andreas Hövelmeyer Neu» -> «Bad Dürkheim»).
    Допустимые хвосты: «am Main», «an der Weinstraße», «a.d. Isar», «(Bergstraße)», «OT ...» —
    связки плюс одно слово-название. aggressive=True режет и двухсловные остатки; нужен для источников,
    где за городом сразу идёт текст организатора (marktcom, meine-flohmarkt-termine, krencky, brauns)."""
    tokens = (city or "").replace(";", " ").split()
    if len(tokens) < 2:
        return " ".join(tokens)
    if normalize_de_ascii(" ".join(tokens).lower()) in CITY_COORDS:
        return " ".join(tokens)
    n_pref = 2 if tokens[0].lower() in _CITY_PREFIX_WORDS else 1
    if len(tokens) <= n_pref:
        return " ".join(tokens)
    head = tokens[:n_pref]
    rest = tokens[n_pref:]
    if rest[0].startswith("(") or _is_city_connector(rest[0]):
        keep, k = [], 0
        while k < len(rest) and (_is_city_connector(rest[k]) or rest[k].startswith("(")) and not re.search(r"\d", rest[k]):
            keep.append(rest[k]); k += 1
        if k < len(rest) and not re.search(r"\d", rest[k]) and not (keep and keep[-1].startswith("(")):
            keep.append(rest[k])
        return " ".join(head + keep)
    if any(re.search(r"\d", t) for t in rest):
        return " ".join(head)
    if len(rest) == 1 and rest[0].lower() in _CITY_KEEP_SECOND:
        return " ".join(tokens)
    if aggressive or len(rest) >= 2:
        return " ".join(head)
    return " ".join(tokens)


ALLCAPS_TAIL_RE = re.compile(r"\s+[A-ZÄÖÜ]{2,}(?:\s+[A-ZÄÖÜ]{2,})+.*$")

KNOWN_CITIES_BY_LEN = sorted(CITY_COORDS.keys(), key=len, reverse=True)
AMBIGUOUS_DE_CITIES = {"essen", "leer", "lage", "wehr", "halle"}
CITY_BOUNDARY_PATTERNS = []
for _known_de in KNOWN_CITIES_BY_LEN:
    if len(_known_de) < 4:
        continue
    if _known_de == "essen":
        _pat_de = re.compile(
            r"(?<!\b[Zz]um\s)(?<!\b[Bb]eim\s)(?<!\b[Ww]armes\s)(?<!\b[Ll]eckeres\s)(?<!\b[Gg]utes\s)(?<!\b[Ff]ür\s)"
            r"\bEssen\b"
            r"(?!\s*(?:und|&|trinken|Trinken|gibt|oder|gehen))",
        )
    elif _known_de in ("münster", "muenster"):
        _pat_de = re.compile(r"(?<!\b[Bb]ad\s)\b" + re.escape(_known_de) + r"\b", re.I)
    elif _known_de in AMBIGUOUS_DE_CITIES:
        _pat_de = re.compile(r"\b" + re.escape(_known_de.capitalize()) + r"\b")
    else:
        _pat_de = re.compile(r"\b" + re.escape(_known_de) + r"\b", re.I)
    CITY_BOUNDARY_PATTERNS.append((_known_de, _pat_de))
NL_CITIES_BY_LEN = sorted(NL_CITY_COORDS.keys(), key=len, reverse=True)
AMBIGUOUS_NL_CITIES = {"best", "echt", "heel", "goes", "born", "stein", "bergen", "hoorn", "houten"}
NL_CITY_BOUNDARY_PATTERNS = []
for _known in NL_CITIES_BY_LEN:
    if len(_known) < 4:
        continue
    if _known == "best":
        _pat = re.compile(r"(?<!\bDen\s)\bBest\b(?!\s+of\b)")
    elif _known == "houten":
        _pat = re.compile(
            r"(?<!\bmet\s)(?<!\bvan\s)(?<!\bde\s)(?<!\been\s)\bHouten\b"
            r"(?!\s+(?:kraam|kramen|kraampje|chalet|huisje|blokhut|speelgoed|stalletje|vloer|plank|kerst|beeld|markt))",
        )
    elif _known in AMBIGUOUS_NL_CITIES:
        _pat = re.compile(r"\b" + re.escape(_known.capitalize()) + r"\b")
    else:
        _pat = re.compile(r"\b" + re.escape(_known) + r"\b", re.I)
    NL_CITY_BOUNDARY_PATTERNS.append((_known, _pat))

NL_FOREIGN_CITY_RE = re.compile(
    r"\b(?:Manchester|Cochem|Keulen|Köln|Oberhausen|Düsseldorf|Aken|Aachen|Münster|"
    r"Antwerpen|Brugge|Brussel|Gent|Londen|Parijs|Praag|Wenen|Berlijn|"
    r"Dortmund|Essen|Duisburg|Bochum|Krefeld|Osnabrück|Bremen|Oldenburg|CentrO|Monschau|Rüdesheim)\b",
    re.I,
)

DE_FOREIGN_CITIES = {
    "bozen", "bolzano", "meran", "merano", "sterzing", "vipiteno",
    "brixen", "bressanone", "bruneck", "brunico", "lana", "eppan",
    "kaltern", "klausen", "glurns", "innichen",
    "strasbourg", "straßburg", "colmar", "mulhouse", "metz", "nancy",
    "wissembourg", "haguenau", "obernai", "riquewihr", "kaysersberg",
    "salzburg", "innsbruck", "wien", "graz", "bregenz", "dornbirn",
    "kufstein", "kitzbühel", "seefeld", "hall in tirol",
    "zürich", "basel", "bern", "luzern", "winterthur", "st. gallen",
    "schaffhausen", "aarau", "luxembourg", "luxemburg",
}
DE_FOREIGN_TITLE_RE = re.compile(
    r"\b(?:mercatino\s+di\s+natale|mercatini\s+di\s+natale|südtirol|suedtirol|eppan|vipiteno|bolzano|merano|"
    r"winterthur|messe\s+salzburg|ischler|bad\s+ischl|auböckplatz|salzkammergut|oberösterreich|steiermark|kärnten)\b",
    re.I,
)


def find_known_nl_city_in_text(text: str) -> str:
    if not text:
        return ""
    for known, pat in NL_CITY_BOUNDARY_PATTERNS:
        m = pat.search(text)
        if m:
            matched = m.group(0)
            return matched[0].upper() + matched[1:]
    return ""


BE_CITIES_BY_LEN = sorted(BE_CITY_COORDS.keys(), key=len, reverse=True)
AMBIGUOUS_BE_CITIES = {"boom", "peer", "halle", "bergen", "forest", "mol", "ath", "huy", "spa", "asse", "bree", "pelt"}
BE_CITY_BOUNDARY_PATTERNS = []
for _known_be in BE_CITIES_BY_LEN:
    if len(_known_be) < 3:
        continue
    if _known_be in AMBIGUOUS_BE_CITIES or len(_known_be) <= 3:
        _pat_be = re.compile(r"\b" + re.escape(_known_be.capitalize()) + r"\b")
    else:
        _pat_be = re.compile(r"\b" + re.escape(_known_be) + r"\b", re.I)
    BE_CITY_BOUNDARY_PATTERNS.append((_known_be, _pat_be))

LU_CITIES_BY_LEN = sorted(LU_CITY_COORDS.keys(), key=len, reverse=True)
LU_CITY_BOUNDARY_PATTERNS = []
for _known_lu in LU_CITIES_BY_LEN:
    if len(_known_lu) < 4:
        continue
    _pat_lu = re.compile(r"\b" + re.escape(_known_lu) + r"\b", re.I)
    LU_CITY_BOUNDARY_PATTERNS.append((_known_lu, _pat_lu))


def find_known_be_city_in_text(text: str) -> str:
    if not text:
        return ""
    for known, pat in BE_CITY_BOUNDARY_PATTERNS:
        m = pat.search(text)
        if m:
            return BE_CITY_CANONICAL.get(known, m.group(0)[0].upper() + m.group(0)[1:])
    return ""


def find_known_lu_city_in_text(text: str) -> str:
    if not text:
        return ""
    for known, pat in LU_CITY_BOUNDARY_PATTERNS:
        m = pat.search(text)
        if m:
            return LU_CITY_CANONICAL.get(known, m.group(0)[0].upper() + m.group(0)[1:])
    return ""


_BE_LU_FAKE_CITIES = {
    "vandaag", "vandaag gesloten", "vandaag gesloten gratis", "vandaag gesloten betaald",
    "rommelmarkten", "rommelmarkt", "samedi", "vendredi", "dimanche", "pina's", "adresse",
    "distance", "décembre", "decembre", "janvier", "février", "newsletter", "facebook",
    "belgique", "province", "privacy",
}


def clean_be_city(raw_city: str) -> str:
    c = re.sub(r"\s*\([^)]*\)", "", raw_city or "").strip(" ,.-|/:;")
    c = re.split(r"\b(?:België|Belgie|Belgique|Belgium|Hainaut|Brabant\s+wallon|Vlaams-Brabant|Oost-Vlaanderen|West-Vlaanderen|Brocante|Rommelmarkt|Vlooienmarkt|Téléphone|Telephone|Partager)\b", c, flags=re.I)[0].strip(" ,.-|/:;")
    known = find_known_be_city_in_text(c)
    res = known or c[:38]
    if res.lower().strip() in _BE_LU_FAKE_CITIES or res.lower().startswith("vandaag "):
        return ""
    if res.isupper() and len(res) > 2:
        res = res.title()
    return BE_CITY_CANONICAL.get(res.lower(), res)


def clean_lu_city(raw_city: str) -> str:
    c = re.sub(r"\s*\([^)]*\)", "", raw_city or "").strip(" ,.-|/:;")
    c = re.split(r"\b(?:Grand-Duché|Brocante|Marché|Weihnachtsmarkt|Téléphone|Telephone)\b", c, flags=re.I)[0].strip(" ,.-|/:;")
    known = find_known_lu_city_in_text(c)
    res = known or c[:38]
    if res.lower().strip() in _BE_LU_FAKE_CITIES or res.lower().startswith("vandaag "):
        return ""
    if res.isupper() and len(res) > 2:
        res = res.title()
    return LU_CITY_CANONICAL.get(res.lower(), res)


def normalize_de_ascii(s: str) -> str:
    return (
        s.lower()
        .replace("ue", "ü")
        .replace("oe", "ö")
        .replace("ae", "ä")
    )


def find_known_city_in_text(text: str) -> str:
    if not text:
        return ""
    for known, pat in CITY_BOUNDARY_PATTERNS:
        m = pat.search(text)
        if m:
            matched = m.group(0)
            return matched[0].upper() + matched[1:]
    return ""


def is_valid_de_plz(plz: str) -> bool:
    if not plz or len(plz) != 5 or not plz.isdigit():
        return True
    p2 = plz[:2]
    return p2 not in INVALID_DE_PLZ2 and "01" <= p2 <= "99"


is_nrw_plz = is_valid_de_plz


def extract_clean_street(text: str, city: str = "") -> str:
    city_stem = re.split(r"[,(/\s\-]", (city or "").strip().lower())[0]
    for pattern in (STREET_RE, STREET_WITH_NUM_RE):
        for m in pattern.finditer(text or ""):
            cand = re.sub(r"\s+", " ", m.group(1)).strip(" ,.-")
            if re.search(r"[а-яА-ЯёЁ]", cand):
                continue
            low_c = cand.lower()
            if any(ew in low_c for ew in EVENT_WORDS_NOT_STREET) or "käufer" in low_c:
                continue
            words_clean = [re.sub(r"\W+", "", w).lower() for w in cand.split()]
            if any(w in NON_STREET_WORDS for w in words_clean):
                continue
            # Отсекаем ложные «улицы» вида «Alsfeld 19» / «Krefeld 27» / «Nürnberg 16» (город + число даты)
            if pattern is STREET_WITH_NUM_RE:
                stem_no_num = re.sub(r"\s+\d+[a-zA-Z]?$", "", low_c).strip()
                if (
                    (city_stem and (stem_no_num == city_stem or stem_no_num.endswith(" " + city_stem)))
                    or stem_no_num in CITY_COORDS
                    or normalize_de_ascii(stem_no_num) in CITY_COORDS
                ):
                    continue
            if len(cand) < 5:
                continue
            return cand[0].upper() + cand[1:]
    return ""


def extract_landmark(text: str) -> str:
    m = LANDMARK_RE.search(text or "")
    if m:
        return re.sub(r"\s+", " ", m.group(1)).strip(" ,.-")
    return ""


_DE_CITY_LOWER = {
    "am", "an", "im", "in", "ob", "bei", "vor", "vorm", "der", "die", "den",
    "dem", "des", "und", "unter", "über", "auf", "von", "vom", "zum", "zur",
    "a.d.", "i.d.", "v.d.", "b.",
}


def _format_de_city_name(name: str) -> str:
    if not name:
        return name

    def _cap_part(p: str, is_first: bool) -> str:
        low = p.lower()
        if not is_first and low in _DE_CITY_LOWER:
            return low
        if low.startswith("(") and len(low) > 1:
            return "(" + _cap_part(p[1:], True)
        return low[0].upper() + low[1:] if low else low

    out = []
    for idx, w in enumerate(name.split()):
        if "-" in w:
            parts = w.split("-")
            out.append("-".join(_cap_part(p, idx == 0 and j == 0) for j, p in enumerate(parts)))
        elif "/" in w:
            parts = w.split("/")
            out.append("/".join(_cap_part(p, idx == 0 and j == 0) for j, p in enumerate(parts)))
        else:
            out.append(_cap_part(w, idx == 0))
    return " ".join(out)


def clean_city_name(raw_city: str, strict: bool = False) -> str:
    city = html.unescape(raw_city or "").strip(" ,.-|/:;*")
    city = re.sub(
        r"^(?:Baden-Württemberg|Bayern|Brandenburg|Hessen|Mecklenburg-Vorpommern|"
        r"Niedersachsen|Nordrhein-Westfalen|Rheinland-Pfalz|Saarland|"
        r"Sachsen-Anhalt|Sachsen|Schleswig-Holstein|Thüringen)\s*[-–/:]\s*",
        "",
        city,
        flags=re.I,
    ).strip(" ,.-|/:;*")
    city = re.split(r"\s*:\s*|\s+OT\s+", city, maxsplit=1)[0].strip(" ,.-|/:;*")
    low_init = city.lower()
    low_init_uml = normalize_de_ascii(low_init)
    for known in KNOWN_CITIES_BY_LEN:
        if " " in known and (low_init == known or low_init.startswith(known + " ") or low_init_uml == known or low_init_uml.startswith(known + " ")):
            return _format_de_city_name(city[:len(known)].strip())
    city = CITY_STOP_RE.split(city)[0].strip(" ,.-|/:;*")
    city = CITY_STEM_RE.sub("", city).strip(" ,.-|/:;*")
    city = ALLCAPS_TAIL_RE.sub("", city).strip(" ,.-|/:;*")
    if strict:
        city = collapse_city_tail(city, aggressive=True)

    parts = [p.strip() for p in city.split(",") if p.strip()]
    if parts:
        city = parts[0]

    city = re.sub(r"\s*\([^)]*\)\s*(?=-)", " ", city)
    city = re.sub(r"\s+", " ", city).strip(" ,.-")

    low = city.lower()
    low_uml = normalize_de_ascii(low)
    for known in KNOWN_CITIES_BY_LEN:
        if low == known or low_uml == known:
            break
        if low.startswith(known + " ") or low_uml.startswith(known + " "):
            tail = low[len(known):].strip()
            if not tail.startswith(("-", "am ", "an ", "im ", "in ", "vor ", "ob ")):
                city = city[:len(known)].strip()
                break

    if " - " in city:
        main_p, sub_p = [x.strip() for x in city.split(" - ", 1)]
        sub_first = sub_p.split()[0] if sub_p else ""
        if sub_first:
            city = f"{main_p} - {sub_first}"
        else:
            city = main_p

    city = re.sub(r"\s+(?:Mo|Di|Mi|Do|Fr|Sa|So)\.?$", "", city).strip(" ,.-")
    city = re.sub(r"\s+(?:[A-Za-z]|a\.?\s*d\.?|i\.?\s*d\.?)$", "", city).strip(" ,.-")
    typos = {
        "regebsurg": "Regensburg",
        "bad kreuzanch": "Bad Kreuznach",
        "hann": "Hann. Münden",
        "osanbrück": "Osnabrück",
        "rothenburg o": "Rothenburg ob der Tauber",
        "rothenburg o. d": "Rothenburg ob der Tauber",
        "hamburg-st": "Hamburg",
        "berlin-prenzlauer": "Berlin",
        "haltern": "Haltern am See",
    }
    if city.lower() in typos:
        city = typos[city.lower()]
    if city.lower() in ("st", "bad", "am", "im", "an", "in", "bergisch", "schwäbisch", "schwaebisch", "wöchentlicher", "monatlicher", "jährlicher"):
        return ""
    # Выравниваем ALL CAPS и разнобой регистра («BREMEN», «Bad homburg», «Castrop-rauxel», «Frankfurt Am Main»)
    if city and (
        (city.isupper() and len(city) > 2)
        or any(
            (sub[0].islower() and sub.lower() not in _DE_CITY_LOWER)
            or (i > 0 and sub.lower() in ("am", "im", "in", "der", "an", "ob") and sub[0].isupper())
            for i, w in enumerate(city.split())
            for sub in re.split(r"[-/]", w)
            if sub and sub[0].isalpha()
        )
    ):
        city = _format_de_city_name(city)
    return city[:38]


# Районы/посёлки (Ortsteile), которые допустимо подставлять внутрь крупного/базового города
_SUB_DISTRICTS_DE = {
    "ottmarsbocholt", "bösensell", "venne", "seppenrade", "appelhülsen", "hiltrup",
    "rooxel", "gievenbeck", "wolbeck", "buldern", "rorup", "merfeld", "hiddingsel",
    "goxel", "lette", "osterwick", "darfeld", "herbern", "burgsteinfurt", "borghorst",
    "wanne-eickel", "wattenscheid", "buer", "kirchhellen", "neheim",
}


def find_district_in_text(text: str, city: str, country: str = "DE") -> str:
    """Находит в заголовке уточняющий район/посёлок (Ortsteil), например Ottmarsbocholt внутри 48308 Senden."""
    if not text or not city or (country or "DE").upper() != "DE":
        return ""
    city_low = normalize_de_ascii(city.strip().lower())
    city_base = re.split(r"[,(/]| - ", city_low)[0].strip()
    base_coords = CITY_COORDS.get(city_low) or CITY_COORDS.get(city_base)
    if not base_coords:
        return ""

    for known, pat in CITY_BOUNDARY_PATTERNS:
        if known not in _SUB_DISTRICTS_DE:
            continue
        if known == city_low or known == city_base or known in city_low:
            continue
        m = pat.search(text)
        if m:
            cand_coords = CITY_COORDS.get(known)
            if cand_coords and haversine_km(base_coords[0], base_coords[1], cand_coords[0], cand_coords[1]) <= 12.0:
                matched = m.group(0)
                return matched[0].upper() + matched[1:]
    return ""


def build_clean_venue(text: str, plz: str, city: str, street_hint: str = "", title: str = "") -> str:
    street = street_hint or extract_clean_street(text, city=city)
    landmark = extract_landmark(f"{title} {text}")
    district = find_district_in_text(title, city, country="DE") if not street else ""
    city_part = f"{plz} {city}".strip()

    parts = []
    if landmark and landmark.lower() not in (street or "").lower() and landmark.lower() not in city.lower():
        parts.append(landmark)
    if street and street.lower() not in city.lower() and (not plz or plz not in street):
        parts.append(street)
    if district and district.lower() not in (landmark or "").lower() and district.lower() not in (street or "").lower() and district.lower() not in city.lower():
        parts.append(district)
    if city_part:
        parts.append(city_part)

    return ", ".join(parts)[:120]


def short_city_label(city: str) -> str:
    s = re.sub(r"\([^)]*\)", "", city or "")
    s = re.sub(r"\s*-\s*", "-", s)
    return re.sub(r"\s+", " ", s).strip(" ,.-")


# True = полностью удалять карточки с одиночным названием торговой сети (KAUFLAND, HORNBACH и т.п.)
# False = дополнять префиксом мероприятия и городом ("Trödelmarkt Kaufland Bergkamen"), чтобы не терять реальные рынки
DROP_BARE_CHAIN_TITLES = False

HARD_DROP_TITLE_RE = re.compile(
    r"^(?:brocantes?|google|de\s+loods|xxl-editie\b.*|trödelmarkt|troedelmarkt|flohmarkt|"
    r"veranstaltung\s+bearbeiten\b.*|accueil|recherche|connexion|"
    r"annuler|annul[eé]e?|abgesagt|geannuleerd|cancelled|entfällt)$",
    re.I,
)

CHAIN_STORE_ONLY_RE = re.compile(
    r"^(?:kaufland|hornbach|media\s*markt|toom(?:\s+baumarkt)?|möbel\s+höffner|moebel\s+hoeffner|"
    r"möbel\s+roller|moebel\s+roller|möbel\s+ostermann|marktkauf|globus(?:\s+baumarkt)?|"
    r"obi|bauhaus|hagebaumarkt|real|edeka(?:\s+center)?|ikea|poco)$",
    re.I,
)

KEEP_ABBR_CANON = {
    "xxl": "XXL", "xl": "XL", "dj": "DJ", "cd": "CD", "lp": "LP", "dvd": "DVD",
    "plz": "PLZ", "wc": "WC", "e-center": "E-Center", "ikea": "IKEA", "obi": "OBI",
    "poco": "POCO", "edeka": "EDEKA", "hit": "HIT", "abb": "ABB", "pfw": "PFW",
    "adac": "ADAC", "drk": "DRK", "tsv": "TSV", "vfl": "VfL", "mec": "MEC",
    "vip": "VIP", "nrw": "NRW", "ksm": "KSM", "sms": "SMS", "tsge": "TSGE",
    "brk": "BRK", "ge": "GE", "a6": "A6", "s&m": "S&M", "ü60": "Ü60",
}

LOWER_PARTICLES = {
    "in", "im", "am", "an", "auf", "der", "die", "das", "den", "dem", "des",
    "und", "oder", "mit", "für", "fuer", "von", "vom", "zu", "zum", "zur",
    "bei", "beim", "vor", "über", "unter", "neben", "nach", "aus", "um",
    "op", "de", "het", "van", "en", "bij", "te", "aan", "met", "voor",
    "le", "la", "les", "du", "et", "à", "au", "aux", "sur", "par",
}

TITLE_TAIL_JUNK_RE = re.compile(
    r"(?:\s*[/|\-–—,:!]+\s*|\s+)(?:"
    r"findet\s+(?:jeden\s+\w+\s+)?(?:st|stat|statt).*|"
    r"findet\s+jeden\s+\w+.*|"
    r"ohne\s+anmeldung.*|"
    r"ohne\s+termin.*|"
    r"einfach\s+vorbeikommen.*|"
    r"aussteller\s+bitte.*|"
    r"veranstaltung\s+bearbeiten.*|"
    r"es\s+wird\s+mild.*|"
    r"bleibt\s+hoffentlich.*|"
    r"jeder\s+stand\s+pauschal.*|"
    r"jeden\s+(?:samstag|sonntag|freitag|donnerstag|mittwoch|dienstag|montag)\b.*|"
    r"sonntag\s+oder\s+feiertag\b.*|"
    r"(?:samstag|sonntag|freitag|donnerstag|mittwoch|dienstag|montag),?\s+(?:(?:den|dem)\s+)?\d.*|"
    r"lfm\s*\d+\s*€.*|"
    r"beginn\s*\d{1,2}[:.]\d{2}.*|"
    r"von\s+\d{1,2}\s*[-–]\s*\d{1,2}\s*uhr.*|"
    r"\d{1,2}\s*[-–]\s*\d{1,2}\s*uhr.*"
    r")$",
    re.I,
)


def normalize_all_caps_title(text: str) -> str:
    """Переводит ALL CAPS заголовки в читаемый регистр, сохраняя короткие аббревиатуры и ß."""
    if not text:
        return text
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 6:
        return text
    upper_count = sum(1 for c in letters if c.isupper() or c == "ß")
    if upper_count / len(letters) < 0.72:
        return text

    def _cap_word(w: str, is_first: bool) -> str:
        low = w.lower()
        if low in KEEP_ABBR_CANON:
            return KEEP_ABBR_CANON[low]
        if not is_first and low in LOWER_PARTICLES:
            return low
        if "-" in w:
            parts = w.split("-")
            return "-".join(_cap_word(p, is_first and idx == 0) for idx, p in enumerate(parts))
        return low[0].upper() + low[1:] if low else low

    tokens = text.split()
    out = []
    for idx, tok in enumerate(tokens):
        m = re.match(r"^([^\wÄÖÜäöüß]*)(.*?)([^\wÄÖÜäöüß]*)$", tok)
        if not m or not m.group(2):
            out.append(tok)
            continue
        pref, core, suff = m.group(1), m.group(2), m.group(3)
        out.append(pref + _cap_word(core, is_first=(idx == 0)) + suff)
    return " ".join(out)


def sanitize_title(raw_title: str, fallback_city: str, street_hint: str = "", default_prefix: str = "Trödelmarkt") -> str:
    city_short = short_city_label(fallback_city)
    t = html.unescape(raw_title or "").replace("\u00ad", "")
    t = re.sub(r"[♥💛🎄⭐✨]+", " ", t)
    t = re.sub(r"\s*\[\s*mehr\s*\]\s*", " ", t, flags=re.I)
    t = JUNK_BETEP_RE.sub("", t)
    t = re.sub(r"(?<=\w)_(?=\w)", " ", t)
    t = re.sub(r"\s*//\s*", " – ", t)
    t = re.sub(r"\bE-\s+Center\b", "E-Center", t, flags=re.I)
    t = re.sub(r"^Auch\s+202\d[!:\s,-]*", "", t, flags=re.I)
    t = re.sub(r"^(\S+(?:\s+\S+)?)\s+\1\b[,:\s-]*", r"\1 ", t, flags=re.I)
    t = re.sub(
        r"([a-zäöüß])(Weihnachtsmarkt|Flohmarkt|Trödelmarkt|Jahrmarkt|Stadtfest|Wintermarkt|Nikolausmarkt)",
        r"\1 \2",
        t,
    )
    t = re.sub(r"\bHaltern\s+Am\s+See\b", "Haltern am See", t, flags=re.I)
    t = re.sub(r"\s+", " ", t).strip(" *|/:;-·")

    for _ in range(3):
        t_next = TITLE_TAIL_JUNK_RE.sub("", t).strip(" *|/:;-·!,")
        if t_next == t:
            break
        t = t_next

    t = re.sub(r"[\s,/\-–—]+\d{1,2}\.\d{1,2}\.(?:20\d{2})?(?:\s+\d{1,2}\s*[-–]\s*\d{0,2})?\.{0,3}$", "", t).strip(" *|/:;-·!,")
    if not re.search(r"\b(?:Straße|Strasse|Platz|Allee)\s+des\s+\d{1,2}\.?\s*(?:Juni|Mai|Oktober)\b", t, re.I):
        t = re.sub(r"[\s,/\-–—]+\d{1,2}\.?\s*(?:Januar|Februar|März|Maerz|April|Mai|Juni|Juli|August|September|Oktober|November|Dezember)\b.*$", "", t, flags=re.I).strip(" *|/:;-·!,")
    t = re.sub(r"[\s,/\-–—]+\d{1,2}-\d{1,2}-(?:\d{2,4})?\.{0,3}$", "", t).strip(" *|/:;-·!,")

    if re.search(r"(?:\.{2,}|…)\s*$", t):
        t = re.sub(r"(?:\s+\S*|\S*)(?:\.{2,}|…)\s*$", "", t).strip(" *|/:;-·!,(")
    if re.search(r"(?:\.{2,}|…)", t):
        t = re.sub(r"\s+\S*(?:\.{2,}|…)\s*", " ", t).strip(" *|/:;-·!,(")
        t = re.sub(r"(?:\.{2,}|…)", " ", t).strip(" *|/:;-·!,(")
        t = re.sub(r"\s+", " ", t)

    if "(" in t and t.count("(") > t.count(")"):
        t = re.sub(r"\s*\([^)]*$", "", t).strip(" *|/:;-·!,")

    t = re.sub(r"(?<!\bStr)(?<!\bNr)\.$", "", t).strip()

    for _ in range(4):
        t_clean = re.sub(
            r"\s+(?:und|oder|mit|in|im|am|an|auf|für|von|neben|nähe|Nähe|seit|bei|zu|zum|zur|des|der|die|das|dem|den|"
            r"Samstag|Sonntag|Freitag|Donnerstag|Mittwoch|Dienstag|Montag|"
            r"kleinem|großem|großer|grosser|van|de|du|en|et|à|au|ne)$",
            "",
            t,
        ).strip(" *|/:;-·!,(")
        t_clean = re.sub(r"(?<!\bStr)(?<!\bNr)\.$", "", t_clean).strip()
        if t_clean == t:
            break
        t = t_clean
    t = normalize_all_caps_title(t)

    if CHAIN_STORE_ONLY_RE.fullmatch(t):
        if DROP_BARE_CHAIN_TITLES:
            return ""
        store_disp = KEEP_ABBR_CANON.get(t.lower(), t.title())
        return f"{default_prefix} {store_disp} {city_short}".strip()[:120]

    if t.lower() in ("trödelmarkt", "troedelmarkt", "flohmarkt", "hallentrödelmarkt", "hallenflohmarkt"):
        extra = street_hint or city_short
        if extra:
            return f"{t} {extra}".strip()[:120]

    if not t or BAD_TITLE_RE.fullmatch(t) or len(t) < 3:
        if street_hint:
            return f"{default_prefix} {street_hint}"[:120]
        return f"{default_prefix} {city_short}".strip()[:120]

    t = t[0].upper() + t[1:]
    low_t = t.lower()
    has_market_word = any(w in low_t for w in MARKET_TITLE_WORDS)
    looks_like_bare_street = bool(
        STREET_RE.fullmatch(t)
        or re.match(r"^(?:Am|An\s+der|Auf\s+der|Auf\s+dem|Im|In\s+der|Ecke|Parkplatz)\b", t, re.I)
    )
    if not has_market_word and looks_like_bare_street:
        return f"{default_prefix} {t}"[:120]

    return t[:120]


def is_weekly_farmers_market(title: str, raw_text: str = "") -> bool:
    t_low = (title or "").lower()
    if any(k in t_low for k in FARMERS_WEEKLY_KEYWORDS):
        return True
    full_low = f"{t_low} {(raw_text or '').lower()}"
    if re.search(r"\b(?:wöchentlich\w*|wekelijks\w*)\b", full_low):
        return True
    if any(k in full_low for k in ("wochenmarkt", "weekmarkt")) and not any(
        w in t_low for w in ("bauernmarkt", "hofmarkt", "regionalmarkt", "boerenmarkt", "streekmarkt", "oogstmarkt")
    ):
        return True
    return False


def classify_category(text: str, default_cat: str, title: str = "") -> str:
    t_low = (title or "").lower()
    full_low = f"{t_low} {(text or '').lower()}"

    if t_low:
        has_xmas_in_title = any(k in t_low for k in CHRISTMAS_KEYWORDS)
        has_strict_floh_in_title = any(k in t_low for k in STRICT_FLOH_TITLE_WORDS)
        has_kids_in_title = any(k in t_low for k in KIDS_KEYWORDS) and not any(m in t_low for m in MODEL_EXCLUDE_FOR_KIDS)
        has_farmers_in_title = any(k in t_low for k in FARMERS_KEYWORDS)
        has_craft_in_title = any(k in t_low for k in CRAFT_KEYWORDS)

        if has_kids_in_title:
            return "kids"
        if has_xmas_in_title and not has_strict_floh_in_title:
            return "christmas"
        if has_farmers_in_title and not any(w in t_low for w in ("trödel", "flohmarkt", "rommelmarkt", "vlooienmarkt")):
            return "farmers"
        if has_craft_in_title and not any(w in t_low for w in ("trödelhalle", "trödelmarkt", "flohmarkt", "rommelmarkt", "vlooienmarkt")):
            return "craft"
        if has_strict_floh_in_title:
            return "flohmarkt"
        if has_farmers_in_title:
            return "farmers"
        if has_craft_in_title:
            return "craft"
        if any(k in t_low for k in FLOHMARKT_KEYWORDS):
            return "flohmarkt"
        if any(k in t_low for k in FAIR_KEYWORDS):
            return "fair"

    if any(k in full_low for k in CHRISTMAS_KEYWORDS):
        return "christmas"
    if default_cat in ("kids", "farmers", "craft"):
        if default_cat == "kids" and any(k in full_low for k in KIDS_KEYWORDS) and not any(m in full_low for m in MODEL_EXCLUDE_FOR_KIDS):
            return "kids"
        if default_cat == "farmers" and any(k in full_low for k in FARMERS_KEYWORDS):
            return "farmers"
        if default_cat == "craft" and any(k in full_low for k in CRAFT_KEYWORDS):
            return "craft"
    if any(k in full_low for k in FLOHMARKT_KEYWORDS):
        return "flohmarkt"
    if any(k in full_low for k in KIDS_KEYWORDS) and not any(m in full_low for m in MODEL_EXCLUDE_FOR_KIDS):
        return "kids"
    if any(k in full_low for k in FARMERS_KEYWORDS):
        return "farmers"
    if any(k in full_low for k in CRAFT_KEYWORDS):
        return "craft"
    if any(k in full_low for k in FAIR_KEYWORDS):
        return "fair"
    return default_cat


def build_event_desc_meta(category: str, indoor: bool, raw_text: str = "", title: str = "") -> tuple[str, bool, str]:
    """Возвращает компактный ключ описания (dk), флаг бесплатного входа (free) и организатора (org)."""
    title_low = (title or "").lower()
    combined = f"{title_low} {(raw_text or '').lower()}"

    if category == "christmas":
        if re.search(
            r"\b(?:fluweelengrot|gemeentegrot|mergelrijk|wilhelminagrot|kerstgrot|unterwelt|felsenkeller|tropfsteinhöhle|weihnachtsgrotte)\b",
            combined,
        ):
            dk = "xmas_cave"
        elif any(k in title_low for k in ("mittelalter", "dickens", "staufersaga", "piratenmärchen", "ritter")):
            dk = "xmas_medieval"
        elif any(
            k in title_low
            for k in (
                "waldweihnacht", "winterwald", "weihnachtswald", "märchenwald",
                "weihnachtswäldchen", "winterwäldchen", "adventswald", "waldgut", "tannentraum",
            )
        ):
            dk = "xmas_forest"
        elif re.search(
            r"\b(?:schloss|schloß|kasteel|kloster|abdij|residenz|hofgut|landgut|gut\s+(?!für\b|und\b|mit\b)[a-zäöüß]{4,}|burgweihnacht|weihnachtsburg|festungsweihnacht|schlossweihnacht|schlossmarkt)\b|\bburg\s+(?!auf\b)[a-zäöüß]{3,}",
            title_low,
        ):
            dk = "xmas_castle"
        elif any(
            k in title_low
            for k in (
                "kunsthandwerk", "handwerker", "künstler", "krippe",
                "ökomarkt", "duurzam", "fairer weihnacht", "makersmarkt", "kunstkerst", "spielzeugdorf",
            )
        ):
            dk = "xmas_craft"
        elif any(k in combined for k in ("konzert", "singen", "lieder", "orchester", "chor", "concert", "koor")):
            dk = "xmas_music"
        elif any(
            k in title_low
            for k in (
                "winterdorf", "winterwelt", "winterzauber", "wintertraum", "winterzeit",
                "winterparadijs", "winter wonderland", "winterwonderland", "winterdroom",
                "winterspektakel", "winterpaleis", "hüttenzauber", "lichterzauber",
                "lichtermarkt", "winterleuchten", "light safari", "feest van licht",
                "lumineuze nachten", "kaarslicht", "kaarsenfeest", "ijsbeelden",
                "eisbahn", "eislaufbahn", "schlittschuh",
            )
        ):
            dk = "xmas_winter"
        else:
            dk = "xmas"
    elif category == "kids":
        dk = "kids"
    elif category == "farmers":
        if is_weekly_farmers_market(title, raw_text):
            dk = "farmers_weekly"
        else:
            dk = "farmers"
    elif category == "craft":
        if any(k in title_low for k in ("töpfer", "toepfer", "keramik")):
            dk = "craft_pottery"
        elif any(k in title_low for k in ("design", "mode")):
            dk = "design"
        else:
            dk = "craft"
    elif category == "fair":
        if any(k in combined for k in ("karneval", "fasching", "fastnacht", "weiberfastnacht", "rosenmontag", "rosenmontagszug", "karnevalsumzug", "faschingsumzug", "karnevalszug", "carnavalsoptocht", "lichtjesoptocht", "optocht", "carnaval")):
            dk = "carnival"
        elif any(k in title_low for k in ("kunst", "creatie", "maker", "handwerk", "design", "mode")):
            dk = "fair_craft"
        elif any(
            k in title_low
            for k in ("streetfood", "street food", "foodfestival", "weinfest", "bierfestival", "genussmarkt", "bauernmarkt", "streekmarkt", "boerenmarkt")
        ):
            dk = "fair_food"
        elif any(k in title_low for k in ("krammarkt", "krämermarkt", "jaarmarkt", "braderie")):
            dk = "fair_kram"
        else:
            dk = "fair"
    else:
        if any(k in combined for k in ("mädels", "mädchen klamotte", "frauenflohmarkt", "kleiderwirbel", "kleidermarkt", "modeflohmarkt", "kledingbeurs")):
            dk = "women"
        elif any(k in combined for k in ("kinderbasar", "babybasar", "kindersachen", "kinderflohmarkt", "kinderkledingbeurs", "speelgoedbeurs")):
            dk = "kids"
        elif any(k in combined for k in ("modellbahn", "modellbau", "spielzeugbörse", "modelspoor")):
            dk = "model"
        elif any(k in combined for k in ("schallplatten", "vinyl", "comic", "filmbörse", "retro games", "platenbeurs", "stripbeurs")):
            dk = "vinyl"
        elif any(k in combined for k in ("bücher", "büchermarkt", "boekenmarkt")):
            dk = "books"
        elif any(k in combined for k in ("design", "handgemacht", "kunsthandwerk", "handgemaakt")):
            dk = "design"
        elif any(k in combined for k in ("nachtflohmarkt", "abendflohmarkt", "avondmarkt")):
            dk = "night"
        elif any(k in combined for k in ("kofferbak", "kofferflohmarkt", "carboot", "car boot", "autokino", "drive in", "drive-in")):
            dk = "floh_car"
        elif any(k in title_low for k in ("bauernmarkt", "lunchmarkt", "street food", "streetfood")):
            dk = "floh_food"
        elif any(k in title_low for k in ("sammler", "münzen", "briefmarken", "ansichtskarten", "mineralen", "militaria")):
            dk = "floh_collector"
        elif "antik" in combined or "antiek" in combined or "brocante" in combined or "curiosa" in combined:
            dk = "antik"
        else:
            dk = "floh"

    is_free = any(w in combined for w in ("eintritt frei", "бесплатно", "gratis entree", "gratis toegang", "entrée gratuite", "entree gratuite", "accès gratuit"))
    org = ""
    m_org = re.search(r"Veranstalter\s*:\s*([A-Za-zÄÖÜäöüß0-9\-&., ]{3,95})", raw_text or "", re.I)
    if m_org:
        cand_org = re.split(
            r"\b(?:Alle\s+Termine|Weitere\s+Termine|Termine|Termin|Alle|Straße|Str\.|PLZ|Ort|Uhr|Details|Mehr|Zum|https?)\b",
            m_org.group(1),
            flags=re.I,
        )[0].strip(" ,.-|:")
        cand_org = re.sub(r"\s+(?:alle?|a\.)$", "", cand_org, flags=re.I).strip(" ,.-|:")
        if len(cand_org) > 52:
            cand_org = cand_org[:52].rsplit(" ", 1)[0].strip(" ,.-|:")
        if len(cand_org) >= 3 and cand_org.lower() not in ("https", "http", "www", "gmbh", "ug", "gbr", "e.v", "e. v", "verein", "markt"):
            org = cand_org

    return dk, is_free, org


def _core_title_norm(title: str) -> str:
    t = (title or "").replace("\u00ad", "").lower()
    t = re.sub(
        r"\b(?:großer|grosser|mega|vlooienmarkt|rommelmarkt|snuffelmarkt|flohmarkt|trödelmarkt|"
        r"floh-\s*und\s*trödelmarkt|weihnachtsmarkt|kerstmarkt|melan\s+trödelmarkt|melan\s+markt)\b",
        " ",
        t,
    )
    core = re.sub(r"\W+", "", t)
    if len(core) >= 5:
        return core[:24]
    return re.sub(r"\W+", "", (title or "").lower())[:24]


def event_location_fingerprint(ev: dict) -> str:
    combined = f"{ev.get('title', '')} {ev.get('venue', '')} {ev.get('description', '')}"
    st = extract_clean_street(combined)
    title_clean = _core_title_norm(ev.get("title", ""))
    if st:
        st_norm = st.lower().replace("straße", "str").replace("strasse", "str")
        st_norm = re.sub(r"\W+", "", st_norm)
        if len(st_norm) >= 5:
            return f"st:{st_norm}:{title_clean[:12]}"
    lm = extract_landmark(combined)
    if lm:
        lm_norm = re.sub(r"\W+", "", lm.lower())
        return f"lm:{lm_norm}:{title_clean[:12]}"
    venue_norm = re.sub(r"\W+", "", ev.get("venue", "").lower())[:26]
    return f"tt:{title_clean}:{venue_norm}"


def load_discovered_sources() -> dict:
    if os.path.exists(DISCOVERED_SOURCES_FILE):
        try:
            with open(DISCOVERED_SOURCES_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {"candidates": []}
        except Exception:
            return {"candidates": []}
    return {"candidates": []}


def save_discovered_sources(payload: dict) -> None:
    try:
        with open(DISCOVERED_SOURCES_FILE, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
    except Exception as exc:
        print(f"[warn] Не удалось сохранить {DISCOVERED_SOURCES_FILE}: {exc}")


def extract_real_url(href: str) -> str:
    if not href:
        return ""
    if "duckduckgo.com/l/?" in href:
        qs = parse_qs(urlparse(href).query)
        if "uddg" in qs and qs["uddg"]:
            return unquote(qs["uddg"][0])
    if href.startswith("http://") or href.startswith("https://"):
        return href
    return ""


SEED_CRAWL_PAGES = [
    ("BE", "https://www.rommelmarkten.be/"),
    ("LU", "https://www.vdl.lu/fr/visiter/loisirs-et-divertissement/fetes-foires-et-marches"),
    ("NL", "https://www.rommelmarkten.nl/"),
    ("NL", "https://www.vlooienmarktenkalender.nl/"),
    ("NL", "https://www.kerstmarkten.net/"),
    ("DE", "https://www.braunsmaerkte.de/termine"),
    ("DE", "https://www.marktcom.de/termine/plz?q%5Bevent_plz_start%5D=48"),
    ("DE", "https://krencky24.de/troedelmarkt-flohmarkt_plzgebiet_48.html"),
    ("DE", "https://meine-flohmarkt-termine.de/de/plz-gebiet/48"),
]

_DISCOVER_BAD_DOMAIN_WORDS = (
    "fruehstueck", "dating", "single", "appstore", "cookie", "datenschutz", "impressum", "wetter",
)
_DISCOVER_MARKET_WORDS = (
    "flohmarkt", "trödelmarkt", "troedelmarkt", "trödel", "weihnachtsmarkt",
    "christkindlmarkt", "adventsmarkt", "jahrmarkt", "krammarkt",
    "kinderflohmarkt", "kinderbasar", "babybasar", "kindersachen",
    "bauernmarkt", "hofmarkt", "wochenmarkt", "regionalmarkt", "boerenmarkt", "streekmarkt",
    "kunsthandwerk", "kreativmarkt", "designmarkt", "töpfermarkt", "makersmarkt",
    "rommelmarkt", "vlooienmarkt", "kerstmarkt", "snuffelmarkt", "kofferbakmarkt", "brocante",
)
_DISCOVER_LINK_HINTS = (
    "floh", "trödel", "troedel", "markt", "basar", "bazar", "börse", "boerse",
    "rommel", "vlooien", "kerst", "weihnacht", "kinder", "baby", "bauern",
    "boeren", "streek", "kunst", "kreativ", "handwerk", "design", "töpfer",
    "toepfer", "termin", "agenda", "kalender", "event",
)


def discover_new_market_sites(today: date) -> dict:
    existing = load_discovered_sources()
    by_domain = {
        item["domain"]: item
        for item in existing.get("candidates", [])
        if item.get("domain")
        and not any(item["domain"] == kd or item["domain"].endswith("." + kd) for kd in KNOWN_DOMAINS)
        and not any(bw in item["domain"].lower() for bw in _DISCOVER_BAD_DOMAIN_WORDS)
        and not is_spam(item.get("page_title", ""))
        and item.get("future_dates_found", 0) >= 1
    }
    candidate_urls = []

    # DuckDuckGo HTML отключён: в GitHub Actions стабильно падает по таймауту (экономим ~2 минуты на прогон)

    # 2. Резервный обход внешних ссылок на организаторов и площадки со страниц-источников (работает в CI без поисковика)
    for seed_country, seed_url in SEED_CRAWL_PAGES:
        try:
            r_seed = http_get(seed_url, timeout=14)
            if r_seed.status_code != 200:
                continue
            s_soup = BeautifulSoup(r_seed.text, "html.parser")
            seed_picked = []
            seen_seed_doms = set()
            for a_tag in s_soup.find_all("a", href=True):
                raw_href = a_tag["href"].strip()
                if raw_href.startswith(("mailto:", "tel:", "javascript:", "#")):
                    continue
                full_u = urljoin(seed_url, raw_href)
                parsed_u = urlparse(full_u)
                if parsed_u.scheme not in ("http", "https"):
                    continue
                netloc = parsed_u.netloc.lower().removeprefix("www.")
                if (
                    not netloc
                    or netloc in seen_seed_doms
                    or any(netloc == kd or netloc.endswith("." + kd) for kd in KNOWN_DOMAINS)
                    or any(bw in netloc for bw in _DISCOVER_BAD_DOMAIN_WORDS)
                ):
                    continue
                if any(skip_ext in parsed_u.path.lower() for skip_ext in (".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".pdf", ".css", ".js")):
                    continue
                anchor_txt = re.sub(r"\s+", " ", a_tag.get_text(" ", strip=True)).lower()
                hint_blob = f"{netloc} {parsed_u.path.lower()} {anchor_txt}"
                score = sum(2 for h in _DISCOVER_LINK_HINTS if h in netloc) + sum(1 for h in _DISCOVER_LINK_HINTS if h in hint_blob)
                seen_seed_doms.add(netloc)
                seed_picked.append((score, netloc, full_u, f"seed:{urlparse(seed_url).netloc}", seed_country))
            seed_picked.sort(key=lambda x: x[0], reverse=True)
            candidate_urls.extend(seed_picked[:10])
            time.sleep(0.25)
        except Exception as exc:
            print(f"[discover] Резервный обход '{seed_url}': {exc}")

    candidate_urls.sort(key=lambda x: x[0], reverse=True)
    checked_domains = set()
    for _, domain, url, query_used, country_code in candidate_urls:
        if domain in checked_domains or len(checked_domains) >= 30:
            continue
        checked_domains.add(domain)

        try:
            r = http_get(url, timeout=12)
            if r.status_code != 200:
                continue
            page_soup = BeautifulSoup(r.text, "html.parser")
            title_tag = page_soup.find("title")
            page_title = re.sub(r"\s+", " ", title_tag.get_text(strip=True))[:100] if title_tag else domain
            if is_spam(page_title, title=page_title):
                continue
            text = re.sub(r"\s+", " ", page_soup.get_text(" ", strip=True))
            text_low = text.lower()

            future_dates = 0
            for pat in (GERMAN_DATE_RE, NL_DASH_DATE_RE):
                for m in pat.finditer(text):
                    try:
                        d = date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
                        if today <= d <= today + timedelta(days=180):
                            future_dates += 1
                    except ValueError:
                        pass
            for m in ISO_DATE_RE.finditer(text):
                try:
                    d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                    if today <= d <= today + timedelta(days=180):
                        future_dates += 1
                except ValueError:
                    pass
            for m in GERMAN_NAMED_DATE_RE.finditer(text):
                mon = GERMAN_MONTHS.get(m.group(2).lower(), 0)
                if mon:
                    try:
                        d = date(int(m.group(3)), mon, int(m.group(1)))
                        if today <= d <= today + timedelta(days=180):
                            future_dates += 1
                    except ValueError:
                        pass

            plz_hits = len(PLZ_CITY_RE.findall(text)) + len(NL_PLZ_CITY_RE.findall(text))
            has_market_words = any(w in text_low for w in _DISCOVER_MARKET_WORDS)

            if has_market_words and (future_dates >= 2 or (future_dates >= 1 and plz_hits >= 1)):
                prev = by_domain.get(domain, {})
                by_domain[domain] = {
                    "domain": domain,
                    "country": country_code,
                    "url": url,
                    "page_title": page_title,
                    "future_dates_found": max(future_dates, prev.get("future_dates_found", 0)),
                    "plz_addresses_found": max(plz_hits, prev.get("plz_addresses_found", 0)),
                    "query": query_used,
                    "first_seen": prev.get("first_seen", today.isoformat()),
                    "last_checked": today.isoformat(),
                    "status": "ready_to_add",
                }
                print(f"[discover] Найден новый живой сайт ({country_code}): {domain} (дат: {future_dates}, адресов: {plz_hits})")
            time.sleep(0.3)
        except Exception:
            continue

    sorted_candidates = sorted(
        by_domain.values(),
        key=lambda x: (x.get("future_dates_found", 0), x.get("plz_addresses_found", 0)),
        reverse=True,
    )[:50]

    result_payload = {
        "updated_at": datetime.now(TZ).strftime("%Y-%m-%d %H:%M %Z"),
        "note": "Новые сайты с ярмарками и барахолками DE/NL, найденные автоматически",
        "candidates": sorted_candidates,
    }
    save_discovered_sources(result_payload)
    return result_payload


_GENERIC_EVENT_TITLES = {
    "vlooienmarkt", "rommelmarkt", "snuffelmarkt", "kerstmarkt", "weihnachtsmarkt",
    "weihnacht", "weihnachtsstadt", "christkindlmarkt", "christkindlesmarkt", "christkindelmarkt",
    "christkindl-markt", "adventsmarkt", "weihnachtszauber", "weihnachtstreff", "wintertreff",
    "flohmarkt", "trödelmarkt", "jaarmarkt", "braderie", "mega vlooienmarkt",
    "xxl vlooienmarkt", "binnenrommelmarkt", "wintermarkt", "winterliches", "winterwochen",
}
_DISTINCTIVE_STOPWORDS = {
    "markt", "flohmarkt", "trödelmarkt", "weihnachtsmarkt", "kerstmarkt", "rommelmarkt",
    "vlooienmarkt", "snuffelmarkt", "jaarmarkt", "wintermarkt", "winter", "winters",
    "winterliches", "weihnachten", "weihnacht", "weihnachtsstadt", "christkindlmarkt",
    "christkindlesmarkt", "christkindelmarkt", "adventsmarkt", "innenstadt", "city",
    "kerst", "grote", "kleine", "gezellige", "grosser", "großer", "centrum", "binnen",
    "overdekte", "overdekt", "super", "events", "event", "festival", "feest", "dagen",
    "weekend", "beurs", "marktplatz", "plein", "straat", "traditionelle", "traditioneller",
}


def _is_generic_title_for_city(title: str, city: str) -> bool:
    t = re.sub(r"[^\w\s-]", "", (title or "").lower()).strip()
    t = re.sub(r"\b202\d\b", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    if t in _GENERIC_EVENT_TITLES:
        return True
    c = (city or "").lower().strip()
    if c:
        c_words = [w for w in re.findall(r"[a-zäöüßà-ÿ]{4,}", c)]
        c_stems = set()
        for cw in c_words:
            c_stems.add(cw)
            if len(cw) >= 5:
                c_stems.add(cw[:5])
                c_stems.add(cw.rstrip("en") or cw[:4])
        t_no_c = re.sub(r"\b" + re.escape(c) + r"\b", "", t)
        rem_words = []
        for w in t_no_c.split():
            w_clean = w.strip("-–:,")
            if not w_clean or w_clean in ("der", "die", "das", "in", "am", "an", "im", "bij", "op", "van", "oud", "innenstadt", "city", "traditionelle", "traditioneller"):
                continue
            if any(len(st) >= 4 and w_clean.startswith(st) for st in c_stems):
                continue
            rem_words.append(w_clean)
        t_rem = " ".join(rem_words).strip()
        if not t_rem or t_rem in _GENERIC_EVENT_TITLES or len(t_rem) <= 3:
            return True
    return False


def _distinctive_tokens(title: str, city: str) -> set[str]:
    c_words = set(re.findall(r"[a-zäöüßà-ÿ]{4,}", (city or "").lower()))
    c_stems = set()
    for cw in c_words:
        c_stems.add(cw)
        if len(cw) >= 5:
            c_stems.add(cw[:5])
            c_stems.add(cw.rstrip("en") or cw[:4])
    tokens = set(re.findall(r"[a-zäöüßà-ÿ0-9]{5,}", (title or "").lower()))
    out = set()
    for tok in tokens:
        if tok in _DISTINCTIVE_STOPWORDS or tok in c_words:
            continue
        if any(len(st) >= 4 and tok.startswith(st) for st in c_stems):
            continue
        out.add(tok)
    return out


def _venue_precision_score(ev: dict) -> int:
    venue = ev.get("venue") or ""
    st = extract_clean_street(venue, city=ev.get("city", ""))
    if st and re.search(r"\d", st):
        return 3
    if st or extract_landmark(venue):
        return 2
    if re.search(r"\b\d{4,5}\b", venue):
        return 1
    return 0


def _coord_quality_key(ev: dict) -> tuple:
    """Чем меньше кортеж — тем надёжнее координаты записи в группе."""
    country = (ev.get("country") or "DE").upper()
    city_low = (ev.get("city") or "").strip().lower()
    coord_dict = COUNTRY_CONFIG.get(country, COUNTRY_CONFIG["DE"])["city_coords"]
    center = coord_dict.get(city_low) or coord_dict.get(normalize_de_ascii(city_low))

    dist_tier = 1
    if center and ev.get("lat") is not None and ev.get("lng") is not None:
        d_km = haversine_km(float(ev["lat"]), float(ev["lng"]), center[0], center[1])
        if 0.45 <= d_km <= 18.0:
            dist_tier = 0
        elif d_km > 18.0:
            dist_tier = 2

    return (
        dist_tier,
        -_venue_precision_score(ev),
        0 if ev.get("source") == "openstreetmap.org" else 1,
        -len(ev.get("venue") or ""),
    )


def _city_dedup_key(ev: dict) -> str:
    """Нормализованный ключ города для склейки дублей («Heppenheim (Bergstraße)» == «Heppenheim»,
    «Mühlhausen/Thüringen» == «Mühlhausen», «Frankfurt» == «Frankfurt am Main»)."""
    country = (ev.get("country") or "DE").upper()
    city = (ev.get("city") or "").strip()
    low = city.lower()
    if country != "DE" or not low:
        return low
    venue = ev.get("venue") or ""
    m_plz = re.search(r"\b(\d{5})\b", venue)
    plz = m_plz.group(1) if m_plz else ""
    if low in ("frankfurt", "frankfurt am main", "frankfurt (oder)"):
        if "oder" in low or plz.startswith("15") or float(ev.get("lng", 8.6)) > 12.0:
            return "frankfurt (oder)"
        return "frankfurt am main"
    if low.startswith("halle"):
        if "saale" in low or plz.startswith("06") or float(ev.get("lng", 8.3)) > 10.5:
            return "halle (saale)"
        if "westf" in low or plz.startswith("33"):
            return "halle (westf.)"
    base = re.split(r"\s*[(/]|\s+(?:am|an\s+der|im|in\s+der|unter|ob\s+der|a\.?\s*d\.?)\s+", low, maxsplit=1)[0].strip(" ,.-")
    return base or low


def align_group_coordinates(events: list[dict]) -> list[dict]:
    """Приводит все события одной группы (country, city, title, venue) к единым каноническим координатам."""
    from collections import defaultdict

    groups: dict[tuple[str, str, str, str], list[dict]] = defaultdict(list)
    for ev in events:
        key = (
            (ev.get("country") or "DE").upper(),
            _city_dedup_key(ev),
            re.sub(r"\W+", "", (ev.get("title") or "").lower()),
            re.sub(r"\W+", "", (ev.get("venue") or "").lower()),
        )
        groups[key].append(ev)

    for grp in groups.values():
        if len(grp) < 2:
            continue
        best = min(grp, key=_coord_quality_key)
        canon_lat, canon_lng = best["lat"], best["lng"]
        for ev in grp:
            ev["lat"] = canon_lat
            ev["lng"] = canon_lng

    return events


def _merge_event_into(prev: dict, ev: dict) -> None:
    p_start = date.fromisoformat(prev["date"])
    p_end = date.fromisoformat(prev.get("endDate") or prev["date"])
    c_start = date.fromisoformat(ev["date"])
    c_end = date.fromisoformat(ev.get("endDate") or ev["date"])

    new_start = min(p_start, c_start)
    new_end = max(p_end, c_end)
    prev["date"] = new_start.isoformat()
    if new_end != new_start:
        prev["endDate"] = new_end.isoformat()
    if ev.get("free") and not prev.get("free"):
        prev["free"] = True
    if ev.get("weekly") and not prev.get("weekly"):
        prev["weekly"] = True
    if ev.get("org") and not prev.get("org"):
        prev["org"] = ev["org"]
    if ev.get("u"):
        if not prev.get("u"):
            prev["u"] = ev["u"]
        else:
            p_path = urlparse("https://" + prev["u"].removeprefix("https://").removeprefix("http://")).path.strip("/")
            c_path = urlparse("https://" + ev["u"].removeprefix("https://").removeprefix("http://")).path.strip("/")
            p_generic = (not p_path) or p_path.startswith("deutschland/") or p_path.endswith(".aspx")
            c_generic = (not c_path) or c_path.startswith("deutschland/") or c_path.endswith(".aspx")
            if p_generic and not c_generic:
                prev["u"] = ev["u"]
    if prev.get("dk") in ("floh", "fair", "xmas") and ev.get("dk") not in (None, "floh", "fair", "xmas"):
        prev["dk"] = ev["dk"]

    # Выбираем более качественный заголовок (не обрезанный, не чисто общий, для NL приоритет не-немецкому)
    p_title = prev.get("title", "")
    c_title = ev.get("title", "")
    city = prev.get("city", "")
    p_gen = _is_generic_title_for_city(p_title, city)
    c_gen = _is_generic_title_for_city(c_title, city)
    p_de_in_nl = (prev.get("country") == "NL") and any(w in p_title.lower() for w in ("weihnacht", "winterliches", "winterwärme", "winterwochen"))
    c_de_in_nl = (ev.get("country") == "NL") and any(w in c_title.lower() for w in ("weihnacht", "winterliches", "winterwärme", "winterwochen"))
    if (p_de_in_nl and not c_de_in_nl) or (p_gen and not c_gen) or (not c_gen and not c_de_in_nl and len(c_title) > len(p_title) and len(c_title) <= 68):
        prev["title"] = c_title

    if not prev.get("time") and ev.get("time"):
        prev["time"] = ev["time"]

    prev_v = prev.get("venue", "")
    curr_v = ev.get("venue", "")
    prev_prec = _venue_precision_score(prev)
    curr_prec = _venue_precision_score(ev)
    if curr_prec > prev_prec or (
        curr_prec == prev_prec
        and (len(curr_v) > len(prev_v) or (re.search(r"\b\d{5}\b", curr_v) and not re.search(r"\b\d{5}\b", prev_v)))
    ):
        prev["venue"] = curr_v
    if _coord_quality_key(ev) < _coord_quality_key(prev):
        prev["lat"] = ev["lat"]
        prev["lng"] = ev["lng"]

    if ev.get("indoor") and not prev.get("indoor"):
        prev["indoor"] = True

    for field in ("title_ru", "title_ua", "title_de", "title_nl", "description_ru", "description_ua", "description_de", "description_nl"):
        if ev.get(field) and (not prev.get(field) or len(ev[field]) > len(prev[field])):
            prev[field] = ev[field]

    if ev.get("description") and len(ev["description"]) > len(prev.get("description", "")):
        prev["description"] = ev["description"]


def deduplicate_and_merge_events(events: list[dict]) -> list[dict]:
    if not events:
        return []

    # Проход 1: слияние по точному отпечатку локации/названия
    sorted_evs = sorted(
        events,
        key=lambda e: (
            e.get("country", "DE"),
            _city_dedup_key(e),
            e.get("category", ""),
            event_location_fingerprint(e),
            e.get("date", "9999-12-31"),
        ),
    )

    pass1: list[dict] = []
    for ev in sorted_evs:
        if not pass1:
            pass1.append(ev)
            continue

        prev = pass1[-1]
        same_city = (
            prev.get("country", "DE") == ev.get("country", "DE")
            and _city_dedup_key(prev) == _city_dedup_key(ev)
        )
        same_cat = prev.get("category", "") == ev.get("category", "")
        same_fp = event_location_fingerprint(prev) == event_location_fingerprint(ev)

        if same_city and same_cat and same_fp:
            try:
                p_start = date.fromisoformat(prev["date"])
                p_end = date.fromisoformat(prev.get("endDate") or prev["date"])
                c_start = date.fromisoformat(ev["date"])
                c_end = date.fromisoformat(ev.get("endDate") or ev["date"])
                if (c_start <= p_end + timedelta(days=1)) and (p_start <= c_end + timedelta(days=1)):
                    _merge_event_into(prev, ev)
                    continue
            except ValueError:
                pass

        pass1.append(ev)

    # Проход 2: слияние пересекающихся дублей в одном городе и категории (общий заголовок vs конкретный, или общие ключевые слова)
    pass2: list[dict] = []
    by_bucket: dict[tuple[str, str, str], list[dict]] = {}
    for ev in pass1:
        bkey = (ev.get("country", "DE"), _city_dedup_key(ev), ev.get("category", ""))
        bucket = by_bucket.setdefault(bkey, [])
        merged_here = False
        try:
            c_start = date.fromisoformat(ev["date"])
            c_end = date.fromisoformat(ev.get("endDate") or ev["date"])
        except ValueError:
            bucket.append(ev)
            pass2.append(ev)
            continue

        c_title = ev.get("title", "")
        c_gen = _is_generic_title_for_city(c_title, ev.get("city", ""))
        c_toks = _distinctive_tokens(c_title, ev.get("city", ""))

        for prev in bucket:
            try:
                p_start = date.fromisoformat(prev["date"])
                p_end = date.fromisoformat(prev.get("endDate") or prev["date"])
            except ValueError:
                continue

            overlaps = (c_start <= p_end) and (p_start <= c_end)
            if not overlaps:
                continue

            p_title = prev.get("title", "")
            p_gen = _is_generic_title_for_city(p_title, prev.get("city", ""))
            p_toks = _distinctive_tokens(p_title, prev.get("city", ""))

            same_source = (prev.get("source") or "") == (ev.get("source") or "")
            date_nested = c_start == p_start or (c_start >= p_start and c_end <= p_end) or (p_start >= c_start and p_end <= c_end)
            same_exact_dates = (c_start == p_start and c_end == p_end)

            p_st = extract_clean_street(f"{prev.get('venue', '')} {p_title}", city=prev.get("city", ""))
            c_st = extract_clean_street(f"{ev.get('venue', '')} {c_title}", city=ev.get("city", ""))
            same_exact_street = bool(
                p_st and c_st and re.search(r"\d", p_st)
                and re.sub(r"\W+", "", p_st.lower().replace("straße", "str").replace("strasse", "str"))
                == re.sub(r"\W+", "", c_st.lower().replace("straße", "str").replace("strasse", "str"))
            )

            p_lm = (
                re.sub(r"\W+", "", extract_landmark(f"{p_title} {prev.get('venue', '')}").lower())
                .replace("ruhruniversität", "ruhruni")
                .replace("ruhruniversitaet", "ruhruni")
            )
            c_lm = (
                re.sub(r"\W+", "", extract_landmark(f"{c_title} {ev.get('venue', '')}").lower())
                .replace("ruhruniversität", "ruhruni")
                .replace("ruhruniversitaet", "ruhruni")
            )
            same_landmark = bool(p_lm and c_lm and p_lm == c_lm)

            m_p_plz = re.search(r"\b(\d{5})\b", prev.get("venue") or "")
            m_c_plz = re.search(r"\b(\d{5})\b", ev.get("venue") or "")
            same_plz = bool(m_p_plz and m_c_plz and m_p_plz.group(1) == m_c_plz.group(1))

            should_merge = False
            if same_exact_dates and same_exact_street:
                should_merge = True
            elif same_exact_dates and same_landmark:
                should_merge = True
            elif not same_source and p_gen and c_gen and date_nested:
                should_merge = True
            elif not same_source and same_exact_dates and same_plz and (p_gen ^ c_gen) and prev.get("indoor") == ev.get("indoor"):
                should_merge = True
            elif not same_source and p_toks and c_toks and (p_toks & c_toks):
                should_merge = True
            elif (
                ev.get("country") == "NL"
                and same_exact_dates
                and (
                    (ev.get("category") == "christmas" and (ev.get("source") == "das-andere-holland.de" or prev.get("source") == "das-andere-holland.de"))
                    or (ev.get("category") == "flohmarkt" and p_gen and c_gen)
                )
            ):
                should_merge = True

            if should_merge:
                _merge_event_into(prev, ev)
                merged_here = True
                break

        if not merged_here:
            bucket.append(ev)
            pass2.append(ev)

    return pass2


_XMAS_CITY_ALIASES = {
    "freiburg": "Freiburg im Breisgau",
    "offenbach": "Offenbach am Main",
    "esslingen": "Esslingen am Neckar",
    "landau": "Landau in der Pfalz",
    "bernburg (saale)": "Bernburg",
    "lutherstadt wittenberg": "Wittenberg",
    "kurort oberwiesenthal": "Oberwiesenthal",
    "ostseebad sellin": "Sellin",
    "sellin auf rügen": "Sellin",
    "rotenburg an der fulda": "Rotenburg",
    "rotenburg a. d. fulda": "Rotenburg",
    "bensheim an der bergstraße": "Bensheim",
    "lauf a. d. pegnitz": "Lauf",
    "neumarkt i.d.opf": "Neumarkt",
    "pfaffenhofen a. d. ilm": "Pfaffenhofen",
    "königstein (sächsische schweiz)": "Königstein",
    "trebsen/mulde": "Trebsen",
    "bernkastel": "Bernkastel-Kues",
    "laufenburg (baden)": "Laufenburg",
    "rothenburg/o": "Rothenburg",
    "st. ingbert": "Sankt Ingbert",
    "bad münster": "Bad Kreuznach",
    "bad muenster": "Bad Kreuznach",
    "bad münster am stein": "Bad Kreuznach",
    "bad muenster am stein": "Bad Kreuznach",
    "bad münster am stein-ebernburg": "Bad Kreuznach",
    "liebenberg": "Löwenberger Land",
}

_XMAS_SPOT_STOPWORDS = {
    "weihnachtsmarkt", "weihnachtsmärkte", "weihnachts", "weihnachten", "weihnacht",
    "weihnachtsdorf", "weihnachtszauber", "weihnachtswelt", "weihnachtsstadt",
    "weihnachtszeit", "weihnachtstreff", "christkindlmarkt", "christkindlesmarkt",
    "christkindelmarkt", "christkindchenmarkt", "adventsmarkt", "advent", "advents",
    "adventszauber", "adventstreff", "wintermarkt", "winterdorf", "winterzauber",
    "winterwelt", "winterzeit", "wintertreff", "winter", "nikolausmarkt",
    "kerstmarkt", "kerstmarkten", "kerst", "kerststad",
    "markt", "marktplatz", "rathausplatz", "innenstadt", "altstadt", "zentrum",
    "centrum", "romantischer", "romantische",
    "kleiner", "kleine", "großer", "grosser",
    "gemütlicher", "gemütlichster", "gemütliche", "schöner", "festlicher",
    "rund", "über", "unter", "durch", "beim", "nach", "diese", "dieser",
    "platz", "straße", "strasse", "kirche", "deutschland", "nederland",
    "stadt", "original", "treffpunkt", "essen", "trinken",
    "jahre", "jahren", "weihnachtliches", "weihnachtlicher", "weihnachtliche",
    "traditionelle", "traditioneller", "traditionelles", "ältester", "älteste",
    "special", "crefelder", "leidse", "eislaufbahn", "eisbahn",
}


def _canonical_xmas_city(ev: dict) -> str:
    city = (ev.get("city") or "").strip()
    country = (ev.get("country") or "DE").upper()
    if not city:
        return ""
    if country == "NL":
        if city.lower() in ("valkenburg aan de geul", "valkenburg"):
            return "Valkenburg"
        return city
    if country == "BE":
        return BE_CITY_CANONICAL.get(city.lower(), city)
    if country == "LU":
        return LU_CITY_CANONICAL.get(city.lower(), city)

    if " - " in city:
        base = city.split(" - ", 1)[0].strip()
        if base.lower() in CITY_COORDS or normalize_de_ascii(base) in CITY_COORDS:
            city = base

    if "-" in city and city.lower() not in CITY_COORDS and normalize_de_ascii(city) not in CITY_COORDS:
        left = city.split("-", 1)[0].strip()
        if left.lower() in CITY_COORDS and left.lower() not in ("bad", "neu", "alt", "ober", "unter", "sankt", "st."):
            city = left

    m_par = re.match(r"^(.+?)\s*\(([^)]+)\)$", city)
    if m_par:
        base = m_par.group(1).strip()
        par = m_par.group(2).strip().lower()
        if par not in ("oder", "westf.", "saale") and (base.lower() in CITY_COORDS or normalize_de_ascii(base) in CITY_COORDS):
            city = base

    low = city.lower()
    venue = ev.get("venue") or ""
    plz_m = re.search(r"\b(\d{5})\b", venue)
    plz = plz_m.group(1) if plz_m else ""

    ev_u_low = (ev.get("u") or "").lower()
    if low == "frankfurt":
        if plz.startswith("15") or "frankfurt-oder" in ev_u_low or "/brandenburg/" in ev_u_low or float(ev.get("lng", 8.6)) > 12.0:
            return "Frankfurt (Oder)"
        return "Frankfurt am Main"
    if low == "halle" and (plz.startswith("06") or "halle-saale" in ev_u_low or "/sachsen-anhalt/" in ev_u_low or float(ev.get("lng", 8.0)) > 10.5):
        return "Halle (Saale)"
    if low == "waldshut" and plz.startswith("79761"):
        return "Waldshut-Tiengen"
    if low == "garmisch" and plz.startswith("82467"):
        return "Garmisch-Partenkirchen"
    if low == "bietigheim" and plz.startswith("74321"):
        return "Bietigheim-Bissingen"
    if low == "annaberg" and plz.startswith("09456"):
        return "Annaberg-Buchholz"
    if low == "dessau" and plz.startswith("068"):
        return "Dessau-Roßlau"
    if low == "burg" and "hohenzollern" in (ev.get("title") or "").lower():
        return "Burg Hohenzollern"
    if low == "merode":
        return "Langerwehe"
    if low == "mülheim" and (
        plz.startswith("454")
        or (51.35 <= float(ev.get("lat", 0)) <= 51.50 and 6.75 <= float(ev.get("lng", 0)) <= 7.00)
    ):
        return "Mülheim an der Ruhr"
    return _XMAS_CITY_ALIASES.get(low, city)


def _xmas_spot_tokens(ev: dict, city: str) -> set[str]:
    title_norm = re.sub(r"([a-zäöüß])([A-ZÄÖÜ])", r"\1 \2", ev.get("title", ""))
    text = f"{title_norm} {ev.get('venue', '')}".lower()
    city_stems = {w[:5] for w in re.findall(r"[a-zäöüßà-ÿ]{4,}", (city or "").lower())}
    toks = set()
    for w in re.findall(r"[a-zäöüßà-ÿ]{5,}", text):
        if w in _XMAS_SPOT_STOPWORDS:
            continue
        if any(w.startswith(st) for st in city_stems):
            continue
        toks.add(w[:6])
    for sw in re.findall(r"\b(?:zoo|burg|dom|alm)\b", text):
        if not any(sw == st or st.startswith(sw) for st in city_stems):
            toks.add(sw)
    return toks


def _clean_xmas_spot_name(ev: dict, city: str) -> str:
    t = (ev.get("title") or "").replace("*", "").strip()
    t = re.sub(r"\b202\d\b", "", t).strip(" ,.-–—·|:")
    t = re.sub(r"(?:\.{2,}|…)+", " ", t)
    t = re.sub(r"\s+", " ", t).strip(" ,.-–—·|:")
    if city:
        esc = re.escape(city)
        t2 = re.sub(
            rf"(?:\s+(?:in|zu|von|van|op|bij|te|de|du|des|à|en))?\s+{esc}(?:\s*,\s*(?:België|Belgique|Nederland))?$",
            "",
            t,
            flags=re.I,
        ).strip(" ,.-–—·|:")
        if len(t2) >= 8 and t2.lower() not in ("winters", "magisch", "winter", "kerst", "advent", "weihnacht"):
            t = t2
        if city.lower() == "brussel":
            t = re.sub(r"(?:\s+(?:à|de|en))?\s+Bruxelles$", "", t, flags=re.I).strip(" ,.-–—·|:")
    for _ in range(2):
        t_next = re.sub(
            r"\s+(?:van|in|zu|von|op|bij|te|de|du|des|à|en|am|an|im|auf|und|et|[A-Za-z])$",
            "",
            t,
            flags=re.I,
        ).strip(" ,.-–—·|:")
        if t_next == t:
            break
        t = t_next
    t = normalize_all_caps_title(t)
    venue = (ev.get("venue") or "").strip()
    place = ""
    if venue:
        v = venue
        if city:
            v = re.sub(rf"(?:,\s*)?(?:\b\d{{4,5}}(?:\s?[A-Z]{{2}})?\s+)?{re.escape(city)}\b", "", v, flags=re.I)
        v = re.sub(r"\b\d{4,5}(?:\s?[A-Z]{2})?\b", "", v)
        v = re.sub(r"^[\s,\-–—·]+|[\s,\-–—·]+$", "", v).strip()
        if len(v) >= 4:
            cand = v.split(",")[0].strip()
            if cand.lower() not in ("zentrum", "centrum", "innenstadt", "altstadt", "markt", "stadt", "kerststad"):
                p_words = [w for w in re.findall(r"[a-zäöüßà-ÿ]{5,}", cand.lower())]
                if cand.lower() not in t.lower() and not any(w[:6] in t.lower() for w in p_words):
                    place = cand
    if place and len(t) + len(place) <= 68:
        return f"{t} ({place})"
    return t[:78]


def _pick_better_event_url(u1: str, u2: str) -> str:
    if not u1:
        return u2 or ""
    if not u2:
        return u1
    p1 = urlparse("https://" + u1.removeprefix("https://").removeprefix("http://")).path.strip("/")
    p2 = urlparse("https://" + u2.removeprefix("https://").removeprefix("http://")).path.strip("/")
    g1 = (not p1) or p1.startswith("deutschland/") or p1.endswith(".aspx")
    g2 = (not p2) or p2.startswith("deutschland/") or p2.endswith(".aspx")
    if g1 and not g2:
        return u2
    return u1


def merge_city_christmas_markets(events: list[dict]) -> list[dict]:
    """Объединяет пересекающиеся рождественские ярмарки внутри одного города в сводную карточку
    с опорной точкой центра города и списком площадок (spots). Барахолки и обычные ярмарки не затрагивает."""
    from collections import Counter, defaultdict

    non_xmas = []
    by_city: dict[tuple[str, str], list[tuple[str, dict]]] = defaultdict(list)

    for ev in events:
        if ev.get("category") != "christmas":
            non_xmas.append(ev)
            continue
        country = (ev.get("country") or "DE").upper()
        canon_city = _canonical_xmas_city(ev)
        if not canon_city:
            non_xmas.append(ev)
            continue
        by_city[(country, canon_city.lower())].append((canon_city, ev))

    merged_xmas = []
    for (country, _), pairs in by_city.items():
        city_disp = Counter(cn for cn, _ in pairs).most_common(1)[0][0]
        evs = [e for _, e in pairs]
        evs.sort(key=lambda e: (e.get("date", "9999-12-31"), e.get("title", "")))

        clusters = []
        for ev in evs:
            try:
                s = date.fromisoformat(ev["date"])
                e_d = date.fromisoformat(ev.get("endDate") or ev["date"])
            except ValueError:
                merged_xmas.append(ev)
                continue

            placed = False
            for cl in clusters:
                if s <= cl["e"] + timedelta(days=5) and cl["s"] <= e_d + timedelta(days=5):
                    dist = haversine_km(
                        float(cl["evs"][0]["lat"]), float(cl["evs"][0]["lng"]),
                        float(ev["lat"]), float(ev["lng"]),
                    )
                    if dist <= 25.0:
                        cl["evs"].append(ev)
                        cl["s"] = min(cl["s"], s)
                        cl["e"] = max(cl["e"], e_d)
                        placed = True
                        break
            if not placed:
                clusters.append({"s": s, "e": e_d, "evs": [ev]})

        for cl in clusters:
            cl_evs = cl["evs"]
            if len(cl_evs) == 1:
                merged_xmas.append(cl_evs[0])
                continue

            cl_evs.sort(key=lambda x: (
                0 if _xmas_spot_tokens(x, city_disp) else 1,
                0 if x.get("source") == "christkindlmaerkte.com" else 1,
                -(date.fromisoformat(x.get("endDate") or x["date"]) - date.fromisoformat(x["date"])).days,
                -len(_xmas_spot_tokens(x, city_disp)),
                -len(x.get("title", "")),
            ))

            _specialty_spot_re = re.compile(
                r"(?:schloss|schloß|burgweihnacht|\bburg\s+|museum|eventcenter|\bzoo\b|scheune|halle|"
                r"werk\s*2|felsenkeller|hafen|mittelalter|kunstmarkt|"
                r"wunderland|maritim|feierabend|schlösschen|feinkost|petri|kloster|\bgut\s+|"
                r"waldweihnacht|winterwald|kirmes|phantasialand|autostadt|playmobil|mediapark|"
                r"flughafen|kulturbrauerei|ökolog|ökomarkt|fairer|cranger|steeler|benrath)",
                re.I,
            )

            spot_entries = []
            for ev in cl_evs:
                title_raw = (ev.get("title") or "").strip()
                if re.match(r"^(?:van\s+|vanaf$|op\s+(?:maandag|dinsdag|woensdag|donderdag|vrijdag|zaterdag|zondag)\b|bekijk\s+\d+)", title_raw, re.I) or CKM_BAD_TITLE_RE.fullmatch(title_raw):
                    continue
                toks = _xmas_spot_tokens(ev, city_disp)
                if not toks and spot_entries:
                    # Поглощаем общий городской рынок только в другой основной городской рынок,
                    # но НЕ в узкую локальную площадку (Eventcenter, Schloss, Museum, Wunderland и т.д.)
                    main_target = next(
                        (
                            se for se in spot_entries
                            if not se["toks"] or not _specialty_spot_re.search(se["n"])
                        ),
                        None,
                    )
                    if main_target is not None:
                        main_target["u"] = _pick_better_event_url(main_target["u"], ev.get("u", ""))
                        continue

                matched_entry = None
                for entry in spot_entries:
                    et = entry["toks"]
                    if toks and et:
                        inter = len(toks & et)
                        if inter >= 1 and (inter / min(len(toks), len(et)) >= 0.5):
                            matched_entry = entry
                            break
                    elif not toks and not et:
                        matched_entry = entry
                        break

                if matched_entry is not None:
                    matched_entry["u"] = _pick_better_event_url(matched_entry["u"], ev.get("u", ""))
                    continue

                clean_sp = _clean_xmas_spot_name(ev, city_disp)
                if (
                    len(clean_sp) < 4
                    or BAD_TITLE_RE.fullmatch(clean_sp)
                    or HARD_DROP_TITLE_RE.fullmatch(clean_sp)
                    or clean_sp.lower() in (city_disp.lower(), f"{city_disp.lower()}, belgië", f"{city_disp.lower()}, belgique")
                ):
                    continue
                spot_entries.append({
                    "n": clean_sp,
                    "u": ev.get("u", ""),
                    "toks": toks,
                    "ev": ev,
                })

            coord_dict = COUNTRY_CONFIG.get(country, COUNTRY_CONFIG["DE"])["city_coords"]
            center_coords = coord_dict.get(city_disp.lower()) or coord_dict.get(normalize_de_ascii(city_disp))
            avg_lat = sum(float(e["lat"]) for e in cl_evs) / len(cl_evs)
            avg_lng = sum(float(e["lng"]) for e in cl_evs) / len(cl_evs)
            if center_coords and haversine_km(center_coords[0], center_coords[1], avg_lat, avg_lng) <= 25.0:
                lat, lng = round(center_coords[0], 5), round(center_coords[1], 5)
            else:
                lat, lng = round(avg_lat, 5), round(avg_lng, 5)

            if len(spot_entries) <= 1:
                primary = dict(spot_entries[0]["ev"] if spot_entries else cl_evs[0])
                primary["city"] = city_disp
                primary["date"] = cl["s"].isoformat()
                if cl["e"] != cl["s"]:
                    primary["endDate"] = cl["e"].isoformat()
                else:
                    primary.pop("endDate", None)
                if any(e.get("free") for e in cl_evs):
                    primary["free"] = True
                if not primary.get("org"):
                    for e in cl_evs:
                        if e.get("org"):
                            primary["org"] = e["org"]
                            break
                for e in cl_evs:
                    primary["u"] = _pick_better_event_url(primary.get("u", ""), e.get("u", ""))
                merged_xmas.append(primary)
                continue

            plz_list = []
            for e in cl_evs:
                m_p = re.search(r"\b(\d{5})\b", e.get("venue") or "")
                if m_p:
                    plz_list.append(m_p.group(1))
            main_plz = Counter(plz_list).most_common(1)[0][0] if plz_list else ""
            venue_city = f"{main_plz} {city_disp}".strip() if main_plz else city_disp

            best_u = ""
            best_source = cl_evs[0].get("source", "")
            for e in cl_evs:
                prev_u = best_u
                best_u = _pick_better_event_url(best_u, e.get("u", ""))
                if best_u != prev_u and e.get("source"):
                    best_source = e["source"]

            spots_payload = []
            for entry in spot_entries:
                sp_obj = {"n": entry["n"]}
                if entry["u"] and not _is_bare_aggregator_url(entry["u"]):
                    sp_obj["u"] = entry["u"]
                spots_payload.append(sp_obj)

            if country == "NL":
                city_title = f"Kerstmarkten {city_disp}"
            elif country == "LU":
                city_title = f"Marchés de Noël {city_disp}"
            elif country == "BE":
                city_title = f"Marchés de Noël {city_disp}" if city_disp in ("Liège", "Namur", "Charleroi", "Mons", "Durbuy", "Tournai") else f"Kerstmarkten {city_disp}"
            else:
                city_title = f"Weihnachtsmärkte {city_disp}"
            cid_raw = f"xmas-city|{country}|{city_disp.lower()}|{cl['s'].year}|{cl['s'].month}"
            ev_id = "ev-" + hashlib.md5(cid_raw.encode("utf-8")).hexdigest()[:12]

            city_ev = {
                "id": ev_id,
                "country": country,
                "title": city_title,
                "category": "christmas",
                "city": city_disp,
                "venue": venue_city,
                "date": cl["s"].isoformat(),
                "time": "",
                "indoor": all(bool(e.get("indoor")) for e in cl_evs),
                "lat": lat,
                "lng": lng,
                "dk": "xmas_city",
                "source": best_source,
                "spots": spots_payload,
            }
            if cl["e"] != cl["s"]:
                city_ev["endDate"] = cl["e"].isoformat()
            if any(e.get("free") for e in cl_evs):
                city_ev["free"] = True
            if best_u:
                city_ev["u"] = best_u
            merged_xmas.append(city_ev)

    return non_xmas + merged_xmas


def load_geo_cache() -> dict:
    if os.path.exists(GEO_CACHE_FILE):
        try:
            with open(GEO_CACHE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except Exception:
            return {}
    return {}


def save_geo_cache(cache: dict) -> None:
    try:
        with open(GEO_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False, indent=2)
    except Exception as exc:
        print(f"[warn] Не удалось сохранить geo_cache: {exc}")


def tr_cache_key(source_lang: str, target_lang: str, text: str) -> str:
    return f"{source_lang}>{target_lang}|{text}"


def get_cached_tr(tr_store: dict, source_lang: str, target_lang: str, text: str) -> str:
    clean = (text or "").strip()
    if not clean:
        return ""
    if source_lang == target_lang:
        return clean
    val = tr_store.get(tr_cache_key(source_lang, target_lang, clean))
    if val:
        return val
    if source_lang == "ru":
        return tr_store.get(f"{target_lang}|{clean}", "")
    return ""


def translate_batch(texts: list[str], source_lang: str, target_lang: str, cache: dict) -> bool:
    tr_store = cache.setdefault("__tr__", {})
    unique_missing = []
    seen_local = set()
    for txt in texts:
        clean = (txt or "").strip()
        if not clean or clean in seen_local:
            continue
        seen_local.add(clean)
        if not get_cached_tr(tr_store, source_lang, target_lang, clean):
            unique_missing.append(clean)

    if not unique_missing:
        return False

    updated = False
    chunk = []
    chunk_len = 0
    chunks = []
    for item in unique_missing:
        if chunk and (len(chunk) >= 12 or chunk_len + len(item) > 1500):
            chunks.append(chunk)
            chunk = [item]
            chunk_len = len(item)
        else:
            chunk.append(item)
            chunk_len += len(item)
    if chunk:
        chunks.append(chunk)

    sep = "\n@@\n"
    for grp in chunks:
        joined = sep.join(grp)
        try:
            resp = requests.get(
                "https://translate.googleapis.com/translate_a/single",
                params={
                    "client": "gtx",
                    "sl": source_lang,
                    "tl": target_lang,
                    "dt": "t",
                    "q": joined,
                },
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=10,
            )
            if resp.status_code == 200:
                payload = resp.json()
                translated_full = "".join(
                    part[0] for part in payload[0] if part and part[0]
                )
                parts = [p.strip() for p in re.split(r"\s*@@\s*", translated_full)]
                if len(parts) == len(grp):
                    for orig_s, trans_s in zip(grp, parts):
                        if trans_s:
                            tr_store[tr_cache_key(source_lang, target_lang, orig_s)] = trans_s
                            updated = True
                else:
                    for orig_s in grp:
                        r1 = requests.get(
                            "https://translate.googleapis.com/translate_a/single",
                            params={"client": "gtx", "sl": source_lang, "tl": target_lang, "dt": "t", "q": orig_s},
                            headers={"User-Agent": "Mozilla/5.0"},
                            timeout=8,
                        )
                        if r1.status_code == 200:
                            t1 = "".join(p[0] for p in r1.json()[0] if p and p[0]).strip()
                            if t1:
                                tr_store[tr_cache_key(source_lang, target_lang, orig_s)] = t1
                                updated = True
                        time.sleep(0.15)
            time.sleep(0.25)
        except Exception as exc:
            print(f"[tr] Ошибка перевода ({source_lang}->{target_lang}): {exc}")
            break

    return updated


class Geocoder:
    def __init__(self, max_city_calls: int = 120, max_street_calls: int = 30):
        self.cache = load_geo_cache()
        self.city_calls = 0
        self.street_calls = 0
        self.max_city_calls = max_city_calls
        self.max_street_calls = max_street_calls
        self.dirty = False

    def _in_country_bounds(self, lat: float, lng: float, country: str) -> bool:
        cfg = COUNTRY_CONFIG.get((country or "DE").upper(), COUNTRY_CONFIG["DE"])
        lat_min, lat_max, lng_min, lng_max = cfg["bounds"]
        return lat_min <= lat <= lat_max and lng_min <= lng <= lng_max

    _UNIQUE_MAJOR_DE_CITIES = {
        "berlin", "hamburg", "münchen", "muenchen", "köln", "koeln", "frankfurt am main",
        "stuttgart", "düsseldorf", "leipzig", "dortmund", "essen", "bremen", "dresden",
        "hannover", "nürnberg", "duisburg", "bochum", "wuppertal", "bielefeld", "bonn",
        "mannheim", "karlsruhe", "wiesbaden", "augsburg", "aachen", "kiel", "lübeck",
        "rostock", "magdeburg", "erfurt", "chemnitz", "potsdam", "heidelberg", "regensburg",
        "würzburg", "kassel", "braunschweig", "göttingen", "saarbrücken", "trier", "koblenz",
    }

    def _coords_consistent_with_plz(self, coords: tuple[float, float], plz: str, country: str, city_hint: str = "") -> bool:
        if city_hint and normalize_de_ascii(city_hint.strip().lower()) in self._UNIQUE_MAJOR_DE_CITIES:
            return True
        if not plz or country != "DE" or len(plz) != 5 or not plz.isdigit():
            return True
        ref = NRW_PLZ3_COORDS.get(plz[:3]) or DE_PLZ2_COORDS.get(plz[:2])
        if not ref:
            return True
        return haversine_km(coords[0], coords[1], ref[0], ref[1]) <= 115.0

    def lookup(self, city: str, plz: str = "", venue: str = "", country: str = "DE", title: str = ""):
        country = (country or "DE").upper()
        country_name = COUNTRY_CONFIG.get(country, COUNTRY_CONFIG["DE"])["name"]
        cc_param = country.lower()

        city_clean = re.sub(r"\s+", " ", (city or "").strip())
        city_base = re.split(r"[,(/]| - ", city_clean)[0].strip()

        street_hint = extract_clean_street(f"{venue or ''} {city_clean}", city=city_clean)
        if street_hint and not any(ch.isdigit() for ch in street_hint):
            street_hint = ""

        if street_hint:
            street_key = f"st|{country}|{street_hint.lower()}|{plz}|{city_clean.lower()}"
            if street_key in self.cache:
                val = self.cache[street_key]
                if val and self._coords_consistent_with_plz(tuple(val), plz, country):
                    return tuple(val)
            elif self.street_calls < self.max_street_calls:
                query_st = f"{street_hint}, {plz} {city_clean}, {country_name}".strip()
                query_st = re.sub(r"\s+", " ", query_st)
                try:
                    self.street_calls += 1
                    time.sleep(1.05)
                    resp = http_get(
                        "https://nominatim.openstreetmap.org/search",
                        params={"format": "json", "limit": 1, "countrycodes": cc_param, "q": query_st},
                        headers={"User-Agent": "MarktRadar-Bot/1.7 (berloga-lab)"},
                        timeout=10,
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        if data:
                            lat = float(data[0]["lat"])
                            lng = float(data[0]["lon"])
                            if self._in_country_bounds(lat, lng, country) and self._coords_consistent_with_plz((lat, lng), plz, country):
                                coords_st = (round(lat, 5), round(lng, 5))
                                self.cache[street_key] = list(coords_st)
                                self.dirty = True
                                return coords_st
                    self.cache[street_key] = None
                    self.dirty = True
                except Exception as exc:
                    print(f"[geo] Ошибка геокодинга улицы '{query_st}': {exc}")

        coord_dict = COUNTRY_CONFIG.get(country, COUNTRY_CONFIG["DE"])["city_coords"]
        district_hint = find_district_in_text(f"{venue or ''} {title or ''}", city_clean, country=country)
        if district_hint:
            d_coords = coord_dict.get(district_hint.lower()) or coord_dict.get(normalize_de_ascii(district_hint))
            if d_coords and self._coords_consistent_with_plz(d_coords, plz, country):
                return d_coords

        candidates = [city_clean.lower(), normalize_de_ascii(city_clean)]
        if "-" in city_clean and country == "DE":
            right_p = city_clean.split("-", 1)[-1].strip().lower()
            left_p = city_clean.split("-", 1)[0].strip().lower()
            candidates.extend([right_p, normalize_de_ascii(right_p), left_p, normalize_de_ascii(left_p)])
        candidates.extend([city_base.lower(), normalize_de_ascii(city_base)])

        for candidate in candidates:
            if candidate in coord_dict:
                cand_coords = coord_dict[candidate]
                if self._coords_consistent_with_plz(cand_coords, plz, country, city_hint=candidate):
                    return cand_coords
        low_base = normalize_de_ascii(city_base)
        for known in sorted(coord_dict.keys(), key=len, reverse=True):
            if len(known) >= 4 and re.search(r"\b" + re.escape(known) + r"\b", low_base):
                cand_coords = coord_dict[known]
                if self._coords_consistent_with_plz(cand_coords, plz, country):
                    return cand_coords

        cache_key = f"{country}|{plz}|{city_base.lower()}" if plz else f"{country}|{city_base.lower()}"
        if cache_key in self.cache:
            val = self.cache[cache_key]
            if val and self._coords_consistent_with_plz(tuple(val), plz, country):
                return tuple(val)

        if self.city_calls < self.max_city_calls and (city_base or plz):
            query = f"{plz} {city_base}, {country_name}".strip()
            query = re.sub(r"\s+", " ", query)
            try:
                self.city_calls += 1
                time.sleep(1.05)
                resp = http_get(
                    "https://nominatim.openstreetmap.org/search",
                    params={"format": "json", "limit": 1, "countrycodes": cc_param, "q": query},
                    headers={"User-Agent": "MarktRadar-Bot/1.7 (berloga-lab)"},
                    timeout=10,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    if data:
                        lat = float(data[0]["lat"])
                        lng = float(data[0]["lon"])
                        if self._in_country_bounds(lat, lng, country) and self._coords_consistent_with_plz((lat, lng), plz, country):
                            self.cache[cache_key] = [round(lat, 5), round(lng, 5)]
                            self.dirty = True
                            return (round(lat, 5), round(lng, 5))
                self.cache[cache_key] = None
                self.dirty = True
            except Exception as exc:
                print(f"[geo] Ошибка геокодинга '{query}': {exc}")

        if country == "DE" and plz and len(plz) == 5:
            if plz[:3] in NRW_PLZ3_COORDS:
                return NRW_PLZ3_COORDS[plz[:3]]
            if plz[:2] in DE_PLZ2_COORDS:
                return DE_PLZ2_COORDS[plz[:2]]
        if country == "NL" and plz and len(plz) >= 4 and plz[:2] in NL_PLZ2_COORDS:
            return NL_PLZ2_COORDS[plz[:2]]
        if country == "BE" and plz:
            p_digits = re.sub(r"\D+", "", plz)
            if len(p_digits) == 4 and p_digits[:2] in BE_PLZ2_COORDS:
                return BE_PLZ2_COORDS[p_digits[:2]]
        if country == "LU" and plz:
            p_digits = re.sub(r"\D+", "", plz)
            if len(p_digits) == 4 and p_digits[0] in LU_PLZ1_COORDS:
                return LU_PLZ1_COORDS[p_digits[0]]

        return None


def detect_indoor(text: str) -> bool:
    low = text.lower()
    if "freigelände" in low and "überdacht" not in low and "halle" not in low:
        return False
    return any(k in low for k in INDOOR_KEYWORDS)


def is_spam(text: str, title: str = "") -> bool:
    low = (text or "").lower()
    if any(k in low for k in HARD_SPAM_KEYWORDS):
        return True
    if any(k in low for k in CONTEXT_SPAM_KEYWORDS):
        if title and EXPLICIT_MARKET_TITLE_RE.search(title):
            return False
        return True
    return False


def format_date_ru(d: date, end_d: date = None) -> tuple[str, str]:
    wd = d.weekday()
    if end_d and end_d > d:
        label = f"{d.day} {MONTHS_RU[d.month]} – {end_d.day} {MONTHS_RU[end_d.month]}"
    else:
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


def parse_date_span(text: str, ref_year: int = 2026, max_span_days: int = 65) -> tuple[date | None, date | None]:
    text = re.sub(r"\b1er\b", "1", text or "", flags=re.I)
    m_vandaag = NL_VANDAAG_UNTIL_RE.search(text)
    if m_vandaag:
        try:
            d2 = int(m_vandaag.group(1))
            mon2 = GERMAN_MONTHS.get(m_vandaag.group(2).lower(), 0)
            yr2_raw = m_vandaag.group(3)
            if mon2 and 1 <= d2 <= 31:
                today_d = datetime.now(TZ).date()
                if yr2_raw:
                    yr2 = int(yr2_raw)
                else:
                    yr2 = today_d.year + 1 if (today_d.month >= 10 and mon2 <= 3) else today_d.year
                e_vd = date(yr2, mon2, d2)
                if e_vd >= today_d and (e_vd - today_d).days <= max_span_days:
                    return today_d, e_vd
        except ValueError:
            pass

    m_cross_mon = NL_CROSS_MONTH_RANGE_RE.search(text or "")
    if m_cross_mon:
        try:
            d1 = int(m_cross_mon.group(1))
            m1 = GERMAN_MONTHS.get(m_cross_mon.group(2).lower(), 0)
            y1_raw = m_cross_mon.group(3)
            d2 = int(m_cross_mon.group(4))
            m2 = GERMAN_MONTHS.get(m_cross_mon.group(5).lower(), 0)
            y2_raw = m_cross_mon.group(6)
            if m1 and m2 and 1 <= d1 <= 31 and 1 <= d2 <= 31:
                if y1_raw and y2_raw:
                    y1, y2 = int(y1_raw), int(y2_raw)
                elif y2_raw:
                    y2 = int(y2_raw)
                    y1 = y2 - 1 if (m1 >= 10 and m2 <= 3) else y2
                elif y1_raw:
                    y1 = int(y1_raw)
                    y2 = y1 + 1 if (m1 >= 10 and m2 <= 3) else y1
                else:
                    y1 = ref_year + 1 if (ref_year == 2026 and m1 <= 3) else ref_year
                    y2 = y1 + 1 if (m1 >= 10 and m2 <= 3) else y1
                s_cm = date(y1, m1, d1)
                e_cm = date(y2, m2, d2)
                if e_cm >= s_cm and (e_cm - s_cm).days <= max_span_days:
                    return s_cm, e_cm
        except ValueError:
            pass

    m_same_mon = NL_SAME_MONTH_RANGE_RE.search(text or "")
    if m_same_mon:
        try:
            d1 = int(m_same_mon.group(1))
            d2 = int(m_same_mon.group(2))
            mon = GERMAN_MONTHS.get(m_same_mon.group(3).lower(), 0)
            yr_raw = m_same_mon.group(4)
            if mon and 1 <= d1 <= 31 and 1 <= d2 <= 31:
                if yr_raw:
                    yr = int(yr_raw) if len(yr_raw) == 4 else (2000 + int(yr_raw))
                else:
                    yr = ref_year + 1 if (ref_year == 2026 and mon <= 3) else ref_year
                s_sm = date(yr, mon, d1)
                e_sm = date(yr, mon, d2)
                if e_sm >= s_sm and (e_sm - s_sm).days <= max_span_days:
                    return s_sm, e_sm
        except ValueError:
            pass

    m_full_range = FULL_DATE_RANGE_RE.search(text or "")
    if m_full_range:
        try:
            s_fr = date(int(m_full_range.group(3)), int(m_full_range.group(2)), int(m_full_range.group(1)))
            e_fr = date(int(m_full_range.group(6)), int(m_full_range.group(5)), int(m_full_range.group(4)))
            if e_fr >= s_fr and (e_fr - s_fr).days <= max_span_days:
                return s_fr, e_fr
        except ValueError:
            pass

    m_dash_range = NL_DASH_RANGE_RE.search(text or "")
    if m_dash_range:
        try:
            s_dr = date(int(m_dash_range.group(3)), int(m_dash_range.group(2)), int(m_dash_range.group(1)))
            e_dr = date(int(m_dash_range.group(6)), int(m_dash_range.group(5)), int(m_dash_range.group(4)))
            if e_dr >= s_dr and (e_dr - s_dr).days <= max_span_days:
                return s_dr, e_dr
        except ValueError:
            pass

    full_matches = GERMAN_DATE_RE.findall(text or "")
    parsed_full = []
    for d_tup in full_matches:
        try:
            parsed_full.append(date(int(d_tup[2]), int(d_tup[1]), int(d_tup[0])))
        except ValueError:
            pass

    if len(parsed_full) >= 2:
        start_d = min(parsed_full)
        end_d = max(parsed_full)
        if (end_d - start_d).days <= max_span_days:
            return start_d, end_d
        return start_d, start_d

    m_range = DATE_RANGE_SHORT_RE.search(text or "")
    if m_range:
        try:
            d1, m1 = int(m_range.group(1)), int(m_range.group(2))
            d2, m2 = int(m_range.group(3)), int(m_range.group(4))
            y2 = int(m_range.group(5)) if m_range.group(5) else ref_year
            if not m_range.group(5) and m1 >= 10 and m2 <= 3:
                y2 = ref_year + 1
            y1 = y2 - 1 if (m1 >= 10 and m2 <= 3) else y2
            start_d = date(y1, m1, d1)
            end_d = date(y2, m2, d2)
            if end_d >= start_d and (end_d - start_d).days <= max_span_days:
                return start_d, end_d
        except ValueError:
            pass

    if len(parsed_full) == 1:
        return parsed_full[0], parsed_full[0]

    dash_matches = NL_DASH_DATE_RE.findall(text or "")
    parsed_dash = []
    for d_tup in dash_matches:
        try:
            parsed_dash.append(date(int(d_tup[2]), int(d_tup[1]), int(d_tup[0])))
        except ValueError:
            pass
    if len(parsed_dash) >= 2:
        start_d = min(parsed_dash)
        end_d = max(parsed_dash)
        if (end_d - start_d).days <= max_span_days:
            return start_d, end_d
        return start_d, start_d
    if len(parsed_dash) == 1:
        return parsed_dash[0], parsed_dash[0]

    named_full = GERMAN_NAMED_DATE_RE.findall(text or "")
    if len(named_full) >= 2:
        parsed_nf = []
        for m_tup in named_full:
            mon = GERMAN_MONTHS.get(m_tup[1].lower())
            if mon:
                try:
                    parsed_nf.append(date(int(m_tup[2]), mon, int(m_tup[0])))
                except ValueError:
                    pass
        if len(parsed_nf) >= 2:
            s_nf, e_nf = min(parsed_nf), max(parsed_nf)
            if (e_nf - s_nf).days <= max_span_days:
                return s_nf, e_nf
            return s_nf, s_nf

    named_noyear = GERMAN_NAMED_NO_YEAR_RE.findall(text or "")
    if len(named_noyear) >= 2 and not named_full:
        parsed_ny = []
        for m_tup in named_noyear:
            mon = GERMAN_MONTHS.get(m_tup[1].lower())
            if mon:
                yr = ref_year + 1 if (ref_year == 2026 and mon <= 3) else ref_year
                try:
                    parsed_ny.append(date(yr, mon, int(m_tup[0])))
                except ValueError:
                    pass
        if len(parsed_ny) >= 2:
            s_ny, e_ny = min(parsed_ny), max(parsed_ny)
            if (e_ny - s_ny).days <= max_span_days:
                return s_ny, e_ny

    d_named = parse_any_german_date(text or "", ref_year=ref_year)
    if d_named:
        return d_named, d_named

    slash_matches = NL_SLASH_DATE_RE.findall(text or "")
    parsed_sl = []
    for d_tup in slash_matches:
        try:
            parsed_sl.append(date(int(d_tup[2]), int(d_tup[1]), int(d_tup[0])))
        except ValueError:
            pass
    if len(parsed_sl) >= 2:
        s_sl, e_sl = min(parsed_sl), max(parsed_sl)
        return (s_sl, e_sl) if (e_sl - s_sl).days <= max_span_days else (s_sl, s_sl)
    if len(parsed_sl) == 1:
        return parsed_sl[0], parsed_sl[0]

    iso_matches = ISO_DATE_RE.findall(text or "")
    parsed_iso = []
    for d_tup in iso_matches:
        try:
            parsed_iso.append(date(int(d_tup[0]), int(d_tup[1]), int(d_tup[2])))
        except ValueError:
            pass
    if len(parsed_iso) >= 2:
        s_is, e_is = min(parsed_iso), max(parsed_iso)
        return (s_is, e_is) if (e_is - s_is).days <= max_span_days else (s_is, s_is)
    if len(parsed_iso) == 1:
        return parsed_iso[0], parsed_iso[0]

    m_sd = NL_SHORT_DASH_DATE_RE.search(text or "")
    if m_sd:
        try:
            d_num, m_num = int(m_sd.group(1)), int(m_sd.group(2))
            if 1 <= d_num <= 31 and 1 <= m_num <= 12:
                yr = ref_year + 1 if (ref_year == 2026 and m_num <= 3) else ref_year
                return date(yr, m_num, d_num), date(yr, m_num, d_num)
        except ValueError:
            pass

    return None, None


def parse_any_german_date(text: str, ref_year: int = 2026):
    text = re.sub(r"\b1er\b", "1", text or "", flags=re.I)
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
            yr = ref_year + 1 if (ref_year == 2026 and month <= 3) else ref_year
            try:
                return date(yr, month, day_num)
            except ValueError:
                return None
    return None


def parse_time(text: str, default_time: str = "") -> str:
    """Возвращает интервал "HH:MM – HH:MM", "HH:MM+" (только начало) или "" (время неизвестно).
    default_time оставлен для совместимости и намеренно игнорируется: придуманное время
    выглядит в карточке как факт, поэтому клиент показывает «время уточняйте»."""
    for m in TIME_RE.finditer(text or ""):
        t1 = m.group(1).replace(".", ":")
        t2 = m.group(2).replace(".", ":")
        try:
            h1, m1 = map(int, t1.split(":"))
            h2, m2 = map(int, t2.split(":"))
            if 5 <= h1 <= 23 and 0 <= m1 <= 59 and 6 <= h2 <= 23 and 0 <= m2 <= 59 and (h2 > h1 or (h2 == h1 and m2 > m1)):
                return f"{h1:02d}:{m1:02d} – {h2:02d}:{m2:02d}"
        except ValueError:
            pass
    m_uhr = TIME_UHR_RE.search(text or "")
    if m_uhr:
        h1, min1 = int(m_uhr.group(1)), m_uhr.group(2) or "00"
        h2, min2 = int(m_uhr.group(3)), m_uhr.group(4) or "00"
        if 5 <= h1 <= 23 and 6 <= h2 <= 23 and (h2 > h1 or (h2 == h1 and int(min2) > int(min1))):
            return f"{h1:02d}:{min1} – {h2:02d}:{min2}"
    for pat_t in (TIME_SHORT_UHR_RE, BEGINN_ENDE_TIME_RE):
        m_t = pat_t.search(text or "")
        if m_t:
            h1, min1 = int(m_t.group(1)), m_t.group(2) or "00"
            h2, min2 = int(m_t.group(3)), m_t.group(4) or "00"
            if 5 <= h1 <= 23 and 6 <= h2 <= 23 and (h2 > h1 or (h2 == h1 and int(min2) > int(min1))):
                return f"{h1:02d}:{min1} – {h2:02d}:{min2}"
    m_single = SINGLE_TIME_UHR_RE.search(text or "")
    if m_single:
        if m_single.group(1):
            h1, m1 = int(m_single.group(1)), int(m_single.group(2))
            if 5 <= h1 <= 23 and 0 <= m1 <= 59:
                return f"{h1:02d}:{m1:02d}+"
        if m_single.group(3):
            h1 = int(m_single.group(3))
            if 5 <= h1 <= 23:
                return f"{h1:02d}:00+"
    for ln in (text or "").splitlines():
        m_bare = BARE_TIME_LINE_RE.match(ln)
        if m_bare:
            h1, min1 = int(m_bare.group(1)), m_bare.group(2)
            if 5 <= h1 <= 23 and 0 <= int(min1) <= 59:
                if m_bare.group(3):
                    h2, min2 = int(m_bare.group(3)), m_bare.group(4)
                    if 6 <= h2 <= 23 and (h2 > h1 or (h2 == h1 and int(min2) > int(min1))):
                        return f"{h1:02d}:{min1} – {h2:02d}:{min2}"
                return f"{h1:02d}:{min1}+"
    return ""


def ru_city_to_de(ru_name: str) -> str:
    clean = re.sub(r"\s+", " ", (ru_name or "").strip(" ·•:-"))
    low = clean.lower()
    if low in RU_TO_DE_CITY:
        return RU_TO_DE_CITY[low]
    return clean


def make_event_id(city: str, ev_date: str, title: str, country: str = "DE") -> str:
    clean_t = re.sub(r"\W+", "", title.lower())[:30]
    raw = f"{country.upper()}|{city.lower().strip()}|{ev_date}|{clean_t}"
    return "ev-" + hashlib.md5(raw.encode("utf-8")).hexdigest()[:12]


NL_BOILERPLATE_TAIL_RE = re.compile(
    r"\s*(?:\(Gemeente\b|\bLigt\s+aan\b|\bGelegen\s+aan\b|\bBurgermeester\b|\bBurgemeester\b|\bMeer\s+informatie\b).*$",
    re.I,
)

NL_JUNK_TITLE_RE = re.compile(
    r"^(?:waar\??|opmerking|datum\s+en\s+locatie|aankomende\s+markten|"
    r"tickets?|lees\s+verder|toon\s+info|bekijk\s+evenement|favorite_border|uitgelicht|"
    r"mehr\s+erfahren|privacy\s+en\s+cookies|bereikbaarheidspagina|"
    r"vanaf|van\s+(?:zaterdag|zondag|vrijdag|maandag|dinsdag|woensdag|donderdag)\b.*|"
    r"op\s+(?:zaterdag|zondag|vrijdag|maandag|dinsdag|woensdag|donderdag)\b.*|"
    r"alle\s+evenementen\b.*|evenement\s+in\s+.*|tentoonstelling\b.*|de\s+\d+\s+leukste\b.*|overzicht\s+van\s+uitjes\b.*|"
    r"festivals\s+in\s+(?:januari|februari|maart|april|mei|juni|juli|augustus|september|oktober|november|december)\b.*|"
    r"verrassend\s+er\s+op\s+uit\b.*|"
    r"(?:kerstmarkten|markten|rommelmarkten|vlooienmarkten)(?:\s*(?:en|&)\s*(?:kerstfairs|fairs))?\s+in\s+"
    r"(?:utrecht|groningen|flevoland|noord-holland|zuid-holland|gelderland|overijssel|limburg|noord-brabant|drenthe|friesland|zeeland|nederland)\b.*|"
    r"lijkt\s+deze\s+rommelmarkt\b.*|naast\s+de\s+bekende\b.*|"
    r"meer\s+rommelmarkten\b.*|meld\s+je\s+rommelmarkt\b.*|"
    r"rommelmarkten|vlooienmarkten|kerstmarkten|"
    r"parkeer\w*\b.*|park\s*&\s*train|alleen\s+maandag\b.*|"
    r"arriva\s+tickets\b.*|bereikbaarheid\b.*|boek\s+je\s+verblijf\b.*|"
    r"cultuur[\u00ad\-]?programma|kribkes[\u00ad\-]?wandelingen|"
    r"een\s+magische\s+kerst\b.*|"
    r"het\s+cultureel\s+programma\b.*|je\s+reist\s+in\b.*|"
    r"tickets\s+zijn\s+boekbaar\b.*|grotbiken\b.*|ongelofelijk\s+zand|"
    r"route\s+d['’]amuse|winterglow|ijskunstenaars|ijsbanen\s+en\s+schaatsbanen|"
    r"(?:\d+\s+)?persoon\s+kijkt\b.*|\d+\s+personen\s+kijken\b.*|"
    r"op\s+een\s+rij|plaats\s+dan\s+hier\b.*|gratis\s+uitjes\b.*|zin\s+om\s+een\s+markt\b.*|"
    r"kerststallenroutes\b.*|heel\s+veel\s+aanbod\b.*|mode\s+bewonderen\b.*|markeer\s+zondag\b.*|"
    r"borgen\s+in\s+groningen\b.*|vreeswijk\s*-\s*nieuwegein|\(?achter\s+hotel\b.*|"
    r"modelspoorclub\s+de|.*\bhoudt\s+op\s+\d+.*|"
    r"bekijk\s+de\b.*|gratis\s+parkeren|de\s+oude|ontdek\s+de\s+mooiste\b.*|zeker\s+een\s+bezoekje\s+waard|"
    r"(?:drenthe|overijssel|gelderland|limburg|utrecht|groningen|friesland|flevoland|zeeland|noord-holland|zuid-holland|noord-brabant)|"
    r"[a-z0-9\-]+\.(?:nl|de|com|eu))$",
    re.I,
)

NL_SENTENCE_TITLE_RE = re.compile(
    r"^(?:in\s+het\s+|in\s+de\s+aanloop\s+|op\s+de\s+|beleef\s+de\s+|maar\s+liefst\s+|van\s+catwalk\s+|"
    r"de\s+kerstmarkten\s+in\s+|de\s+nostalgische\s+.*brengt\s+|kom\s+gezellig\s+|"
    r"ontdek\s+|geniet\s+van\s+|rondom\s+de\s+|drie\s+hallen\s+gevuld\s+)",
    re.I,
)

NL_NON_TITLE_CANDIDATE_RE = re.compile(
    r"^(?:kraam\s*€.*|€\s*\d.*|org\.?\s*buro\b.*|don\s+events|.*\b\d{4}\s?[A-Z]{2}\b.*)$",
    re.I,
)

NL_CANONICAL_CITY_CASE = {
    "'s-hertogenbosch": "'s-Hertogenbosch",
    "'s-gravenhage": "'s-Gravenhage",
    "den bosch": "Den Bosch",
    "den haag": "Den Haag",
    "den helder": "Den Helder",
    "den hoorn": "Den Hoorn",
    "den hout": "Den Hout",
    "den dungen": "Den Dungen",
    "de bilt": "De Bilt",
    "de lutte": "De Lutte",
    "bergen op zoom": "Bergen op Zoom",
    "alphen aan den rijn": "Alphen aan den Rijn",
    "capelle aan den ijssel": "Capelle aan den IJssel",
    "ouderkerk aan de amstel": "Ouderkerk aan de Amstel",
    "valkenburg aan de geul": "Valkenburg",
    "schin op geul": "Schin op Geul",
    "cadier en keer": "Cadier en Keer",
    "broek in waterland": "Broek in Waterland",
    "wijk aan zee": "Wijk aan Zee",
    "heilig landstichting": "Heilig Landstichting",
    "etten-leur": "Etten-Leur",
    "sittard-geleen": "Sittard-Geleen",
}


def is_bad_nl_title(title: str) -> bool:
    t = (title or "").replace("\u00ad", "")
    t = re.sub(r"^[\W_]+|[\W_]+$", "", re.sub(r"\s+", " ", t)).strip()
    if len(t) < 4:
        return True
    if HARD_DROP_TITLE_RE.fullmatch(t) or NL_JUNK_TITLE_RE.fullmatch(t) or BAD_TITLE_RE.fullmatch(t):
        return True
    if re.fullmatch(r"\(?\d{1,2}e\s+[eé]dition\)?", t, re.I):
        return True
    if NL_SENTENCE_TITLE_RE.search(t):
        return True
    if t.lower() in NL_CITY_COORDS:
        return True
    if re.match(r"^(?:van\s+|bekijk\s+\d+)", t, re.I):
        return True
    if "?" in t or (len(t) > 72 and (". " in t or "!" in t or " vindt " in t.lower() or re.search(r"\b(?:is\s+één|is\s+een|zijn\s+er|vindt\s+plaats|m²|m2|gevuld\s+met|kramen\s+vol|verandert\s+de|paradijs\s+voor)\b", t, re.I))):
        return True
    if re.search(
        r"\b(?:parkeerticket|parkeer\s+je\s+auto|arriva|boek\s+je\s+verblijf|"
        r"meld\s+je\s+rommelmarkt|meer\s+rommelmarkten|privacy\s+en\s+cookies|"
        r"lijkt\s+deze\s+rommelmarkt|alle\s+evenementen|overzicht\s+van\s+uitjes|"
        r"leukste\s+(?:musea|attracties|theaters))\b",
        t,
        re.I,
    ):
        return True
    return False


def clean_nl_city(raw_city: str) -> str:
    c = re.sub(r"\s*\([^)]*\)", "", raw_city or "").strip(" ,.-|/:;")
    c = re.split(r"\b(?:Locatie|Binnen|Buiten|Meer|Nederland|Rommelmarkt|Vlooienmarkt)\b", c, flags=re.I)[0].strip(" ,.-|/:;")
    known = find_known_nl_city_in_text(c)
    res = known or c[:35]
    low = res.lower()
    if low in NL_CANONICAL_CITY_CASE:
        return NL_CANONICAL_CITY_CASE[low]
    if res.isupper() or res.islower():
        res = " ".join(w.capitalize() if w not in ("aan", "den", "de", "op", "in", "en", "van", "het") else w for w in res.lower().split())
        if res:
            res = res[0].upper() + res[1:]
    return res


def clean_nl_title(raw_title: str, city: str) -> str:
    """Очищает заголовок нидерландской карточки от мягких переносов, приклеенных дат, описаний местности и служебных хвостов."""
    t = html.unescape(raw_title or "").replace("\u00ad", "")
    t = re.sub(r"\s+", " ", t).strip(" *|/:;-·")
    if re.fullmatch(r"meer\s+(?:informatie|info)|bekijk(?:\s+(?:meer|evenement))?|toon\s+info|details|info", t, flags=re.I):
        return ""
    t = NL_BOILERPLATE_TAIL_RE.sub("", t).strip(" ,.-|")
    t = re.sub(r"^(?:maandag|dinsdag|woensdag|donderdag|vrijdag|zaterdag|zondag)\s+(?=\d{1,2}\b)", "", t, flags=re.I).strip(" ,.-|")
    t = NL_CROSS_MONTH_RANGE_RE.split(t)[0].strip(" ,.-|")
    t = NL_SAME_MONTH_RANGE_RE.split(t)[0].strip(" ,.-|")
    t = GERMAN_NAMED_DATE_RE.split(t)[0].strip(" ,.-|")
    t = GERMAN_NAMED_NO_YEAR_RE.split(t)[0].strip(" ,.-|")
    t = NL_DASH_DATE_RE.split(t)[0].strip(" ,.-|")
    t = GERMAN_DATE_RE.split(t)[0].strip(" ,.-|")
    t = re.sub(r",?\s*Nederland\b.*$", "", t, flags=re.I).strip(" ,.-|")
    t = re.sub(r"\s+(?:vanaf|t/m|op\s+(?:zaterdag|zondag|vrijdag|maandag|dinsdag|woensdag|donderdag))$", "", t, flags=re.I).strip(" ,.-|")
    t = re.sub(r"\s+Nieuw$", "", t).strip(" ,.-|")
    t = re.sub(r"^Uitgelicht\s+", "", t, flags=re.I).strip(" ,.-|")
    if city:
        esc_c = re.escape(city)
        t = re.sub(rf"\b({esc_c})\s+\1\b", r"\1", t, flags=re.I)
        if re.search(r"\b(?:in|van|bij|op|te|naar|voor|aan|met|oud)$", t, re.I) and not re.search(rf"\b{esc_c}\b", t, re.I):
            t = f"{t} {city}"
        elif t.lower() in ("kerstmarkt", "weihnachtsmarkt", "rommelmarkt", "vlooienmarkt", "snuffelmarkt", "winterliches", "winterwochen", "magisch"):
            t = f"{t} {city}"
    if re.fullmatch(r"Tolkamer\s*\(Lobith\)", t, flags=re.I):
        return "Rommelmarkt Tolkamer (Lobith)"
    t = re.sub(r"^(?:MARCH[EÉ]\s+DE\s+NO[EË]L|SALON,\s*MARCHE|CONCERT\s+DE\s+NO[EË]L|BOURSE/FOIRE\s+AUX\s+LIVRES|ANIMATION,\s*FETE,\.?\.?|SPORT/\s*MARCHE,\s*RANDONNEE)\s+", "", t).strip(" ,.-|")
    t = re.sub(r"\s+\d+\s+exposants?\b.*$", "", t, flags=re.I).strip(" ,.-|")
    t = re.sub(r"\s+(?:Gratuit\s+)?Aujourd['’]hui\b.*$", "", t, flags=re.I).strip(" ,.-|")
    t = re.sub(r"\s+Du\s+(?:lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche)\b.*$", "", t, flags=re.I).strip(" ,.-|")
    t = re.sub(r"\s+Tous\s+les\s+(?:lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche).*$", "", t, flags=re.I).strip(" ,.-|")
    t = re.sub(r"\s+(?:Gratuit|Enfants(?:\s+\d+\+)?)(?:\s+(?:Samedi|Dimanche|Vendredi|Jeudi|Mercredi|Mardi|Lundi))?$", "", t, flags=re.I).strip(" ,.-|")
    t = re.sub(r"\s+Du$", "", t).strip(" ,.-|")
    return t[:110]


def parse_nl_markets(soup: BeautifulSoup, default_cat: str, source_domain: str, fallback_city: str = "", strict_market_filter: bool = False, page_url: str = "", country: str = "NL") -> list[dict]:
    """Универсальный парсер барахолок, ярмарок и рождественских рынков Бенилюкса (NL / BE / LU)."""
    country = (country or "NL").upper()
    results = []
    seen_local = set()
    ref_year = datetime.now(TZ).year
    base_u = page_url or f"https://{source_domain}/"
    if country == "BE":
        find_city_fn = find_known_be_city_in_text
        clean_city_fn = clean_be_city
        plz_re = BE_PLZ_CITY_RE
        street_re = FR_NL_STREET_RE
        lm_re = BE_LU_LANDMARK_RE
        def_prefix_map = {"christmas": "Kerstmarkt", "kids": "Kinderbeurs", "farmers": "Boerenmarkt", "craft": "Ambachtsmarkt", "fair": "Braderie"}
        def_floh_prefix = "Brocante" if any(k in source_domain for k in ("brocante", "brocabrac", "quefaire")) else "Rommelmarkt"
    elif country == "LU":
        find_city_fn = find_known_lu_city_in_text
        clean_city_fn = clean_lu_city
        plz_re = LU_PLZ_CITY_RE
        street_re = FR_NL_STREET_RE
        lm_re = BE_LU_LANDMARK_RE
        def_prefix_map = {"christmas": "Marché de Noël", "kids": "Bourse aux jouets", "farmers": "Marché fermier", "craft": "Marché artisanal", "fair": "Marché"}
        def_floh_prefix = "Brocante"
    else:
        find_city_fn = find_known_nl_city_in_text
        clean_city_fn = clean_nl_city
        plz_re = NL_PLZ_CITY_RE
        street_re = NL_STREET_RE
        lm_re = NL_LANDMARK_RE
        def_prefix_map = {"christmas": "Kerstmarkt", "kids": "Kinderbeurs", "farmers": "Boerenmarkt", "craft": "Ambachtsmarkt"}
        def_floh_prefix = "Rommelmarkt"

    # 1. Проверяем JSON-LD Event (visitzuidlimburg.nl, kerststadvalkenburg.nl и др.)
    for script_tag in soup.find_all("script", type="application/ld+json"):
        try:
            raw_json = script_tag.string or script_tag.get_text()
            if not raw_json:
                continue
            data = json.loads(raw_json)
            nodes = data if isinstance(data, list) else (data.get("@graph", [data]) if isinstance(data, dict) else [])
            for node in nodes:
                if not isinstance(node, dict):
                    continue
                if "Event" not in str(node.get("@type", "")):
                    continue
                raw_title = re.sub(r"\s+", " ", str(node.get("name", ""))).strip()
                desc = re.sub(r"\s+", " ", str(node.get("description", ""))).strip()
                combined = f"{raw_title} {desc}"
                if len(raw_title) < 4 or is_spam(combined) or (country == "NL" and NL_FOREIGN_CITY_RE.search(raw_title)):
                    continue

                start_raw = str(node.get("startDate", ""))[:10]
                end_raw = str(node.get("endDate", ""))[:10] or start_raw
                try:
                    start_d = date.fromisoformat(start_raw)
                    end_d = date.fromisoformat(end_raw)
                except ValueError:
                    continue

                loc_obj = node.get("location") or {}
                loc_name = loc_obj.get("name", "") if isinstance(loc_obj, dict) else ""
                addr_obj = loc_obj.get("address", {}) if isinstance(loc_obj, dict) else {}
                city_cand = ""
                plz_cand = ""
                street_str = ""
                if isinstance(addr_obj, dict):
                    city_cand = str(addr_obj.get("addressLocality", "")).strip()
                    plz_cand = str(addr_obj.get("postalCode", "")).strip()
                    street_str = str(addr_obj.get("streetAddress", "")).strip()
                else:
                    street_str = str(addr_obj)

                city = clean_city_fn(find_city_fn(f"{city_cand} {loc_name} {combined}") or city_cand or fallback_city)
                if not city:
                    continue

                cleaned_j = clean_nl_title(raw_title, city)
                if is_bad_nl_title(cleaned_j):
                    continue
                cat = classify_category(combined, "" if strict_market_filter else default_cat, title=cleaned_j)
                if not cat:
                    continue
                def_prefix = def_prefix_map.get(cat, def_floh_prefix)
                title = sanitize_title(cleaned_j, city, default_prefix=def_prefix)
                venue_parts = [p for p in [loc_name, street_str, f"{plz_cand} {city}".strip()] if p]
                venue = ", ".join(dict.fromkeys(venue_parts))[:120]
                time_str = parse_time(f"{node.get('startDate', '')} {combined}", default_time="10:00 – 17:00")

                local_key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
                if local_key not in seen_local:
                    seen_local.add(local_key)
                    results.append({
                        "title": title,
                        "city": city,
                        "country": country,
                        "plz": plz_cand,
                        "venue": venue,
                        "date": start_d,
                        "end_date": end_d if end_d >= start_d else start_d,
                        "time": time_str,
                        "indoor": detect_indoor(combined),
                        "category": cat,
                        "description": "",
                        "source": source_domain,
                        "url": jsonld_event_url(node, base_u),
                        "raw_text": combined[:400],
                    })
        except Exception:
            continue

    # 2. Разбор HTML-карточек, таблиц и ссылок-карточек с отслеживанием заголовков дат дня
    current_date = None
    for block in soup.find_all(["h1", "h2", "h3", "h4", "h5", "time", "article", "li", "tr", "div", "a"]):
        raw_multiline = block.get_text("\n", strip=True)
        text = re.sub(r"\s+", " ", raw_multiline).strip()
        if not text:
            continue

        # Обновляем текущую дату дня, если встретили заголовок даты (например, "Zaterdag 19 december 2026")
        if len(text) <= 75 and (block.name in ("h1", "h2", "h3", "h4", "h5", "time") or not block.find(["h2", "h3", "h4"])):
            d_head, _ = parse_date_span(text, ref_year, max_span_days=120)
            if d_head:
                current_date = d_head
                if block.name in ("h1", "h2", "h3", "h4", "h5", "time") and len(text) <= 50:
                    continue

        if block.name not in ("article", "li", "tr", "div", "a"):
            continue
        if len(text) < 20 or len(text) > 950:
            continue
        # Пропускаем общие контейнеры списка (несколько карточек внутри одного div)
        if len(block.find_all(["h2", "h3", "h4"])) > 2:
            continue
        if block.name == "div" and (len(block.find_all("article")) > 1 or len(block.find_all("li")) > 2):
            continue
        if is_spam(text) or "geannuleerd" in text.lower() or "afgelast" in text.lower():
            continue

        start_d, end_d = parse_date_span(text, ref_year, max_span_days=120)
        if not start_d and current_date:
            start_d = end_d = current_date
        if not start_d:
            continue

        plz = ""
        plz_city = ""
        m_nl_plz = plz_re.search(text)
        if m_nl_plz:
            plz = m_nl_plz.group(1).strip()
            plz_city = clean_city_fn(m_nl_plz.group(2))

        title_hint_city = ""
        raw_title = ""
        for tag in block.find_all(["h1", "h2", "h3", "h4", "strong", "a"]):
            cand = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip(" *|/:;-·")
            if len(cand) < 4 or len(cand) > 160:
                continue
            if GERMAN_DATE_RE.fullmatch(cand) or NL_DASH_DATE_RE.fullmatch(cand) or NL_SLASH_DATE_RE.fullmatch(cand) or TIME_RE.fullmatch(cand):
                continue
            if BAD_TITLE_RE.fullmatch(cand) or re.search(r"\bmeer\s+informatie\b", cand, re.I):
                continue
            if NL_NON_TITLE_CANDIDATE_RE.fullmatch(cand):
                continue
            if country == "NL" and NL_FOREIGN_CITY_RE.search(cand):
                raw_title = "__FOREIGN__"
                break
            t_city = find_city_fn(cand)
            cand_cleaned = clean_nl_title(cand, t_city or plz_city or fallback_city)
            if len(cand_cleaned) >= 4 and not is_bad_nl_title(cand_cleaned) and not NL_NON_TITLE_CANDIDATE_RE.fullmatch(cand_cleaned):
                raw_title = cand_cleaned
                title_hint_city = t_city
                break

        if raw_title == "__FOREIGN__":
            continue

        city = clean_city_fn(title_hint_city or plz_city or find_city_fn(text) or fallback_city)
        if not city:
            continue

        if not raw_title:
            for ln_item in [x.strip() for x in raw_multiline.splitlines() if x.strip()]:
                if len(ln_item) >= 4 and len(ln_item) <= 160:
                    if BAD_TITLE_RE.fullmatch(ln_item) or NL_NON_TITLE_CANDIDATE_RE.fullmatch(ln_item) or re.search(r"\bmeer\s+informatie\b", ln_item, re.I) or ln_item.lower() == city.lower():
                        continue
                    if parse_date_span(ln_item, ref_year)[0] and len(ln_item) < 32:
                        continue
                    c_ln = clean_nl_title(ln_item, city)
                    if len(c_ln) >= 4 and not is_bad_nl_title(c_ln) and not NL_NON_TITLE_CANDIDATE_RE.fullmatch(c_ln):
                        raw_title = c_ln
                        break

        if not raw_title and block.name == "a":
            lines_a = [ln.strip() for ln in raw_multiline.splitlines() if ln.strip()]
            for ln_a in lines_a:
                if len(ln_a) >= 4 and not NL_NON_TITLE_CANDIDATE_RE.fullmatch(ln_a) and not parse_date_span(ln_a, ref_year)[0] and ln_a.lower() != city.lower():
                    raw_title = ln_a
                    break

        if not raw_title and "rommelmarkten.be" in source_domain:
            blk_url = event_link(block, base_u)
            m_slug = re.search(r"/rommelmarkt/\d+/([^/?#]+)", blk_url)
            if m_slug:
                slug_t = re.sub(r"-+", " ", m_slug.group(1)).strip().capitalize()
                if len(slug_t) >= 4:
                    raw_title = slug_t
        if not raw_title:
            if not strict_market_filter and default_cat == "flohmarkt":
                raw_title = f"{def_floh_prefix} {city}"
            else:
                continue

        cleaned_t = clean_nl_title(raw_title, city)
        if is_bad_nl_title(cleaned_t) or NL_NON_TITLE_CANDIDATE_RE.fullmatch(cleaned_t):
            if not strict_market_filter and default_cat == "flohmarkt":
                cleaned_t = f"{def_floh_prefix} {city}"
            else:
                continue
        combined = f"{cleaned_t} {text}"
        cat = classify_category(combined, "" if strict_market_filter else default_cat, title=cleaned_t)
        if not cat:
            continue
        def_prefix = def_prefix_map.get(cat, def_floh_prefix)
        title = sanitize_title(cleaned_t, city, default_prefix=def_prefix)

        nl_street = ""
        m_st = street_re.search(text)
        if m_st:
            nl_street = m_st.group(1).strip()
        nl_lm = ""
        m_lm = lm_re.search(text)
        if m_lm:
            cand_lm = m_lm.group(1).strip()
            if not (city.lower() != "valkenburg" and any(v in cand_lm.lower() for v in ("gemeentegrot", "fluweelengrot", "mergelrijk", "valkenburg"))):
                nl_lm = cand_lm

        venue_parts = []
        if nl_lm and nl_lm.lower() not in city.lower():
            venue_parts.append(nl_lm)
        if nl_street and nl_street.lower() not in city.lower():
            venue_parts.append(nl_street)
        venue_parts.append(f"{plz} {city}".strip())
        venue = ", ".join(dict.fromkeys(venue_parts))[:120]

        def_time = "11:00 – 20:00" if cat == "christmas" else "09:30 – 16:30"
        local_key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
        if local_key in seen_local:
            continue
        seen_local.add(local_key)

        results.append({
            "title": title,
            "city": city,
            "country": country,
            "plz": plz,
            "venue": venue,
            "date": start_d,
            "end_date": end_d or start_d,
            "time": parse_time(raw_multiline, default_time=def_time),
            "indoor": detect_indoor(combined),
            "category": cat,
            "description": "",
            "source": source_domain,
            "url": (
                (lambda _u: base_u if ("donevents.nl/product/" in _u.lower() and city.lower().split()[0] not in _u.lower()) else _u)(
                    event_link(block, base_u) or ("" if _is_bare_aggregator_url(base_u) else base_u)
                )
            ),
            "raw_text": text[:400],
        })

    return results


_LINK_SKIP_RE = re.compile(r"^(?:mailto:|tel:|javascript:|#)|impressum|datenschutz|kontakt|login|privacyverklaring|cdn-cgi/l/email-protection|twitter\.com/share|facebook\.com|instagram\.com|google\.[a-z]+/maps|goo\.gl|\.pdf$", re.I)


def event_link(block, base_url: str) -> str:
    """Ссылка на страницу события внутри блока (или сам блок, если это <a>). Берём только однозначную ссылку:
    если в блоке несколько разных адресов — предпочитаем один адрес с того же сайта, иначе возвращаем ""
    (лучше вообще без ссылки, чем со ссылкой на чужое событие)."""
    base_clean = (base_url or "").split("#")[0].rstrip("/")
    base_host = urlparse(base_url).netloc.replace("www.", "")
    anchors = ([block] if getattr(block, "name", None) == "a" and block.get("href") else []) + list(block.find_all("a", href=True))
    found = []
    for a in anchors:
        raw = (a.get("href") or "").strip()
        if not raw or _LINK_SKIP_RE.search(raw):
            continue
        full = urljoin(base_url, raw).split("#")[0]
        if not full.startswith("http"):
            continue
        if full.rstrip("/") == base_clean:
            continue
        if full not in found:
            found.append(full)
    if len(found) == 1:
        return found[0]
    same = [u for u in found if urlparse(u).netloc.replace("www.", "") == base_host]
    return same[0] if len(same) == 1 else ""


def jsonld_event_url(node: dict, base_url: str) -> str:
    raw = node.get("url")
    if isinstance(raw, str) and raw.strip():
        full = urljoin(base_url, raw.strip()).split("#")[0]
        if full.startswith("http") and not _LINK_SKIP_RE.search(full):
            return full
    return (base_url or "").split("#")[0]


def parse_marktcom(soup: BeautifulSoup, default_cat: str) -> list[dict]:
    results = []
    current_date = None
    seen_hrefs = set()
    ref_year = datetime.now(TZ).year

    for el in soup.find_all(["h2", "h3", "h4", "li", "article", "div"]):
        if el.name in ("h2", "h3", "h4"):
            txt = el.get_text(" ", strip=True)
            if "märkte am" in txt.lower() or GERMAN_DATE_RE.search(txt):
                d = parse_german_date(txt)
                if d:
                    current_date = d
            continue

        links = el.find_all("a", href=re.compile(r"/veranstaltung/"))
        unique_hrefs = {a.get("href", "").split("#")[0] for a in links if a.get("href")}
        if len(unique_hrefs) != 1:
            continue

        href = next(iter(unique_hrefs))
        if href in seen_hrefs:
            continue

        text = re.sub(r"\s+", " ", el.get_text(" ", strip=True))
        if len(text) < 25 or len(text) > 1500:
            continue

        start_d, end_d = parse_date_span(text, ref_year)
        if not start_d and current_date:
            start_d = end_d = current_date
        if not start_d:
            continue

        raw_title = ""
        for a in links:
            cand = a.get_text(" ", strip=True)
            if cand and not BAD_TITLE_RE.fullmatch(cand.strip()):
                raw_title = cand
                break
        if not raw_title:
            h = el.find(["h3", "h4", "h5", "strong"])
            raw_title = h.get_text(" ", strip=True) if h else ""
        if not raw_title or BAD_TITLE_RE.fullmatch(raw_title.strip()):
            head_part = re.split(r"\b\d{5}\b|\b\d{1,2}\.\d{1,2}\.20\d{2}\b", text, maxsplit=1)[0]
            raw_title = head_part

        cat = classify_category(text, default_cat, title=raw_title)
        m_plz = PLZ_CITY_RE.search(text)
        plz = ""
        city = ""
        if m_plz:
            plz = m_plz.group(1)
            if not is_nrw_plz(plz):
                continue
            city = clean_city_name(m_plz.group(2), strict=True)
        elif cat == "christmas":
            city = find_known_city_in_text(text)

        if not city:
            continue

        street_hint = extract_clean_street(text, city=city)
        def_prefix = {"christmas": "Weihnachtsmarkt", "kids": "Kinderflohmarkt", "farmers": "Bauernmarkt", "craft": "Kunsthandwerkermarkt"}.get(cat, "Trödelmarkt")
        title = sanitize_title(raw_title, city, street_hint, default_prefix=def_prefix)
        cat = classify_category(text, default_cat, title=title)
        venue = build_clean_venue(text, plz, city, street_hint, title=title)
        def_time = "11:00 – 20:00" if cat == "christmas" else "11:00 – 17:00"

        seen_hrefs.add(href)
        results.append({
            "title": title,
            "city": city,
            "plz": plz,
            "venue": venue,
            "date": start_d,
            "end_date": end_d or start_d,
            "time": parse_time(text, default_time=def_time),
            "indoor": detect_indoor(text),
            "category": cat,
            "description": "",
            "source": "marktcom.de",
            "url": urljoin("https://www.marktcom.de", href),
            "raw_text": text,
        })

    return results


def parse_mft(soup: BeautifulSoup, default_cat: str, source_domain: str = "meine-flohmarkt-termine.de", base_url: str = "https://www.meine-flohmarkt-termine.de") -> list[dict]:
    results = []
    seen_local = set()
    ref_year = datetime.now(TZ).year

    for block in soup.find_all(["article", "li", "tr", "div"]):
        text = re.sub(r"\s+", " ", block.get_text(" ", strip=True))
        if len(text) < 28 or len(text) > 1200:
            continue

        start_d, end_d = parse_date_span(text, ref_year)
        if not start_d:
            continue

        m_plz = PLZ_CITY_RE.search(text)
        if not m_plz:
            continue

        plz = m_plz.group(1)
        if not is_nrw_plz(plz):
            continue

        after_plz = text[m_plz.end() - len(m_plz.group(2)):]
        after_plz = re.split(r"\bVeranstalter\s*:", after_plz)[0].strip(" .,-")
        city = clean_city_name(after_plz, strict=True)
        if not city:
            continue

        raw_title = ""
        for tag in block.find_all(["h2", "h3", "h4", "strong", "a"]):
            cand = re.sub(r"\s+", " ", tag.get_text(" ", strip=True))
            if len(cand) >= 4 and not GERMAN_DATE_RE.fullmatch(cand) and plz not in cand:
                if not BAD_TITLE_RE.fullmatch(cand.strip()):
                    raw_title = cand
                    break

        if not raw_title:
            d_match = GERMAN_DATE_RE.search(text)
            if d_match:
                raw_title = text[d_match.end(): m_plz.start()].strip(" .,-|")

        street_hint = extract_clean_street(text, city=city)
        cat = classify_category(text, default_cat, title=raw_title)
        def_prefix = {"christmas": "Weihnachtsmarkt", "kids": "Kinderflohmarkt", "farmers": "Bauernmarkt", "craft": "Kunsthandwerkermarkt"}.get(cat, "Trödelmarkt")
        title = sanitize_title(raw_title, city, street_hint, default_prefix=def_prefix)
        cat = classify_category(text, default_cat, title=title)
        venue = build_clean_venue(text, plz, city, street_hint, title=title)
        def_time = "11:00 – 20:00" if cat == "christmas" else "11:00 – 17:00"

        local_key = (start_d.isoformat(), plz, re.sub(r"\W+", "", title.lower())[:24])
        if local_key in seen_local:
            continue
        seen_local.add(local_key)

        results.append({
            "title": title,
            "city": city,
            "plz": plz,
            "venue": venue,
            "date": start_d,
            "end_date": end_d or start_d,
            "time": parse_time(text, default_time=def_time),
            "indoor": detect_indoor(f"{title} {text}"),
            "category": cat,
            "description": "",
            "source": source_domain,
            "url": event_link(block, base_url),
            "raw_text": text,
        })

    return results


def parse_krencky(soup: BeautifulSoup, default_cat: str) -> list[dict]:
    results = []
    seen_local = set()
    ref_year = datetime.now(TZ).year

    for block in soup.find_all(["article", "li", "tr", "div"]):
        text = re.sub(r"\s+", " ", block.get_text(" ", strip=True))
        if len(text) < 28 or len(text) > 1000:
            continue
        if "abgesagt" in text.lower():
            continue

        start_d, end_d = parse_date_span(text, ref_year)
        if not start_d:
            continue

        m_plz = PLZ_CITY_RE.search(text)
        if not m_plz:
            continue

        plz = m_plz.group(1)
        if not is_nrw_plz(plz):
            continue

        city = clean_city_name(m_plz.group(2), strict=True)
        if not city:
            continue

        raw_title = ""
        for tag in block.find_all(["h2", "h3", "h4", "strong", "a"]):
            cand = re.sub(r"\s+", " ", tag.get_text(" ", strip=True))
            if len(cand) >= 4 and not GERMAN_DATE_RE.search(cand) and plz not in cand:
                if not BAD_TITLE_RE.fullmatch(cand.strip()):
                    raw_title = cand
                    break

        street_hint = extract_clean_street(text, city=city)
        cat = classify_category(text, default_cat, title=raw_title)
        def_prefix = {"christmas": "Weihnachtsmarkt", "kids": "Kinderflohmarkt", "farmers": "Bauernmarkt", "craft": "Kunsthandwerkermarkt"}.get(cat, "Trödelmarkt")
        title = sanitize_title(raw_title, city, street_hint, default_prefix=def_prefix)
        cat = classify_category(text, default_cat, title=title)
        venue = build_clean_venue(text, plz, city, street_hint, title=title)

        local_key = (start_d.isoformat(), plz, re.sub(r"\W+", "", title.lower())[:24])
        if local_key in seen_local:
            continue
        seen_local.add(local_key)

        results.append({
            "title": title,
            "city": city,
            "plz": plz,
            "venue": venue,
            "date": start_d,
            "end_date": end_d or start_d,
            "time": parse_time(text),
            "indoor": detect_indoor(f"{title} {text}"),
            "category": cat,
            "description": "",
            "source": "krencky24.de",
            "url": event_link(block, "https://www.krencky24.de"),
            "raw_text": text,
        })

    return results


def parse_brauns(soup: BeautifulSoup, default_cat: str, page_url: str = "https://www.braunsmaerkte.de/termine") -> list[dict]:
    results = []
    seen_local = set()

    lines = [re.sub(r"\s+", " ", ln).strip() for ln in soup.get_text("\n").splitlines()]
    lines = [ln for ln in lines if ln]

    for idx, ln in enumerate(lines):
        m_plz = PLZ_CITY_RE.search(ln)
        if not m_plz:
            continue

        plz = m_plz.group(1)
        city = clean_city_name(m_plz.group(2), strict=True)
        if not city or len(city) < 2:
            continue

        ev_date = None
        for offset in (1, 2, 3, -1, -2):
            pos = idx + offset
            if 0 <= pos < len(lines):
                if offset != 0 and PLZ_CITY_RE.search(lines[pos]):
                    continue
                d_cand = parse_any_german_date(lines[pos])
                if d_cand and len(lines[pos]) <= 55:
                    ev_date = d_cand
                    break

        if not ev_date:
            continue

        # Границы окна — не залезаем в соседнюю карточку с другим PLZ
        w_start = idx
        for back in range(1, 3):
            if idx - back >= 0 and not PLZ_CITY_RE.search(lines[idx - back]):
                w_start = idx - back
            else:
                break
        w_end = idx + 1
        for fwd in range(1, 6):
            if idx + fwd < len(lines) and not PLZ_CITY_RE.search(lines[idx + fwd]):
                w_end = idx + fwd + 1
            else:
                break
        window_lines = [wl for wl in lines[w_start:w_end] if not re.match(r"^mdi-[a-z0-9-]+$", wl, re.I)]
        window_text = " ".join(window_lines)
        if is_spam(window_text):
            continue

        raw_title = ""
        for offset in (1, 2, 3, -1, -2):
            pos = idx + offset
            if w_start <= pos < w_end:
                cand = re.sub(
                    r"\b(?:Alle\s+Termine|Details|Mehr|Infos?|Подробности)\b", "", lines[pos], flags=re.I
                ).strip(" ,.-|>")
                if not cand or len(cand) < 4 or len(cand) > 90:
                    continue
                if re.match(r"^mdi-[a-z0-9-]+$", cand, re.I):
                    continue
                if PLZ_CITY_RE.search(cand) or parse_any_german_date(cand):
                    continue
                if TIME_RE.fullmatch(cand) or TIME_UHR_RE.fullmatch(cand) or BARE_TIME_LINE_RE.match(cand):
                    continue
                raw_title = cand
                break

        street_part = extract_clean_street(ln) or extract_clean_street(raw_title) or extract_clean_street(window_text)
        if not street_part:
            before_plz = ln[:m_plz.start()].strip(" ,.-/")
            if before_plz and not re.search(r"\b(?:Verkaufsplatz|Parkplatz)\b", before_plz, re.I):
                street_part = before_plz[0].upper() + before_plz[1:]

        title = sanitize_title(raw_title, city, street_part)
        venue = build_clean_venue(window_text, plz, city, street_part, title=title)

        local_key = (ev_date.isoformat(), city.lower(), re.sub(r"\W+", "", title.lower())[:24])
        if local_key in seen_local:
            continue
        seen_local.add(local_key)

        results.append({
            "title": title,
            "city": city,
            "plz": plz,
            "venue": venue,
            "date": ev_date,
            "end_date": ev_date,
            "time": parse_time(window_text),
            "indoor": detect_indoor(window_text),
            "category": classify_category(window_text, default_cat, title=title),
            "description": "",
            "source": "braunsmaerkte.de",
            "url": page_url,
            "raw_text": window_text,
        })

    return results


def parse_weihnachtsmarkt_de(soup: BeautifulSoup, default_cat: str, page_url: str = "") -> list[dict]:
    results = []
    seen_local = set()
    ref_year = datetime.now(TZ).year
    base_u = page_url or "https://www.weihnachtsmarkt-deutschland.de/"

    # 1. JSON-LD Event (если присутствует на странице каталога или детальной карточке)
    for script_tag in soup.find_all("script", type="application/ld+json"):
        try:
            raw_json = script_tag.string or script_tag.get_text()
            if not raw_json:
                continue
            data = json.loads(raw_json)
            nodes = data if isinstance(data, list) else (data.get("@graph", [data]) if isinstance(data, dict) else [])
            for node in nodes:
                if not isinstance(node, dict) or "Event" not in str(node.get("@type", "")):
                    continue
                raw_title = re.sub(r"\s+", " ", str(node.get("name", ""))).strip()
                desc = re.sub(r"\s+", " ", str(node.get("description", ""))).strip()
                combined = f"{raw_title} {desc}"
                if len(raw_title) < 4 or is_spam(combined, title=raw_title):
                    continue
                start_raw = str(node.get("startDate", ""))[:10]
                end_raw = str(node.get("endDate", ""))[:10] or start_raw
                try:
                    start_d = date.fromisoformat(start_raw)
                    end_d = date.fromisoformat(end_raw)
                except ValueError:
                    continue
                loc_obj = node.get("location") or {}
                loc_name = loc_obj.get("name", "") if isinstance(loc_obj, dict) else ""
                addr_obj = loc_obj.get("address", {}) if isinstance(loc_obj, dict) else {}
                city_cand = str(addr_obj.get("addressLocality", "")).strip() if isinstance(addr_obj, dict) else ""
                plz_cand = str(addr_obj.get("postalCode", "")).strip() if isinstance(addr_obj, dict) else ""
                street_str = str(addr_obj.get("streetAddress", "")).strip() if isinstance(addr_obj, dict) else str(addr_obj)
                if plz_cand and not is_valid_de_plz(plz_cand):
                    continue
                city = clean_city_name(city_cand) or find_known_city_in_text(f"{loc_name} {combined}")
                if not city:
                    continue
                title = sanitize_title(raw_title, city, default_prefix="Weihnachtsmarkt")
                venue_text = f"{loc_name} {street_str}".strip()
                venue = build_clean_venue(venue_text, plz_cand, city, extract_clean_street(venue_text, city=city), title=title)
                local_key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:24])
                if local_key not in seen_local:
                    seen_local.add(local_key)
                    results.append({
                        "title": title,
                        "city": city,
                        "plz": plz_cand,
                        "venue": venue,
                        "date": start_d,
                        "end_date": end_d if end_d >= start_d else start_d,
                        "time": parse_time(f"{node.get('startDate', '')} {combined}", default_time="11:00 – 20:00"),
                        "indoor": detect_indoor(combined),
                        "category": "christmas",
                        "description": "",
                        "source": "weihnachtsmarkt-deutschland.de",
                        "url": jsonld_event_url(node, base_u),
                        "raw_text": combined[:450],
                    })
        except Exception:
            continue

    # 2. HTML-карточки, строки таблиц и блоки списка
    for block in soup.find_all(["tr", "article", "li", "div", "p", "section"]):
        if len(block.find_all("tr")) > 2 or len(block.find_all("article")) > 1:
            continue
        if len(block.find_all(["h2", "h3", "h4"])) > 2 or len(block.find_all("li")) > 4:
            continue

        text = re.sub(r"\s+", " ", block.get_text(" ", strip=True))
        if len(text) < 16 or len(text) > 900:
            continue
        if "abgesagt" in text.lower():
            continue

        start_d, end_d = parse_date_span(text, ref_year, max_span_days=95)
        if not start_d:
            continue

        city = ""
        plz = ""
        m_plz = PLZ_CITY_RE.search(text)
        if m_plz:
            plz = m_plz.group(1)
            if not is_valid_de_plz(plz):
                continue
            city = clean_city_name(m_plz.group(2))
        if not city:
            city = find_known_city_in_text(text)
        if not city:
            continue

        raw_title = ""
        for a in block.find_all(["h1", "h2", "h3", "h4", "strong", "a"]):
            cand = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip(" -–|:")
            if len(cand) < 4 or len(cand) > 120:
                continue
            if GERMAN_DATE_RE.search(cand) or DATE_RANGE_SHORT_RE.search(cand):
                continue
            if cand.lower() == city.lower() or BAD_TITLE_RE.fullmatch(cand) or CKM_BAD_TITLE_RE.fullmatch(cand) or BAD_MUNICIPAL_TITLE_RE.fullmatch(cand):
                continue
            raw_title = cand
            break

        if not raw_title:
            raw_title = f"Weihnachtsmarkt {city}"

        if is_spam(text, title=raw_title):
            continue

        street_hint = extract_clean_street(text, city=city)
        title = sanitize_title(raw_title, city, street_hint, default_prefix="Weihnachtsmarkt")
        venue = build_clean_venue(text, plz, city, street_hint, title=title)

        local_key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:24])
        if local_key in seen_local:
            continue
        seen_local.add(local_key)

        results.append({
            "title": title,
            "city": city,
            "plz": plz,
            "venue": venue,
            "date": start_d,
            "end_date": end_d or start_d,
            "time": parse_time(text, default_time="11:00 – 20:00"),
            "indoor": detect_indoor(f"{title} {text}"),
            "category": "christmas",
            "description": "",
            "source": "weihnachtsmarkt-deutschland.de",
            "url": event_link(block, base_u) or ("" if _is_bare_aggregator_url(base_u) else base_u),
            "raw_text": text[:450],
        })

    # 3. Резерв для отдельной страницы конкретной ярмарки/города (если даты в тексте вне тесной карточки)
    if not results and page_url:
        low_path = urlparse(page_url).path.lower()
        is_state_overview = any(
            f"weihnachtsmarkt-{sl}" in low_path
            for sl in (
                "nordrhein-westfalen", "niedersachsen", "bayern", "baden-wuerttemberg",
                "hessen", "rheinland-pfalz", "schleswig-holstein", "sachsen",
                "thueringen", "brandenburg", "sachsen-anhalt", "mecklenburg-vorpommern",
                "saarland", "deutschland",
            )
        )
        if not is_state_overview:
            h1_tag = soup.find("h1")
            t_tag = soup.find("title")
            raw_h1 = re.sub(r"\s+", " ", h1_tag.get_text(" ", strip=True)) if h1_tag else ""
            raw_t = re.sub(r"\s+", " ", t_tag.get_text(" ", strip=True)).split("|")[0].split("–")[0].strip() if t_tag else ""
            cand_title = raw_h1 or raw_t
            main_el = soup.find("main") or soup.find("article") or soup.body
            body_text = re.sub(r"\s+", " ", main_el.get_text(" ", strip=True))[:4000] if main_el else ""
            city = find_known_city_in_text(f"{cand_title} {low_path.replace('-', ' ')}")
            plz = ""
            m_plz = PLZ_CITY_RE.search(body_text)
            if m_plz and is_valid_de_plz(m_plz.group(1)):
                plz = m_plz.group(1)
                if not city:
                    city = clean_city_name(m_plz.group(2))
            start_d, end_d = parse_date_span(body_text, ref_year, max_span_days=95)
            if city and start_d and cand_title and not is_spam(body_text[:1000], title=cand_title):
                street_hint = extract_clean_street(body_text[:1800], city=city)
                title = sanitize_title(cand_title, city, street_hint, default_prefix="Weihnachtsmarkt")
                venue = build_clean_venue(body_text[:1800], plz, city, street_hint, title=title)
                results.append({
                    "title": title,
                    "city": city,
                    "plz": plz,
                    "venue": venue,
                    "date": start_d,
                    "end_date": end_d or start_d,
                    "time": parse_time(body_text[:1800], default_time="11:00 – 20:00"),
                    "indoor": detect_indoor(f"{title} {body_text[:1200]}"),
                    "category": "christmas",
                    "description": "",
                    "source": "weihnachtsmarkt-deutschland.de",
                    "url": base_u,
                    "raw_text": body_text[:450],
                })

    return results



CKM_BAD_TITLE_RE = re.compile(
    r"^(?:mehr|mehr\s+infos?|details|info|zum\s+markt|zur\s+website|website|"
    r"routenplaner|route|karte|auf\s+der\s+karte|anzeigen|weiterlesen|"
    r"(?:alle\s+)?weihnachtsmärkte\s+in\s+.*|(?:alle\s+)?christkindlmärkte\s+in\s+.*|"
    r"(?:weihnachtsmarkt\s+)?am\s+wochenende\b.*|besonders\s+gefragt\b.*|"
    r"nach\s+(?:thema|datum|bundesland|region|ort|monat)\b.*|nach\s+weihnachten\b.*|"
    r"(?:heute|morgen|diese\s+woche|nächstes\s+wochenende|beliebteste\s+.*|alle\s+märkte)\b.*|"
    r"eintritt\s+frei|kostenlos|termine|öffnungszeiten)$",
    re.I,
)


def parse_christkindlmaerkte(
    soup: BeautifulSoup,
    page_url: str = "",
    source_domain: str = "christkindlmaerkte.com",
) -> list[dict]:
    """Парсер всегерманских каталогов рождественских ярмарок (christkindlmaerkte.com, alle-weihnachtsmaerkte.de)."""
    results = []
    seen_local = set()
    ref_year = datetime.now(TZ).year
    base_u = page_url or f"https://www.{source_domain}/"

    # 1. JSON-LD Event (если есть на странице)
    for script_tag in soup.find_all("script", type="application/ld+json"):
        try:
            raw_json = script_tag.string or script_tag.get_text()
            if not raw_json:
                continue
            data = json.loads(raw_json)
            nodes = data if isinstance(data, list) else (data.get("@graph", [data]) if isinstance(data, dict) else [])
            for node in nodes:
                if not isinstance(node, dict) or "Event" not in str(node.get("@type", "")):
                    continue
                raw_title = re.sub(r"\s+", " ", str(node.get("name", ""))).strip()
                desc = re.sub(r"\s+", " ", str(node.get("description", ""))).strip()
                combined = f"{raw_title} {desc}"
                if len(raw_title) < 4 or is_spam(combined, title=raw_title):
                    continue
                start_raw = str(node.get("startDate", ""))[:10]
                end_raw = str(node.get("endDate", ""))[:10] or start_raw
                try:
                    start_d = date.fromisoformat(start_raw)
                    end_d = date.fromisoformat(end_raw)
                except ValueError:
                    continue

                loc_obj = node.get("location") or {}
                loc_name = loc_obj.get("name", "") if isinstance(loc_obj, dict) else ""
                addr_obj = loc_obj.get("address", {}) if isinstance(loc_obj, dict) else {}
                city_cand = ""
                plz_cand = ""
                street_str = ""
                if isinstance(addr_obj, dict):
                    city_cand = str(addr_obj.get("addressLocality", "")).strip()
                    plz_cand = str(addr_obj.get("postalCode", "")).strip()
                    street_str = str(addr_obj.get("streetAddress", "")).strip()
                else:
                    street_str = str(addr_obj)

                if plz_cand and not is_valid_de_plz(plz_cand):
                    continue
                city = clean_city_name(city_cand) or find_known_city_in_text(f"{loc_name} {combined}")
                if not city:
                    continue

                title = sanitize_title(raw_title, city, default_prefix="Weihnachtsmarkt")
                venue_text = f"{loc_name} {street_str}".strip()
                venue = build_clean_venue(venue_text, plz_cand, city, extract_clean_street(venue_text, city=city), title=title)
                local_key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
                if local_key not in seen_local:
                    seen_local.add(local_key)
                    results.append({
                        "title": title,
                        "city": city,
                        "plz": plz_cand,
                        "venue": venue,
                        "date": start_d,
                        "end_date": end_d if end_d >= start_d else start_d,
                        "time": parse_time(f"{node.get('startDate', '')} {combined}", default_time="11:00 – 20:00"),
                        "indoor": detect_indoor(combined),
                        "category": "christmas",
                        "description": "",
                        "source": source_domain,
                        "url": jsonld_event_url(node, base_u),
                        "raw_text": combined[:450],
                    })
        except Exception:
            continue

    # 2. HTML-карточки, строки таблиц и списки
    for block in soup.find_all(["article", "tr", "li", "div", "section"]):
        # Пропускаем крупные контейнеры и обёртки секций, объединяющие карточки или фильтры
        if len(block.find_all("article")) > 1 or len(block.find_all("tr")) > 2:
            continue
        if block.name in ("div", "section") and (block.find("article") is not None or len(block.find_all("li")) > 2):
            continue
        if len(block.find_all(["h2", "h3", "h4"])) > 2:
            continue

        raw_multiline = block.get_text("\n", strip=True)
        text = re.sub(r"\s+", " ", raw_multiline).strip()
        if len(text) < 20 or len(text) > 1200:
            continue

        start_d, end_d = parse_date_span(text, ref_year, max_span_days=95)
        if not start_d:
            continue

        item_url = event_link(block, base_u) or page_url or base_u
        item_url_low = item_url.lower()
        page_url_low = (page_url or "").lower()

        plz = ""
        city = ""
        m_plz = PLZ_CITY_RE.search(text)
        if m_plz:
            plz = m_plz.group(1)
            if not is_valid_de_plz(plz):
                continue
            city = clean_city_name(m_plz.group(2))
        if not city:
            city = _find_regional_city(text)
        if not city:
            continue

        # Уточняем города-тёзки по URL карточки и земле страницы
        city_low_ckm = city.lower()
        if city_low_ckm == "halle" and ("halle-saale" in item_url_low or "sachsen-anhalt" in page_url_low or "saale" in text.lower()):
            city = "Halle (Saale)"
        elif city_low_ckm == "frankfurt" and ("frankfurt-oder" in item_url_low or "brandenburg" in page_url_low or "oder" in text.lower()):
            city = "Frankfurt (Oder)"
        elif city_low_ckm in ("münster", "muenster") and ("bad-muenster" in item_url_low or "rheinland-pfalz" in page_url_low or "bad muenster" in text.lower() or "bad münster" in text.lower()):
            city = "Bad Kreuznach"

        saw_bad_section_heading = False
        raw_title = ""
        for tag in block.find_all(["h2", "h3", "h4", "strong", "a"]):
            cand = html.unescape(re.sub(r"\s+", " ", tag.get_text(" ", strip=True))).strip(" *|/:;-·")
            if len(cand) < 4 or len(cand) > 125:
                continue
            if GERMAN_DATE_RE.fullmatch(cand) or DATE_RANGE_SHORT_RE.fullmatch(cand) or TIME_RE.fullmatch(cand):
                continue
            if BAD_TITLE_RE.fullmatch(cand) or CKM_BAD_TITLE_RE.fullmatch(cand):
                if tag.name in ("h2", "h3", "h4"):
                    saw_bad_section_heading = True
                continue
            if plz and cand.startswith(plz):
                continue
            if cand.lower() == city.lower():
                continue
            # Если ссылка <a> оборачивает всю карточку (заголовок + дата + индекс), отсекаем хвост с датой/индексом
            cand_clean = GERMAN_DATE_RE.split(cand)[0]
            cand_clean = DATE_RANGE_SHORT_RE.split(cand_clean)[0]
            cand_clean = PLZ_CITY_RE.split(cand_clean)[0].strip(" *|/:;-·(,")
            if len(cand_clean) >= 4 and cand_clean.lower() != city.lower() and not BAD_TITLE_RE.fullmatch(cand_clean) and not CKM_BAD_TITLE_RE.fullmatch(cand_clean):
                raw_title = cand_clean
                break

        if not raw_title:
            if saw_bad_section_heading:
                continue
            raw_title = f"Weihnachtsmarkt {city}"

        if is_spam(text, title=raw_title):
            continue

        street_hint = extract_clean_street(text, city=city)
        title = sanitize_title(raw_title, city, street_hint, default_prefix="Weihnachtsmarkt")
        venue = build_clean_venue(text, plz, city, street_hint, title=title)

        local_key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
        if local_key in seen_local:
            continue
        seen_local.add(local_key)

        results.append({
            "title": title,
            "city": city,
            "plz": plz,
            "venue": venue,
            "date": start_d,
            "end_date": end_d or start_d,
            "time": parse_time(raw_multiline, default_time="11:00 – 20:00"),
            "indoor": detect_indoor(f"{title} {text}"),
            "category": "christmas",
            "description": "",
            "source": source_domain,
            "url": item_url,
            "raw_text": text[:450],
        })

    # 3. Построчный резервный разбор (если страница свёрстана плоским текстом без карточек)
    if not results:
        lines = [re.sub(r"\s+", " ", ln).strip() for ln in soup.get_text("\n").splitlines()]
        lines = [ln for ln in lines if ln]
        for idx, ln in enumerate(lines):
            m_plz = PLZ_CITY_RE.search(ln)
            if not m_plz:
                continue
            plz = m_plz.group(1)
            if not is_valid_de_plz(plz):
                continue
            city = clean_city_name(m_plz.group(2))
            if not city:
                continue

            w_start = max(0, idx - 3)
            w_end = min(len(lines), idx + 5)
            win_lines = lines[w_start:w_end]
            win_text = " ".join(win_lines)
            start_d, end_d = parse_date_span(win_text, ref_year, max_span_days=95)
            if not start_d:
                continue

            raw_title = ""
            for cand in win_lines:
                if PLZ_CITY_RE.search(cand) or GERMAN_DATE_RE.search(cand) or DATE_RANGE_SHORT_RE.search(cand):
                    continue
                if 4 <= len(cand) <= 115 and not BAD_TITLE_RE.fullmatch(cand) and not CKM_BAD_TITLE_RE.fullmatch(cand):
                    raw_title = cand
                    break
            if not raw_title:
                raw_title = f"Weihnachtsmarkt {city}"
            if is_spam(win_text, title=raw_title):
                continue

            street_hint = extract_clean_street(win_text, city=city)
            title = sanitize_title(raw_title, city, street_hint, default_prefix="Weihnachtsmarkt")
            venue = build_clean_venue(win_text, plz, city, street_hint, title=title)
            local_key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
            if local_key in seen_local:
                continue
            seen_local.add(local_key)
            results.append({
                "title": title,
                "city": city,
                "plz": plz,
                "venue": venue,
                "date": start_d,
                "end_date": end_d or start_d,
                "time": parse_time(win_text, default_time="11:00 – 20:00"),
                "indoor": detect_indoor(f"{title} {win_text}"),
                "category": "christmas",
                "description": "",
                "source": source_domain,
                "url": page_url or base_u,
                "raw_text": win_text[:450],
            })

    return results


def discover_christkindlmaerkte_state_urls() -> list[tuple[str, str]]:
    """Находит точные живые URL страниц 16 земель на christkindlmaerkte.com с резервным шаблоном."""
    found_by_slug: dict[str, str] = {}
    for seed_url in ("https://www.christkindlmaerkte.com/", "https://www.christkindlmaerkte.com/deutschland/"):
        try:
            r = http_get(seed_url, timeout=15)
            if r.status_code != 200:
                continue
            soup = BeautifulSoup(r.text, "html.parser")
            for a in soup.find_all("a", href=True):
                full_u = urljoin(seed_url, a["href"].strip()).split("#")[0]
                parsed = urlparse(full_u)
                if "christkindlmaerkte.com" not in parsed.netloc.lower():
                    continue
                low_path = parsed.path.lower().strip("/")
                parts = [p for p in low_path.split("/") if p]
                if not parts or len(parts) > 3:
                    continue
                last_seg = parts[-1].removesuffix(".html")
                for slug in DE_XMAS_STATE_SLUGS:
                    if last_seg == slug or last_seg == f"weihnachtsmaerkte-{slug}" or last_seg == f"weihnachtsmarkt-{slug}":
                        if slug not in found_by_slug or "/deutschland/" in full_u.lower():
                            found_by_slug[slug] = full_u
        except Exception as exc:
            print(f"[ckm] Ошибка индекса {seed_url}: {exc}")

    ordered: list[tuple[str, str]] = []
    for slug in DE_XMAS_STATE_SLUGS:
        ordered.append((slug, found_by_slug.get(slug, f"https://www.christkindlmaerkte.com/deutschland/{slug}/")))
    return ordered


def _find_ckm_next_page(
    soup: BeautifulSoup,
    current_url: str,
    base_path: str,
    visited: set[str],
    domain_host: str = "christkindlmaerkte.com",
) -> str:
    link_next = soup.find("link", rel="next")
    if link_next and link_next.get("href"):
        cand = urljoin(current_url, link_next["href"]).split("#")[0]
        if cand not in visited:
            return cand

    for a in soup.find_all("a", href=True):
        rel = a.get("rel") or []
        if isinstance(rel, str):
            rel = rel.split()
        txt = a.get_text(" ", strip=True).lower()
        href = a["href"].strip()
        if not href or href.startswith(("#", "javascript:", "mailto:")):
            continue
        full_u = urljoin(current_url, href).split("#")[0]
        if full_u in visited:
            continue
        parsed = urlparse(full_u)
        if domain_host not in parsed.netloc.lower():
            continue
        if "next" in [r.lower() for r in rel] or txt in ("weiter", "nächste", "nächste seite", "›", "»", "→", ">"):
            if base_path in parsed.path.lower() or "page" in parsed.query.lower() or "seite" in parsed.query.lower():
                return full_u

    # Пробуем следующую числовую страницу (2, 3, ...) внутри того же пути
    curr_m = re.search(r"(?:[?&](?:page|seite)=|/page/|/seite/)(\d+)", current_url, re.I)
    next_num = (int(curr_m.group(1)) + 1) if curr_m else 2
    for a in soup.find_all("a", href=True):
        full_u = urljoin(current_url, a["href"].strip()).split("#")[0]
        if full_u in visited:
            continue
        parsed = urlparse(full_u)
        if domain_host not in parsed.netloc.lower():
            continue
        if base_path in parsed.path.lower() and re.search(rf"(?:[?&](?:page|seite)=|/page/|/seite/){next_num}(?:\D|$)", full_u, re.I):
            return full_u
    return ""


def scrape_alle_weihnachtsmaerkte_state(slug: str, max_pages: int = 6) -> tuple[list[dict], int, int]:
    """Обходит все страницы одной федеральной земли на alle-weihnachtsmaerkte.de."""
    items: list[dict] = []
    ok_urls = 0
    total_urls = 0
    visited: set[str] = set()
    domain = "alle-weihnachtsmaerkte.de"

    candidate_starts = [
        f"https://www.{domain}/weihnachtsmaerkte/{slug}/",
        f"https://www.{domain}/{slug}/",
    ]

    curr_url = ""
    first_soup = None
    for cand_u in candidate_starts:
        total_urls += 1
        for attempt in range(2):
            try:
                r = http_get(cand_u, timeout=20)
                if r.status_code == 200:
                    ok_urls += 1
                    curr_url = cand_u
                    visited.add(cand_u)
                    first_soup = BeautifulSoup(r.text, "html.parser")
                    break
                else:
                    print(f"[skip] awm ({cand_u}) -> HTTP {r.status_code}")
                    break
            except Exception as exc:
                if attempt == 0:
                    time.sleep(0.8)
                    continue
                print(f"[err]  awm ({cand_u}) -> {exc}")
        if first_soup:
            break

    if not first_soup or not curr_url:
        return items, ok_urls, total_urls

    base_path = urlparse(curr_url).path.lower().rstrip("/")
    page_items = parse_christkindlmaerkte(first_soup, curr_url, source_domain=domain)
    items.extend(page_items)
    print(f"[ok]   awm ({curr_url}) -> найдено {len(page_items)}")

    if not page_items:
        t_tag = first_soup.find("title")
        t_txt = t_tag.get_text(" ", strip=True)[:80] if t_tag else ""
        print(f"[diag] awm ({curr_url}) 0 items | title={t_txt!r} | text_len={len(first_soup.get_text())}")
        return items, ok_urls, total_urls

    soup = first_soup
    for _ in range(max_pages - 1):
        next_url = _find_ckm_next_page(soup, curr_url, base_path, visited, domain_host=domain)
        if not next_url:
            break
        visited.add(next_url)
        total_urls += 1
        time.sleep(0.25)
        try:
            r_next = http_get(next_url, timeout=20)
            if r_next.status_code != 200:
                print(f"[skip] awm ({next_url}) -> HTTP {r_next.status_code}")
                break
            ok_urls += 1
            soup = BeautifulSoup(r_next.text, "html.parser")
            next_items = parse_christkindlmaerkte(soup, next_url, source_domain=domain)
            print(f"[ok]   awm ({next_url}) -> найдено {len(next_items)}")
            if not next_items:
                break
            items.extend(next_items)
            curr_url = next_url
        except Exception as exc:
            print(f"[err]  awm ({next_url}) -> {exc}")
            break

    return items, ok_urls, total_urls


def scrape_christkindlmaerkte_state(slug: str, start_url: str, max_pages: int = 8) -> tuple[list[dict], int, int]:
    """Обходит все страницы одной федеральной земли на christkindlmaerkte.com."""
    items: list[dict] = []
    ok_urls = 0
    total_urls = 0
    visited: set[str] = set()

    # Если основной URL дал 404, пробуем альтернативный путь
    candidate_starts = [start_url]
    alt_root = f"https://www.christkindlmaerkte.com/{slug}/"
    alt_de = f"https://www.christkindlmaerkte.com/deutschland/{slug}/"
    for alt in (alt_de, alt_root):
        if alt not in candidate_starts:
            candidate_starts.append(alt)

    curr_url = ""
    first_soup = None
    for cand_u in candidate_starts:
        total_urls += 1
        for attempt in range(2):
            try:
                r = http_get(cand_u, timeout=20)
                if r.status_code == 200:
                    ok_urls += 1
                    curr_url = cand_u
                    visited.add(cand_u)
                    first_soup = BeautifulSoup(r.text, "html.parser")
                    break
                else:
                    print(f"[skip] ckm ({cand_u}) -> HTTP {r.status_code}")
                    break
            except Exception as exc:
                if attempt == 0:
                    time.sleep(0.8)
                    continue
                print(f"[err]  ckm ({cand_u}) -> {exc}")
        if first_soup:
            break

    if not first_soup or not curr_url:
        return items, ok_urls, total_urls

    base_path = urlparse(curr_url).path.lower().rstrip("/")
    page_items = parse_christkindlmaerkte(first_soup, curr_url)
    items.extend(page_items)
    print(f"[ok]   ckm ({curr_url}) -> найдено {len(page_items)}")

    if not page_items:
        t_tag = first_soup.find("title")
        t_txt = t_tag.get_text(" ", strip=True)[:80] if t_tag else ""
        sample_links = [
            a["href"] for a in first_soup.find_all("a", href=True)
            if slug in a["href"].lower() or "weihnacht" in a["href"].lower() or "christkindl" in a["href"].lower()
        ][:6]
        print(f"[diag] ckm ({curr_url}) 0 items | title={t_txt!r} | text_len={len(first_soup.get_text())} | links={sample_links}")
        return items, ok_urls, total_urls

    soup = first_soup
    for _ in range(max_pages - 1):
        next_url = _find_ckm_next_page(soup, curr_url, base_path, visited)
        if not next_url:
            break
        visited.add(next_url)
        total_urls += 1
        time.sleep(0.2)
        try:
            r_next = http_get(next_url, timeout=20)
            if r_next.status_code != 200:
                print(f"[skip] ckm ({next_url}) -> HTTP {r_next.status_code}")
                break
            ok_urls += 1
            soup = BeautifulSoup(r_next.text, "html.parser")
            next_items = parse_christkindlmaerkte(soup, next_url)
            print(f"[ok]   ckm ({next_url}) -> найдено {len(next_items)}")
            if not next_items:
                break
            items.extend(next_items)
            curr_url = next_url
        except Exception as exc:
            print(f"[err]  ckm ({next_url}) -> {exc}")
            break

    return items, ok_urls, total_urls


def _extract_jsonld_event_nodes(data) -> list[dict]:
    """Извлекает узлы Event из JSON-LD (включая @graph и ItemList -> itemListElement)."""
    out = []
    if isinstance(data, list):
        for x in data:
            out.extend(_extract_jsonld_event_nodes(x))
    elif isinstance(data, dict):
        if "@graph" in data and isinstance(data["@graph"], list):
            out.extend(_extract_jsonld_event_nodes(data["@graph"]))
        ev_type = str(data.get("@type", ""))
        if "Event" in ev_type:
            out.append(data)
        if "ItemList" in ev_type and isinstance(data.get("itemListElement"), list):
            for el in data["itemListElement"]:
                if isinstance(el, dict):
                    item = el.get("item") if isinstance(el.get("item"), dict) else el
                    out.extend(_extract_jsonld_event_nodes(item))
    return out


def _is_relevant_municipal_title(raw_title: str) -> bool:
    t = (raw_title or "").strip()
    if len(t) < 4 or BAD_TITLE_RE.fullmatch(t) or BAD_MUNICIPAL_TITLE_RE.fullmatch(t):
        return False
    low = t.lower()
    return bool(EXPLICIT_MARKET_TITLE_RE.search(t) or any(w in low for w in MUNICIPAL_RELEVANT_WORDS))



def _ical_unescape(val: str) -> str:
    return (
        (val or "")
        .replace("\\n", " ")
        .replace("\\N", " ")
        .replace("\\,", ",")
        .replace("\\;", ";")
        .replace("\\\\", "\\")
        .strip()
    )


def _parse_ical_dt(raw_val: str) -> tuple[date | None, str]:
    val = (raw_val or "").strip()
    m_dt = re.match(r"^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})", val)
    if m_dt:
        try:
            d = date(int(m_dt.group(1)), int(m_dt.group(2)), int(m_dt.group(3)))
            return d, f"{int(m_dt.group(4)):02d}:{int(m_dt.group(5)):02d}"
        except ValueError:
            return None, ""
    m_d = re.match(r"^(\d{4})(\d{2})(\d{2})$", val)
    if m_d:
        try:
            return date(int(m_d.group(1)), int(m_d.group(2)), int(m_d.group(3))), ""
        except ValueError:
            return None, ""
    return None, ""


def parse_ical_events(ics_text: str, city: str, plz: str, source_domain: str, page_url: str = "", country: str = "DE") -> list[dict]:
    """Парсит стандартный календарь iCal (.ics) с городских и региональных сайтов."""
    if not ics_text or "BEGIN:VEVENT" not in ics_text:
        return []
    unfolded = re.sub(r"\r?\n[ \t]", "", ics_text)
    results = []
    seen_local = set()

    for block in unfolded.split("BEGIN:VEVENT")[1:]:
        body = block.split("END:VEVENT", 1)[0]
        props = {}
        for ln in body.splitlines():
            if ":" not in ln:
                continue
            k_part, v_part = ln.split(":", 1)
            k_name = k_part.split(";", 1)[0].strip().upper()
            if k_name not in props:
                props[k_name] = v_part.strip()

        raw_title = _ical_unescape(props.get("SUMMARY", ""))
        desc = _ical_unescape(props.get("DESCRIPTION", ""))
        loc = _ical_unescape(props.get("LOCATION", ""))
        ev_url = _ical_unescape(props.get("URL", ""))
        combined = f"{raw_title} {desc} {loc}"

        if not raw_title or not _is_relevant_municipal_title(raw_title) or is_spam(combined, title=raw_title):
            continue

        start_d, t_start = _parse_ical_dt(props.get("DTSTART", ""))
        end_d, t_end = _parse_ical_dt(props.get("DTEND", ""))
        if not start_d:
            continue
        if end_d and not t_start and not t_end and end_d > start_d:
            end_d = end_d - timedelta(days=1)
        if not end_d or end_d < start_d:
            end_d = start_d

        time_str = ""
        if t_start and t_end and t_end > t_start:
            time_str = f"{t_start} – {t_end}"
        elif t_start:
            time_str = f"{t_start}+"
        else:
            time_str = parse_time(desc)

        cat = classify_category(combined, "fair", title=raw_title)
        title = sanitize_title(raw_title, city, default_prefix="Stadtfest")
        street_hint = extract_clean_street(f"{loc} {desc}", city=city)
        venue = build_clean_venue(f"{loc} {desc}", plz, city, street_hint, title=title)

        local_key = (start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:28])
        if local_key in seen_local:
            continue
        seen_local.add(local_key)

        results.append({
            "title": title,
            "city": city,
            "country": country,
            "plz": plz,
            "venue": venue,
            "date": start_d,
            "end_date": end_d,
            "time": time_str,
            "indoor": detect_indoor(combined),
            "category": cat,
            "description": "",
            "source": source_domain,
            "url": ev_url if ev_url.startswith("http") else (page_url or f"https://{source_domain}/"),
            "raw_text": combined[:400],
        })

    return results


_OSM_DOW_MAP = {"mo": 0, "tu": 1, "we": 2, "th": 3, "fr": 4, "sa": 5, "su": 6}


def parse_osm_opening_hours(oh: str) -> list[tuple[int, str]]:
    """Разбирает стандартное расписание OSM opening_hours (напр. 'Tu,Fr 07:00-13:00; Sa 08:00-14:00')
    в список кортежей (weekday_0mon, 'HH:MM – HH:MM')."""
    if not oh:
        return []
    oh_clean = oh.strip()
    if oh_clean.lower() in ("24/7", "unknown", "closed", "off"):
        return []
    out: dict[int, str] = {}
    for rule in oh_clean.split(";"):
        rule = rule.strip()
        if not rule or re.search(r"\b(?:off|closed|ph\s+off)\b", rule, re.I):
            continue
        m_rule = re.match(
            r"^((?:Mo|Tu|We|Th|Fr|Sa|Su)(?:\s*[-,]\s*(?:Mo|Tu|We|Th|Fr|Sa|Su))*)\s+(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})",
            rule,
            re.I,
        )
        if not m_rule:
            continue
        days_part, t1, t2 = m_rule.group(1), m_rule.group(2), m_rule.group(3)
        try:
            h1, m1 = map(int, t1.split(":"))
            h2, m2 = map(int, t2.split(":"))
            if not (5 <= h1 <= 22 and 6 <= h2 <= 23 and (h2 > h1 or (h2 == h1 and m2 > m1))):
                continue
            time_fmt = f"{h1:02d}:{m1:02d} – {h2:02d}:{m2:02d}"
        except ValueError:
            continue

        for chunk in days_part.split(","):
            chunk = chunk.strip().lower()
            if "-" in chunk:
                p = [x.strip() for x in chunk.split("-", 1)]
                if p[0] in _OSM_DOW_MAP and p[1] in _OSM_DOW_MAP:
                    d1, d2 = _OSM_DOW_MAP[p[0]], _OSM_DOW_MAP[p[1]]
                    if d1 <= d2:
                        for dw in range(d1, d2 + 1):
                            out[dw] = time_fmt
            elif chunk in _OSM_DOW_MAP:
                out[_OSM_DOW_MAP[chunk]] = time_fmt

    if not out or len(out) > 4:
        return []
    return sorted(out.items())


def _nearest_city_for_coords(lat: float, lng: float, country: str) -> str:
    coord_dict = COUNTRY_CONFIG.get(country, COUNTRY_CONFIG["DE"])["city_coords"]
    best_name = ""
    best_dist = 18.0
    for cname, (clat, clng) in coord_dict.items():
        d = haversine_km(lat, lng, clat, clng)
        if d < best_dist:
            best_dist = d
            best_name = cname
    if not best_name:
        return ""
    if country == "NL":
        return NL_CANONICAL_CITY_CASE.get(best_name, best_name.title())
    if country == "DE":
        return _format_de_city_name(best_name)
    canon_map = COUNTRY_CONFIG.get(country, {}).get("canonical_cities") or {}
    return canon_map.get(best_name, best_name.title())


def fetch_overpass_weekly_markets(today: date, days_ahead: int = 28) -> tuple[list[dict], dict]:
    """Собирает регулярные еженедельные рынки (amenity=marketplace + opening_hours) из OpenStreetMap Overpass API
    через POST, с таймаутом 45 сек, ретраями и недельным кэшированием в osm_markets_cache.json."""
    stat = {"ok_urls": 0, "total_urls": 0, "raw_found": 0}
    regions = [
        ("DE_NRW", "DE", "50.30,5.86,52.53,9.46"),
        ("DE_BERLIN", "DE", "51.90,12.40,53.15,14.55"),
        ("DE_HAMBURG", "DE", "53.20,9.40,53.95,10.80"),
        ("DE_MUNICH", "DE", "47.75,10.85,48.55,12.25"),
        ("DE_RHINEMAIN", "DE", "49.70,7.80,50.45,9.15"),
        ("NL", "NL", "50.75,3.35,53.55,7.22"),
        ("BE", "BE", "49.49,2.54,51.51,6.41"),
        ("LU", "LU", "49.44,5.73,50.19,6.53"),
    ]
    endpoints = (
        "https://overpass.private.coffee/api/interpreter",
        "https://overpass-api.de/api/interpreter",
        "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    )

    cached_elements = None
    if os.path.exists(OSM_MARKETS_CACHE_FILE):
        try:
            with open(OSM_MARKETS_CACHE_FILE, "r", encoding="utf-8") as f:
                c_data = json.load(f)
            c_date = date.fromisoformat(str(c_data.get("fetched_date", ""))[:10])
            c_regs = c_data.get("regions")
            if (
                c_data.get("schema") == 3
                and (today - c_date).days < 7
                and isinstance(c_regs, dict)
                and all(rk in c_regs for rk, _, _ in regions)
                and any(c_regs.values())
            ):
                cached_elements = c_regs
                print(f"[ok]   osm_overpass: использован свежий кэш от {c_date.isoformat()}")
        except Exception:
            cached_elements = None

    regions_data: dict[str, list] = {}
    if cached_elements is not None:
        regions_data = cached_elements
        stat["total_urls"] = len(regions)
        stat["ok_urls"] = sum(1 for rk, _, _ in regions if regions_data.get(rk))
    else:
        for rk, cc, bbox in regions:
            stat["total_urls"] += 1
            query = (
                f"[out:json][timeout:45];"
                f'(node["amenity"="marketplace"]["opening_hours"]({bbox});'
                f'way["amenity"="marketplace"]["opening_hours"]({bbox}););'
                f"out center tags;"
            )
            fetched_ok = False
            for ep in endpoints:
                for attempt in range(2):
                    try:
                        resp = http_post(
                            ep,
                            data={"data": query},
                            headers={
                                "User-Agent": "MarktRadar-Bot/1.9 (berloga-lab)",
                                "Accept": "application/json",
                            },
                            timeout=50,
                        )
                        if resp.status_code == 200:
                            js = resp.json()
                            els = js.get("elements", []) if isinstance(js, dict) else []
                            regions_data[rk] = els
                            stat["ok_urls"] += 1
                            fetched_ok = True
                            print(f"[ok]   osm_overpass ({rk} @ {urlparse(ep).netloc}) -> получено {len(els)} рынков")
                            break
                        if resp.status_code in (429, 502, 503, 504) and attempt == 0:
                            print(f"[retry] osm_overpass ({rk} @ {urlparse(ep).netloc}) -> HTTP {resp.status_code}")
                            time.sleep(3.0)
                            continue
                        print(f"[skip] osm_overpass ({rk} @ {urlparse(ep).netloc}) -> HTTP {resp.status_code}")
                        break
                    except Exception as exc:
                        if attempt == 0:
                            print(f"[retry] osm_overpass ({rk} @ {urlparse(ep).netloc}) -> {exc}")
                            time.sleep(3.0)
                            continue
                        print(f"[err]  osm_overpass ({rk} @ {urlparse(ep).netloc}) -> {exc}")
                if fetched_ok:
                    break
                time.sleep(1.2)
            if not fetched_ok:
                regions_data[rk] = []
            time.sleep(1.5)

        if any(regions_data.values()):
            try:
                with open(OSM_MARKETS_CACHE_FILE, "w", encoding="utf-8") as f:
                    json.dump({"schema": 3, "fetched_date": today.isoformat(), "regions": regions_data}, f, ensure_ascii=False)
            except Exception as exc:
                print(f"[warn] Не удалось сохранить {OSM_MARKETS_CACHE_FILE}: {exc}")

    results = []
    seen_osm = set()
    default_titles = {cc: cfg["default_osm_title"] for cc, cfg in COUNTRY_CONFIG.items()}

    for region_key, elements in regions_data.items():
        region_cc = region_key.split("_", 1)[0]
        for el in elements or []:
            tags = el.get("tags") or {}
            lat = el.get("lat") or (el.get("center") or {}).get("lat")
            lng = el.get("lon") or (el.get("center") or {}).get("lon")
            if lat is None or lng is None:
                continue
            lat, lng = float(lat), float(lng)

            cc = _detect_osm_country(lat, lng, tags, region_cc)
            if cc not in COUNTRY_CONFIG:
                continue
            cc_bounds = COUNTRY_CONFIG[cc]["bounds"]
            if not (cc_bounds[0] <= lat <= cc_bounds[1] and cc_bounds[2] <= lng <= cc_bounds[3]):
                continue

            schedule = parse_osm_opening_hours(tags.get("opening_hours", ""))
            if not schedule:
                continue

            raw_city = str(tags.get("addr:city") or tags.get("addr:town") or tags.get("addr:village") or "").strip()
            if cc == "DE":
                city = clean_city_name(raw_city) if raw_city else _nearest_city_for_coords(lat, lng, cc)
            elif cc == "NL":
                city = clean_nl_city(raw_city) if raw_city else _nearest_city_for_coords(lat, lng, cc)
            elif cc == "BE":
                city = clean_be_city(raw_city) if raw_city else _nearest_city_for_coords(lat, lng, cc)
            else:
                city = clean_lu_city(raw_city) if raw_city else _nearest_city_for_coords(lat, lng, cc)
            if not city:
                continue

            raw_name = str(tags.get("name") or "").strip()
            if not raw_name or raw_name.lower() == city.lower():
                title = f"{default_titles[cc]} {city}"
            else:
                title = sanitize_title(raw_name, city, default_prefix=default_titles[cc])

            plz = str(tags.get("addr:postcode", "")).strip()
            street = str(tags.get("addr:street", "")).strip()
            hnum = str(tags.get("addr:housenumber", "")).strip()
            st_full = f"{street} {hnum}".strip() if street else ""
            venue_parts = [p for p in [st_full, f"{plz} {city}".strip()] if p]
            venue = ", ".join(dict.fromkeys(venue_parts))[:120]

            website = str(tags.get("website") or tags.get("contact:website") or "").strip()
            osm_type = "way" if el.get("type") == "way" else "node"
            ev_url = website if website.startswith("http") else f"https://www.openstreetmap.org/{osm_type}/{el.get('id', '')}"

            osm_uid = f"{osm_type}/{el.get('id', '')}"
            if osm_uid in seen_osm:
                continue
            seen_osm.add(osm_uid)

            cat = "flohmarkt" if any(k in title.lower() for k in ("flohmarkt", "trödel", "rommelmarkt", "vlooienmarkt", "brocante", "puces", "floumaart")) else "farmers"
            for dow, time_fmt in schedule:
                for offset in range(days_ahead):
                    d_cand = today + timedelta(days=offset)
                    if d_cand.weekday() == dow:
                        results.append({
                            "title": title,
                            "city": city,
                            "country": cc,
                            "plz": plz,
                            "venue": venue,
                            "date": d_cand,
                            "end_date": d_cand,
                            "time": time_fmt,
                            "indoor": str(tags.get("indoor", "")).lower() == "yes",
                            "category": cat,
                            "weekly": True,
                            "preset_coords": (round(lat, 5), round(lng, 5)),
                            "description": "",
                            "source": "openstreetmap.org",
                            "url": ev_url,
                            "raw_text": f"{title} {tags.get('opening_hours', '')}",
                        })

    stat["raw_found"] = len(results)
    return results, stat


def parse_municipal_calendar(soup: BeautifulSoup, city: str, plz: str, source_domain: str, page_url: str = "") -> list[dict]:
    """Парсер официальных городских афиш:
    1) JSON-LD Event (schema.org)
    2) HTML-карточки как с датой внутри блока, так и с общим заголовком даты над списком дня (как на coesfeld.de)
    3) Резервный разбор целевой страницы одного крупного события (например, duelmen-marketing.de/duelmener-winter/)
    """
    results = []
    seen_local = set()
    ref_year = datetime.now(TZ).year
    base_u = page_url or f"https://{source_domain}/"

    # 1. Встроенная разметка JSON-LD (schema.org/Event)
    for script_tag in soup.find_all("script", type="application/ld+json"):
        try:
            raw_json = script_tag.string or script_tag.get_text()
            if not raw_json:
                continue
            data = json.loads(raw_json)
            for node in _extract_jsonld_event_nodes(data):
                raw_title = re.sub(r"\s+", " ", str(node.get("name", ""))).strip()
                desc = re.sub(r"\s+", " ", str(node.get("description", ""))).strip()
                combined = f"{raw_title} {desc}"
                if not _is_relevant_municipal_title(raw_title) or is_spam(combined, title=raw_title):
                    continue

                start_raw = str(node.get("startDate", ""))[:10]
                end_raw = str(node.get("endDate", ""))[:10] or start_raw
                try:
                    start_d = date.fromisoformat(start_raw)
                    end_d = date.fromisoformat(end_raw)
                except ValueError:
                    continue

                loc_obj = node.get("location") or {}
                loc_name = loc_obj.get("name", "") if isinstance(loc_obj, dict) else ""
                addr_obj = loc_obj.get("address", {}) if isinstance(loc_obj, dict) else {}
                street_str = addr_obj.get("streetAddress", "") if isinstance(addr_obj, dict) else str(addr_obj)
                venue_text = f"{loc_name} {street_str}".strip()

                cat = classify_category(combined, "fair", title=raw_title)
                title = sanitize_title(raw_title, city, default_prefix="Stadtfest")
                venue = build_clean_venue(venue_text, plz, city, extract_clean_street(venue_text, city=city), title=title)
                time_str = parse_time(f"{node.get('startDate', '')} {combined}", default_time="11:00 – 19:00")

                local_key = (start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:28])
                if local_key not in seen_local:
                    seen_local.add(local_key)
                    results.append({
                        "title": title,
                        "city": city,
                        "plz": plz,
                        "venue": venue,
                        "date": start_d,
                        "end_date": end_d if end_d >= start_d else start_d,
                        "time": time_str,
                        "indoor": detect_indoor(combined),
                        "category": cat,
                        "description": "",
                        "source": source_domain,
                        "url": jsonld_event_url(node, base_u),
                        "raw_text": combined[:400],
                    })
        except Exception:
            continue

    # 2. Обход HTML в порядке следования элементов на странице с отслеживанием заголовков дат дня
    current_date = None
    for el in soup.find_all(["h1", "h2", "h3", "h4", "h5", "time", "article", "li", "tr", "div"]):
        raw_multiline = el.get_text("\n", strip=True)
        text = re.sub(r"\s+", " ", raw_multiline).strip()
        if not text:
            continue

        # Если это заголовок дня (например "Freitag, 18. Dezember 2026" или "24.12.2026")
        if len(text) <= 75 and (el.name in ("h1", "h2", "h3", "h4", "h5", "time") or not el.find(["h2", "h3", "h4"])):
            d_head, _ = parse_date_span(text, ref_year)
            if d_head:
                current_date = d_head
                if el.name in ("h1", "h2", "h3", "h4", "h5", "time") and len(text) <= 45:
                    continue

        if el.name not in ("article", "li", "tr", "div"):
            continue
        if len(text) < 22 or len(text) > 1200:
            continue
        # Пропускаем общие контейнеры списка, внутри которых сразу несколько карточек
        if len(el.find_all(["h2", "h3", "h4"])) > 1 or len(el.find_all("hr")) > 1:
            continue
        if "abgesagt" in text.lower():
            continue

        start_d, end_d = parse_date_span(text, ref_year, max_span_days=120)
        if not start_d and current_date:
            start_d = end_d = current_date
        if not start_d:
            continue

        raw_title = ""
        for tag in el.find_all(["h2", "h3", "h4", "a", "strong"]):
            cand = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip(" *|/:;-·")
            if len(cand) < 5 or len(cand) > 125:
                continue
            if GERMAN_DATE_RE.fullmatch(cand) or TIME_RE.fullmatch(cand) or TIME_UHR_RE.fullmatch(cand):
                continue
            if BARE_TIME_LINE_RE.match(cand) or BAD_TITLE_RE.fullmatch(cand) or BAD_MUNICIPAL_TITLE_RE.fullmatch(cand):
                continue
            raw_title = cand
            break

        if not raw_title:
            continue

        raw_title = re.sub(r"^\d{1,2}\.\d{1,2}\.20\d{2}\s+", "", raw_title).strip(" -–|:")
        if not _is_relevant_municipal_title(raw_title):
            continue

        combined = f"{raw_title} {text}"
        if is_spam(combined, title=raw_title):
            continue

        cat = classify_category(combined, "fair", title=raw_title)
        title = sanitize_title(raw_title, city, default_prefix="Stadtfest")
        street_hint = extract_clean_street(text, city=city)
        venue = build_clean_venue(text, plz, city, street_hint, title=title)
        def_time = "17:00 – 21:00" if cat == "christmas" else "11:00 – 18:00"

        local_key = (start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:28])
        if local_key in seen_local:
            continue
        seen_local.add(local_key)

        results.append({
            "title": title,
            "city": city,
            "plz": plz,
            "venue": venue,
            "date": start_d,
            "end_date": end_d or start_d,
            "time": parse_time(raw_multiline, default_time=def_time),
            "indoor": detect_indoor(combined),
            "category": cat,
            "description": "",
            "source": source_domain,
            "url": event_link(el, base_u) or base_u,
            "raw_text": text[:400],
        })

    # 3. Резерв для целевой страницы отдельного события (например, duelmen-marketing.de/duelmener-winter/)
    if not results:
        h1_tag = soup.find("h1")
        title_tag = soup.find("title")
        h1_txt = re.sub(r"\s+", " ", h1_tag.get_text(" ", strip=True)) if h1_tag else ""
        t_txt = re.sub(r"\s+", " ", title_tag.get_text(" ", strip=True)).split("|")[0].split("–")[0].strip() if title_tag else ""
        url_slug = urlparse(base_u).path.replace("-", " ").replace("/", " ")
        cand_title = h1_txt if _is_relevant_municipal_title(h1_txt) else (t_txt if _is_relevant_municipal_title(t_txt) else "")
        if cand_title and (EXPLICIT_MARKET_TITLE_RE.search(cand_title) or EXPLICIT_MARKET_TITLE_RE.search(url_slug)):
            main_el = soup.find("main") or soup.find("article") or soup.body
            body_text = re.sub(r"\s+", " ", main_el.get_text(" ", strip=True))[:4500] if main_el else ""
            start_d, end_d = parse_date_span(body_text, ref_year, max_span_days=120)
            if start_d and not is_spam(body_text[:1200], title=cand_title):
                cat = classify_category(body_text[:1500], "christmas", title=cand_title)
                title = sanitize_title(cand_title, city, default_prefix="Weihnachtsmarkt" if cat == "christmas" else "Stadtfest")
                street_hint = extract_clean_street(body_text[:1800], city=city)
                venue = build_clean_venue(body_text[:1800], plz, city, street_hint, title=title)
                results.append({
                    "title": title,
                    "city": city,
                    "plz": plz,
                    "venue": venue,
                    "date": start_d,
                    "end_date": end_d or start_d,
                    "time": parse_time(body_text[:1800]),
                    "indoor": detect_indoor(f"{title} {body_text[:1200]}"),
                    "category": cat,
                    "description": "",
                    "source": source_domain,
                    "url": base_u,
                    "raw_text": body_text[:400],
                })

    return results


_REGIONAL_CITY_ADJ_PATTERNS = [
    (re.compile(r"\bAachener\b", re.I), "Aachen"),
    (re.compile(r"\bBielefelder\b", re.I), "Bielefeld"),
    (re.compile(r"\bBocholter\b", re.I), "Bocholt"),
    (re.compile(r"\bBochumer\b", re.I), "Bochum"),
    (re.compile(r"\bBonner\b", re.I), "Bonn"),
    (re.compile(r"\bBorkener\b", re.I), "Borken"),
    (re.compile(r"\bBottroper\b", re.I), "Bottrop"),
    (re.compile(r"\bCastroper\b", re.I), "Castrop-Rauxel"),
    (re.compile(r"\bCoesfelder\b", re.I), "Coesfeld"),
    (re.compile(r"\bDattelner\b", re.I), "Datteln"),
    (re.compile(r"\bDetmolder\b", re.I), "Detmold"),
    (re.compile(r"\bDorstener\b", re.I), "Dorsten"),
    (re.compile(r"\bDortmunder\b", re.I), "Dortmund"),
    (re.compile(r"\bDuisburger\b", re.I), "Duisburg"),
    (re.compile(r"\bDülmener\b", re.I), "Dülmen"),
    (re.compile(r"\bDürener\b", re.I), "Düren"),
    (re.compile(r"\bDüsseldorfer\b", re.I), "Düsseldorf"),
    (re.compile(r"\bEssener\b", re.I), "Essen"),
    (re.compile(r"\bGelsenkirchener\b", re.I), "Gelsenkirchen"),
    (re.compile(r"\bGladbecker\b", re.I), "Gladbeck"),
    (re.compile(r"\bGütersloher\b", re.I), "Gütersloh"),
    (re.compile(r"\bHagener\b", re.I), "Hagen"),
    (re.compile(r"\bHalterner\b", re.I), "Haltern am See"),
    (re.compile(r"\bHattinger\b", re.I), "Hattingen"),
    (re.compile(r"\bHerforder\b", re.I), "Herford"),
    (re.compile(r"\bHertener\b", re.I), "Herten"),
    (re.compile(r"\bHöxteraner\b", re.I), "Höxter"),
    (re.compile(r"\bIserlohner\b", re.I), "Iserlohn"),
    (re.compile(r"\bKamener\b", re.I), "Kamen"),
    (re.compile(r"\bKölner\b", re.I), "Köln"),
    (re.compile(r"\bKrefelder\b", re.I), "Krefeld"),
    (re.compile(r"\bLeverkusener\b", re.I), "Leverkusen"),
    (re.compile(r"\bLippstädter\b", re.I), "Lippstadt"),
    (re.compile(r"\bLüdinghauser\b", re.I), "Lüdinghausen"),
    (re.compile(r"\bLünener\b", re.I), "Lünen"),
    (re.compile(r"\bMarler\b", re.I), "Marl"),
    (re.compile(r"\bMindener\b", re.I), "Minden"),
    (re.compile(r"\bMonschauer\b", re.I), "Monschau"),
    (re.compile(r"\bMülheimer\b", re.I), "Mülheim an der Ruhr"),
    (re.compile(r"\bMünsteraner\b|\bMünsters\b", re.I), "Münster"),
    (re.compile(r"\bNeusser\b", re.I), "Neuss"),
    (re.compile(r"\bOberhausener\b", re.I), "Oberhausen"),
    (re.compile(r"\bOer-Erkenschwicker\b", re.I), "Oer-Erkenschwick"),
    (re.compile(r"\bPaderborner\b", re.I), "Paderborn"),
    (re.compile(r"\bRecklinghäuser\b", re.I), "Recklinghausen"),
    (re.compile(r"\bRemscheider\b", re.I), "Remscheid"),
    (re.compile(r"\bSiegburger\b", re.I), "Siegburg"),
    (re.compile(r"\bSiegener\b", re.I), "Siegen"),
    (re.compile(r"\bSoester\b", re.I), "Soest"),
    (re.compile(r"\bSolinger\b", re.I), "Solingen"),
    (re.compile(r"\bUnnaer\b", re.I), "Unna"),
    (re.compile(r"\bWaltroper\b", re.I), "Waltrop"),
    (re.compile(r"\bWarendorfer\b", re.I), "Warendorf"),
    (re.compile(r"\bWiedenbrück(?:er)?\b", re.I), "Rheda-Wiedenbrück"),
    (re.compile(r"\bWittener\b", re.I), "Witten"),
    (re.compile(r"\bWuppertaler\b", re.I), "Wuppertal"),
]


def _extract_inline_title_from_text(text: str) -> str:
    """Извлекает заголовок ярмарки из плоской строки списка/абзаца:
    - '5. November bis 24. Dezember: Dorstener Winterzauber, Marktplatz, Dorsten.'
    - 'Dattelner Weihnachtsdorf (6.11.2026 - 01.01.2027) Weihnachten im Rathauspark.'
    """
    t = re.sub(r"\s+", " ", (text or "")).strip()
    if not t:
        return ""
    # Вариант 1: сначала идёт дата/диапазон, затем двоеточие или тире, затем название
    m_colon = re.match(
        r"^(?:(?:Mo|Di|Mi|Do|Fr|Sa|So)\.?,?\s*)?"
        r"(?:\d{1,2}\.\d{1,2}\.(?:20\d{2})?|\d{1,2}\.?\s+[A-Za-zÄÖÜäöüß]+(?:\s+20\d{2})?)"
        r"(?:\s*(?:bis|[–—-])\s*(?:\d{1,2}\.\d{1,2}\.(?:20\d{2})?|\d{1,2}\.?\s+[A-Za-zÄÖÜäöüß]+(?:\s+20\d{2})?))?"
        r"\s*[:–—-]\s*(.+)$",
        t,
        re.I,
    )
    if m_colon:
        rest = m_colon.group(1).strip()
        cand = re.split(r"[,|(]|\s+[–—-]\s+", rest, maxsplit=1)[0].strip(" .,-–—:|")
        if 4 <= len(cand) <= 110:
            return cand

    # Вариант 2: сначала название, затем дата в скобках или через разделитель
    m_paren = re.match(r"^([^(\n]{4,110}?)\s*\([^)]*\d{1,2}\.\d{1,2}\.?[^)]*\)", t)
    if m_paren:
        cand = m_paren.group(1).strip(" .,-–—:|")
        if 4 <= len(cand) <= 110:
            return cand

    # Вариант 3: название до первой даты в строке
    for pat in (NL_CROSS_MONTH_RANGE_RE, NL_SAME_MONTH_RANGE_RE, DATE_RANGE_SHORT_RE, GERMAN_DATE_RE):
        m_d = pat.search(t)
        if m_d and m_d.start() >= 5:
            cand = t[:m_d.start()].strip(" .,-–—:|(")
            if 4 <= len(cand) <= 110:
                return cand
    return ""


def _find_regional_city(text: str) -> str:
    if not text:
        return ""
    exact = find_known_city_in_text(text)
    if exact:
        return exact
    for pat, cname in _REGIONAL_CITY_ADJ_PATTERNS:
        if pat.search(text):
            return cname
    return ""


def parse_regional_portal(
    soup: BeautifulSoup,
    default_cat: str,
    source_domain: str,
    page_url: str = "",
    is_xmas_page: bool = False,
    is_detail_page: bool = False,
) -> list[dict]:
    """Парсер региональных туристических и событийных порталов (muensterland.com, nrw-tourismus.de):
    1) JSON-LD Event / ItemList
    2) HTML-карточки, списки и секции с определением города по PLZ или словарю городов
    """
    results = []
    seen_local = set()
    ref_year = datetime.now(TZ).year
    base_u = page_url or f"https://{source_domain}/"

    _photo_credit_re = re.compile(
        r"(?:cc-by|©|\bfoto\s*:|\bbild\s*:|tourismus\s+nrw|blick\s+auf\s+den|\bgmbh\s*/|\be\.v\.,|shutterstock|getty|imago|dpa)",
        re.I,
    )

    def _title_allowed(raw_t: str) -> bool:
        t = (raw_t or "").strip()
        if len(t) < 4 or len(t) > 125:
            return False
        if _photo_credit_re.search(t):
            return False
        if BAD_TITLE_RE.fullmatch(t) or CKM_BAD_TITLE_RE.fullmatch(t) or BAD_MUNICIPAL_TITLE_RE.fullmatch(t):
            return False
        low = t.lower()
        if EXPLICIT_MARKET_TITLE_RE.search(t) or any(w in low for w in MUNICIPAL_RELEVANT_WORDS):
            return True
        if is_xmas_page and any(k in low for k in CHRISTMAS_KEYWORDS):
            return True
        return False

    # 1. JSON-LD Event / ItemList
    for script_tag in soup.find_all("script", type="application/ld+json"):
        try:
            raw_json = script_tag.string or script_tag.get_text()
            if not raw_json:
                continue
            data = json.loads(raw_json)
            for node in _extract_jsonld_event_nodes(data):
                raw_title = re.sub(r"\s+", " ", str(node.get("name", ""))).strip()
                desc = re.sub(r"\s+", " ", str(node.get("description", ""))).strip()
                combined = f"{raw_title} {desc}"
                if not _title_allowed(raw_title) or is_spam(combined, title=raw_title):
                    continue

                start_raw = str(node.get("startDate", ""))[:10]
                end_raw = str(node.get("endDate", ""))[:10] or start_raw
                try:
                    start_d = date.fromisoformat(start_raw)
                    end_d = date.fromisoformat(end_raw)
                except ValueError:
                    continue

                loc_obj = node.get("location") or {}
                loc_name = loc_obj.get("name", "") if isinstance(loc_obj, dict) else ""
                addr_obj = loc_obj.get("address", {}) if isinstance(loc_obj, dict) else {}
                city_cand = str(addr_obj.get("addressLocality", "")).strip() if isinstance(addr_obj, dict) else ""
                plz_cand = str(addr_obj.get("postalCode", "")).strip() if isinstance(addr_obj, dict) else ""
                street_str = str(addr_obj.get("streetAddress", "")).strip() if isinstance(addr_obj, dict) else str(addr_obj)
                if plz_cand and not is_valid_de_plz(plz_cand):
                    continue
                city = clean_city_name(city_cand) or find_known_city_in_text(f"{loc_name} {combined}")
                if not city:
                    continue

                cat = classify_category(combined, "christmas" if is_xmas_page else default_cat, title=raw_title)
                def_prefix = "Weihnachtsmarkt" if cat == "christmas" else "Stadtfest"
                title = sanitize_title(raw_title, city, default_prefix=def_prefix)
                venue_text = f"{loc_name} {street_str}".strip()
                venue = build_clean_venue(venue_text, plz_cand, city, extract_clean_street(venue_text, city=city), title=title)
                local_key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
                if local_key not in seen_local:
                    seen_local.add(local_key)
                    results.append({
                        "title": title,
                        "city": city,
                        "plz": plz_cand,
                        "venue": venue,
                        "date": start_d,
                        "end_date": end_d if end_d >= start_d else start_d,
                        "time": parse_time(f"{node.get('startDate', '')} {combined}"),
                        "indoor": detect_indoor(combined),
                        "category": cat,
                        "description": "",
                        "source": source_domain,
                        "url": jsonld_event_url(node, base_u),
                        "raw_text": combined[:450],
                    })
        except Exception:
            continue

    # 1b. На детальной странице отдельного события не парсим блок «Похожие ярмарки» других городов —
    # разбираем только главный заголовок <h1> и основной текст этой страницы (если JSON-LD ничего не дал)
    if is_detail_page:
        if results:
            return results
        h1_tag = soup.find("h1")
        raw_h1 = re.sub(r"\s+", " ", h1_tag.get_text(" ", strip=True)).strip(" *|/:;-·") if h1_tag else ""
        if raw_h1 and _title_allowed(raw_h1):
            main_el = soup.find("main") or soup.find("article") or soup.body
            body_text = re.sub(r"\s+", " ", main_el.get_text(" ", strip=True))[:2200] if main_el else ""
            start_d, end_d = parse_date_span(body_text, ref_year, max_span_days=95)
            if start_d and not is_spam(f"{raw_h1} {body_text[:900]}", title=raw_h1):
                url_slug_h1 = urlparse(base_u).path.replace("-", " ").replace("/", " ")
                plz = ""
                city = ""
                m_plz = PLZ_CITY_RE.search(body_text[:1200])
                if m_plz and is_valid_de_plz(m_plz.group(1)):
                    plz = m_plz.group(1)
                    city = clean_city_name(m_plz.group(2))
                if not city:
                    city = _find_regional_city(raw_h1) or _find_regional_city(url_slug_h1)
                if city:
                    cat = classify_category(f"{raw_h1} {body_text[:900]}", "christmas" if is_xmas_page else default_cat, title=raw_h1)
                    def_prefix = "Weihnachtsmarkt" if cat == "christmas" else "Stadtfest"
                    title = sanitize_title(raw_h1, city, default_prefix=def_prefix)
                    street_hint = extract_clean_street(body_text[:1200], city=city)
                    venue = build_clean_venue(body_text[:1200], plz, city, street_hint, title=title)
                    results.append({
                        "title": title,
                        "city": city,
                        "plz": plz,
                        "venue": venue,
                        "date": start_d,
                        "end_date": end_d or start_d,
                        "time": parse_time(body_text[:1200]),
                        "indoor": detect_indoor(f"{title} {body_text[:900]}"),
                        "category": cat,
                        "description": "",
                        "source": source_domain,
                        "url": base_u,
                        "raw_text": body_text[:450],
                    })
        return results

    # 2. HTML-карточки, списки, аккордеоны и таблицы
    current_date = None
    for el in soup.find_all(["h1", "h2", "h3", "h4", "h5", "time", "article", "li", "tr", "div", "section", "p"]):
        raw_multiline = el.get_text("\n", strip=True)
        text = re.sub(r"\s+", " ", raw_multiline).strip()
        if not text:
            continue

        if len(text) <= 75 and (el.name in ("h1", "h2", "h3", "h4", "h5", "time") or not el.find(["h2", "h3", "h4"])):
            d_head, _ = parse_date_span(text, ref_year)
            if d_head:
                current_date = d_head
                if el.name in ("h1", "h2", "h3", "h4", "h5", "time") and len(text) <= 45:
                    continue

        if el.name not in ("article", "li", "tr", "div", "section", "p"):
            continue
        if el.name == "p" and (len(text) > 450 or el.find_parent(["article", "li", "tr"]) is not None):
            continue
        if len(text) < 22 or len(text) > 1200:
            continue
        if len(el.find_all("article")) > 1 or len(el.find_all(["h2", "h3", "h4"])) > 2 or len(el.find_all("tr")) > 2 or len(el.find_all("li")) > 2:
            continue
        if "abgesagt" in text.lower():
            continue

        start_d, end_d = parse_date_span(text, ref_year, max_span_days=95)
        if not start_d and current_date:
            start_d = end_d = current_date
        if not start_d:
            continue

        if el.find_parent("figcaption") is not None:
            continue
        raw_title = ""
        for tag in el.find_all(["h2", "h3", "h4", "strong", "a"]):
            if tag.find_parent("figcaption") is not None:
                continue
            cand = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip(" *|/:;-·")
            if len(cand) < 4 or len(cand) > 125:
                continue
            if _photo_credit_re.search(cand):
                continue
            if GERMAN_DATE_RE.fullmatch(cand) or DATE_RANGE_SHORT_RE.fullmatch(cand) or TIME_RE.fullmatch(cand):
                continue
            if BAD_TITLE_RE.fullmatch(cand) or CKM_BAD_TITLE_RE.fullmatch(cand) or BAD_MUNICIPAL_TITLE_RE.fullmatch(cand):
                continue
            raw_title = cand
            break

        if not raw_title and el.name in ("li", "p", "tr") and len(text) <= 380:
            raw_title = _extract_inline_title_from_text(text)
        if not raw_title:
            continue
        raw_title = html.unescape(raw_title)
        raw_title = re.sub(r"^\d{1,2}\.\d{1,2}\.20\d{2}\s+", "", raw_title).strip(" -–|:")
        # Отсекаем приклеенную дату в скобках и подзаголовок (как на regiofreizeit.de)
        raw_title_cut = re.sub(
            r"\s*\(\s*\d{1,2}\.\d{1,2}\.?(?:20\d{2})?\s*(?:[–—-]|\bbis\b)[^)]*\)?.*$",
            "",
            raw_title,
            flags=re.I,
        ).strip(" -–|:,")
        if len(raw_title_cut) >= 4:
            raw_title = raw_title_cut
        if not _title_allowed(raw_title):
            continue

        combined = f"{raw_title} {text}"
        if is_spam(combined, title=raw_title):
            continue

        own_url = event_link(el, base_u)
        item_url = own_url or base_u
        url_slug_txt = urlparse(own_url).path.replace("-", " ").replace("/", " ") if own_url else ""
        plz = ""
        city = ""
        m_plz = PLZ_CITY_RE.search(text)
        if m_plz:
            plz = m_plz.group(1)
            if not is_valid_de_plz(plz):
                continue
            city = clean_city_name(m_plz.group(2))
        if not city:
            title_city = _find_regional_city(raw_title)
            slug_city = _find_regional_city(url_slug_txt)
            # Если в заголовке и в собственной ссылке карточки указаны разные города — пропускаем
            if title_city and slug_city and title_city.lower() != slug_city.lower():
                continue
            city = title_city or slug_city or _find_regional_city(text)
        if not city:
            continue

        # Убираем повтор названия города в самом начале заголовка («Datteln Dattelner Weihnachtsdorf» -> «Dattelner Weihnachtsdorf»)
        if city and raw_title.lower().startswith(city.lower() + " "):
            rem_t = raw_title[len(city):].strip(" -–|:,")
            if _title_allowed(rem_t):
                raw_title = rem_t
        cat = classify_category(combined, "christmas" if is_xmas_page else default_cat, title=raw_title)
        def_prefix = "Weihnachtsmarkt" if cat == "christmas" else "Stadtfest"
        title = sanitize_title(raw_title, city, default_prefix=def_prefix)
        street_hint = extract_clean_street(text, city=city)
        venue = build_clean_venue(text, plz, city, street_hint, title=title)

        local_key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
        if local_key in seen_local:
            continue
        seen_local.add(local_key)

        results.append({
            "title": title,
            "city": city,
            "plz": plz,
            "venue": venue,
            "date": start_d,
            "end_date": end_d or start_d,
            "time": parse_time(raw_multiline),
            "indoor": detect_indoor(combined),
            "category": cat,
            "description": "",
            "source": source_domain,
            "url": item_url,
            "raw_text": text[:450],
        })

    return results


def discover_regional_portal_urls(domain: str, seasonal_xmas: bool = False) -> list[tuple[str, str, bool]]:
    """Ищет актуальные разделы рождественских ярмарок и событий на главной странице регионального портала."""
    root = f"https://www.{domain}/"
    found: list[tuple[str, str, bool]] = []
    seen = set()
    try:
        r = http_get(root, timeout=14)
        if r.status_code != 200:
            return []
        soup = BeautifulSoup(r.text, "html.parser")
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            txt = a.get_text(" ", strip=True).lower()
            low_h = href.lower()
            if any(bad in low_h for bad in ("impressum", "datenschutz", "kontakt", "login", "suche", ".pdf", "presse", "jobs")):
                continue
            is_xmas_link = any(k in low_h or k in txt for k in ("weihnachtsmarkt", "weihnachtsmaerkte", "weihnachtsmärkte"))
            is_ev_link = any(k in low_h or k in txt for k in ("veranstaltung", "maerkte", "märkte", "flohmarkt"))
            if not is_xmas_link and not is_ev_link:
                continue
            if is_xmas_link and not seasonal_xmas:
                continue
            full = urljoin(root, href).split("#")[0]
            host = urlparse(full).netloc.lower().removeprefix("www.")
            if (host == domain or host.endswith("." + domain)) and full not in seen:
                seen.add(full)
                found.append(("christmas" if is_xmas_link else "fair", full, is_xmas_link))
    except Exception:
        pass
    # Сначала ставим рождественские подборки, затем общие календари
    found.sort(key=lambda x: (0 if x[2] else 1))
    return found[:4]


def discover_municipal_calendar_urls(base_url: str) -> list[str]:
    """Если стандартные пути календаря на сайте города не сработали, ищем ссылку с главной страницы."""
    parsed = urlparse(base_url)
    root = f"{parsed.scheme}://{parsed.netloc}/"
    found = []
    try:
        r = http_get(root, timeout=12)
        if r.status_code != 200:
            return []
        soup = BeautifulSoup(r.text, "html.parser")
        for a in soup.find_all("a", href=True):
            href = a["href"]
            txt = a.get_text(" ", strip=True).lower()
            low_h = href.lower()
            if any(bad in low_h for bad in ("impressum", "datenschutz", "kontakt", "melden", "login", "suche", ".pdf")):
                continue
            if "veranstaltung" in low_h or "veranstaltung" in txt or "kalender" in low_h:
                full = urljoin(root, href)
                if urlparse(full).netloc == parsed.netloc and full not in found:
                    found.append(full)
    except Exception:
        pass
    return found[:3]


def parse_betep_date_line(ln: str, ref_year: int) -> tuple[date | None, date | None, int]:
    m_range = DATE_RANGE_SHORT_RE.search(ln)
    if m_range:
        try:
            d1, m1 = int(m_range.group(1)), int(m_range.group(2))
            d2, m2 = int(m_range.group(3)), int(m_range.group(4))
            y1 = int(m_range.group(5)) if m_range.group(5) else ref_year
            y2 = y1 + 1 if (m1 >= 10 and m2 <= 3) else y1
            return date(y1, m1, d1), date(y2, m2, d2), m_range.end()
        except ValueError:
            pass

    m_ru = RU_DATE_RANGE_RE.search(ln)
    if m_ru:
        try:
            d1 = int(m_ru.group(1))
            m1 = RU_MONTHS.get(m_ru.group(2).lower(), 0)
            d2 = int(m_ru.group(3))
            m2 = RU_MONTHS.get(m_ru.group(4).lower(), 0)
            if m1 and m2:
                y1 = int(m_ru.group(5)) if m_ru.group(5) else ref_year
                y2 = y1 + 1 if (m1 >= 10 and m2 <= 3) else y1
                return date(y1, m1, d1), date(y2, m2, d2), m_ru.end()
        except ValueError:
            pass

    return None, None, -1


def parse_betep(soup: BeautifulSoup, default_cat: str) -> list[dict]:
    results = []
    seen_local = set()
    ref_year = datetime.now(TZ).year

    lines = [re.sub(r"\s+", " ", ln).strip() for ln in soup.get_text("\n").splitlines()]
    lines = [ln for ln in lines if ln]

    same_line_city_re = re.compile(
        r"^([А-ЯЁA-ZÄÖÜ][А-ЯЁа-яёA-Za-zÄÖÜäöüß\- ]{1,35}?)\s+(\d+)\s+ярмар(?:ка|ки|ок)\b",
        re.I,
    )
    count_only_re = re.compile(r"^\d+\s+ярмар(?:ка|ки|ок)\b", re.I)

    current_city_de = ""
    i = 0
    while i < len(lines):
        ln = lines[i]

        m_same = same_line_city_re.match(ln)
        if m_same:
            cand_city = ru_city_to_de(m_same.group(1))
            if cand_city.lower() in CITY_COORDS or m_same.group(1).strip().lower() in RU_TO_DE_CITY:
                current_city_de = cand_city
                i += 1
                continue

        if len(ln) <= 40:
            cand_city = ru_city_to_de(ln)
            is_known_city = (cand_city.lower() in CITY_COORDS) or (ln.lower() in RU_TO_DE_CITY)
            if is_known_city:
                if i + 1 < len(lines) and count_only_re.match(lines[i + 1]):
                    current_city_de = cand_city
                    i += 2
                    continue
                if i + 2 < len(lines) and count_only_re.match(lines[i + 2]):
                    current_city_de = cand_city
                    i += 3
                    continue
                if i + 1 < len(lines) and parse_betep_date_line(lines[i + 1], ref_year)[0]:
                    current_city_de = cand_city
                    i += 1
                    continue

        start_d, end_d, end_pos = parse_betep_date_line(ln, ref_year) if len(ln) <= 180 else (None, None, -1)
        if start_d and current_city_de:
            card_lines = []
            tail_after_date = JUNK_BETEP_RE.sub("", ln[end_pos:]).strip(" ·•:-")
            if len(tail_after_date) >= 4:
                card_lines.append(tail_after_date)

            j = i + 1
            while j < len(lines) and len(card_lines) < 9:
                nxt = lines[j]
                if same_line_city_re.match(nxt):
                    break
                if j + 1 < len(lines) and count_only_re.match(lines[j + 1]):
                    break
                if len(nxt) <= 180 and parse_betep_date_line(nxt, ref_year)[0]:
                    break
                if re.match(r"^(?:идёт|откроется)\b", nxt, re.I) and card_lines:
                    break

                nxt_clean = JUNK_BETEP_RE.sub("", nxt).strip(" ·•:-")
                if nxt_clean:
                    card_lines.append(nxt_clean)
                j += 1

            if card_lines:
                raw_title = card_lines[0]
                if re.fullmatch(r"рождественские\s+рынки(?:\s+в\s+[а-яё\-]+)?", raw_title.strip(), re.I):
                    i = j
                    continue

                title = sanitize_title(raw_title, current_city_de, default_prefix="Weihnachtsmarkt")

                desc_parts = []
                time_str = "11:00 – 21:00"
                addr_clean = ""

                for cl in card_lines[1:]:
                    if TIME_RE.search(cl):
                        time_str = parse_time(cl, default_time="11:00 – 21:00")
                        if len(cl) <= 45:
                            continue
                    low_cl = cl.lower()
                    is_long_desc = len(cl) > 55 or any(
                        w in low_cl for w in ("рынков", "тематических", "изделиями", "глинтвейном", "угощениями", "атмосфер")
                    )
                    if not is_long_desc and ("на карте" in low_cl or "бесплатно" in low_cl or "вход" in low_cl or extract_clean_street(cl)):
                        cleaned_addr = re.sub(
                            r"\s*(?:бесплатно|платно|на карте|вход[^,·]*)\s*",
                            " ",
                            cl,
                            flags=re.I,
                        ).strip(" ,.-·")
                        if cleaned_addr and 3 <= len(cleaned_addr) <= 55 and not addr_clean:
                            addr_clean = cleaned_addr
                    elif len(cl) > 20 and not desc_parts:
                        desc_parts.append(cl)

                full_text = " ".join([title] + card_lines)
                if not addr_clean:
                    addr_clean = extract_clean_street(full_text) or extract_landmark(full_text)

                venue = f"{addr_clean}, {current_city_de}".strip(", ") if addr_clean else current_city_de
                desc_text = desc_parts[0][:180] if desc_parts else ""

                local_key = (start_d.isoformat(), current_city_de.lower(), re.sub(r"\W+", "", title.lower())[:24])
                if local_key not in seen_local:
                    seen_local.add(local_key)
                    results.append({
                        "title": title,
                        "city": current_city_de,
                        "plz": "",
                        "venue": venue[:120],
                        "date": start_d,
                        "end_date": end_d or start_d,
                        "time": time_str,
                        "indoor": detect_indoor(full_text),
                        "category": "christmas",
                        "description": desc_text,
                        "source": "betep.de",
                        "lang_origin": "ru",
                        "raw_text": full_text,
                    })

            i = j
            continue

        i += 1

    return results


def fetch_source(source_type: str, default_cat: str, url: str) -> tuple[list[dict], bool]:
    try:
        resp = http_get(url, timeout=20)
        if resp.status_code != 200:
            print(f"[skip] {source_type} ({url}) -> HTTP {resp.status_code}")
            return [], False
        soup = BeautifulSoup(resp.text, "html.parser")
        if source_type == "marktcom":
            items = parse_marktcom(soup, default_cat)
        elif source_type == "brauns":
            items = parse_brauns(soup, default_cat, page_url=url)
        elif source_type == "betep":
            items = parse_betep(soup, default_cat)
        elif source_type == "wmd":
            items = parse_weihnachtsmarkt_de(soup, default_cat, page_url=url)
            state_slugs = {
                "nordrhein-westfalen", "niedersachsen", "bayern", "baden-wuerttemberg",
                "hessen", "rheinland-pfalz", "schleswig-holstein", "sachsen",
                "thueringen", "brandenburg", "sachsen-anhalt", "mecklenburg-vorpommern",
                "saarland", "deutschland",
            }
            wmd_link_kw = (
                "weihnachtsmarkt-", "weihnachtsdorf-", "weihnachtszauber-",
                "winterzauber-", "winterdorf-", "winterwelt-", "christkindl", "adventsmarkt-",
            )
            sub_candidates = []
            seen_sub = {url}
            for a in soup.find_all("a", href=True):
                href = a["href"].strip()
                txt = a.get_text(" ", strip=True)
                low_h = href.lower()
                if any(k in low_h for k in wmd_link_kw) and low_h.endswith(".html"):
                    if any(f"weihnachtsmarkt-{sl}.html" in low_h for sl in state_slugs):
                        continue
                    city_hit = find_known_city_in_text(txt) or find_known_city_in_text(low_h.replace("-", " "))
                    if city_hit:
                        full_u = urljoin(url, href).split("#")[0]
                        if full_u not in seen_sub:
                            seen_sub.add(full_u)
                            c_coords = CITY_COORDS.get(city_hit.lower()) or CITY_COORDS.get(normalize_de_ascii(city_hit))
                            dist_senden = haversine_km(51.8528, 7.4847, c_coords[0], c_coords[1]) if c_coords else 999.0
                            sub_candidates.append((dist_senden, full_u))
            sub_candidates.sort(key=lambda x: x[0])
            sub_urls = [u for _, u in sub_candidates[:90]]

            def _fetch_wmd_sub(sub_u: str) -> list[dict]:
                try:
                    r_sub = http_get(sub_u, timeout=12)
                    time.sleep(0.08)
                    if r_sub.status_code == 200:
                        return parse_weihnachtsmarkt_de(BeautifulSoup(r_sub.text, "html.parser"), default_cat, page_url=sub_u)
                except Exception:
                    pass
                return []

            if sub_urls:
                with ThreadPoolExecutor(max_workers=4) as wpool:
                    for wfut in as_completed([wpool.submit(_fetch_wmd_sub, su) for su in sub_urls]):
                        try:
                            items.extend(wfut.result())
                        except Exception:
                            pass
            if not items:
                t_tag = soup.find("title")
                t_txt = t_tag.get_text(" ", strip=True)[:80] if t_tag else ""
                print(f"[diag] wmd ({url}) 0 items | title={t_txt!r} | sub_links={len(sub_urls)}")
        elif source_type == "krencky":
            items = parse_krencky(soup, default_cat)
        else:
            items = parse_mft(soup, default_cat)
        print(f"[ok]   {source_type} ({url}) -> найдено {len(items)}")
        return items, True
    except Exception as exc:
        print(f"[err]  {source_type} ({url}) -> {exc}")
        return [], False


def scrape_paginated_plz(
    source_type: str,
    default_cat: str,
    url_builder,
    max_pages: int,
    max_date: date,
    source_stats: dict,
) -> list[dict]:
    collected = []
    st = source_stats.setdefault(source_type, {"ok_urls": 0, "total_urls": 0, "raw_found": 0})
    for page in range(1, max_pages + 1):
        url = url_builder(page)
        fetched, ok = fetch_source(source_type, default_cat, url)
        st["total_urls"] += 1
        if ok:
            st["ok_urls"] += 1
        st["raw_found"] += len(fetched)
        collected.extend(fetched)
        time.sleep(0.2)

        if not ok or not fetched:
            break
        if default_cat != "flohmarkt" and len(fetched) < 8:
            break
        earliest_on_page = min(it["date"] for it in fetched)
        if earliest_on_page > max_date:
            break
    return collected


def load_existing_events() -> list[dict]:
    if not os.path.exists(OUTPUT_FILE):
        return []
    try:
        with open(OUTPUT_FILE, "r", encoding="utf-8") as f:
            return json.load(f).get("events", [])
    except Exception:
        return []


def apply_small_jitter(lat: float, lng: float, seed_str: str, index_at_spot: int) -> tuple[float, float]:
    if index_at_spot == 0:
        return round(lat, 5), round(lng, 5)
    h = int(hashlib.md5(seed_str.encode("utf-8")).hexdigest()[:8], 16)
    angle = (index_at_spot * 2.39996) + (h % 100) * 0.01
    radius = 0.0028 * (1 + (index_at_spot // 6) * 0.6)
    return round(lat + radius * math.cos(angle), 5), round(lng + radius * 1.4 * math.sin(angle), 5)


def main():
    now_dt = datetime.now(TZ)
    today = now_dt.date()
    max_date = today + timedelta(days=120)
    print(f"=== Старт обновления MarktRadar (DE + NL + BE + LU): {now_dt.strftime('%Y-%m-%d %H:%M %Z')} ===")

    raw_items = []
    source_stats = {}

    # 1. Статичные источники (Brauns, Betep, Weihnachtsmarkt-Deutschland)
    for source_type, default_cat, url in STATIC_SOURCES:
        fetched, ok = fetch_source(source_type, default_cat, url)
        raw_items.extend(fetched)
        st = source_stats.setdefault(source_type, {"ok_urls": 0, "total_urls": 0, "raw_found": 0})
        st["total_urls"] += 1
        if ok:
            st["ok_urls"] += 1
        st["raw_found"] += len(fetched)
        time.sleep(0.2)

    # 1b. Всегерманский сезонный каталог рождественских ярмарок (christkindlmaerkte.com, все 16 земель, окт–янв)
    if today.month in (10, 11, 12, 1):
        st_ckm = source_stats.setdefault("christkindlmaerkte", {"ok_urls": 0, "total_urls": 0, "raw_found": 0})
        ckm_state_urls = discover_christkindlmaerkte_state_urls()
        with ThreadPoolExecutor(max_workers=4) as xpool:
            xfuts = [
                xpool.submit(scrape_christkindlmaerkte_state, slug, su, 8)
                for slug, su in ckm_state_urls
            ]
            for xfut in as_completed(xfuts):
                try:
                    xfetched, xok, xtot = xfut.result()
                    st_ckm["ok_urls"] += xok
                    st_ckm["total_urls"] += xtot
                    st_ckm["raw_found"] += len(xfetched)
                    raw_items.extend(xfetched)
                except Exception as exc:
                    print(f"[err]  ckm worker -> {exc}")

        # alle-weihnachtsmaerkte.de отключён (отдаёт 0 карточек на текущей вёрстке; домен оставлен в KNOWN_DOMAINS)

    # 1d. Региональные каталоги НРВ (nrw-tourismus.de, regiofreizeit.de, datteln-erleben.de)
    st_reg = source_stats.setdefault("regional", {"ok_urls": 0, "total_urls": 0, "raw_found": 0})
    is_xmas_season = today.month in (10, 11, 12, 1)
    for reg_domain, reg_entries in REGIONAL_SOURCES:
        tried_reg = set()
        found_on_portal = 0

        def try_regional_url(r_cat: str, r_url: str, r_is_xmas: bool) -> int:
            if r_url in tried_reg:
                return 0
            tried_reg.add(r_url)
            st_reg["total_urls"] += 1
            try:
                resp = http_get(r_url, timeout=18)
                if resp.status_code != 200:
                    print(f"[skip] regional ({reg_domain} - {r_url}) -> HTTP {resp.status_code}")
                    return 0
                st_reg["ok_urls"] += 1
                r_soup = BeautifulSoup(resp.text, "html.parser")
                r_items = parse_regional_portal(r_soup, r_cat, reg_domain, page_url=r_url, is_xmas_page=r_is_xmas)

                # Для nrw-tourismus.de дополнительно добираем детальные карточки того же домена
                if r_is_xmas and reg_domain == "nrw-tourismus.de":
                    sub_links = []
                    for a_tag in r_soup.find_all("a", href=True):
                        href_s = a_tag["href"].strip()
                        low_s = href_s.lower()
                        txt_s = a_tag.get_text(" ", strip=True)
                        if any(k in low_s for k in ("weihnachtsmarkt", "weihnachtsdorf", "winterzauber", "winterwelt", "adventsmarkt", "christkindl")):
                            full_s = urljoin(r_url, href_s).split("#")[0]
                            host_s = urlparse(full_s).netloc.lower().removeprefix("www.")
                            if (host_s == reg_domain or host_s.endswith("." + reg_domain)) and full_s not in tried_reg and full_s not in sub_links:
                                if find_known_city_in_text(txt_s) or find_known_city_in_text(low_s.replace("-", " ")):
                                    sub_links.append(full_s)
                    for sub_u in sub_links[:18]:
                        tried_reg.add(sub_u)
                        try:
                            r_sub = http_get(sub_u, timeout=12)
                            if r_sub.status_code == 200:
                                r_items.extend(
                                    parse_regional_portal(
                                        BeautifulSoup(r_sub.text, "html.parser"),
                                        r_cat,
                                        reg_domain,
                                        page_url=sub_u,
                                        is_xmas_page=True,
                                        is_detail_page=True,
                                    )
                                )
                            time.sleep(0.15)
                        except Exception:
                            pass

                st_reg["raw_found"] += len(r_items)
                raw_items.extend(r_items)
                print(f"[ok]   regional ({reg_domain} - {r_url}) -> найдено {len(r_items)}")
                if not r_items:
                    t_tag = r_soup.find("title")
                    t_txt = t_tag.get_text(" ", strip=True)[:80] if t_tag else ""
                    jld_cnt = len(r_soup.find_all("script", type="application/ld+json"))
                    date_cnt = len(GERMAN_DATE_RE.findall(r_soup.get_text(" ", strip=True)))
                    print(f"[diag] regional ({reg_domain} - {r_url}) 0 items | title={t_txt!r} | jsonld={jld_cnt} | de_dates={date_cnt}")
                return len(r_items)
            except Exception as exc:
                print(f"[err]  regional ({r_url}) -> {exc}")
                return 0

        for r_cat, r_url, seasonal_only, r_is_xmas in reg_entries:
            if seasonal_only and not is_xmas_season:
                continue
            found_on_portal += try_regional_url(r_cat, r_url, r_is_xmas)
            time.sleep(0.2)

        if found_on_portal == 0:
            for d_cat, d_url, d_is_xmas in discover_regional_portal_urls(reg_domain, seasonal_xmas=is_xmas_season):
                try_regional_url(d_cat, d_url, d_is_xmas)
                time.sleep(0.2)

    # 2. Официальные городские афиши (с автопоиском ссылки календаря на сайте города, если прямой путь изменился)
    st_mun = source_stats.setdefault("municipal", {"ok_urls": 0, "total_urls": 0, "raw_found": 0})
    for m_city, m_plz, m_urls in MUNICIPAL_SOURCES:
        city_found_any = False
        tried_urls = set()

        def try_municipal_url(target_url: str) -> int:
            if target_url in tried_urls:
                return 0
            tried_urls.add(target_url)
            st_mun["total_urls"] += 1
            try:
                resp = http_get(target_url, timeout=15)
                if resp.status_code == 200:
                    st_mun["ok_urls"] += 1
                    domain = urlparse(target_url).netloc.lower().removeprefix("www.")
                    ctype_m = (resp.headers.get("Content-Type") or "").lower()
                    if target_url.lower().endswith(".ics") or "text/calendar" in ctype_m or "BEGIN:VCALENDAR" in resp.text[:400]:
                        m_items = parse_ical_events(resp.text, m_city, m_plz, domain, page_url=target_url)
                        m_soup = None
                    else:
                        m_soup = BeautifulSoup(resp.text, "html.parser")
                        m_items = parse_municipal_calendar(m_soup, m_city, m_plz, domain, page_url=target_url)
                        ics_feed_url = ""
                        for a_ics in m_soup.find_all("a", href=True):
                            h_ics = a_ics["href"].strip()
                            low_ics = h_ics.lower()
                            if (low_ics.endswith(".ics") or "format=ical" in low_ics or "type=ical" in low_ics or "ical.ics" in low_ics) and not re.search(r"(?:event|termin|id=\d{4,})", low_ics):
                                full_ics = urljoin(target_url, h_ics).split("#")[0]
                                if urlparse(full_ics).netloc.endswith(domain) and full_ics not in tried_urls:
                                    ics_feed_url = full_ics
                                    break
                        if ics_feed_url:
                            tried_urls.add(ics_feed_url)
                            try:
                                r_ics = http_get(ics_feed_url, timeout=14)
                                if r_ics.status_code == 200 and "BEGIN:VEVENT" in r_ics.text:
                                    ics_items = parse_ical_events(r_ics.text, m_city, m_plz, domain, page_url=ics_feed_url)
                                    m_items.extend(ics_items)
                                    print(f"[ok]   municipal iCal ({m_city} - {ics_feed_url}) -> найдено {len(ics_items)}")
                            except Exception:
                                pass
                    st_mun["raw_found"] += len(m_items)
                    raw_items.extend(m_items)
                    print(f"[ok]   municipal ({m_city} - {target_url}) -> найдено {len(m_items)}")
                    if not m_items and m_soup is not None:
                        t_tag = m_soup.find("title")
                        t_txt = t_tag.get_text(" ", strip=True)[:80] if t_tag else ""
                        jld_cnt = len(m_soup.find_all("script", type="application/ld+json"))
                        date_cnt = len(GERMAN_DATE_RE.findall(m_soup.get_text(" ", strip=True)))
                        print(f"[diag] municipal ({m_city} - {target_url}) 0 items | title={t_txt!r} | jsonld={jld_cnt} | de_dates={date_cnt}")
                    return len(m_items)
                else:
                    print(f"[skip] municipal ({m_city} - {target_url}) -> HTTP {resp.status_code}")
            except Exception as exc:
                print(f"[err]  municipal ({target_url}) -> {exc}")
            return 0

        for m_url in m_urls:
            if try_municipal_url(m_url) > 0:
                city_found_any = True
            time.sleep(0.2)

        if not city_found_any and m_urls:
            auto_urls = discover_municipal_calendar_urls(m_urls[0])
            for a_url in auto_urls:
                if try_municipal_url(a_url) > 0:
                    break
                time.sleep(0.2)

    # 2b. Источники по Нидерландам (Лимбург / Валкенбюрг, рождественские рынки, все провинции NL)
    st_nl = source_stats.setdefault("nl_sources", {"ok_urls": 0, "total_urls": 0, "raw_found": 0})
    visited_nl_sub_urls = {u for _, _, u, _ in NL_SOURCES}
    for nl_mode, nl_cat, nl_url, nl_fallback_city in NL_SOURCES:
        st_nl["total_urls"] += 1
        use_strict = nl_mode == "nl_market_strict"
        try:
            resp = http_get(nl_url, timeout=18)
            if resp.status_code == 200:
                st_nl["ok_urls"] += 1
                domain = urlparse(nl_url).netloc.lower().removeprefix("www.")
                nl_soup = BeautifulSoup(resp.text, "html.parser")
                nl_items = parse_nl_markets(
                    nl_soup,
                    nl_cat,
                    domain,
                    fallback_city=nl_fallback_city,
                    strict_market_filter=use_strict,
                    page_url=nl_url,
                )
                # Заходим на внутренние страницы событий только для сайтов, где список требует добора подстраниц
                if any(k in domain for k in ("valkenburg", "rommelmarkten", "vlooienmarkten", "animo", "snuffelmarkt", "mikado", "vitalis", "bb-evenementen")):
                    sub_links = []
                    for a_tag in nl_soup.find_all("a", href=True):
                        href_s = a_tag["href"]
                        low_s = href_s.lower()
                        if any(sk in low_s for sk in ("kerst", "grot", "markt", "event", "agenda", "valkenburg", "maastricht", "heerlen", "roermond", "venlo")):
                            full_s = urljoin(nl_url, href_s).split("#")[0]
                            if urlparse(full_s).netloc.endswith(domain) and full_s not in visited_nl_sub_urls and full_s not in sub_links:
                                sub_links.append(full_s)
                    for sub_u in sub_links[:15]:
                        visited_nl_sub_urls.add(sub_u)
                        try:
                            r_sub = http_get(sub_u, timeout=12)
                            if r_sub.status_code == 200:
                                sub_city = nl_fallback_city or find_known_nl_city_in_text(sub_u)
                                nl_items.extend(
                                    parse_nl_markets(
                                        BeautifulSoup(r_sub.text, "html.parser"),
                                        nl_cat,
                                        domain,
                                        fallback_city=sub_city,
                                        page_url=sub_u,
                                    )
                                )
                            time.sleep(0.15)
                        except Exception:
                            pass
                st_nl["raw_found"] += len(nl_items)
                raw_items.extend(nl_items)
                print(f"[ok]   nl_market ({nl_url}) -> найдено {len(nl_items)}")
            else:
                print(f"[skip] nl_market ({nl_url}) -> HTTP {resp.status_code}")
        except Exception as exc:
            print(f"[err]  nl_market ({nl_url}) -> {exc}")
        time.sleep(0.25)

    # 2c. Вручную проверенные события по Нидерландам
    manual_nl_urls = {
        "das-andere-holland.de": "https://www.das-andere-holland.de/weihnachten/weihnachtsmarkte-in-holland",
        "kerstmarkten.net": "https://www.kerstmarkten.net/nederland/",
        "uitzinnig.nl": "https://www.uitzinnig.nl/kerstmarkten.aspx",
        "iamsterdam.com": "https://www.iamsterdam.com/uit/agenda",
        "visitoost.nl": "https://www.visitoost.nl/",
        "anwb.nl": "https://www.anwb.nl/",
        "rodi.nl": "https://www.rodi.nl/",
        "bartsboekje.com": "https://www.bartsboekje.com/",
        "yourlittleblackbook.me": "https://www.yourlittleblackbook.me/",
        "reischeck.nl": "https://www.reischeck.nl/",
    }
    for m_city, m_title, m_venue, m_cat, m_indoor, m_time, m_start, m_end, m_src in MANUAL_NL_EVENTS:
        raw_items.append({
            "title": m_title,
            "city": m_city,
            "country": "NL",
            "plz": "",
            "venue": m_venue,
            "date": date.fromisoformat(m_start),
            "end_date": date.fromisoformat(m_end),
            "time": m_time,
            "indoor": m_indoor,
            "category": m_cat,
            "description": "",
            "source": m_src,
            "url": manual_nl_urls.get(m_src, f"https://{m_src}/"),
            "raw_text": m_title,
        })

    # 2d. Источники по Бельгии и Люксембургу (BE + LU)
    for b_country, b_stat_key, b_sources, b_sub_domains, b_sub_kw in (
        (
            "BE",
            "be_sources",
            BE_SOURCES,
            ("rommelmarkten.be", "rommelmarkt.be", "brocantes.be", "quefaire.be"),
            ("rommelmarkt", "brocantes/", "marches-de-noel", "marches-artisanaux", "kerstmarkt", "antwerpen", "gent", "brugge", "brussel"),
        ),
        (
            "LU",
            "lu_sources",
            LU_SOURCES,
            ("vdl.lu", "agenda.esch.lu"),
            ("marche", "markt", "brocante", "noel", "winterlights", "floh", "chrescht"),
        ),
    ):
        st_b = source_stats.setdefault(b_stat_key, {"ok_urls": 0, "total_urls": 0, "raw_found": 0})
        visited_b_sub = {u for _, _, u, _ in b_sources}
        find_b_city = find_known_be_city_in_text if b_country == "BE" else find_known_lu_city_in_text
        for b_mode, b_cat, b_url, b_fallback_city in b_sources:
            st_b["total_urls"] += 1
            use_strict_b = b_mode.endswith("_strict")
            try:
                resp = http_get(b_url, timeout=18)
                if resp.status_code == 200:
                    st_b["ok_urls"] += 1
                    domain = urlparse(b_url).netloc.lower().removeprefix("www.")
                    b_soup = BeautifulSoup(resp.text, "html.parser")
                    b_items = parse_nl_markets(
                        b_soup,
                        b_cat,
                        domain,
                        fallback_city=b_fallback_city,
                        strict_market_filter=use_strict_b,
                        page_url=b_url,
                        country=b_country,
                    )
                    if any(sd in domain for sd in b_sub_domains):
                        sub_links_b = []
                        for a_tag in b_soup.find_all("a", href=True):
                            href_s = a_tag["href"]
                            low_s = href_s.lower()
                            if any(sk in low_s for sk in b_sub_kw) and not low_s.endswith(".shtml") and "privacyverklaring" not in low_s and "email-protection" not in low_s:
                                full_s = urljoin(b_url, href_s).split("#")[0]
                                if urlparse(full_s).netloc.endswith(domain) and full_s not in visited_b_sub and full_s not in sub_links_b:
                                    sub_links_b.append(full_s)
                        for sub_u in sub_links_b[:8]:
                            visited_b_sub.add(sub_u)
                            try:
                                r_sub = http_get(sub_u, timeout=12)
                                if r_sub.status_code == 200:
                                    sub_city = b_fallback_city or find_b_city(sub_u)
                                    b_items.extend(
                                        parse_nl_markets(
                                            BeautifulSoup(r_sub.text, "html.parser"),
                                            b_cat,
                                            domain,
                                            fallback_city=sub_city,
                                            strict_market_filter=use_strict_b,
                                            page_url=sub_u,
                                            country=b_country,
                                        )
                                    )
                                time.sleep(0.15)
                            except Exception:
                                pass
                    st_b["raw_found"] += len(b_items)
                    raw_items.extend(b_items)
                    print(f"[ok]   {b_country.lower()}_market ({b_url}) -> найдено {len(b_items)}")
                else:
                    print(f"[skip] {b_country.lower()}_market ({b_url}) -> HTTP {resp.status_code}")
            except Exception as exc:
                print(f"[err]  {b_country.lower()}_market ({b_url}) -> {exc}")
            time.sleep(0.25)

    # 2e. Проверенные сезонные ярмарки по Бельгии и Люксембургу
    for m_cc, m_city, m_title, m_venue, m_cat, m_indoor, m_time, m_start, m_end, m_src, m_url in MANUAL_BE_LU_EVENTS:
        raw_items.append({
            "title": m_title,
            "city": m_city,
            "country": m_cc,
            "plz": "",
            "venue": m_venue,
            "date": date.fromisoformat(m_start),
            "end_date": date.fromisoformat(m_end),
            "time": m_time,
            "indoor": m_indoor,
            "category": m_cat,
            "description": "",
            "source": m_src,
            "url": m_url,
            "raw_text": m_title,
        })

    # 2f. Постоянные знаковые еженедельные рынки и барахолки Бельгии и Люксембурга (ближайшие 4 недели)
    BE_LU_WEEKLY_MARKETS = [
        # (country, city, title, venue, category, weekday_0mon, time, source, url)
        ("LU", "Luxembourg", "Stater Maart (Marché hebdomadaire)", "Place Guillaume II (Knuedler), Luxembourg", "farmers", 2, "07:30 – 14:00", "vdl.lu", "https://www.vdl.lu/fr/visiter/loisirs-et-divertissement/fetes-foires-et-marches/marches-de-la-ville"),
        ("LU", "Luxembourg", "Stater Maart (Marché hebdomadaire)", "Place Guillaume II (Knuedler), Luxembourg", "farmers", 5, "07:30 – 14:00", "vdl.lu", "https://www.vdl.lu/fr/visiter/loisirs-et-divertissement/fetes-foires-et-marches/marches-de-la-ville"),
        ("LU", "Luxembourg", "Floumaart — Brocante Place d'Armes", "Place d'Armes, Luxembourg", "flohmarkt", 5, "08:00 – 18:00", "vdl.lu", "https://www.vdl.lu/fr/visiter/loisirs-et-divertissement/fetes-foires-et-marches/marches-de-la-ville"),
        ("LU", "Esch-sur-Alzette", "Marché hebdomadaire d'Esch-sur-Alzette", "Place de l'Hôtel de Ville, Esch-sur-Alzette", "farmers", 1, "07:30 – 13:00", "esch.lu", "https://agenda.esch.lu/"),
        ("LU", "Esch-sur-Alzette", "Marché hebdomadaire d'Esch-sur-Alzette", "Place de l'Hôtel de Ville, Esch-sur-Alzette", "farmers", 4, "07:30 – 13:00", "esch.lu", "https://agenda.esch.lu/"),
        ("LU", "Dudelange", "Marché hebdomadaire de Dudelange", "Place de l'Hôtel de Ville, Dudelange", "farmers", 3, "08:00 – 12:30", "dudelange.lu", "https://www.dudelange.lu/"),
        ("LU", "Ettelbruck", "Marché hebdomadaire d'Ettelbruck", "Place de la Libération, Ettelbruck", "farmers", 4, "07:30 – 12:30", "ettelbruck.lu", "https://ettelbruck.lu/"),
        ("LU", "Diekirch", "Marché hebdomadaire de Diekirch", "Place Guillaume, Diekirch", "farmers", 1, "07:30 – 12:30", "diekirch.lu", "https://www.diekirch.lu/"),
        ("BE", "Brussel", "Vlooienmarkt Vossenplein / Jeu de Balle", "Place du Jeu de Balle, Brussel", "flohmarkt", 5, "06:00 – 15:00", "bruxelles.be", "https://www.bruxelles.be/"),
        ("BE", "Brussel", "Vlooienmarkt Vossenplein / Jeu de Balle", "Place du Jeu de Balle, Brussel", "flohmarkt", 6, "06:00 – 15:00", "bruxelles.be", "https://www.bruxelles.be/"),
        ("BE", "Tongeren", "Antiek- en Brocantemarkt Tongeren", "Leopoldwal & Veemarkt, Tongeren", "flohmarkt", 6, "07:00 – 13:00", "tongeren.be", "https://www.tongeren.be/"),
        ("BE", "Liège", "Marché de la Batte", "Quai de la Batte, Liège", "farmers", 6, "08:00 – 14:30", "liege.be", "https://www.liege.be/"),
        ("BE", "Antwerpen", "Vogelenmarkt Antwerpen", "Theaterplein, Antwerpen", "farmers", 6, "08:00 – 13:00", "antwerpen.be", "https://www.antwerpen.be/"),
    ]
    for w_cc, w_city, w_title, w_venue, w_cat, w_dow, w_time, w_src, w_url in BE_LU_WEEKLY_MARKETS:
        for offset in range(28):
            d_cand = today + timedelta(days=offset)
            if d_cand.weekday() == w_dow:
                raw_items.append({
                    "title": w_title,
                    "city": w_city,
                    "country": w_cc,
                    "plz": "",
                    "venue": w_venue,
                    "date": d_cand,
                    "end_date": d_cand,
                    "time": w_time,
                    "indoor": False,
                    "category": w_cat,
                    "weekly": True,
                    "description": "",
                    "source": w_src,
                    "url": w_url,
                    "raw_text": w_title,
                })

    # 2g. Регулярные еженедельные рынки из OpenStreetMap (Overpass API с недельным кэшем)
    try:
        osm_items, osm_stat = fetch_overpass_weekly_markets(today, days_ahead=28)
        source_stats["osm_overpass"] = osm_stat
        raw_items.extend(osm_items)
    except Exception as exc:
        print(f"[err]  osm_overpass -> {exc}")

    # 3. Вся Германия — все 94 действующие 2-значные PLZ-зоны (многопоточный сбор с мягким троттлингом)
    stats_lock = threading.Lock()

    # Предварительная проверка доп. разделов (детские, фермерские, ремесленники) на зонах 48 / 40,
    # чтобы не гонять вхолостую десятки запросов, если путь на сайте изменился
    EXTRA_CATEGORY_SPECS = [
        ("mft", "kids", [
            lambda p, z: f"https://meine-flohmarkt-termine.de/veranstaltungsarten/kinderflohmarkt/plz-gebiet/{z}" if p == 1 else f"https://meine-flohmarkt-termine.de/veranstaltungsarten/kinderflohmarkt/plz-gebiet/{z}?page={p}",
            lambda p, z: f"https://meine-flohmarkt-termine.de/veranstaltungsarten/kinderbasar/plz-gebiet/{z}" if p == 1 else f"https://meine-flohmarkt-termine.de/veranstaltungsarten/kinderbasar/plz-gebiet/{z}?page={p}",
        ]),
        ("mft", "farmers", [
            lambda p, z: f"https://meine-flohmarkt-termine.de/veranstaltungsarten/bauernmarkt/plz-gebiet/{z}" if p == 1 else f"https://meine-flohmarkt-termine.de/veranstaltungsarten/bauernmarkt/plz-gebiet/{z}?page={p}",
            lambda p, z: f"https://meine-flohmarkt-termine.de/veranstaltungsarten/wochenmarkt/plz-gebiet/{z}" if p == 1 else f"https://meine-flohmarkt-termine.de/veranstaltungsarten/wochenmarkt/plz-gebiet/{z}?page={p}",
        ]),
        ("mft", "craft", [
            lambda p, z: f"https://meine-flohmarkt-termine.de/veranstaltungsarten/kunsthandwerkermarkt/plz-gebiet/{z}" if p == 1 else f"https://meine-flohmarkt-termine.de/veranstaltungsarten/kunsthandwerkermarkt/plz-gebiet/{z}?page={p}",
            lambda p, z: f"https://meine-flohmarkt-termine.de/veranstaltungsarten/kreativmarkt/plz-gebiet/{z}" if p == 1 else f"https://meine-flohmarkt-termine.de/veranstaltungsarten/kreativmarkt/plz-gebiet/{z}?page={p}",
        ]),
        ("marktcom", "kids", [
            lambda p, z: f"https://www.marktcom.de/kinderflohmaerkte/plz?q%5Bevent_plz_start%5D={z}" if p == 1 else f"https://www.marktcom.de/kinderflohmaerkte/plz?page={p}&q%5Bevent_plz_start%5D={z}",
        ]),
        ("marktcom", "craft", [
            lambda p, z: f"https://www.marktcom.de/kunsthandwerkermaerkte/plz?q%5Bevent_plz_start%5D={z}" if p == 1 else f"https://www.marktcom.de/kunsthandwerkermaerkte/plz?page={p}&q%5Bevent_plz_start%5D={z}",
        ]),
    ]
    active_extra_feeds = []
    seen_probe_sigs: dict[tuple[str, str], set[str]] = {}
    for src_t, cat_name, builders in EXTRA_CATEGORY_SPECS:
        for bld in builders:
            probe_ok = False
            probe_urls_sig = set()
            for probe_z in ("48", "40"):
                p_items, ok_p = fetch_source(src_t, cat_name, bld(1, probe_z))
                if ok_p and len(p_items) > 0:
                    probe_urls_sig = {it.get("url") or f"{it.get('city')}|{it.get('date')}|{it.get('title')}" for it in p_items}
                    prev_sig = seen_probe_sigs.setdefault((src_t, cat_name), set())
                    if prev_sig and probe_urls_sig.issubset(prev_sig):
                        print(f"[probe] Пропуск дубля раздела {src_t}/{cat_name}")
                        break
                    prev_sig.update(probe_urls_sig)
                    raw_items.extend(p_items)
                    st_p = source_stats.setdefault(src_t, {"ok_urls": 0, "total_urls": 0, "raw_found": 0})
                    st_p["total_urls"] += 1
                    st_p["ok_urls"] += 1
                    st_p["raw_found"] += len(p_items)
                    probe_ok = True
                    break
                time.sleep(0.15)
            if probe_ok:
                active_extra_feeds.append((src_t, cat_name, bld))
                print(f"[probe] Подключён раздел {src_t}/{cat_name}")

    def scrape_de_plz2_zone(plz2: str) -> list[dict]:
        zone_items = []
        local_stats = {}
        is_nrw = plz2 in NRW_PLZ_SET
        is_major = plz2 in MAJOR_DE_PLZ_SET
        if plz2 in ("48", "59"):
            pages_limit = 6
            xmas_pages = 2
        elif is_nrw or is_major:
            pages_limit = 3
            xmas_pages = 2
        else:
            pages_limit = 2
            xmas_pages = 1

        u_krencky = f"https://krencky24.de/troedelmarkt-flohmarkt_plzgebiet_{plz2}.html"
        fetched_k, ok_k = fetch_source("krencky", "flohmarkt", u_krencky)
        zone_items.extend(fetched_k)
        st_k = local_stats.setdefault("krencky", {"ok_urls": 0, "total_urls": 0, "raw_found": 0})
        st_k["total_urls"] += 1
        if ok_k:
            st_k["ok_urls"] += 1
        st_k["raw_found"] += len(fetched_k)
        time.sleep(0.12)

        zone_items.extend(
            scrape_paginated_plz(
                "marktcom",
                "flohmarkt",
                lambda p, z=plz2: (
                    f"https://www.marktcom.de/termine/plz?q%5Bevent_plz_start%5D={z}"
                    if p == 1
                    else f"https://www.marktcom.de/termine/plz?page={p}&q%5Bevent_plz_start%5D={z}"
                ),
                max_pages=pages_limit,
                max_date=max_date,
                source_stats=local_stats,
            )
        )

        zone_items.extend(
            scrape_paginated_plz(
                "mft",
                "flohmarkt",
                lambda p, z=plz2: (
                    f"https://meine-flohmarkt-termine.de/de/plz-gebiet/{z}"
                    if p == 1
                    else f"https://meine-flohmarkt-termine.de/de/plz-gebiet/{z}?page={p}"
                ),
                max_pages=pages_limit,
                max_date=max_date,
                source_stats=local_stats,
            )
        )

        if today.month in (10, 11, 12, 1):
            zone_items.extend(
                scrape_paginated_plz(
                    "mft",
                    "christmas",
                    lambda p, z=plz2: (
                        f"https://meine-flohmarkt-termine.de/veranstaltungsarten/weihnachtsmarkt/plz-gebiet/{z}"
                        if p == 1
                        else f"https://meine-flohmarkt-termine.de/veranstaltungsarten/weihnachtsmarkt/plz-gebiet/{z}?page={p}"
                    ),
                    max_pages=xmas_pages,
                    max_date=max_date,
                    source_stats=local_stats,
                )
            )

        for ex_src, ex_cat, ex_bld in active_extra_feeds:
            ex_pages = 2 if plz2 in ("48", "59") else 1
            zone_items.extend(
                scrape_paginated_plz(
                    ex_src,
                    ex_cat,
                    lambda p, z=plz2, b=ex_bld: b(p, z),
                    max_pages=ex_pages,
                    max_date=max_date,
                    source_stats=local_stats,
                )
            )

        with stats_lock:
            for k_src, v_st in local_stats.items():
                dst = source_stats.setdefault(k_src, {"ok_urls": 0, "total_urls": 0, "raw_found": 0})
                dst["ok_urls"] += v_st["ok_urls"]
                dst["total_urls"] += v_st["total_urls"]
                dst["raw_found"] += v_st["raw_found"]
        return zone_items

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(scrape_de_plz2_zone, z) for z in ALL_DE_PLZ_PREFIXES]
        for fut in as_completed(futures):
            try:
                raw_items.extend(fut.result())
            except Exception as exc:
                print(f"[err]  DE PLZ worker -> {exc}")

    # 4. Прицельный добор по 3-значным зонам вокруг Зендена, Мюнстера, Дюльмена, Косфельда, Людингхаузена и Хальтерна
    for plz3 in LOCAL_PLZ3_PREFIXES:
        if today.month in (10, 11, 12, 1):
            raw_items.extend(
                scrape_paginated_plz(
                    "mft",
                    "christmas",
                    lambda p, z=plz3: (
                        f"https://meine-flohmarkt-termine.de/veranstaltungsarten/weihnachtsmarkt/plz-gebiet/{z}"
                        if p == 1
                        else f"https://meine-flohmarkt-termine.de/veranstaltungsarten/weihnachtsmarkt/plz-gebiet/{z}?page={p}"
                    ),
                    max_pages=2,
                    max_date=max_date,
                    source_stats=source_stats,
                )
            )
        raw_items.extend(
            scrape_paginated_plz(
                "marktcom",
                "flohmarkt",
                lambda p, z=plz3: (
                    f"https://www.marktcom.de/termine/plz?q%5Bevent_plz_start%5D={z}"
                    if p == 1
                    else f"https://www.marktcom.de/termine/plz?page={p}&q%5Bevent_plz_start%5D={z}"
                ),
                max_pages=3,
                max_date=max_date,
                source_stats=source_stats,
            )
        )

    discovered_info = discover_new_market_sites(today)

    # 4c. Подтягиваем события со свежих кандидатов из discovered_sources.json (до 6 сайтов, исключая уже встроенные)
    st_disc = source_stats.setdefault("discovered_sites", {"ok_urls": 0, "total_urls": 0, "raw_found": 0})
    for cand in discovered_info.get("candidates", [])[:6]:
        c_url = cand.get("url", "")
        c_dom = urlparse(c_url).netloc.lower().removeprefix("www.") if c_url else ""
        if not c_url or any(c_dom == kd or c_dom.endswith("." + kd) for kd in KNOWN_DOMAINS):
            continue
        c_country = (cand.get("country") or "DE").upper()
        st_disc["total_urls"] += 1
        try:
            r_c = http_get(c_url, timeout=12)
            if r_c.status_code == 200:
                st_disc["ok_urls"] += 1
                c_soup = BeautifulSoup(r_c.text, "html.parser")
                if c_country in ("NL", "BE", "LU"):
                    c_items = parse_nl_markets(c_soup, "flohmarkt", c_dom, fallback_city="", strict_market_filter=True, page_url=c_url, country=c_country)
                else:
                    c_items = parse_mft(c_soup, "flohmarkt", source_domain=c_dom, base_url=c_url)
                st_disc["raw_found"] += len(c_items)
                raw_items.extend(c_items)
                print(f"[ok]   discovered ({c_dom}) -> найдено {len(c_items)}")
            time.sleep(0.2)
        except Exception:
            pass

    geocoder = Geocoder(max_city_calls=180, max_street_calls=30)

    ru_texts_to_translate = []
    for it in raw_items:
        if it.get("lang_origin") == "ru":
            if it.get("title"):
                ru_texts_to_translate.append(it["title"])
            if it.get("description"):
                ru_texts_to_translate.append(it["description"])

    if ru_texts_to_translate:
        if translate_batch(ru_texts_to_translate, "ru", "uk", geocoder.cache):
            geocoder.dirty = True
        if translate_batch(ru_texts_to_translate, "ru", "de", geocoder.cache):
            geocoder.dirty = True
        if translate_batch(ru_texts_to_translate, "ru", "nl", geocoder.cache):
            geocoder.dirty = True

    tr_store = geocoder.cache.get("__tr__", {})

    normalized = []
    seen_keys = set()
    spot_counts = {}
    recurring_coords_cache = {}

    for item in raw_items:
        ev_date = item["date"]
        ev_end = item.get("end_date") or ev_date
        if ev_end < today or ev_date > max_date:
            continue

        country = (item.get("country") or "DE").upper()
        plz = item.get("plz", "")
        if country == "DE" and plz and not is_nrw_plz(plz):
            continue

        full_text = f"{item['title']} {item['venue']} {item.get('raw_text', '')}"
        if is_spam(full_text, title=item["title"]):
            continue

        city = item["city"].strip()
        if not city:
            continue
        if not item.get("title") or HARD_DROP_TITLE_RE.fullmatch(item["title"].strip()):
            continue
        if not item.get("time"):
            item["time"] = parse_time(f"{item.get('title', '')} {item.get('raw_text', '')}")

        # Приводим районы Берлина (например, 10827 Schöneberg) к Berlin
        if country == "DE" and city.lower() in BERLIN_DISTRICTS and (not plz or plz[:2] in ("10", "12", "13", "14")):
            if city.lower() not in (item.get("venue") or "").lower():
                item["venue"] = f"{city}, {item.get('venue', '')}".strip(", ")
            city = "Berlin"
        # Отсекаем ошибочно распарсенные рождественские/адвент-ярмарки с датой старта в феврале–августе
        if (
            item["category"] == "christmas"
            and 2 <= ev_date.month <= 8
            and any(w in item["title"].lower() for w in ("weihnacht", "advent", "nikolaus", "christkind", "kerst"))
        ):
            continue

        if country == "DE":
            c_low = city.lower()
            if c_low in DE_FOREIGN_CITIES or normalize_de_ascii(c_low) in DE_FOREIGN_CITIES or DE_FOREIGN_TITLE_RE.search(item["title"]):
                continue

        norm_title = re.sub(r"\W+", "", item["title"].lower())[:26]
        dedup_key = (country, city.lower(), ev_date.isoformat(), norm_title)
        if dedup_key in seen_keys:
            continue

        # Единая геопривязка для повторяющихся событий: один геокод и одно смещение на связку «страна + город + название + место»
        norm_venue = re.sub(r"\W+", "", (item.get("venue") or "").lower())[:26]
        loc_cache_key = (country, city.lower(), norm_title, norm_venue)
        if loc_cache_key in recurring_coords_cache:
            lat, lng = recurring_coords_cache[loc_cache_key]
        else:
            coords = item.get("preset_coords") or geocoder.lookup(city, plz, item.get("venue", ""), country=country, title=item.get("title", ""))
            if not coords:
                continue
            base_lat, base_lng = coords
            if item.get("preset_coords"):
                lat, lng = round(base_lat, 5), round(base_lng, 5)
            else:
                spot_key = (round(base_lat, 3), round(base_lng, 3))
                idx = spot_counts.get(spot_key, 0)
                spot_counts[spot_key] = idx + 1
                lat, lng = apply_small_jitter(base_lat, base_lng, item["title"] + (item.get("venue") or ""), idx)
            recurring_coords_cache[loc_cache_key] = (lat, lng)

        seen_keys.add(dedup_key)

        dk, is_free, org_name = build_event_desc_meta(
            item["category"], item["indoor"], item.get("raw_text", ""), item["title"]
        )

        ev_obj = {
            "id": make_event_id(city, ev_date.isoformat(), item["title"], country=country),
            "country": country,
            "title": item["title"],
            "category": item["category"],
            "city": city,
            "venue": item["venue"],
            "date": ev_date.isoformat(),
            "time": item["time"],
            "indoor": item["indoor"],
            "lat": lat,
            "lng": lng,
            "dk": dk,
            "source": item.get("source", ""),
        }
        if item["category"] == "farmers" and is_weekly_farmers_market(item["title"], item.get("raw_text", "")):
            ev_obj["weekly"] = True
        if is_free:
            ev_obj["free"] = True
        if org_name:
            ev_obj["org"] = org_name
        if item.get("url") and not _is_bare_aggregator_url(item["url"]):
            # без схемы: экономит размер events.json; клиент добавляет https://
            ev_obj["u"] = re.sub(r"^https?://", "", item["url"])[:200]
        if item.get("description"):
            ev_obj["description"] = item["description"]
        if ev_end != ev_date:
            ev_obj["endDate"] = ev_end.isoformat()

        origin = item.get("lang_origin", "de")
        if origin == "ru":
            ev_obj["title_ru"] = item["title"]
            t_ua = get_cached_tr(tr_store, "ru", "uk", item["title"])
            t_de = get_cached_tr(tr_store, "ru", "de", item["title"])
            t_nl = get_cached_tr(tr_store, "ru", "nl", item["title"])
            if t_ua:
                ev_obj["title_ua"] = t_ua
            if t_de:
                ev_obj["title_de"] = t_de
            if t_nl:
                ev_obj["title_nl"] = t_nl
            if item["description"]:
                ev_obj["description_ru"] = item["description"]
                d_ua = get_cached_tr(tr_store, "ru", "uk", item["description"])
                d_de = get_cached_tr(tr_store, "ru", "de", item["description"])
                d_nl = get_cached_tr(tr_store, "ru", "nl", item["description"])
                if d_ua:
                    ev_obj["description_ua"] = d_ua
                if d_de:
                    ev_obj["description_de"] = d_de
                if d_nl:
                    ev_obj["description_nl"] = d_nl

        normalized.append(ev_obj)

    normalized = deduplicate_and_merge_events(normalized)
    normalized = align_group_coordinates(normalized)
    normalized = merge_city_christmas_markets(normalized)

    if geocoder.dirty:
        save_geo_cache(geocoder.cache)

    existing = load_existing_events()
    existing_future = []
    for ev in existing:
        try:
            d = date.fromisoformat(ev.get("endDate") or ev.get("date", ""))
        except ValueError:
            continue
        if d >= today:
            existing_future.append(ev)

    new_xmas_count = sum(1 for ev in normalized if ev.get("category") == "christmas")
    if new_xmas_count < 5:
        existing_xmas = [ev for ev in existing_future if ev.get("category") == "christmas"]
        if existing_xmas:
            by_id_tmp = {ev["id"]: ev for ev in normalized}
            for ev in existing_xmas:
                by_id_tmp.setdefault(ev["id"], ev)
            normalized = list(by_id_tmp.values())

    print(f"Итого новых актуальных событий с сайтов: {len(normalized)}")

    # Сохраняем актуальные чистые будущие события по NL/BE/LU из предыдущей базы только при сбое свежего парсинга
    for fb_cc, fb_cfg in COUNTRY_CONFIG.items():
        if fb_cc == "DE":
            continue
        fb_min = fb_cfg.get("min_fallback", 5)
        new_cc_count = sum(1 for ev in normalized if (ev.get("country") or "DE").upper() == fb_cc)
        if new_cc_count < fb_min and existing_future:
            existing_cc = [
                ev for ev in existing_future
                if (ev.get("country") or "DE").upper() == fb_cc
                and not is_spam(f"{ev.get('title', '')} {ev.get('venue', '')}")
                and not is_bad_nl_title(ev.get("title", ""))
            ]
            if existing_cc:
                by_id_cc = {ev["id"]: ev for ev in normalized}
                for ev in existing_cc:
                    by_id_cc.setdefault(ev["id"], ev)
                normalized = list(by_id_cc.values())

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
        "region": "Germany, Netherlands, Belgium & Luxembourg",
        "source_health": source_stats,
        "discovered_candidates_count": len(discovered_info.get("candidates", [])),
        "events": final_events,
    }

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))

    print(f"=== Готово! В {OUTPUT_FILE} записано событий: {len(final_events)} ===")


if __name__ == "__main__":
    main()
