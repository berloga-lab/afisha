#!/usr/bin/env python3
"""
Автоматический сборщик барахолок, ярмарок и рождественских рынков
для приложения MarktRadar (berloga-lab/afisha).
"""

import hashlib
import json
import math
import os
import re
import time
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, unquote, urlparse
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

TZ = ZoneInfo("Europe/Berlin")
OUTPUT_FILE = "events.json"
GEO_CACHE_FILE = "geo_cache.json"
DISCOVERED_SOURCES_FILE = "discovered_sources.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "de-DE,de;q=0.9,ru;q=0.8,en;q=0.7",
}

MONTHS_RU = [
    "", "янв", "фев", "мар", "апр", "май", "июн",
    "июл", "авг", "сен", "окт", "ноя", "дек",
]
WEEKDAYS_RU = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]

SOURCES = [
    ("brauns", "flohmarkt", "https://www.braunsmaerkte.de/termine"),
    ("brauns", "flohmarkt", "https://www.braunsmaerkte.de/"),
    ("betep", "christmas", "https://betep.de/rozhdestvenskie-yarmarki/"),
    ("krencky", "flohmarkt", "https://krencky24.de/troedelmarkt-flohmarkt_plzgebiet_48.html"),
    ("krencky", "flohmarkt", "https://krencky24.de/troedelmarkt-flohmarkt_plzgebiet_59.html"),
    ("krencky", "flohmarkt", "https://krencky24.de/troedelmarkt-flohmarkt_plzgebiet_44.html"),
    ("krencky", "flohmarkt", "https://krencky24.de/troedelmarkt-flohmarkt_plzgebiet_45.html"),
    ("krencky", "flohmarkt", "https://krencky24.de/troedelmarkt-flohmarkt_plzgebiet_46.html"),
    ("marktcom", "flohmarkt", "https://www.marktcom.de/termine/plz?q%5Bevent_plz_start%5D=48"),
    ("marktcom", "flohmarkt", "https://www.marktcom.de/termine/plz?page=2&q%5Bevent_plz_start%5D=48"),
    ("marktcom", "flohmarkt", "https://www.marktcom.de/termine/plz?q%5Bevent_plz_start%5D=59"),
    ("marktcom", "flohmarkt", "https://www.marktcom.de/termine/plz?page=2&q%5Bevent_plz_start%5D=59"),
    ("marktcom", "flohmarkt", "https://www.marktcom.de/termine/plz?q%5Bevent_plz_start%5D=44"),
    ("marktcom", "flohmarkt", "https://www.marktcom.de/termine/plz?page=2&q%5Bevent_plz_start%5D=44"),
    ("marktcom", "flohmarkt", "https://www.marktcom.de/termine/plz?q%5Bevent_plz_start%5D=45"),
    ("marktcom", "flohmarkt", "https://www.marktcom.de/termine/plz?page=2&q%5Bevent_plz_start%5D=45"),
    ("marktcom", "flohmarkt", "https://www.marktcom.de/termine/plz?q%5Bevent_plz_start%5D=46"),
    ("mft", "flohmarkt", "https://meine-flohmarkt-termine.de/de/plz-gebiet/48"),
    ("mft", "flohmarkt", "https://meine-flohmarkt-termine.de/de/plz-gebiet/48?page=2"),
    ("mft", "flohmarkt", "https://meine-flohmarkt-termine.de/de/plz-gebiet/48?page=3"),
    ("mft", "flohmarkt", "https://meine-flohmarkt-termine.de/de/plz-gebiet/59"),
    ("mft", "flohmarkt", "https://meine-flohmarkt-termine.de/de/plz-gebiet/59?page=2"),
    ("mft", "flohmarkt", "https://meine-flohmarkt-termine.de/de/plz-gebiet/59?page=3"),
    ("mft", "flohmarkt", "https://meine-flohmarkt-termine.de/de/plz-gebiet/44"),
    ("mft", "flohmarkt", "https://meine-flohmarkt-termine.de/de/plz-gebiet/44?page=2"),
    ("mft", "flohmarkt", "https://meine-flohmarkt-termine.de/de/plz-gebiet/45"),
    ("mft", "flohmarkt", "https://meine-flohmarkt-termine.de/de/plz-gebiet/45?page=2"),
    ("mft", "flohmarkt", "https://meine-flohmarkt-termine.de/de/plz-gebiet/46"),
    ("mft", "christmas", "https://meine-flohmarkt-termine.de/veranstaltungsarten/weihnachtsmarkt/plz-gebiet/48"),
    ("mft", "christmas", "https://meine-flohmarkt-termine.de/veranstaltungsarten/weihnachtsmarkt/plz-gebiet/59"),
    ("mft", "christmas", "https://meine-flohmarkt-termine.de/veranstaltungsarten/weihnachtsmarkt/plz-gebiet/44"),
    ("mft", "christmas", "https://meine-flohmarkt-termine.de/veranstaltungsarten/weihnachtsmarkt/plz-gebiet/45"),
]

KNOWN_DOMAINS = {
    "braunsmaerkte.de", "betep.de", "krencky24.de", "marktcom.de",
    "meine-flohmarkt-termine.de", "facebook.com", "instagram.com",
    "youtube.com", "wikipedia.org", "amazon.de", "ebay.de", "kleinanzeigen.de",
    "google.com", "google.de", "bing.com", "duckduckgo.com", "pinterest.de",
}

DISCOVERY_QUERIES = [
    "Flohmarkt Trödelmarkt Termine 48308 Senden Münsterland",
    "Trödelmarkt Termine NRW 48 59 aktuell",
    "Weihnachtsmarkt Termine Münsterland NRW",
    "Flohmarkt Veranstalter NRW Termine",
]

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
    "aachen": (50.7753, 6.0839),
    "mönchengladbach": (51.1805, 6.4428),
    "krefeld": (51.3388, 6.5853),
    "neuss": (51.2042, 6.6879),
    "solingen": (51.1652, 7.0671),
    "remscheid": (51.1787, 7.1897),
    "leverkusen": (51.0459, 7.0192),
    "bergisch gladbach": (50.9916, 7.1368),
    "siegen": (50.8838, 8.0209),
    "hattingen": (51.3992, 7.1856),
    "monschau": (50.5553, 6.2414),
    "osnabrück": (52.2799, 8.0472),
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
}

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
    "wetterunabhängig", "крытой", "в залах", "павильон",
)

CHRISTMAS_KEYWORDS = (
    "weihnacht", "advent", "nikolaus", "christkind", "glühwein", "winterdorf",
    "рождествен", "новогодн",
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
    "nachtflohmarkt", "hallenflohmarkt", "schallplatten", "spielzeug", "modellbahn",
    "filmbörse", "comic", "retro games", "kleiderwirbel", "mädchen klamotte",
)

NON_STREET_WORDS = {
    "verkaufsplatz", "parkplatz", "ausstellungsplatz", "standplatz",
    "flohmarktplatz", "veranstaltungsplatz", "rundweg", "fußweg",
    "radweg", "schleichweg", "ausweg", "umweg",
}

MARKET_TITLE_WORDS = (
    "markt", "floh", "trödel", "basar", "börse", "messe", "fest",
    "kirmes", "advent", "weihnacht", "nikolaus", "klamotte", "antik",
    "vinyl", "bücher", "kleider", "kinder", "design", "gipfel",
    "preußenstadion", "stadion", "ярмар", "рынок", "барахол",
)

GERMAN_DATE_RE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(20\d{2})\b")
DATE_RANGE_SHORT_RE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\s*[–—-]\s*(\d{1,2})\.(\d{1,2})(?:\.(20\d{2}))?\b")
TIME_RE = re.compile(r"\b(\d{1,2}[:.]\d{2})\s*(?:[-–—]|bis|до)\s*(\d{1,2}[:.]\d{2})\b", re.I)
TIME_UHR_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*Uhr\s*(?:[-–—]|bis)\s*(\d{1,2})(?::(\d{2}))?\s*Uhr\b", re.I)
PLZ_CITY_RE = re.compile(r"\b(\d{5})\s+([A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-/() ]{1,42})")

STREET_RE = re.compile(
    r"\b((?:(?:[Aa]n\s+der|[Aa]m|[Aa]uf\s+der|[Aa]uf\s+dem|[Ii]m|[Ii]n\s+der|[Uu]nter\s+den|[Vv]or\s+dem|[Zz]u\s+den|[Zz]um|[Zz]ur)\s+)?"
    r"(?:[A-ZÄÖÜ][a-zäöüß\-]+\s+)?"
    r"[A-ZÄÖÜ][a-zäöüß\-]*(?:[Ss]traße|[Ss]trasse|[Ss]tr\.|[Ww]eg|[Pp]latz|[Aa]llee|[Rr]ing|[Dd]amm|[Cc]haussee|[Gg]asse|[Uu]fer|[Bb]rücke|[Bb]ruecke|[Zz]iegelei)"
    r"(?:\s*\d+[a-zA-Z]?)?)"
)

LANDMARK_RE = re.compile(
    r"\b(Aegidiimarkt|Prinzipalmarkt|Überwasserkirche|Lambertikirchplatz|Mühlenhof|Alter\s+Markt|"
    r"Domplatz|Roncalliplatz|Heumarkt|Neumarkt|Rudolfplatz|Hansaplatz|CentrO|Preußenstadion|"
    r"Stadthalle\s+[A-ZÄÖÜ][a-zäöüß\-]+|Westfalenhalle[n]?|Vestlandhalle|Zentralhallen|"
    r"Halle\s+Münsterland|Schloss\s+[A-ZÄÖÜ][a-zäöüß\-]+|Burg\s+[A-ZÄÖÜ][a-zäöüß\-]+|"
    r"Möbel\s+Roller|POCO|IKEA|Edeka\s+Center|Kaufland|Marktkauf)\b",
    re.I,
)

BAD_TITLE_RE = re.compile(r"^\[?\s*(?:alle\s+)?(?:mehr|details|info|karte|подробности)\s*\]?$", re.I)
JUNK_BETEP_RE = re.compile(
    r"\(?\s*сайт организатора[^)]*\)?|\(?\s*откроется в новой вкладке\s*\)?",
    re.I,
)

GERMAN_MONTHS = {
    "januar": 1, "februar": 2, "märz": 3, "maerz": 3, "april": 4,
    "mai": 5, "juni": 6, "juli": 7, "august": 8,
    "september": 9, "oktober": 10, "november": 11, "dezember": 12,
}
GERMAN_NAMED_DATE_RE = re.compile(
    r"\b(\d{1,2})\.?\s+(Januar|Februar|März|Maerz|April|Mai|Juni|Juli|August|September|Oktober|November|Dezember)\s+(20\d{2})\b",
    re.I,
)
GERMAN_NAMED_NO_YEAR_RE = re.compile(
    r"\b(\d{1,2})\.?\s+(Januar|Februar|März|Maerz|April|Mai|Juni|Juli|August|September|Oktober|November|Dezember)\b",
    re.I,
)


def extract_clean_street(text: str) -> str:
    for m in STREET_RE.finditer(text or ""):
        cand = re.sub(r"\s+", " ", m.group(1)).strip(" ,.-")
        if re.search(r"[а-яА-ЯёЁ]", cand):
            continue
        words_clean = [re.sub(r"\W+", "", w).lower() for w in cand.split()]
        if any(w in NON_STREET_WORDS for w in words_clean):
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


def short_city_label(city: str) -> str:
    s = re.sub(r"\([^)]*\)", "", city or "")
    s = re.sub(r"\s*-\s*", "-", s)
    return re.sub(r"\s+", " ", s).strip(" ,.-")


def sanitize_title(raw_title: str, fallback_city: str, street_hint: str = "") -> str:
    city_short = short_city_label(fallback_city)
    t = re.sub(r"\s*\[\s*mehr\s*\]\s*", " ", raw_title or "", flags=re.I)
    t = JUNK_BETEP_RE.sub("", t)
    t = re.sub(
        r"([a-zäöüß])(Weihnachtsmarkt|Flohmarkt|Trödelmarkt|Jahrmarkt|Stadtfest|Wintermarkt|Nikolausmarkt)",
        r"\1 \2",
        t,
    )
    t = re.sub(r"\bHaltern\s+Am\s+See\b", "Haltern am See", t, flags=re.I)
    t = re.sub(r"\s+", " ", t).strip(" *|/:;-·")
    t = re.sub(r"(?<!\bStr)(?<!\bNr)\.$", "", t).strip()

    if not t or BAD_TITLE_RE.fullmatch(t) or len(t) < 3:
        if street_hint:
            return f"Trödelmarkt {street_hint}"[:120]
        return f"Trödelmarkt {city_short}".strip()[:120]

    t = t[0].upper() + t[1:]
    low_t = t.lower()
    has_market_word = any(w in low_t for w in MARKET_TITLE_WORDS)
    looks_like_bare_street = bool(
        STREET_RE.fullmatch(t)
        or re.match(r"^(?:Am|An\s+der|Auf\s+der|Auf\s+dem|Im|In\s+der|Ecke|Parkplatz)\b", t, re.I)
    )
    if not has_market_word and looks_like_bare_street:
        return f"Trödelmarkt {t}"[:120]

    return t[:120]


def build_event_descriptions(category: str, indoor: bool, raw_text: str = "", title: str = "") -> tuple[str, str, str]:
    combined = f"{title} {raw_text}".lower()

    if category == "christmas":
        base_ru = "Рождественская ярмарка, угощения и праздничные сувениры"
        base_ua = "Різдвяний ярмарок, частування та святкові сувеніри"
        base_de = "Weihnachtsmarkt mit Glühwein, Ständen & Geschenkideen"
    elif category == "fair":
        base_ru = "Городская ярмарка, аттракционы и праздничная торговля"
        base_ua = "Міський ярмарок, атракціони та святкова торгівля"
        base_de = "Stadt- & Jahrmarkt mit buntem Marktbetrieb"
    else:
        if any(k in combined for k in ("mädels", "mädchen klamotte", "frauenflohmarkt", "kleiderwirbel", "kleidermarkt", "modeflohmarkt")):
            base_ru = "Женский маркет одежды, обуви и аксессуаров"
            base_ua = "Жіночий маркет одягу, взуття та аксесуарів"
            base_de = "Mädels- & Modeflohmarkt für Kleidung & Accessoires"
        elif any(k in combined for k in ("kinderbasar", "babybasar", "kindersachen", "kinderflohmarkt")):
            base_ru = "Детский базар одежды, игрушек и колясок"
            base_ua = "Дитячий базар одягу, іграшок та візочків"
            base_de = "Kinder- & Babybasar für Kleidung & Spielzeug"
        elif any(k in combined for k in ("modellbahn", "modellbau", "spielzeugbörse")):
            base_ru = "Ярмарка моделей железных дорог и коллекционных игрушек"
            base_ua = "Ярмарок моделей залізниць та колекційних іграшок"
            base_de = "Modellbahn- & Spielzeugbörse für Sammler"
        elif any(k in combined for k in ("schallplatten", "vinyl", "comic", "filmbörse", "retro games")):
            base_ru = "Ярмарка виниловых пластинок, комиксов и медиа"
            base_ua = "Ярмарок вінілових платівок, коміксів та медіа"
            base_de = "Schallplatten-, Vinyl- & Medienbörse"
        elif any(k in combined for k in ("bücher", "büchermarkt")):
            base_ru = "Книжная ярмарка и букинистический рынок"
            base_ua = "Книжковий ярмарок та букіністичний ринок"
            base_de = "Bücher- & Antiquariatsmarkt"
        elif any(k in combined for k in ("design", "handgemacht", "kunsthandwerk")):
            base_ru = "Маркет дизайна, хендмейда и авторских изделий"
            base_ua = "Маркет дизайну, хендмейду та авторських виробів"
            base_de = "Design- & Kunsthandwerkermarkt"
        elif any(k in combined for k in ("nachtflohmarkt", "abendflohmarkt")):
            base_ru = "Вечерний блошиный рынок с музыкой и стритфудом"
            base_ua = "Вечірній блошиний ринок з музикою та стрітфудом"
            base_de = "Nacht- & Abendflohmarkt mit Musik & Streetfood"
        elif "antik" in combined:
            base_ru = "Ярмарка антиквариата, винтажа и редких вещей"
            base_ua = "Ярмарок антикваріату, вінтажу та рідкісних речей"
            base_de = "Antik- & Sammlermarkt"
        else:
            base_ru = "Блошиный рынок, винтаж и товары с рук"
            base_ua = "Блошиний ринок, вінтаж та речі з рук"
            base_de = "Floh- & Trödelmarkt"

    extra_ru, extra_ua, extra_de = [], [], []

    if indoor:
        extra_ru.append("в помещении")
        extra_ua.append("у приміщенні")
        extra_de.append("überdacht")

    if "eintritt frei" in combined or "бесплатно" in combined:
        extra_ru.append("вход свободный")
        extra_ua.append("вхід вільний")
        extra_de.append("Eintritt frei")

    m_org = re.search(r"Veranstalter\s*:\s*([A-Za-zÄÖÜäöüß0-9\-&., ]{3,45})", raw_text or "", re.I)
    if m_org:
        org = re.split(
            r"\b(?:Alle\s+Termine|Weitere\s+Termine|Termine|Termin|Alle|Straße|Str\.|PLZ|Ort|Uhr|Details|Mehr|Zum)\b",
            m_org.group(1),
            flags=re.I,
        )[0].strip(" ,.-|:")
        org = re.sub(r"\s+Alle$", "", org, flags=re.I).strip(" ,.-|:")
        if len(org) >= 3:
            extra_ru.append(f"орг.: {org}")
            extra_ua.append(f"орг.: {org}")
            extra_de.append(f"Veranstalter: {org}")

    desc_ru = " · ".join([base_ru] + extra_ru)
    desc_ua = " · ".join([base_ua] + extra_ua)
    desc_de = " · ".join([base_de] + extra_de)
    return desc_ru, desc_ua, desc_de


def event_location_fingerprint(ev: dict) -> str:
    combined = f"{ev.get('title', '')} {ev.get('venue', '')} {ev.get('description', '')}"
    st = extract_clean_street(combined)
    if st:
        st_norm = st.lower().replace("straße", "str").replace("strasse", "str")
        st_norm = re.sub(r"\W+", "", st_norm)
        if len(st_norm) >= 5:
            return f"st:{st_norm}"
    lm = extract_landmark(combined)
    if lm:
        lm_norm = re.sub(r"\W+", "", lm.lower())
        return f"lm:{lm_norm}"
    title_clean = re.sub(r"\W+", "", ev.get("title", "").lower())[:24]
    return f"tt:{title_clean}"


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


def discover_new_market_sites(today: date) -> dict:
    """
    Автоматический поиск новых сайтов-каталогов с ярмарками и барахолками в NRW.
    Проверяет найденные страницы на наличие актуальных немецких дат и индексов PLZ.
    """
    existing = load_discovered_sources()
    by_domain = {item["domain"]: item for item in existing.get("candidates", []) if item.get("domain")}
    candidate_urls = []

    for q in DISCOVERY_QUERIES:
        try:
            resp = requests.post(
                "https://html.duckduckgo.com/html/",
                data={"q": q, "kl": "de-de"},
                headers=HEADERS,
                timeout=15,
            )
            if resp.status_code != 200:
                continue
            soup = BeautifulSoup(resp.text, "html.parser")
            for a in soup.select("a.result__a, a[href*='uddg=']"):
                real_url = extract_real_url(a.get("href", ""))
                if not real_url:
                    continue
                netloc = urlparse(real_url).netloc.lower().removeprefix("www.")
                if not netloc or any(netloc == kd or netloc.endswith("." + kd) for kd in KNOWN_DOMAINS):
                    continue
                candidate_urls.append((netloc, real_url, q))
            time.sleep(0.8)
        except Exception as exc:
            print(f"[discover] Ошибка поиска '{q}': {exc}")

    checked_domains = set()
    for domain, url, query_used in candidate_urls:
        if domain in checked_domains or len(checked_domains) >= 12:
            continue
        checked_domains.add(domain)

        try:
            r = requests.get(url, headers=HEADERS, timeout=12)
            if r.status_code != 200:
                continue
            page_soup = BeautifulSoup(r.text, "html.parser")
            title_tag = page_soup.find("title")
            page_title = re.sub(r"\s+", " ", title_tag.get_text(strip=True))[:100] if title_tag else domain
            text = re.sub(r"\s+", " ", page_soup.get_text(" ", strip=True))

            future_dates = 0
            for m in GERMAN_DATE_RE.finditer(text):
                try:
                    d = date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
                    if today <= d <= today + timedelta(days=180):
                        future_dates += 1
                except ValueError:
                    pass

            plz_hits = len(PLZ_CITY_RE.findall(text))
            has_market_words = any(w in text.lower() for w in ("flohmarkt", "trödelmarkt", "weihnachtsmarkt", "jahrmarkt"))

            if has_market_words and (future_dates >= 2 or plz_hits >= 2):
                prev = by_domain.get(domain, {})
                by_domain[domain] = {
                    "domain": domain,
                    "url": url,
                    "page_title": page_title,
                    "future_dates_found": max(future_dates, prev.get("future_dates_found", 0)),
                    "plz_addresses_found": max(plz_hits, prev.get("plz_addresses_found", 0)),
                    "query": query_used,
                    "first_seen": prev.get("first_seen", today.isoformat()),
                    "last_checked": today.isoformat(),
                    "status": "ready_to_add",
                }
                print(f"[discover] Найден новый живой сайт: {domain} (дат: {future_dates}, адресов: {plz_hits})")
            time.sleep(0.5)
        except Exception:
            continue

    sorted_candidates = sorted(
        by_domain.values(),
        key=lambda x: (x.get("future_dates_found", 0), x.get("plz_addresses_found", 0)),
        reverse=True,
    )[:40]

    result_payload = {
        "updated_at": datetime.now(TZ).strftime("%Y-%m-%d %H:%M %Z"),
        "note": "Новые сайты с ярмарками и барахолками NRW, найденные автоматически",
        "candidates": sorted_candidates,
    }
    save_discovered_sources(result_payload)
    return result_payload


def deduplicate_and_merge_events(events: list[dict]) -> list[dict]:
    if not events:
        return []

    sorted_evs = sorted(
        events,
        key=lambda e: (
            e.get("city", "").lower(),
            e.get("category", ""),
            event_location_fingerprint(e),
            e.get("date", "9999-12-31"),
        ),
    )

    merged: list[dict] = []
    for ev in sorted_evs:
        if not merged:
            merged.append(ev)
            continue

        prev = merged[-1]
        same_city = prev.get("city", "").lower() == ev.get("city", "").lower()
        same_cat = prev.get("category", "") == ev.get("category", "")
        same_fp = event_location_fingerprint(prev) == event_location_fingerprint(ev)

        if same_city and same_cat and same_fp:
            try:
                p_start = date.fromisoformat(prev["date"])
                p_end = date.fromisoformat(prev.get("endDate") or prev["date"])
                c_start = date.fromisoformat(ev["date"])
                c_end = date.fromisoformat(ev.get("endDate") or ev["date"])

                overlaps_or_adjacent = (c_start <= p_end + timedelta(days=1)) and (p_start <= c_end + timedelta(days=1))
                if overlaps_or_adjacent:
                    new_start = min(p_start, c_start)
                    new_end = max(p_end, c_end)
                    prev["date"] = new_start.isoformat()
                    if new_end != new_start:
                        prev["endDate"] = new_end.isoformat()
                    date_label, day_type = format_date_ru(new_start, new_end)
                    prev["dateLabel"] = date_label
                    prev["dayType"] = day_type

                    prev_v = prev.get("venue", "")
                    curr_v = ev.get("venue", "")
                    if len(curr_v) > len(prev_v) or (re.search(r"\b\d{5}\b", curr_v) and not re.search(r"\b\d{5}\b", prev_v)):
                        prev["venue"] = curr_v

                    for field in ("title_ru", "title_ua", "title_de", "description_ru", "description_ua", "description_de"):
                        if ev.get(field) and (not prev.get(field) or len(ev[field]) > len(prev[field])):
                            prev[field] = ev[field]

                    if ev.get("description") and len(ev["description"]) > len(prev.get("description", "")):
                        prev["description"] = ev["description"]

                    continue
            except ValueError:
                pass

        merged.append(ev)

    return merged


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
    def __init__(self, max_api_calls: int = 75):
        self.cache = load_geo_cache()
        self.api_calls = 0
        self.max_api_calls = max_api_calls
        self.dirty = False

    def lookup(self, city: str, plz: str = "", venue: str = ""):
        city_clean = re.sub(r"\s+", " ", (city or "").strip())
        city_base = re.split(r"[,(/]| - ", city_clean)[0].strip()

        street_hint = extract_clean_street(f"{venue or ''} {city_clean}")
        if street_hint and not any(ch.isdigit() for ch in street_hint):
            street_hint = ""

        if street_hint and self.api_calls < self.max_api_calls:
            street_key = f"st|{street_hint.lower()}|{plz}|{city_clean.lower()}"
            if street_key in self.cache:
                val = self.cache[street_key]
                if val:
                    return tuple(val)
            else:
                query_st = f"{street_hint}, {plz} {city_clean}, Germany".strip()
                query_st = re.sub(r"\s+", " ", query_st)
                try:
                    self.api_calls += 1
                    time.sleep(1.05)
                    resp = requests.get(
                        "https://nominatim.openstreetmap.org/search",
                        params={"format": "json", "limit": 1, "countrycodes": "de", "q": query_st},
                        headers={"User-Agent": "MarktRadar-Bot/1.0 (berloga-lab)"},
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
                headers={"User-Agent": "MarktRadar-Bot/1.0 (berloga-lab)"},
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
            yr = ref_year + 1 if (ref_year == 2026 and month <= 3) else ref_year
            try:
                return date(yr, month, day_num)
            except ValueError:
                return None
    return None


def parse_time(text: str) -> str:
    m = TIME_RE.search(text)
    if m:
        return f"{m.group(1).replace('.', ':')} – {m.group(2).replace('.', ':')}"
    m_uhr = TIME_UHR_RE.search(text)
    if m_uhr:
        h1, min1 = int(m_uhr.group(1)), m_uhr.group(2) or "00"
        h2, min2 = int(m_uhr.group(3)), m_uhr.group(4) or "00"
        return f"{h1:02d}:{min1} – {h2:02d}:{min2}"
    return "11:00 – 17:00"


def clean_city_name(raw_city: str) -> str:
    city = raw_city.strip(" ,.-|/:;*")
    city = re.split(
        r"\s+(?:Veranstalter|Verkaufsplatz|Parkplatz|Floh|Trödel|Antik|Weihnacht|Freigelände|überdacht|teilweise|"
        r"ab|am|im|in|bei|von|bis|Uhr|Sa\.|So\.|Mo\.|Di\.|Mi\.|Do\.|Fr\.)\b",
        city,
    )[0].strip(" ,.-|/:;*")
    parts = [p.strip() for p in city.split(",") if p.strip()]
    if parts:
        city = parts[0]
    if "-" in city and "(" not in city:
        head = city.split("-", 1)[0].strip()
        if head.lower() in CITY_COORDS:
            city = head
    return city[:40]


def ru_city_to_de(ru_name: str) -> str:
    clean = re.sub(r"\s+", " ", (ru_name or "").strip(" ·•:-"))
    low = clean.lower()
    if low in RU_TO_DE_CITY:
        return RU_TO_DE_CITY[low]
    return clean


def make_event_id(city: str, ev_date: str, title: str) -> str:
    clean_t = re.sub(r"\W+", "", title.lower())[:30]
    raw = f"{city.lower().strip()}|{ev_date}|{clean_t}"
    return "ev-" + hashlib.md5(raw.encode("utf-8")).hexdigest()[:12]


def parse_marktcom(soup: BeautifulSoup, default_cat: str) -> list[dict]:
    results = []
    current_date = None

    for el in soup.find_all(["h2", "h3", "h4", "li", "article", "div"]):
        if el.name in ("h2", "h3", "h4"):
            txt = el.get_text(" ", strip=True)
            if "märkte am" in txt.lower() or GERMAN_DATE_RE.search(txt):
                d = parse_german_date(txt)
                if d:
                    current_date = d
            continue

        links = el.find_all("a", href=re.compile(r"/veranstaltung/"))
        if len(links) != 1:
            continue
        text = re.sub(r"\s+", " ", el.get_text(" ", strip=True))
        if len(text) < 25 or len(text) > 1200:
            continue

        ev_date = parse_german_date(text) or current_date
        if not ev_date:
            continue

        m_plz = PLZ_CITY_RE.search(text)
        if not m_plz:
            continue
        plz = m_plz.group(1)
        city = clean_city_name(m_plz.group(2))
        if not city:
            continue

        raw_title = links[0].get_text(" ", strip=True)
        if BAD_TITLE_RE.fullmatch(raw_title.strip()):
            h = el.find(["h3", "h4", "h5", "strong"])
            raw_title = h.get_text(" ", strip=True) if h else ""
        if BAD_TITLE_RE.fullmatch(raw_title.strip()):
            head_part = re.split(r"\b\d{5}\b|\b\d{1,2}\.\d{1,2}\.20\d{2}\b", text, maxsplit=1)[0]
            raw_title = head_part

        street_hint = extract_clean_street(text)
        title = sanitize_title(raw_title, city, street_hint)

        venue_raw = re.split(
            r"\s+(?:Brauns|Krencky|Benu|K-Events|Höfges|Veranstalter|\d{2}\.\d{2}\.20\d{2})\b",
            text[m_plz.start():],
            maxsplit=1,
        )[0].strip(" ,.-")
        venue = venue_raw if venue_raw else f"{plz} {city}"

        results.append({
            "title": title,
            "city": city,
            "plz": plz,
            "venue": venue[:130],
            "date": ev_date,
            "end_date": ev_date,
            "time": parse_time(text),
            "indoor": detect_indoor(text),
            "category": classify_category(f"{title} {text}", default_cat),
            "description": "",
            "source": "marktcom.de",
            "raw_text": text,
        })

    return results


def parse_mft(soup: BeautifulSoup, default_cat: str) -> list[dict]:
    results = []

    for block in soup.find_all(["article", "li", "tr", "div"]):
        text = re.sub(r"\s+", " ", block.get_text(" ", strip=True))
        if len(text) < 30 or len(text) > 650:
            continue
        dates = GERMAN_DATE_RE.findall(text)
        if not (1 <= len(dates) <= 2):
            continue
        m_plz = PLZ_CITY_RE.search(text)
        if not m_plz:
            continue

        try:
            ev_date = date(int(dates[0][2]), int(dates[0][1]), int(dates[0][0]))
            ev_end = ev_date
            if len(dates) == 2:
                cand_end = date(int(dates[1][2]), int(dates[1][1]), int(dates[1][0]))
                if cand_end >= ev_date and (cand_end - ev_date).days <= 60:
                    ev_end = cand_end
        except ValueError:
            continue

        plz = m_plz.group(1)
        after_plz = text[m_plz.end() - len(m_plz.group(2)):]
        after_plz = re.split(r"\bVeranstalter\s*:", after_plz)[0].strip(" .,-")
        city = clean_city_name(after_plz)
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
            raw_title = text[d_match.end(): m_plz.start()].strip(" .,-|")

        street_hint = extract_clean_street(text)
        title = sanitize_title(raw_title, city, street_hint)
        venue = f"{plz} {after_plz}"[:130]

        results.append({
            "title": title,
            "city": city,
            "plz": plz,
            "venue": venue,
            "date": ev_date,
            "end_date": ev_end,
            "time": parse_time(text),
            "indoor": detect_indoor(f"{title} {text}"),
            "category": classify_category(f"{title} {text}", default_cat),
            "description": "",
            "source": "meine-flohmarkt-termine.de",
            "raw_text": text,
        })

    return results


def parse_krencky(soup: BeautifulSoup, default_cat: str) -> list[dict]:
    results = []
    seen_local = set()

    for block in soup.find_all(["article", "li", "tr", "div"]):
        text = re.sub(r"\s+", " ", block.get_text(" ", strip=True))
        if len(text) < 28 or len(text) > 700:
            continue
        if "abgesagt" in text.lower():
            continue

        dates = GERMAN_DATE_RE.findall(text)
        if len(dates) != 1:
            continue

        m_plz = PLZ_CITY_RE.search(text)
        if not m_plz:
            continue

        try:
            ev_date = date(int(dates[0][2]), int(dates[0][1]), int(dates[0][0]))
        except ValueError:
            continue

        plz = m_plz.group(1)
        city = clean_city_name(m_plz.group(2))
        if not city:
            continue

        raw_title = ""
        for tag in block.find_all(["h2", "h3", "h4", "strong", "a"]):
            cand = re.sub(r"\s+", " ", tag.get_text(" ", strip=True))
            if len(cand) >= 4 and not GERMAN_DATE_RE.search(cand) and plz not in cand:
                if not BAD_TITLE_RE.fullmatch(cand.strip()):
                    raw_title = cand
                    break

        street_hint = extract_clean_street(text)
        title = sanitize_title(raw_title, city, street_hint)
        venue = ", ".join([p for p in [street_hint, f"{plz} {city}".strip()] if p])[:130]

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
            "time": parse_time(text),
            "indoor": detect_indoor(f"{title} {text}"),
            "category": classify_category(f"{title} {text}", default_cat),
            "description": "",
            "source": "krencky24.de",
            "raw_text": text,
        })

    return results


def parse_brauns(soup: BeautifulSoup, default_cat: str) -> list[dict]:
    results = []
    seen_local = set()

    lines = [re.sub(r"\s+", " ", ln).strip() for ln in soup.get_text("\n").splitlines()]
    lines = [ln for ln in lines if ln]

    for idx, ln in enumerate(lines):
        m_plz = PLZ_CITY_RE.search(ln)
        if not m_plz:
            continue

        plz = m_plz.group(1)
        city = clean_city_name(m_plz.group(2))
        if not city or len(city) < 2:
            continue

        # На braunsmaerkte.de/termine дата и название идут ниже строки с адресом,
        # а в некоторых блоках — выше неё. Проверяем оба направления до следующего PLZ.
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

        window_lines = lines[max(0, idx - 2): min(len(lines), idx + 5)]
        window_text = " ".join(window_lines)
        if "abgesagt" in window_text.lower():
            continue

        raw_title = ""
        for offset in (2, 3, 4, 1, -1, -2):
            pos = idx + offset
            if 0 <= pos < len(lines):
                cand = re.sub(
                    r"\b(?:Alle\s+Termine|Details|Mehr|Подробности)\b", "", lines[pos], flags=re.I
                ).strip(" ,.-|>")
                if not cand or len(cand) < 4 or len(cand) > 90:
                    continue
                if PLZ_CITY_RE.search(cand) or parse_any_german_date(cand):
                    continue
                if TIME_RE.fullmatch(cand) or TIME_UHR_RE.fullmatch(cand):
                    continue
                raw_title = cand
                break

        street_part = extract_clean_street(ln) or extract_clean_street(raw_title) or extract_clean_street(window_text)
        if not street_part:
            before_plz = ln[:m_plz.start()].strip(" ,.-/")
            if before_plz and not re.search(r"\b(?:Verkaufsplatz|Parkplatz)\b", before_plz, re.I):
                street_part = before_plz[0].upper() + before_plz[1:]

        title = sanitize_title(raw_title, city, street_part)
        venue = ", ".join([p for p in [street_part, f"{plz} {city}".strip()] if p])[:130]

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
            "category": classify_category(f"{title} {window_text}", default_cat),
            "description": "",
            "source": "braunsmaerkte.de",
            "raw_text": window_text,
        })

    return results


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

        m_range = DATE_RANGE_SHORT_RE.search(ln)
        if m_range and current_city_de and len(ln) <= 180:
            try:
                d1, m1 = int(m_range.group(1)), int(m_range.group(2))
                d2, m2 = int(m_range.group(3)), int(m_range.group(4))
                y1 = int(m_range.group(5)) if m_range.group(5) else ref_year
                y2 = y1 + 1 if (m1 >= 10 and m2 <= 3) else y1
                start_d = date(y1, m1, d1)
                end_d = date(y2, m2, d2)
            except ValueError:
                i += 1
                continue

            card_lines = []
            tail_after_date = JUNK_BETEP_RE.sub("", ln[m_range.end():]).strip(" ·•:-")
            if len(tail_after_date) >= 4:
                card_lines.append(tail_after_date)

            j = i + 1
            while j < len(lines) and len(card_lines) < 9:
                nxt = lines[j]
                if same_line_city_re.match(nxt):
                    break
                if j + 1 < len(lines) and count_only_re.match(lines[j + 1]):
                    break
                if DATE_RANGE_SHORT_RE.search(nxt) and len(nxt) <= 180:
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

                title = sanitize_title(raw_title, current_city_de)

                desc_parts = []
                time_str = "11:00 – 21:00"
                addr_clean = ""

                for cl in card_lines[1:]:
                    if TIME_RE.search(cl):
                        time_str = parse_time(cl)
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

                venue = f"{addr_clean}, {current_city_de}".strip(", ") if addr_clean else ""
                desc_text = desc_parts[0][:180] if desc_parts else ""

                local_key = (start_d.isoformat(), current_city_de.lower(), re.sub(r"\W+", "", title.lower())[:24])
                if local_key not in seen_local:
                    seen_local.add(local_key)
                    results.append({
                        "title": title,
                        "city": current_city_de,
                        "plz": "",
                        "venue": venue[:130],
                        "date": start_d,
                        "end_date": end_d,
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
        resp = requests.get(url, headers=HEADERS, timeout=20)
        if resp.status_code != 200:
            print(f"[skip] {source_type} ({url}) -> HTTP {resp.status_code}")
            return [], False
        soup = BeautifulSoup(resp.text, "html.parser")
        if source_type == "marktcom":
            items = parse_marktcom(soup, default_cat)
        elif source_type == "brauns":
            items = parse_brauns(soup, default_cat)
        elif source_type == "betep":
            items = parse_betep(soup, default_cat)
        elif source_type == "krencky":
            items = parse_krencky(soup, default_cat)
        else:
            items = parse_mft(soup, default_cat)
        print(f"[ok]   {source_type} ({url}) -> найдено {len(items)}")
        return items, True
    except Exception as exc:
        print(f"[err]  {source_type} ({url}) -> {exc}")
        return [], False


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
    print(f"=== Старт обновления MarktRadar: {now_dt.strftime('%Y-%m-%d %H:%M %Z')} ===")

    raw_items = []
    source_stats = {}
    for source_type, default_cat, url in SOURCES:
        fetched, ok = fetch_source(source_type, default_cat, url)
        raw_items.extend(fetched)
        st = source_stats.setdefault(source_type, {"ok_urls": 0, "total_urls": 0, "raw_found": 0})
        st["total_urls"] += 1
        if ok:
            st["ok_urls"] += 1
        st["raw_found"] += len(fetched)
        time.sleep(0.35)

    discovered_info = discover_new_market_sites(today)

    geocoder = Geocoder(max_api_calls=75)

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

    tr_store = geocoder.cache.get("__tr__", {})

    normalized = []
    seen_keys = set()
    spot_counts = {}

    for item in raw_items:
        ev_date = item["date"]
        ev_end = item.get("end_date") or ev_date
        if ev_end < today or ev_date > max_date:
            continue

        full_text = f"{item['title']} {item['venue']} {item.get('raw_text', '')}"
        if is_spam(full_text):
            continue

        city = item["city"].strip()
        if not city:
            continue

        coords = item.get("preset_coords") or geocoder.lookup(city, item.get("plz", ""), item.get("venue", ""))
        if not coords:
            continue
        base_lat, base_lng = coords

        norm_title = re.sub(r"\W+", "", item["title"].lower())[:26]
        dedup_key = (city.lower(), ev_date.isoformat(), norm_title)
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        if item.get("preset_coords"):
            lat, lng = round(base_lat, 5), round(base_lng, 5)
        else:
            spot_key = (round(base_lat, 3), round(base_lng, 3))
            idx = spot_counts.get(spot_key, 0)
            spot_counts[spot_key] = idx + 1
            lat, lng = apply_small_jitter(base_lat, base_lng, item["title"] + ev_date.isoformat(), idx)

        date_label, day_type = format_date_ru(ev_date, ev_end)
        fallback_ru, fallback_ua, fallback_de = build_event_descriptions(
            item["category"], item["indoor"], item.get("raw_text", ""), item["title"]
        )

        ev_obj = {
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
            "description": item["description"] or fallback_ru,
            "description_ru": fallback_ru,
            "description_ua": fallback_ua,
            "description_de": fallback_de,
            "source": item.get("source", ""),
            "dayType": day_type,
        }
        if ev_end != ev_date:
            ev_obj["endDate"] = ev_end.isoformat()

        origin = item.get("lang_origin", "de")
        if origin == "ru":
            ev_obj["title_ru"] = item["title"]
            t_ua = get_cached_tr(tr_store, "ru", "uk", item["title"])
            t_de = get_cached_tr(tr_store, "ru", "de", item["title"])
            if t_ua:
                ev_obj["title_ua"] = t_ua
            if t_de:
                ev_obj["title_de"] = t_de
            if item["description"]:
                ev_obj["description_ru"] = item["description"]
                d_ua = get_cached_tr(tr_store, "ru", "uk", item["description"])
                d_de = get_cached_tr(tr_store, "ru", "de", item["description"])
                if d_ua:
                    ev_obj["description_ua"] = d_ua
                if d_de:
                    ev_obj["description_de"] = d_de

        normalized.append(ev_obj)

    normalized = deduplicate_and_merge_events(normalized)

    if geocoder.dirty:
        save_geo_cache(geocoder.cache)

    print(f"Итого новых актуальных событий с сайтов: {len(normalized)}")

    existing = load_existing_events()
    existing_future = []
    for ev in existing:
        try:
            d = date.fromisoformat(ev.get("endDate") or ev.get("date", ""))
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
        "region": "Europe / NRW",
        "source_health": source_stats,
        "discovered_candidates_count": len(discovered_info.get("candidates", [])),
        "events": final_events,
    }

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print(f"=== Готово! В {OUTPUT_FILE} записано событий: {len(final_events)} ===")


if __name__ == "__main__":
    main()