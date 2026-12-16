#!/usr/bin/env python3
"""
Автоматический сборщик барахолок, ярмарок, городских праздников и рождественских рынков
для приложения MarktRadar (berloga-lab/afisha).
"""

import hashlib
import json
import math
import os
import re
import time
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, unquote, urljoin, urlparse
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
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "de-DE,de;q=0.9,ru;q=0.8,en;q=0.7",
}

MONTHS_RU = [
    "", "янв", "фев", "мар", "апр", "май", "июн",
    "июл", "авг", "сен", "окт", "ноя", "дек",
]
WEEKDAYS_RU = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]

# Все индексные зоны Северного Рейна-Вестфалии (NRW)
NRW_PLZ_PREFIXES = [
    "48", "59", "44", "45", "46", "47", "58",
    "40", "41", "42", "50", "51", "52", "53",
    "32", "33", "57", "49",
]

# Приграничные 2- и 3-значные зоны вокруг круга (Нижняя Саксония, Гессен, Рейнланд-Пфальц)
BORDER_PLZ_PREFIXES = [
    "344", "345", "350", "355", "356", "357",
    "542", "543", "544", "545", "546", "551", "552",
    "560", "561", "562", "563", "564", "565", "566", "567",
    "490", "491", "492", "493", "494", "495", "496", "497",
]

# Точечные 3-значные зоны вокруг Зендена (Мюнстер, Дюльмен, Зенден, Косфельд, Людингхаузен, Хальтерн)
LOCAL_PLZ3_PREFIXES = ["481", "482", "483", "486", "487", "593", "457"]

STATIC_SOURCES = [
    ("brauns", "flohmarkt", "https://www.braunsmaerkte.de/termine"),
    ("wmd", "christmas", "https://www.weihnachtsmarkt-deutschland.de/weihnachtsmarkt-nordrhein-westfalen.html"),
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

# Официальные городские афиши (Veranstaltungskalender) вокруг Зендена, Косфельда, Дюльмена и Мюнстерланда
MUNICIPAL_SOURCES = [
    ("Coesfeld", "48653", [
        "https://www.coesfeld.de/veranstaltungen/wiederkehrend",
        "https://www.coesfeld.de/veranstaltungen",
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
        "https://www.telgte.de/veranstaltungen",
    ]),
    ("Everswinkel", "48351", [
        "https://www.everswinkel.de/veranstaltungen",
    ]),
    ("Drensteinfurt", "48317", [
        "https://www.drensteinfurt.de/veranstaltungen",
    ]),
]

KNOWN_DOMAINS = {
    "braunsmaerkte.de", "betep.de", "krencky24.de", "marktcom.de",
    "meine-flohmarkt-termine.de", "weihnachtsmarkt-deutschland.de",
    "coesfeld.de", "senden-westfalen.de", "duelmen.de", "luedinghausen.de",
    "nottuln.de", "billerbeck.de", "havixbeck.de", "haltern-am-see.de",
    "stadt-muenster.de", "warendorf.de",
    "ascheberg.de", "nordkirchen.de", "olfen.de", "selm.de",
    "sendenhorst.de", "telgte.de", "everswinkel.de", "drensteinfurt.de",
    "meukisleuk.nl", "vlooienmarktenkalender.nl", "rommelmarkten.nl",
    "dagjeweg.nl", "kerstmarkten.net",
    "kerststadvalkenburg.nl", "visitzuidlimburg.nl", "snuffelmarkt.nl",
    "donevents.nl", "org-buro-vitalis.nl", "animo-vlooienmarkten.nl",
    "bb-evenementen.nl", "mikado-markten.nl",
    "uitzinnig.nl", "kraam-huren.nl", "zwartemarkten.nl", "das-andere-holland.de",
    "facebook.com", "instagram.com", "youtube.com", "wikipedia.org",
    "amazon.de", "ebay.de", "kleinanzeigen.de", "google.com", "google.de",
    "bing.com", "duckduckgo.com", "pinterest.de",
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

# DE (CITY_COORDS) и NL (NL_CITY_COORDS) хранятся раздельно, чтобы города-тёзки (напр. Soest) не путали страны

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

SPAM_KEYWORDS = (
    "abgesagt", "winterpause", "fällt aus", "ausverkauft", "verschoben",
    "geannuleerd", "afgelast", "vervalt",
    "wochenmarkt", "frischemarkt", "eisbahn", "ü60", "seniorentreff", "frühstück", "schrottwichteln",
    "lesung", "nachtwächter", "musikschule", "instagram-algorithmus",
    "weihnachtsfeier im drk", "kulturnacht", "stadt-dialog",
    "für singles", "singleparty", "singletreff", "silvesterparty",
    "frühstückstreffen", "dating", "speeddating", "ü30 party", "ü40 party",
    "vorverkauf", "kartenvorverkauf", "ticketverkauf", "restkarten",
    "ratssitzung", "ausschuss", "sitzung des", "sprechstunde", "blutspende",
    "müllabfuhr", "schadstoffmobil", "impftermin", "gottesdienst", "heilige messe",
    "eucharistiefeier", "rosenkranzgebet", "beichtgelegenheit",
    # Нерелевантные события с общих афиш Нидерландов (катки, кино, концерты, мастер-классы, шопинг-воскресенья)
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
)

INDOOR_KEYWORDS = (
    "überdacht", "teilweise überdacht", "halle", "hallen", "indoor",
    "messe", "kongress", "bürgerhaus", "stadthalle", "sporthalle",
    "turnhalle", "mehrzweckhalle", "westfalenhalle", "vestlandhalle",
    "parkhaus", "einkaufszentrum", "eventcenter", "mensa", "seestadthalle",
    "schützenhalle", "ladenpassage", "trödelhalle", "trödelscheune",
    "wetterunabhängig", "overdekt", "binnen", "sporthal", "evenementenhal",
    "beurshal", "megaland", "mecc", "ijsselhallen", "brabanthallen", "jaarbeurs",
    "крытой", "в залах", "павильон",
)

CHRISTMAS_KEYWORDS = (
    "weihnacht", "advent", "nikolaus", "christkind", "glühwein", "winterdorf",
    "winterzauber", "hüttenzauber", "lichtermarkt", "sternenmarkt", "krippenmarkt",
    "wintermarkt", "kerstmarkt", "kerststad", "kerstbraderie", "kerstsfeer",
    "kerstwereld", "kersteditie", "kerstfabriek", "veldkerst", "kerstparade",
    "kerstfair", "kerstdorp", "kerstweekend", "kerstopenstelling", "kerstshoppen",
    "kerst in ", "kerst op ", "kerst bij ",
    "winterfair", "winterwonderland", "winter wonderland", "winterdroom", "wintertraum",
    "winterpaleis", "winterparadijs", "winterplein", "winterspektakel", "winterfest",
    "winterwarmte", "winterwärme", "winterliches", "winters ", "winterburg",
    "winterweken", "winterwochen", "brabantse winter", "decemberdagen",
    "magisch maastricht", "dickens", "kaarslicht", "ijsbeelden",
    "christmas", "x-mas", "xmas", "рождествен", "новогодн",
)

FAIR_KEYWORDS = (
    "jahrmarkt", "volksfest", "kirmes", "stadtfest", "frühjahrsmarkt",
    "herbstmarkt", "neujahrsmarkt", "ostermarkt", "pfingstmarkt",
    "verkaufsoffen", "schützenfest", "weinfest", "streetfood",
    "krammarkt", "rummel",
    "karneval", "fasching", "rosenmontag", "optocht", "umzug", "osterfeuer",
    "frühlingsfest", "herbstfest", "sommerfest", "open air", "open-air",
    "jaarmarkt", "braderie", "stadsfeest", "kermis", "carnaval", "vrijmarkt", "koningsdag",
    "boerenmarkt", "lentemarkt", "lentefair", "lente fair", "voorjaarsfair",
    "gezinsmarkt", "sunday market", "avondmarkt", "streekmarkt",
    "fantasymarkt", "zadenmarkt", "cadeaumarkt", "museum market",
    "foodfestival", "bierfestival", "whiskyfest", "tea festival",
    "chocolade festival", "festival markt", "japanse markt",
)

FLOHMARKT_KEYWORDS = (
    "flohmarkt", "trödel", "antik", "secondhand", "second-hand", "second hand",
    "kinderbasar", "basar", "kleidermarkt", "börse", "mädelsflohmarkt",
    "nachtflohmarkt", "hallenflohmarkt", "hoftrödel", "garagenflohmarkt",
    "schallplatten", "spielzeug", "modellbahn",
    "filmbörse", "comic", "retro games", "kleiderwirbel", "mädchen klamotte",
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
)

STRICT_FLOH_TITLE_WORDS = (
    "flohmarkt", "floh- und trödelmarkt", "trödelmarkt", "trödel",
    "kinderbasar", "kleidermarkt", "mädelsflohmarkt", "nachtflohmarkt",
    "hallenflohmarkt", "modellbahn", "schallplatten", "filmbörse",
    "rommelmarkt", "kerstrommelmarkt", "vlooienmarkt", "vooienmarkt",
    "kofferbakmarkt", "brocante", "snuffelmarkt", "antiekmarkt", "vintage",
    "neuzelbeurs", "boekenbeurs", "platenmarkt", "platenbeurs", "vinylmarkt",
    "kledingbeurs", "carbootsale", "bazaar", "ij-hallen",
)

MUNICIPAL_RELEVANT_WORDS = (
    "weihnachtsmarkt", "adventsmarkt", "nikolausmarkt", "christkindlmarkt",
    "winterdorf", "winterzauber", "hüttenzauber", "lichtermarkt", "sternenmarkt",
    "krippenmarkt", "glühwein", "kunsthandwerkermarkt", "kunstmarkt",
    "jahrmarkt", "volksfest", "kirmes", "stadtfest", "frühjahrsmarkt",
    "herbstmarkt", "neujahrsmarkt", "ostermarkt", "pfingstmarkt",
    "verkaufsoffen", "schützenfest", "weinfest", "streetfood",
    "krammarkt", "wintermarkt", "rummel", "karneval", "rosenmontag",
    "frühlingsfest", "herbstfest", "sommerfest", "osterfeuer",
) + FLOHMARKT_KEYWORDS

BAD_MUNICIPAL_TITLE_RE = re.compile(
    r"^(?:startseite|veranstaltungskalender|aktuelles|märkte|marktplatz|wochenmarkt|"
    r"ehrenamt|tourismus\s*&\s*freizeit|kunst\s+im\s+rathaus|"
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
    "flohmarkt", "trödel", "weihnacht", "jahrmarkt", "basar", "börse", "kirmes", "stadtfest",
)

MARKET_TITLE_WORDS = (
    "markt", "floh", "trödel", "basar", "börse", "messe", "fest",
    "kirmes", "advent", "weihnacht", "nikolaus", "klamotte", "antik",
    "vinyl", "bücher", "kleider", "kinder", "design", "gipfel",
    "preußenstadion", "stadion", "konzert", "singen", "karneval", "ярмар", "рынок", "барахол",
)

GERMAN_DATE_RE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(20\d{2})\b")
DATE_RANGE_SHORT_RE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.?\s*[–—-]\s*(\d{1,2})\.(\d{1,2})\.?(?:\s*(20\d{2}))?\b")
TIME_RE = re.compile(r"\b(\d{1,2}[:.]\d{2})\s*(?:[-–—]|bis|до)\s*(\d{1,2}[:.]\d{2})\b", re.I)
TIME_UHR_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*Uhr\s*(?:[-–—]|bis)\s*(\d{1,2})(?::(\d{2}))?\s*Uhr\b", re.I)
SINGLE_TIME_UHR_RE = re.compile(r"\b(?:ab\s+)?(\d{1,2})[:.](\d{2})\s*Uhr\b|\b(?:ab\s+)(\d{1,2})\s*Uhr\b", re.I)
BARE_TIME_LINE_RE = re.compile(r"^\s*(?:ab\s+|von\s+)?(\d{1,2})[:.](\d{2})(?:\s*(?:[-–—]|bis)\s*(\d{1,2})[:.](\d{2}))?(?:\s*Uhr)?[.,]?\s*$", re.I)
PLZ_CITY_RE = re.compile(r"\b(\d{5})[\s,\-–]+([A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-/() ]{1,45})")

STREET_RE = re.compile(
    r"\b((?:(?:[Aa]n\s+der|[Aa]m|[Aa]uf\s+der|[Aa]uf\s+dem|[Ii]m|[Ii]n\s+der|[Uu]nter\s+den|[Vv]or\s+dem|[Zz]u\s+den|[Zz]um|[Zz]ur)\s+)?"
    r"(?:[A-ZÄÖÜ][a-zäöüß\-]+\s+)?"
    r"[A-ZÄÖÜ][a-zäöüß\-]*(?:[Ss]traße|[Ss]trasse|[Ss]tr\.|[Ww]eg|[Pp]latz|[Aa]llee|[Rr]ing|[Dd]amm|[Cc]haussee|[Gg]asse|[Uu]fer|[Bb]rücke|[Bb]ruecke|[Zz]iegelei)"
    r"(?:\s*\d{1,4}[a-zA-Z]?)?)"
)

STREET_WITH_NUM_RE = re.compile(
    r"\b((?:(?:[Aa]n\s+der|[Aa]m|[Aa]uf\s+der|[Aa]uf\s+dem|[Ii]m|[Ii]n\s+der)\s+)?"
    r"(?:[A-ZÄÖÜ][a-zäöüß\-]+\s+)?"
    r"[A-ZÄÖÜ][a-zäöüß\-]{2,}(?:kamp|garten|feld|berg|heide|tor|hof|park|pfad|steig|stiege|bogen|winkel|gürtel|promenade)"
    r"\s+\d{1,4}[a-zA-Z]?)\b"
)

LANDMARK_RE = re.compile(
    r"\b(Marktplatz|Kirchplatz|Rathausplatz|Schlossplatz|Domplatz|Prinzipalmarkt|Aegidiimarkt|"
    r"Überwasserkirche|Lambertikirchplatz|Mühlenhof|Alter\s+Markt|Roncalliplatz|Heumarkt|Neumarkt|"
    r"Rudolfplatz|Hansaplatz|CentrO|Preußenstadion|Franz-Rohls-Platz|Jakobikirche|St\.\s*Lamberti|"
    r"Anna\s+Katharina|Walkenbrückentor|Bürgerhalle|Stadthalle\s+[A-ZÄÖÜ][a-zäöüß\-]+|"
    r"Westfalenhalle[n]?|Vestlandhalle|Zentralhallen|Halle\s+Münsterland|"
    r"Schloss\s+[A-ZÄÖÜ][a-zäöüß\-]+|Burg\s+[A-ZÄÖÜ][a-zäöüß\-]+|"
    r"Möbel\s+Roller|POCO|IKEA|Edeka\s+Center|Kaufland|Marktkauf|Globus|toom|OBI|Bauhaus|Hagebaumarkt|Real)\b",
    re.I,
)

BAD_TITLE_RE = re.compile(
    r"^\[?\s*(alle\s+)?(mehr(\s+(informatie|info))?|details|info|karte|weiterlesen|bekijk(\s+(meer|evenement))?|toon\s+info|meer(\s+info)?|favorite_border|подробности)\s*\]?$",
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
    "december": 12, "dec": 12,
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
NL_SHORT_DASH_DATE_RE = re.compile(r"\b(\d{1,2})-(\d{1,2})(?!-\d)\b")
NL_VANDAAG_UNTIL_RE = re.compile(
    r"\bvandaag\s*(?:t/m|tot\s+en\s+met|tot)\s*(\d{1,2})\.?\s+(" + _MONTH_NAMES_PAT + r")\.?(?:\s*['’]?(20\d{2}))?\b",
    re.I,
)
NL_CROSS_MONTH_RANGE_RE = re.compile(
    r"\b(\d{1,2})\.?\s+(" + _MONTH_NAMES_PAT + r")\.?(?:\s*(20\d{2}))?\s*(?:t/m|tot\s+en\s+met|tot|bis|[–—-])\s*(\d{1,2})\.?\s+(" + _MONTH_NAMES_PAT + r")\.?(?:\s*(20\d{2}))?\b",
    re.I,
)
NL_SAME_MONTH_RANGE_RE = re.compile(
    r"\b(\d{1,2})\.?\s*(?:t/m|tot\s+en\s+met|tot|bis|en|und|\+|[–—-])\s*(\d{1,2})\.?\s+(" + _MONTH_NAMES_PAT + r")\.?(?:\s*['’]?(20\d{2}|\d{2}))?\b",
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
    r"Service|Promotion|Messe|Locatie|Binnen|Meer|"
    r"ab|am|im|in|bei|von|bis|Uhr|Sa\.|So\.|Mo\.|Di\.|Mi\.|Do\.|Fr\.)\b",
    re.I,
)
ALLCAPS_TAIL_RE = re.compile(r"\s+[A-ZÄÖÜ]{2,}(?:\s+[A-ZÄÖÜ]{2,})+.*$")

KNOWN_CITIES_BY_LEN = sorted(CITY_COORDS.keys(), key=len, reverse=True)
CITY_BOUNDARY_PATTERNS = [
    (known, re.compile(r"\b" + re.escape(known) + r"\b", re.I))
    for known in KNOWN_CITIES_BY_LEN
    if len(known) >= 4
]
NL_CITIES_BY_LEN = sorted(NL_CITY_COORDS.keys(), key=len, reverse=True)
AMBIGUOUS_NL_CITIES = {"best", "echt", "heel", "goes", "born", "stein", "bergen", "hoorn"}
NL_CITY_BOUNDARY_PATTERNS = []
for _known in NL_CITIES_BY_LEN:
    if len(_known) < 4:
        continue
    if _known == "best":
        _pat = re.compile(r"(?<!\bDen\s)\bBest\b(?!\s+of\b)")
    elif _known in AMBIGUOUS_NL_CITIES:
        _pat = re.compile(r"\b" + re.escape(_known.capitalize()) + r"\b")
    else:
        _pat = re.compile(r"\b" + re.escape(_known) + r"\b", re.I)
    NL_CITY_BOUNDARY_PATTERNS.append((_known, _pat))


def find_known_nl_city_in_text(text: str) -> str:
    if not text:
        return ""
    for known, pat in NL_CITY_BOUNDARY_PATTERNS:
        m = pat.search(text)
        if m:
            matched = m.group(0)
            return matched[0].upper() + matched[1:]
    return ""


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


def is_nrw_plz(plz: str) -> bool:
    if not plz or len(plz) != 5 or not plz.isdigit():
        return True
    p2 = plz[:2]
    if p2 in {"32", "33", "40", "41", "42", "44", "45", "46", "47", "48", "50", "51", "52", "53", "57", "58", "59"}:
        return True
    if p2 == "49":
        return plz[:3] in {"490", "491", "494", "495"}
    if plz[:3] in BORDER_PLZ_PREFIXES:
        return True
    return False


def extract_clean_street(text: str) -> str:
    for pattern in (STREET_RE, STREET_WITH_NUM_RE):
        for m in pattern.finditer(text or ""):
            cand = re.sub(r"\s+", " ", m.group(1)).strip(" ,.-")
            if re.search(r"[а-яА-ЯёЁ]", cand):
                continue
            low_c = cand.lower()
            if any(ew in low_c for ew in EVENT_WORDS_NOT_STREET):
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


def clean_city_name(raw_city: str) -> str:
    city = (raw_city or "").strip(" ,.-|/:;*")
    low_init = city.lower()
    low_init_uml = normalize_de_ascii(low_init)
    for known in KNOWN_CITIES_BY_LEN:
        if " " in known and (low_init == known or low_init.startswith(known + " ") or low_init_uml == known or low_init_uml.startswith(known + " ")):
            return city[:len(known)].strip()
    city = CITY_STOP_RE.split(city)[0].strip(" ,.-|/:;*")
    city = ALLCAPS_TAIL_RE.sub("", city).strip(" ,.-|/:;*")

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

    city = re.sub(r"\s+[A-Z]$", "", city).strip(" ,.-")
    return city[:38]


def build_clean_venue(text: str, plz: str, city: str, street_hint: str = "") -> str:
    street = street_hint or extract_clean_street(text)
    landmark = extract_landmark(text)
    city_part = f"{plz} {city}".strip()

    parts = []
    if landmark and landmark.lower() not in (street or "").lower() and landmark.lower() not in city.lower():
        parts.append(landmark)
    if street and street.lower() not in city.lower() and (not plz or plz not in street):
        parts.append(street)
    if city_part:
        parts.append(city_part)

    return ", ".join(parts)[:120]


def short_city_label(city: str) -> str:
    s = re.sub(r"\([^)]*\)", "", city or "")
    s = re.sub(r"\s*-\s*", "-", s)
    return re.sub(r"\s+", " ", s).strip(" ,.-")


def sanitize_title(raw_title: str, fallback_city: str, street_hint: str = "", default_prefix: str = "Trödelmarkt") -> str:
    city_short = short_city_label(fallback_city)
    t = (raw_title or "").replace("\u00ad", "")
    t = re.sub(r"\s*\[\s*mehr\s*\]\s*", " ", t, flags=re.I)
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


def classify_category(text: str, default_cat: str, title: str = "") -> str:
    t_low = (title or "").lower()
    full_low = f"{t_low} {(text or '').lower()}"

    if t_low:
        has_xmas_in_title = any(k in t_low for k in CHRISTMAS_KEYWORDS)
        has_strict_floh_in_title = any(k in t_low for k in STRICT_FLOH_TITLE_WORDS)

        if has_strict_floh_in_title and (not has_xmas_in_title or "kerstrommel" in t_low):
            return "flohmarkt"
        if has_xmas_in_title:
            return "christmas"
        if any(k in t_low for k in FLOHMARKT_KEYWORDS):
            return "flohmarkt"
        if any(k in t_low for k in FAIR_KEYWORDS):
            return "fair"

    if any(k in full_low for k in CHRISTMAS_KEYWORDS):
        return "christmas"
    if any(k in full_low for k in FLOHMARKT_KEYWORDS):
        return "flohmarkt"
    if any(k in full_low for k in FAIR_KEYWORDS):
        return "fair"
    return default_cat


def build_event_descriptions(category: str, indoor: bool, raw_text: str = "", title: str = "") -> tuple[str, str, str, str]:
    combined = f"{title} {raw_text}".lower()

    if category == "christmas":
        if any(k in combined for k in ("konzert", "singen", "lieder", "orchester", "chor", "concert", "koor")):
            base_ru = "Рождественский музыкальный вечер, песни и глинтвейн"
            base_ua = "Різдвяний музичний вечір, пісні та глінтвейн"
            base_de = "Advents- & Weihnachtsmusik mit Glühwein & Plätzchen"
            base_nl = "Kerstmuziek & optredens met glühwein en lekkernijen"
        else:
            base_ru = "Рождественская ярмарка, угощения и праздничные сувениры"
            base_ua = "Різдвяний ярмарок, частування та святкові сувеніри"
            base_de = "Weihnachtsmarkt mit Glühwein, Ständen & Geschenkideen"
            base_nl = "Kerstmarkt met glühwein, kraampjes en cadeautips"
    elif category == "fair":
        if any(k in combined for k in ("karneval", "fasching", "rosenmontag", "optocht", "umzug", "carnaval")):
            base_ru = "Карнавальное шествие, костюмы и уличный праздник"
            base_ua = "Карнавальна хода, костюми та вуличне свято"
            base_de = "Karnevalsumzug & Straßenkarneval"
            base_nl = "Carnavalsoptocht, kostuums en straatfeest"
        else:
            base_ru = "Городская ярмарка, аттракционы и праздничная торговля"
            base_ua = "Міський ярмарок, атракціони та святкова торгівля"
            base_de = "Stadt- & Jahrmarkt mit buntem Marktbetrieb"
            base_nl = "Jaarmarkt, braderie en gezellige kramen"
    else:
        if any(k in combined for k in ("mädels", "mädchen klamotte", "frauenflohmarkt", "kleiderwirbel", "kleidermarkt", "modeflohmarkt", "kledingbeurs")):
            base_ru = "Женский маркет одежды, обуви и аксессуаров"
            base_ua = "Жіночий маркет одягу, взуття та аксесуарів"
            base_de = "Mädels- & Modeflohmarkt für Kleidung & Accessoires"
            base_nl = "Kleding- & modebeurs voor dames en accessoires"
        elif any(k in combined for k in ("kinderbasar", "babybasar", "kindersachen", "kinderflohmarkt", "kinderkledingbeurs", "speelgoedbeurs")):
            base_ru = "Детский базар одежды, игрушек и колясок"
            base_ua = "Дитячий базар одягу, іграшок та візочків"
            base_de = "Kinder- & Babybasar für Kleidung & Spielzeug"
            base_nl = "Kinderkleding- & speelgoedbeurs"
        elif any(k in combined for k in ("modellbahn", "modellbau", "spielzeugbörse", "modelspoor")):
            base_ru = "Ярмарка моделей железных дорог и коллекционных игрушек"
            base_ua = "Ярмарок моделей залізниць та колекційних іграшок"
            base_de = "Modellbahn- & Spielzeugbörse für Sammler"
            base_nl = "Modelspoor- & verzamelaarsbeurs"
        elif any(k in combined for k in ("schallplatten", "vinyl", "comic", "filmbörse", "retro games", "platenbeurs", "stripbeurs")):
            base_ru = "Ярмарка виниловых пластинок, комиксов и медиа"
            base_ua = "Ярмарок вінілових платівок, коміксів та медіа"
            base_de = "Schallplatten-, Vinyl- & Medienbörse"
            base_nl = "Platen-, vinyl- & mediabeurs"
        elif any(k in combined for k in ("bücher", "büchermarkt", "boekenmarkt")):
            base_ru = "Книжная ярмарка и букинистический рынок"
            base_ua = "Книжковий ярмарок та букіністичний ринок"
            base_de = "Bücher- & Antiquariatsmarkt"
            base_nl = "Boeken- & antiquariaatsmarkt"
        elif any(k in combined for k in ("design", "handgemacht", "kunsthandwerk", "handgemaakt")):
            base_ru = "Маркет дизайна, хендмейда и авторских изделий"
            base_ua = "Маркет дизайну, хендмейду та авторських виробів"
            base_de = "Design- & Kunsthandwerkermarkt"
            base_nl = "Design- & kunstnijverheidsmarkt"
        elif any(k in combined for k in ("nachtflohmarkt", "abendflohmarkt", "avondmarkt")):
            base_ru = "Вечерний блошиный рынок с музыкой и стритфудом"
            base_ua = "Вечірній блошиний ринок з музикою та стрітфудом"
            base_de = "Nacht- & Abendflohmarkt mit Musik & Streetfood"
            base_nl = "Avondrommelmarkt met muziek en streetfood"
        elif "antik" in combined or "antiek" in combined or "brocante" in combined or "curiosa" in combined:
            base_ru = "Ярмарка антиквариата, винтажа и редких вещей"
            base_ua = "Ярмарок антикваріату, вінтажу та рідкісних речей"
            base_de = "Antik- & Sammlermarkt"
            base_nl = "Antiek-, brocante- & curiosamarkt"
        else:
            base_ru = "Блошиный рынок, винтаж и товары с рук"
            base_ua = "Блошиний ринок, вінтаж та речі з рук"
            base_de = "Floh- & Trödelmarkt"
            base_nl = "Rommel- & vlooienmarkt voor tweedehands & curiosa"

    extra_ru, extra_ua, extra_de, extra_nl = [], [], [], []

    if indoor:
        extra_ru.append("в помещении")
        extra_ua.append("у приміщенні")
        extra_de.append("überdacht")
        extra_nl.append("overdekt")

    if any(w in combined for w in ("eintritt frei", "бесплатно", "gratis entree", "gratis toegang")):
        extra_ru.append("вход свободный")
        extra_ua.append("вхід вільний")
        extra_de.append("Eintritt frei")
        extra_nl.append("gratis entree")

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
            extra_nl.append(f"organisatie: {org}")

    desc_ru = " · ".join([base_ru] + extra_ru)
    desc_ua = " · ".join([base_ua] + extra_ua)
    desc_de = " · ".join([base_de] + extra_de)
    desc_nl = " · ".join([base_nl] + extra_nl)
    return desc_ru, desc_ua, desc_de, desc_nl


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
    ("NL", "https://www.rommelmarkten.nl/"),
    ("NL", "https://www.vlooienmarktenkalender.nl/"),
    ("NL", "https://www.kerstmarkten.net/"),
    ("DE", "https://www.braunsmaerkte.de/termine"),
]


def discover_new_market_sites(today: date) -> dict:
    existing = load_discovered_sources()
    by_domain = {item["domain"]: item for item in existing.get("candidates", []) if item.get("domain")}
    candidate_urls = []

    # DuckDuckGo HTML отключён: в GitHub Actions стабильно падает по таймауту (экономим ~2 минуты на прогон)

    # 2. Резервный обход внешних ссылок на организаторов и площадки со страниц-источников (работает в CI без поисковика)
    for seed_country, seed_url in SEED_CRAWL_PAGES:
        try:
            r_seed = requests.get(seed_url, headers=HEADERS, timeout=14)
            if r_seed.status_code != 200:
                continue
            s_soup = BeautifulSoup(r_seed.text, "html.parser")
            for a_tag in s_soup.find_all("a", href=True):
                raw_href = a_tag["href"].strip()
                if raw_href.startswith(("mailto:", "tel:", "javascript:", "#")):
                    continue
                full_u = urljoin(seed_url, raw_href)
                parsed_u = urlparse(full_u)
                if parsed_u.scheme not in ("http", "https"):
                    continue
                netloc = parsed_u.netloc.lower().removeprefix("www.")
                if not netloc or any(netloc == kd or netloc.endswith("." + kd) for kd in KNOWN_DOMAINS):
                    continue
                if any(skip_ext in parsed_u.path.lower() for skip_ext in (".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".pdf", ".css", ".js")):
                    continue
                candidate_urls.append((netloc, full_u, f"seed:{urlparse(seed_url).netloc}", seed_country))
            time.sleep(0.25)
        except Exception as exc:
            print(f"[discover] Резервный обход '{seed_url}': {exc}")

    checked_domains = set()
    for domain, url, query_used, country_code in candidate_urls:
        if domain in checked_domains or len(checked_domains) >= 18:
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
            for pat in (GERMAN_DATE_RE, NL_DASH_DATE_RE):
                for m in pat.finditer(text):
                    try:
                        d = date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
                        if today <= d <= today + timedelta(days=180):
                            future_dates += 1
                    except ValueError:
                        pass

            plz_hits = len(PLZ_CITY_RE.findall(text)) + len(NL_PLZ_CITY_RE.findall(text))
            has_market_words = any(
                w in text.lower()
                for w in ("flohmarkt", "trödelmarkt", "weihnachtsmarkt", "jahrmarkt", "rommelmarkt", "vlooienmarkt", "kerstmarkt", "markt", "evenement")
            )

            if has_market_words and (future_dates >= 1 or plz_hits >= 1):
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

                    for field in ("title_ru", "title_ua", "title_de", "title_nl", "description_ru", "description_ua", "description_de", "description_nl"):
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
    def __init__(self, max_city_calls: int = 45, max_street_calls: int = 25):
        self.cache = load_geo_cache()
        self.city_calls = 0
        self.street_calls = 0
        self.max_city_calls = max_city_calls
        self.max_street_calls = max_street_calls
        self.dirty = False

    def _in_country_bounds(self, lat: float, lng: float, country: str) -> bool:
        if country == "NL":
            return 50.7 <= lat <= 53.6 and 3.3 <= lng <= 7.3
        return 50.3 <= lat <= 52.6 and 5.8 <= lng <= 9.5

    def lookup(self, city: str, plz: str = "", venue: str = "", country: str = "DE"):
        country = (country or "DE").upper()
        country_name = "Netherlands" if country == "NL" else "Germany"
        cc_param = country.lower()

        city_clean = re.sub(r"\s+", " ", (city or "").strip())
        city_base = re.split(r"[,(/]| - ", city_clean)[0].strip()

        street_hint = extract_clean_street(f"{venue or ''} {city_clean}")
        if street_hint and not any(ch.isdigit() for ch in street_hint):
            street_hint = ""

        if street_hint:
            street_key = f"st|{country}|{street_hint.lower()}|{plz}|{city_clean.lower()}"
            if street_key in self.cache:
                val = self.cache[street_key]
                if val:
                    return tuple(val)
            elif self.street_calls < self.max_street_calls:
                query_st = f"{street_hint}, {plz} {city_clean}, {country_name}".strip()
                query_st = re.sub(r"\s+", " ", query_st)
                try:
                    self.street_calls += 1
                    time.sleep(1.05)
                    resp = requests.get(
                        "https://nominatim.openstreetmap.org/search",
                        params={"format": "json", "limit": 1, "countrycodes": cc_param, "q": query_st},
                        headers={"User-Agent": "MarktRadar-Bot/1.6 (berloga-lab)"},
                        timeout=10,
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        if data:
                            lat = float(data[0]["lat"])
                            lng = float(data[0]["lon"])
                            if self._in_country_bounds(lat, lng, country):
                                coords_st = (round(lat, 5), round(lng, 5))
                                self.cache[street_key] = list(coords_st)
                                self.dirty = True
                                return coords_st
                    self.cache[street_key] = None
                    self.dirty = True
                except Exception as exc:
                    print(f"[geo] Ошибка геокодинга улицы '{query_st}': {exc}")

        coord_dict = NL_CITY_COORDS if country == "NL" else CITY_COORDS
        candidates = [city_clean.lower(), normalize_de_ascii(city_clean)]
        if "-" in city_clean and country != "NL":
            right_p = city_clean.split("-", 1)[-1].strip().lower()
            left_p = city_clean.split("-", 1)[0].strip().lower()
            candidates.extend([right_p, normalize_de_ascii(right_p), left_p, normalize_de_ascii(left_p)])
        candidates.extend([city_base.lower(), normalize_de_ascii(city_base)])

        for candidate in candidates:
            if candidate in coord_dict:
                return coord_dict[candidate]
        low_base = normalize_de_ascii(city_base)
        for known in sorted(coord_dict.keys(), key=len, reverse=True):
            if len(known) >= 4 and re.search(r"\b" + re.escape(known) + r"\b", low_base):
                return coord_dict[known]

        cache_key = f"{country}|{plz}|{city_base.lower()}" if plz else f"{country}|{city_base.lower()}"
        if cache_key in self.cache:
            val = self.cache[cache_key]
            if val:
                return tuple(val)

        if self.city_calls < self.max_city_calls and (city_base or plz):
            query = f"{plz} {city_base}, {country_name}".strip()
            query = re.sub(r"\s+", " ", query)
            try:
                self.city_calls += 1
                time.sleep(1.05)
                resp = requests.get(
                    "https://nominatim.openstreetmap.org/search",
                    params={"format": "json", "limit": 1, "countrycodes": cc_param, "q": query},
                    headers={"User-Agent": "MarktRadar-Bot/1.6 (berloga-lab)"},
                    timeout=10,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    if data:
                        lat = float(data[0]["lat"])
                        lng = float(data[0]["lon"])
                        if self._in_country_bounds(lat, lng, country):
                            self.cache[cache_key] = [round(lat, 5), round(lng, 5)]
                            self.dirty = True
                            return (round(lat, 5), round(lng, 5))
                self.cache[cache_key] = None
                self.dirty = True
            except Exception as exc:
                print(f"[geo] Ошибка геокодинга '{query}': {exc}")

        if country == "DE" and plz and len(plz) == 5 and plz[:3] in NRW_PLZ3_COORDS:
            return NRW_PLZ3_COORDS[plz[:3]]
        if country == "NL" and plz and len(plz) >= 4 and plz[:2] in NL_PLZ2_COORDS:
            return NL_PLZ2_COORDS[plz[:2]]

        return None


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


def parse_date_span(text: str, ref_year: int = 2026) -> tuple[date | None, date | None]:
    m_vandaag = NL_VANDAAG_UNTIL_RE.search(text or "")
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
                if e_vd >= today_d and (e_vd - today_d).days <= 120:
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
                if e_cm >= s_cm and (e_cm - s_cm).days <= 120:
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
                if e_sm >= s_sm and (e_sm - s_sm).days <= 120:
                    return s_sm, e_sm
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
        if (end_d - start_d).days <= 120:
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
            if end_d >= start_d and (end_d - start_d).days <= 120:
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
        if (end_d - start_d).days <= 120:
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
            if (e_nf - s_nf).days <= 120:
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
            if (e_ny - s_ny).days <= 120:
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
        return (s_sl, e_sl) if (e_sl - s_sl).days <= 120 else (s_sl, s_sl)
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
        return (s_is, e_is) if (e_is - s_is).days <= 120 else (s_is, s_is)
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


def parse_time(text: str, default_time: str = "11:00 – 17:00") -> str:
    m = TIME_RE.search(text)
    if m:
        return f"{m.group(1).replace('.', ':')} – {m.group(2).replace('.', ':')}"
    m_uhr = TIME_UHR_RE.search(text)
    if m_uhr:
        h1, min1 = int(m_uhr.group(1)), m_uhr.group(2) or "00"
        h2, min2 = int(m_uhr.group(3)), m_uhr.group(4) or "00"
        return f"{h1:02d}:{min1} – {h2:02d}:{min2}"
    m_single = SINGLE_TIME_UHR_RE.search(text)
    if m_single:
        if m_single.group(1):
            return f"с {int(m_single.group(1)):02d}:{m_single.group(2)}"
        if m_single.group(3):
            return f"с {int(m_single.group(3)):02d}:00"
    for ln in (text or "").splitlines():
        m_bare = BARE_TIME_LINE_RE.match(ln)
        if m_bare:
            h1, min1 = int(m_bare.group(1)), m_bare.group(2)
            if m_bare.group(3):
                return f"{h1:02d}:{min1} – {int(m_bare.group(3)):02d}:{m_bare.group(4)}"
            return f"с {h1:02d}:{min1}"
    return default_time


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
    r"tickets?|lees\s+verder|toon\s+info|bekijk\s+evenement|favorite_border|uitgelicht|privacy\s+en\s+cookies|bereikbaarheidspagina|"
    r"lijkt\s+deze\s+rommelmarkt\b.*|naast\s+de\s+bekende\b.*|"
    r"meer\s+rommelmarkten\b.*|meld\s+je\s+rommelmarkt\b.*|"
    r"rommelmarkten|vlooienmarkten|kerstmarkten|"
    r"parkeer\w*\b.*|park\s*&\s*train|alleen\s+maandag\b.*|"
    r"arriva\s+tickets\b.*|bereikbaarheid\b.*|boek\s+je\s+verblijf\b.*|"
    r"cultuur[\u00ad\-]?programma|kribkes[\u00ad\-]?wandelingen|"
    r"een\s+magische\s+kerst\b.*|"
    r"het\s+cultureel\s+programma\b.*|je\s+reist\s+in\b.*|"
    r"tickets\s+zijn\s+boekbaar\b.*|grotbiken\b.*|ongelofelijk\s+zand|"
    r"route\s+d['’]amuse|winterglow)$",
    re.I,
)

NL_NON_TITLE_CANDIDATE_RE = re.compile(
    r"^(?:kraam\s*€.*|€\s*\d.*|org\.?\s*buro\b.*|.*\b\d{4}\s?[A-Z]{2}\b.*)$",
    re.I,
)


def is_bad_nl_title(title: str) -> bool:
    t = (title or "").replace("\u00ad", "")
    t = re.sub(r"\s+", " ", t).strip(" *|/:;-·")
    if len(t) < 4:
        return True
    if NL_JUNK_TITLE_RE.fullmatch(t):
        return True
    if t.lower() in NL_CITY_COORDS:
        return True
    if "?" in t or (len(t) > 85 and ". " in t):
        return True
    if re.search(
        r"\b(?:parkeerticket|parkeer\s+je\s+auto|arriva|boek\s+je\s+verblijf|"
        r"meld\s+je\s+rommelmarkt|meer\s+rommelmarkten|privacy\s+en\s+cookies|"
        r"lijkt\s+deze\s+rommelmarkt)\b",
        t,
        re.I,
    ):
        return True
    return False


def clean_nl_city(raw_city: str) -> str:
    c = re.sub(r"\s*\([^)]*\)", "", raw_city or "").strip(" ,.-|/:;")
    c = re.split(r"\b(?:Locatie|Binnen|Buiten|Meer|Nederland|Rommelmarkt|Vlooienmarkt)\b", c, flags=re.I)[0].strip(" ,.-|/:;")
    known = find_known_nl_city_in_text(c)
    return known or c[:35]


def clean_nl_title(raw_title: str, city: str) -> str:
    """Очищает заголовок нидерландской карточки от мягких переносов, приклеенных дат, описаний местности, ', Nederland' и дубля города."""
    t = (raw_title or "").replace("\u00ad", "")
    t = re.sub(r"\s+", " ", t).strip(" *|/:;-·")
    if re.fullmatch(r"meer\s+(?:informatie|info)|bekijk(?:\s+meer)?|details|info", t, flags=re.I):
        return ""
    t = NL_BOILERPLATE_TAIL_RE.sub("", t).strip(" ,.-|")
    t = re.sub(r"^(?:maandag|dinsdag|woensdag|donderdag|vrijdag|zaterdag|zondag)\s+(?=\d{1,2}\b)", "", t, flags=re.I).strip(" ,.-|")
    t = NL_SAME_MONTH_RANGE_RE.split(t)[0].strip(" ,.-|")
    t = GERMAN_NAMED_DATE_RE.split(t)[0].strip(" ,.-|")
    t = GERMAN_NAMED_NO_YEAR_RE.split(t)[0].strip(" ,.-|")
    t = NL_DASH_DATE_RE.split(t)[0].strip(" ,.-|")
    t = GERMAN_DATE_RE.split(t)[0].strip(" ,.-|")
    t = re.sub(r",?\s*Nederland\b.*$", "", t, flags=re.I).strip(" ,.-|")
    if city:
        esc_c = re.escape(city)
        t = re.sub(rf"\b({esc_c})\s+\1\b", r"\1", t, flags=re.I)
        t = re.sub(rf"\s+{esc_c}$", "", t, flags=re.I).strip(" ,.-|")
    t = re.sub(r"\s+Nieuw$", "", t).strip(" ,.-|")
    t = re.sub(r"^Uitgelicht\s+", "", t, flags=re.I).strip(" ,.-|")
    if re.fullmatch(r"Tolkamer\s*\(Lobith\)", t, flags=re.I):
        return "Rommelmarkt Tolkamer (Lobith)"
    return t[:110]


def parse_nl_markets(soup: BeautifulSoup, default_cat: str, source_domain: str, fallback_city: str = "", strict_market_filter: bool = False) -> list[dict]:
    """Универсальный парсер нидерландских барахолок, ярмарок и рождественских рынков."""
    results = []
    seen_local = set()
    ref_year = datetime.now(TZ).year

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
                if len(raw_title) < 4 or is_spam(combined):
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

                city = clean_nl_city(find_known_nl_city_in_text(f"{city_cand} {loc_name} {combined}") or city_cand or fallback_city)
                if not city:
                    continue

                cleaned_j = clean_nl_title(raw_title, city)
                if is_bad_nl_title(cleaned_j):
                    continue
                cat = classify_category(combined, "" if strict_market_filter else default_cat, title=cleaned_j)
                if not cat:
                    continue
                def_prefix = "Kerstmarkt" if cat == "christmas" else "Rommelmarkt"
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
                        "country": "NL",
                        "plz": plz_cand,
                        "venue": venue,
                        "date": start_d,
                        "end_date": end_d if end_d >= start_d else start_d,
                        "time": time_str,
                        "indoor": detect_indoor(combined),
                        "category": cat,
                        "description": "",
                        "source": source_domain,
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
            d_head, _ = parse_date_span(text, ref_year)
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

        start_d, end_d = parse_date_span(text, ref_year)
        if not start_d and current_date:
            start_d = end_d = current_date
        if not start_d:
            continue

        plz = ""
        city = ""
        m_nl_plz = NL_PLZ_CITY_RE.search(text)
        if m_nl_plz:
            plz = m_nl_plz.group(1).strip()
            city = clean_nl_city(m_nl_plz.group(2))

        if not city:
            city = clean_nl_city(find_known_nl_city_in_text(text) or fallback_city)
        if not city:
            continue

        raw_title = ""
        for tag in block.find_all(["h1", "h2", "h3", "h4", "strong", "a"]):
            cand = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip(" *|/:;-·")
            if len(cand) < 4 or len(cand) > 160:
                continue
            if GERMAN_DATE_RE.fullmatch(cand) or NL_DASH_DATE_RE.fullmatch(cand) or NL_SLASH_DATE_RE.fullmatch(cand) or TIME_RE.fullmatch(cand):
                continue
            if BAD_TITLE_RE.fullmatch(cand) or re.search(r"\bmeer\s+informatie\b", cand, re.I) or cand.lower() == city.lower():
                continue
            if NL_NON_TITLE_CANDIDATE_RE.fullmatch(cand):
                continue
            cand_cleaned = clean_nl_title(cand, city)
            if len(cand_cleaned) >= 4 and not is_bad_nl_title(cand_cleaned) and not NL_NON_TITLE_CANDIDATE_RE.fullmatch(cand_cleaned):
                raw_title = cand_cleaned
                break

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

        if not raw_title:
            if not strict_market_filter and default_cat == "flohmarkt":
                raw_title = f"Rommelmarkt {city}"
            else:
                continue

        cleaned_t = clean_nl_title(raw_title, city)
        if is_bad_nl_title(cleaned_t) or NL_NON_TITLE_CANDIDATE_RE.fullmatch(cleaned_t):
            if not strict_market_filter and default_cat == "flohmarkt":
                cleaned_t = f"Rommelmarkt {city}"
            else:
                continue
        combined = f"{cleaned_t} {text}"
        cat = classify_category(combined, "" if strict_market_filter else default_cat, title=cleaned_t)
        if not cat:
            continue
        def_prefix = "Kerstmarkt" if cat == "christmas" else "Rommelmarkt"
        title = sanitize_title(cleaned_t, city, default_prefix=def_prefix)

        nl_street = ""
        m_st = NL_STREET_RE.search(text)
        if m_st:
            nl_street = m_st.group(1).strip()
        nl_lm = ""
        m_lm = NL_LANDMARK_RE.search(text)
        if m_lm:
            nl_lm = m_lm.group(1).strip()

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
            "country": "NL",
            "plz": plz,
            "venue": venue,
            "date": start_d,
            "end_date": end_d or start_d,
            "time": parse_time(raw_multiline, default_time=def_time),
            "indoor": detect_indoor(combined),
            "category": cat,
            "description": "",
            "source": source_domain,
            "raw_text": text[:400],
        })

    return results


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
            city = clean_city_name(m_plz.group(2))
        elif cat == "christmas":
            city = find_known_city_in_text(text)

        if not city:
            continue

        street_hint = extract_clean_street(text)
        def_prefix = "Weihnachtsmarkt" if cat == "christmas" else "Trödelmarkt"
        title = sanitize_title(raw_title, city, street_hint, default_prefix=def_prefix)
        cat = classify_category(text, default_cat, title=title)
        venue = build_clean_venue(text, plz, city, street_hint)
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
            "raw_text": text,
        })

    return results


def parse_mft(soup: BeautifulSoup, default_cat: str) -> list[dict]:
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
            if d_match:
                raw_title = text[d_match.end(): m_plz.start()].strip(" .,-|")

        street_hint = extract_clean_street(text)
        cat = classify_category(text, default_cat, title=raw_title)
        def_prefix = "Weihnachtsmarkt" if cat == "christmas" else "Trödelmarkt"
        title = sanitize_title(raw_title, city, street_hint, default_prefix=def_prefix)
        cat = classify_category(text, default_cat, title=title)
        venue = build_clean_venue(text, plz, city, street_hint)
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
            "source": "meine-flohmarkt-termine.de",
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
        cat = classify_category(text, default_cat, title=raw_title)
        def_prefix = "Weihnachtsmarkt" if cat == "christmas" else "Trödelmarkt"
        title = sanitize_title(raw_title, city, street_hint, default_prefix=def_prefix)
        cat = classify_category(text, default_cat, title=title)
        venue = build_clean_venue(text, plz, city, street_hint)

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
        venue = build_clean_venue(window_text, plz, city, street_part)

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
            "raw_text": window_text,
        })

    return results


def parse_weihnachtsmarkt_de(soup: BeautifulSoup, default_cat: str) -> list[dict]:
    results = []
    seen_local = set()
    ref_year = datetime.now(TZ).year

    for block in soup.find_all(["tr", "article", "li", "div"]):
        text = re.sub(r"\s+", " ", block.get_text(" ", strip=True))
        if len(text) < 16 or len(text) > 450:
            continue
        if "abgesagt" in text.lower():
            continue

        start_d, end_d = parse_date_span(text, ref_year)
        if not start_d:
            continue

        city = ""
        plz = ""
        m_plz = PLZ_CITY_RE.search(text)
        if m_plz:
            plz = m_plz.group(1)
            if not is_nrw_plz(plz):
                continue
            city = clean_city_name(m_plz.group(2))
        if not city:
            city = find_known_city_in_text(text)
        if not city:
            continue

        raw_title = ""
        for a in block.find_all(["a", "h2", "h3", "h4", "strong"]):
            cand = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip(" -–|:")
            if len(cand) >= 4 and not GERMAN_DATE_RE.search(cand) and not DATE_RANGE_SHORT_RE.search(cand):
                if cand.lower() != city.lower() and not BAD_TITLE_RE.fullmatch(cand):
                    raw_title = cand
                    break

        if not raw_title:
            raw_title = f"Weihnachtsmarkt {city}"

        street_hint = extract_clean_street(text)
        title = sanitize_title(raw_title, city, street_hint, default_prefix="Weihnachtsmarkt")
        venue = build_clean_venue(text, plz, city, street_hint)

        local_key = (city.lower(), start_d.isoformat(), (end_d or start_d).isoformat())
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
            "indoor": detect_indoor(text),
            "category": "christmas",
            "description": "",
            "source": "weihnachtsmarkt-deutschland.de",
            "raw_text": text,
        })

    return results


def parse_municipal_calendar(soup: BeautifulSoup, city: str, plz: str, source_domain: str) -> list[dict]:
    """Парсер официальных городских афиш:
    1) JSON-LD Event (schema.org)
    2) HTML-карточки как с датой внутри блока, так и с общим заголовком даты над списком дня (как на coesfeld.de)
    """
    results = []
    seen_local = set()
    ref_year = datetime.now(TZ).year

    # 1. Встроенная разметка JSON-LD (schema.org/Event)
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
                ev_type = str(node.get("@type", ""))
                if "Event" not in ev_type:
                    continue
                raw_title = re.sub(r"\s+", " ", str(node.get("name", ""))).strip()
                desc = re.sub(r"\s+", " ", str(node.get("description", ""))).strip()
                combined = f"{raw_title} {desc}"
                if len(raw_title) < 4 or is_spam(combined):
                    continue
                if not any(w in combined.lower() for w in MUNICIPAL_RELEVANT_WORDS):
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
                venue = build_clean_venue(venue_text, plz, city, extract_clean_street(venue_text))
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
        if len(text) < 22 or len(text) > 750:
            continue
        # Пропускаем общие контейнеры списка, внутри которых сразу несколько карточек
        if len(el.find_all(["h2", "h3", "h4"])) > 1 or len(el.find_all("hr")) > 1:
            continue
        if is_spam(text) or "abgesagt" in text.lower():
            continue

        start_d, end_d = parse_date_span(text, ref_year)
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
        if len(raw_title) < 5 or BAD_MUNICIPAL_TITLE_RE.fullmatch(raw_title):
            continue

        combined = f"{raw_title} {text}"
        if is_spam(combined):
            continue
        if not any(w in combined.lower() for w in MUNICIPAL_RELEVANT_WORDS):
            continue

        cat = classify_category(combined, "fair", title=raw_title)
        title = sanitize_title(raw_title, city, default_prefix="Stadtfest")
        street_hint = extract_clean_street(text)
        venue = build_clean_venue(text, plz, city, street_hint)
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
            "raw_text": text[:400],
        })

    return results


def discover_municipal_calendar_urls(base_url: str) -> list[str]:
    """Если стандартные пути календаря на сайте города не сработали, ищем ссылку с главной страницы."""
    parsed = urlparse(base_url)
    root = f"{parsed.scheme}://{parsed.netloc}/"
    found = []
    try:
        r = requests.get(root, headers=HEADERS, timeout=12)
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
        elif source_type == "wmd":
            items = parse_weihnachtsmarkt_de(soup, default_cat)
            sub_urls = []
            for a in soup.find_all("a", href=True):
                href = a["href"]
                txt = a.get_text(" ", strip=True)
                if "weihnachtsmarkt-" in href and href.endswith(".html") and "nordrhein-westfalen" not in href:
                    if find_known_city_in_text(txt) or find_known_city_in_text(href):
                        full_u = urljoin(url, href)
                        if full_u not in sub_urls:
                            sub_urls.append(full_u)
            for sub_u in sub_urls[:12]:
                try:
                    r_sub = requests.get(sub_u, headers=HEADERS, timeout=12)
                    if r_sub.status_code == 200:
                        items.extend(parse_weihnachtsmarkt_de(BeautifulSoup(r_sub.text, "html.parser"), default_cat))
                    time.sleep(0.18)
                except Exception:
                    pass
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
    print(f"=== Старт обновления MarktRadar (NRW Full + City Calendars): {now_dt.strftime('%Y-%m-%d %H:%M %Z')} ===")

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
                resp = requests.get(target_url, headers=HEADERS, timeout=15)
                if resp.status_code == 200:
                    st_mun["ok_urls"] += 1
                    domain = urlparse(target_url).netloc.lower().removeprefix("www.")
                    m_items = parse_municipal_calendar(BeautifulSoup(resp.text, "html.parser"), m_city, m_plz, domain)
                    st_mun["raw_found"] += len(m_items)
                    raw_items.extend(m_items)
                    print(f"[ok]   municipal ({m_city} - {target_url}) -> найдено {len(m_items)}")
                    return len(m_items)
                else:
                    print(f"[skip] municipal ({m_city} - {target_url}) -> HTTP {resp.status_code}")
            except Exception as exc:
                print(f"[err]  municipal ({target_url}) -> {exc}")
            return 0

        for m_url in m_urls:
            if try_municipal_url(m_url) > 0:
                city_found_any = True
                break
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
            resp = requests.get(nl_url, headers=HEADERS, timeout=18)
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
                            r_sub = requests.get(sub_u, headers=HEADERS, timeout=12)
                            if r_sub.status_code == 200:
                                sub_city = nl_fallback_city or find_known_nl_city_in_text(sub_u)
                                nl_items.extend(
                                    parse_nl_markets(
                                        BeautifulSoup(r_sub.text, "html.parser"),
                                        nl_cat,
                                        domain,
                                        fallback_city=sub_city,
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
            "raw_text": m_title,
        })

    # 3. Все 18 PLZ-зон НРВ
    for plz2 in NRW_PLZ_PREFIXES:
        pages_limit = 8 if plz2 in ("48", "59") else 4

        u_krencky = f"https://krencky24.de/troedelmarkt-flohmarkt_plzgebiet_{plz2}.html"
        fetched, ok = fetch_source("krencky", "flohmarkt", u_krencky)
        raw_items.extend(fetched)
        st_k = source_stats.setdefault("krencky", {"ok_urls": 0, "total_urls": 0, "raw_found": 0})
        st_k["total_urls"] += 1
        if ok:
            st_k["ok_urls"] += 1
        st_k["raw_found"] += len(fetched)
        time.sleep(0.18)

        raw_items.extend(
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
                source_stats=source_stats,
            )
        )

        raw_items.extend(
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
                source_stats=source_stats,
            )
        )

        if today.month in (10, 11, 12, 1):
            raw_items.extend(
                scrape_paginated_plz(
                    "mft",
                    "christmas",
                    lambda p, z=plz2: (
                        f"https://meine-flohmarkt-termine.de/de/veranstaltungsarten/weihnachtsmarkt/plz-gebiet/{z}"
                        if p == 1
                        else f"https://meine-flohmarkt-termine.de/de/veranstaltungsarten/weihnachtsmarkt/plz-gebiet/{z}?page={p}"
                    ),
                    max_pages=2,
                    max_date=max_date,
                    source_stats=source_stats,
                )
            )
            raw_items.extend(
                scrape_paginated_plz(
                    "marktcom",
                    "christmas",
                    lambda p, z=plz2: (
                        f"https://www.marktcom.de/weihnachtsmaerkte/plz?q%5Bevent_plz_start%5D={z}"
                        if p == 1
                        else f"https://www.marktcom.de/weihnachtsmaerkte/plz?page={p}&q%5Bevent_plz_start%5D={z}"
                    ),
                    max_pages=2,
                    max_date=max_date,
                    source_stats=source_stats,
                )
            )

    # 4. Прицельный добор по 3-значным зонам вокруг Зендена, Мюнстера, Дюльмена, Косфельда, Людингхаузена и Хальтерна
    for plz3 in LOCAL_PLZ3_PREFIXES:
        if today.month in (10, 11, 12, 1):
            raw_items.extend(
                scrape_paginated_plz(
                    "marktcom",
                    "christmas",
                    lambda p, z=plz3: (
                        f"https://www.marktcom.de/weihnachtsmaerkte/plz?q%5Bevent_plz_start%5D={z}"
                        if p == 1
                        else f"https://www.marktcom.de/weihnachtsmaerkte/plz?page={p}&q%5Bevent_plz_start%5D={z}"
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

    # 4b. Добор по приграничным индексам вокруг круга (юг/юго-запад и восток/север)
    for b_plz in BORDER_PLZ_PREFIXES:
        if today.month in (10, 11, 12, 1):
            raw_items.extend(
                scrape_paginated_plz(
                    "marktcom",
                    "christmas",
                    lambda p, z=b_plz: (
                        f"https://www.marktcom.de/weihnachtsmaerkte/plz?q%5Bevent_plz_start%5D={z}"
                        if p == 1
                        else f"https://www.marktcom.de/weihnachtsmaerkte/plz?page={p}&q%5Bevent_plz_start%5D={z}"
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
                lambda p, z=b_plz: (
                    f"https://www.marktcom.de/termine/plz?q%5Bevent_plz_start%5D={z}"
                    if p == 1
                    else f"https://www.marktcom.de/termine/plz?page={p}&q%5Bevent_plz_start%5D={z}"
                ),
                max_pages=2,
                max_date=max_date,
                source_stats=source_stats,
            )
        )

    discovered_info = discover_new_market_sites(today)

    # 4c. Подтягиваем события со свежих кандидатов из discovered_sources.json (до 6 сайтов за прогон)
    st_disc = source_stats.setdefault("discovered_sites", {"ok_urls": 0, "total_urls": 0, "raw_found": 0})
    for cand in discovered_info.get("candidates", [])[:6]:
        c_url = cand.get("url", "")
        c_country = (cand.get("country") or "DE").upper()
        if not c_url:
            continue
        st_disc["total_urls"] += 1
        try:
            r_c = requests.get(c_url, headers=HEADERS, timeout=12)
            if r_c.status_code == 200:
                st_disc["ok_urls"] += 1
                c_dom = urlparse(c_url).netloc.lower().removeprefix("www.")
                c_soup = BeautifulSoup(r_c.text, "html.parser")
                if c_country == "NL":
                    c_items = parse_nl_markets(c_soup, "flohmarkt", c_dom, fallback_city="", strict_market_filter=True)
                else:
                    c_items = parse_mft(c_soup, "flohmarkt") or parse_weihnachtsmarkt_de(c_soup, "christmas")
                st_disc["raw_found"] += len(c_items)
                raw_items.extend(c_items)
                print(f"[ok]   discovered ({c_dom}) -> найдено {len(c_items)}")
            time.sleep(0.2)
        except Exception:
            pass

    geocoder = Geocoder(max_city_calls=140, max_street_calls=40)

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
        if is_spam(full_text):
            continue

        city = item["city"].strip()
        if not city:
            continue

        coords = item.get("preset_coords") or geocoder.lookup(city, plz, item.get("venue", ""), country=country)
        if not coords:
            continue
        base_lat, base_lng = coords

        norm_title = re.sub(r"\W+", "", item["title"].lower())[:26]
        dedup_key = (country, city.lower(), ev_date.isoformat(), norm_title)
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
        fallback_ru, fallback_ua, fallback_de, fallback_nl = build_event_descriptions(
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
            "description_nl": fallback_nl,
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

    # Сохраняем актуальные чистые будущие события по NL из предыдущей базы только при сбое свежего парсинга NL
    new_nl_count = sum(1 for ev in normalized if (ev.get("country") or "DE").upper() == "NL")
    if new_nl_count < 15 and existing_future:
        existing_nl = [
            ev for ev in existing_future
            if (ev.get("country") or "DE").upper() == "NL"
            and not is_spam(f"{ev.get('title', '')} {ev.get('venue', '')}")
            and not is_bad_nl_title(ev.get("title", ""))
        ]
        if existing_nl:
            by_id_nl = {ev["id"]: ev for ev in normalized}
            for ev in existing_nl:
                by_id_nl.setdefault(ev["id"], ev)
            normalized = list(by_id_nl.values())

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
        "region": "Germany (NRW) & Netherlands",
        "source_health": source_stats,
        "discovered_candidates_count": len(discovered_info.get("candidates", [])),
        "events": final_events,
    }

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print(f"=== Готово! В {OUTPUT_FILE} записано событий: {len(final_events)} ===")


if __name__ == "__main__":
    main()
