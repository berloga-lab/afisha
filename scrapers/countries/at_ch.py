"""Парсеры и сборщики мероприятий для Австрии (AT) и Швейцарии (CH)."""

import html
import json
import re
import time
from datetime import date, datetime, timedelta
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from scrapers.core import (
    BAD_TITLE_RE,
    CKM_BAD_TITLE_RE,
    DATE_RANGE_SHORT_RE,
    GERMAN_DATE_RE,
    GERMAN_MONTHS,
    TIME_RE,
    TZ,
    _extract_jsonld_event_nodes,
    _format_de_city_name,
    _is_bare_aggregator_url,
    build_clean_venue,
    classify_category,
    detect_indoor,
    event_link,
    extract_clean_street,
    http_get,
    is_spam,
    jsonld_event_url,
    load_existing_sharded_events,
    parse_date_span,
    parse_time,
    register_country,
    sanitize_title,
)
from scrapers.countries.at_ch_data import (
    AT_CH_WEEKLY_EVENTS,
    AT_CITY_CANONICAL,
    AT_CITY_COORDS,
    AT_OSM_REGIONS,
    AT_PLZ2_COORDS,
    AT_POLYGON,
    AT_SOURCES,
    AT_STATE_SLUGS,
    CH_CITY_CANONICAL,
    CH_CITY_COORDS,
    CH_OSM_REGIONS,
    CH_PLZ2_COORDS,
    CH_POLYGON,
    CH_SOURCES,
    MANUAL_AT_CH_EVENTS,
)

# Регистрируем Австрию и Швейцарию в едином реестре при импорте модуля
register_country(
    "AT",
    {
        "name": "Austria",
        "bounds": (46.37, 49.02, 9.53, 17.16),
        "city_coords": AT_CITY_COORDS,
        "canonical_cities": AT_CITY_CANONICAL,
        "plz_coords": AT_PLZ2_COORDS,
        "default_osm_title": "Wochenmarkt",
        "xmas_city_prefix": "Weihnachtsmärkte",
        "min_fallback": 10,
    },
    polygon=AT_POLYGON,
    osm_regions=AT_OSM_REGIONS,
)

register_country(
    "CH",
    {
        "name": "Switzerland",
        "bounds": (45.80, 47.82, 5.95, 10.50),
        "city_coords": CH_CITY_COORDS,
        "canonical_cities": CH_CITY_CANONICAL,
        "plz_coords": CH_PLZ2_COORDS,
        "default_osm_title": "Wochenmarkt",
        "xmas_city_prefix": "Weihnachtsmärkte",
        "min_fallback": 8,
    },
    polygon=CH_POLYGON,
    osm_regions=CH_OSM_REGIONS,
)

# 4-значный почтовый индекс Австрии и Швейцарии (1000–9999, исключая годы 202x/203x)
AT_CH_PLZ_CITY_RE = re.compile(
    r"\b(?:(?:A|AT|CH)-)?(?!20[23]\d\b)([1-9]\d{3})\s+([A-ZÄÖÜÀ-ÿ][A-Za-zÄÖÜäöüßÀ-ÿ\'\-./ ]{1,38})"
)

# Приграничные города соседних стран, которые отсекаем для чистоты шардов AT и CH
AT_FOREIGN_RE = re.compile(
    r"\b(?:passau|freilassing|berchtesgaden|lindau|bad\s+reichenhall|garmisch|mittenwald|füssen|fuessen|"
    r"bozen|bolzano|meran|merano|brixen|bruneck|sterzing|südtirol|suedtirol|"
    r"bratislava|sopron|győr|gyor|maribor|ljubljana|české\s+budějovice|znojmo|mikulov)\b",
    re.I,
)
CH_FOREIGN_RE = re.compile(
    r"\b(?:konstanz|lörrach|loerrach|weil\s+am\s+rhein|waldshut|singen|friedrichshafen|lindau|bregenz|feldkirch|"
    r"vaduz|schaan|liechtenstein|annemasse|annecy|mulhouse|saint-louis|colmar|como|varese|milano|domodossola)\b",
    re.I,
)

_AT_AMBIGUOUS_CITIES = {"horn", "rum", "haid", "rust", "wals", "lech", "hard", "baden"}
_CH_AMBIGUOUS_CITIES = {"wil", "wald", "cham", "baar", "buchs", "suhr", "muri", "zug", "baden", "bern"}

_AT_CITY_PATTERNS = []
for _k_at in sorted(AT_CITY_COORDS.keys(), key=len, reverse=True):
    if len(_k_at) < 4:
        continue
    if _k_at in _AT_AMBIGUOUS_CITIES:
        _p_at = re.compile(r"\b" + re.escape(_k_at.capitalize()) + r"\b")
    else:
        _p_at = re.compile(r"(?<![A-Za-zÄÖÜäöüß])" + re.escape(_k_at) + r"(?![A-Za-zÄÖÜäöüß])", re.I)
    _AT_CITY_PATTERNS.append((_k_at, _p_at))

_CH_CITY_PATTERNS = []
for _k_ch in sorted(CH_CITY_COORDS.keys(), key=len, reverse=True):
    if len(_k_ch) < 3:
        continue
    if _k_ch in _CH_AMBIGUOUS_CITIES or len(_k_ch) <= 3:
        _p_ch = re.compile(r"\b" + re.escape(_k_ch.capitalize()) + r"\b")
    else:
        _p_ch = re.compile(r"(?<![A-Za-zÄÖÜäöüßÀ-ÿ])" + re.escape(_k_ch) + r"(?![A-Za-zÄÖÜäöüßÀ-ÿ])", re.I)
    _CH_CITY_PATTERNS.append((_k_ch, _p_ch))

_AT_CH_FAKE_CITIES = {
    "österreich", "oesterreich", "austria", "schweiz", "suisse", "svizzera", "switzerland",
    "flohmarkt", "flohmärkte", "trödelmarkt", "brocante", "termin", "termine", "datum",
    "samstag", "sonntag", "freitag", "donnerstag", "mittwoch", "dienstag", "montag",
    "heute", "morgen", "wochenende", "kanton", "bundesland", "alle", "eintritt",
    "veranstalter", "adresse", "infos", "details", "kontakt", "wien umgebung",
    "preis", "kostenlos", "gratis", "ort", "standort", "uhrzeit", "zeit", "programm",
    "beschreibung", "kategorie", "karte", "mehr", "suche", "filter",
    "prix", "lieu", "horaire", "gratuit", "prezzo", "luogo", "orario",
}

_AT_CH_JUNK_TITLE_RE = re.compile(
    r"^(?:termin\s+folgt|termin\s+noch\s+offen|mehr\s+infos?|details|zum\s+markt|"
    r"flohmarkt\s+eintragen|veranstaltung\s+eintragen|alle\s+termine\b.*|"
    r"alle\s+\d+\s+märkte\b.*|seite\s+kanton\b.*|nach\s+oben\b.*|"
    r"weitere\s+termine\s+anzeigen|standort\s+anzeigen|beendet|geöffnet|"
    r"flohmarkt\s+in\s+der\s+schweiz\b.*|flohmärkte\s+nach\s+veranstaltungsart\b.*)$",
    re.I,
)

# Короткий формат даты pikitup.ch (напр. "Sa19Dez", "So 20 Dez")
_COMPACT_DM_RE = re.compile(
    r"\b(?:Mo|Di|Mi|Do|Fr|Sa|So)\s*(\d{1,2})\s*(Jän|Jan|Feb|Mär|Mrz|Apr|Mai|Jun|Jul|Aug|Sep|Okt|Nov|Dez)\b",
    re.I,
)


def find_known_at_city(text: str) -> str:
    if not text:
        return ""
    for k, pat in _AT_CITY_PATTERNS:
        m = pat.search(text)
        if m:
            return AT_CITY_CANONICAL.get(k, _format_de_city_name(m.group(0)))
    return ""


def find_known_ch_city(text: str) -> str:
    if not text:
        return ""
    for k, pat in _CH_CITY_PATTERNS:
        m = pat.search(text)
        if m:
            return CH_CITY_CANONICAL.get(k, _format_de_city_name(m.group(0)))
    return ""


def clean_at_ch_city(raw_city: str, country: str) -> str:
    c = html.unescape(raw_city or "").strip(" ,.-|/:;*")
    c = re.sub(r"\s*\([^)]*\)", "", c).strip(" ,.-|/:;*")
    c = re.split(
        r"\b(?:Österreich|Oesterreich|Austria|Schweiz|Suisse|Svizzera|"
        r"Veranstalter|Flohmarkt|Trödelmarkt|Brocante|Antikmarkt|Weihnachtsmarkt|"
        r"Eintritt|Uhr|Parkplatz|Halle|Messe|AG|BE|BL|BS|FR|GE|GL|GR|JU|LU|NE|NW|OW|SG|SH|SO|SZ|TG|TI|UR|VD|VS|ZG|ZH)\b",
        c,
        flags=re.I,
    )[0].strip(" ,.-|/:;*")
    c = re.sub(r"\s+\d+.*$", "", c).strip(" ,.-|/:;*")
    find_fn = find_known_at_city if country == "AT" else find_known_ch_city
    canon = AT_CITY_CANONICAL if country == "AT" else CH_CITY_CANONICAL
    known = find_fn(c)
    if known:
        return known
    res = c.strip(" ,.-|/:;*")
    if not res or len(res.split()) > 5:
        return ""
    if len(res) > 36:
        cut = res[:36]
        res = (cut.rsplit(" ", 1)[0] if " " in cut else cut).strip(" ,.-|/:;*")
    if not res or len(res) < 2 or res.lower() in _AT_CH_FAKE_CITIES or re.search(r"\d{3,}", res):
        return ""
    if res.lower() in canon:
        return canon[res.lower()]
    return _format_de_city_name(res)


def _is_bad_at_ch_title(title: str) -> bool:
    t = (title or "").strip(" *|/:;-·")
    if len(t) < 4 or len(t) > 145:
        return True
    if BAD_TITLE_RE.fullmatch(t) or CKM_BAD_TITLE_RE.fullmatch(t) or _AT_CH_JUNK_TITLE_RE.fullmatch(t):
        return True
    if GERMAN_DATE_RE.fullmatch(t) or DATE_RANGE_SHORT_RE.fullmatch(t) or TIME_RE.fullmatch(t):
        return True
    if re.fullmatch(r"[\d\s.,:\-–/]+", t):
        return True
    return False


def _parse_compact_date(text: str, ref_year: int) -> date | None:
    m = _COMPACT_DM_RE.search(text or "")
    if not m:
        return None
    day_n = int(m.group(1))
    mon_n = GERMAN_MONTHS.get(m.group(2).lower(), 0)
    if not mon_n or not (1 <= day_n <= 31):
        return None
    today_d = datetime.now(TZ).date()
    yr = today_d.year + 1 if (today_d.month >= 10 and mon_n <= 3) else ref_year
    try:
        return date(yr, mon_n, day_n)
    except ValueError:
        return None


def _parse_flohmarkt_at_time(text: str) -> str:
    t = parse_time(text)
    if t:
        return t
    m = re.search(r"\b([0-2]?\d)(?::([0-5]\d))?\s*[-–]\s*([0-2]?\d)(?::([0-5]\d))?\s*(?:Uhr)?\b", text or "")
    if m:
        h1, m1 = int(m.group(1)), int(m.group(2) or 0)
        h2, m2 = int(m.group(3)), int(m.group(4) or 0)
        if 3 <= h1 <= 22 and 6 <= h2 <= 23 and (h2 > h1 or (h2 == h1 and m2 > m1)):
            return f"{h1:02d}:{m1:02d} – {h2:02d}:{m2:02d}"
    return ""


def _parse_flohmarkt_at(soup: BeautifulSoup, page_url: str, fallback_city: str, ref_year: int) -> list[dict]:
    """Парсер региональных страниц flohmarkt.at/flohmaerkte/<bundesland>."""
    results = []
    seen = set()

    for block in soup.find_all(["article", "tr", "li", "div"]):
        raw_ml = block.get_text("\n", strip=True)
        text = re.sub(r"\s+", " ", raw_ml).strip()
        if len(text) < 25 or len(text) > 750:
            continue
        if block.name == "div" and (len(block.find_all("article")) > 1 or len(block.find_all("tr")) > 2 or len(block.find_all("li")) > 2):
            continue
        if len(block.find_all(["h2", "h3", "h4"])) > 2:
            continue
        if is_spam(text) or AT_FOREIGN_RE.search(text):
            continue

        start_d, end_d = parse_date_span(text, ref_year, max_span_days=90)
        if not start_d:
            continue

        plz = ""
        plz_city = ""
        m_plz = AT_CH_PLZ_CITY_RE.search(text)
        if m_plz:
            plz = m_plz.group(1)
            plz_city = m_plz.group(2)

        city = clean_at_ch_city(find_known_at_city(plz_city) or plz_city or find_known_at_city(text) or fallback_city, "AT")
        if not city:
            continue

        raw_title = ""
        for tag in block.find_all(["h2", "h3", "h4", "strong", "a"]):
            cand = html.unescape(re.sub(r"\s+", " ", tag.get_text(" ", strip=True))).strip(" *|/:;-·")
            if _is_bad_at_ch_title(cand) or cand.lower() == city.lower():
                continue
            if parse_date_span(cand, ref_year)[0] and len(cand) < 42:
                continue
            raw_title = cand
            break

        if not raw_title:
            for ln in [x.strip() for x in raw_ml.splitlines() if x.strip()]:
                if not _is_bad_at_ch_title(ln) and not (parse_date_span(ln, ref_year)[0] and len(ln) < 42):
                    raw_title = ln
                    break

        if not raw_title:
            raw_title = f"Flohmarkt {city}"

        # Убираем служебный хвост "in 4020 Linz" из заголовка flohmarkt.at
        raw_title = re.sub(r"\s+in\s+[1-9]\d{3}\s+[^,;|]+$", "", raw_title, flags=re.I).strip(" ,.-–—")
        if len(raw_title) < 4:
            raw_title = f"Flohmarkt {city}"

        cat = classify_category(f"{raw_title} {text}", "flohmarkt", title=raw_title) or "flohmarkt"
        def_prefix = {"christmas": "Weihnachtsmarkt", "kids": "Kinderflohmarkt", "farmers": "Bauernmarkt", "craft": "Kunsthandwerkermarkt"}.get(cat, "Flohmarkt")
        title = sanitize_title(raw_title, city, default_prefix=def_prefix)
        street_hint = extract_clean_street(text, city=city)
        venue = build_clean_venue(text, plz, city, street_hint, title=title)
        ev_u = event_link(block, page_url) or page_url

        key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
        if key in seen:
            continue
        seen.add(key)
        results.append({
            "title": title,
            "city": city,
            "country": "AT",
            "plz": plz,
            "venue": venue or city,
            "date": start_d,
            "end_date": end_d or start_d,
            "time": _parse_flohmarkt_at_time(raw_ml),
            "indoor": detect_indoor(f"{title} {text}"),
            "category": cat,
            "description": "",
            "source": "flohmarkt.at",
            "url": ev_u,
            "raw_text": text[:400],
        })
    return results


def _parse_at_ch_mft_or_krencky(
    soup: BeautifulSoup,
    country: str,
    source_domain: str,
    page_url: str,
    ref_year: int,
) -> list[dict]:
    """Парсер разделов AT / CH на meine-flohmarkt-termine.de и krencky24.de (4-значные индексы)."""
    results = []
    seen = set()
    find_city_fn = find_known_at_city if country == "AT" else find_known_ch_city
    foreign_re = AT_FOREIGN_RE if country == "AT" else CH_FOREIGN_RE

    for block in soup.find_all(["article", "li", "tr", "div"]):
        raw_ml = block.get_text("\n", strip=True)
        text = re.sub(r"\s+", " ", raw_ml).strip()
        if len(text) < 26 or len(text) > 1000:
            continue
        if block.name == "div" and (len(block.find_all("article")) > 1 or len(block.find_all("li")) > 2):
            continue
        if is_spam(text) or foreign_re.search(text):
            continue

        start_d, end_d = parse_date_span(text, ref_year, max_span_days=95)
        if not start_d:
            continue

        m_plz = AT_CH_PLZ_CITY_RE.search(text)
        if not m_plz:
            continue
        plz = m_plz.group(1)
        after_plz = re.split(r"\bVeranstalter\s*:|,", m_plz.group(2))[0]
        city = clean_at_ch_city(find_city_fn(after_plz) or after_plz or find_city_fn(text), country)
        if not city:
            continue

        raw_title = ""
        for tag in block.find_all(["h2", "h3", "h4", "strong", "a"]):
            cand = html.unescape(re.sub(r"\s+", " ", tag.get_text(" ", strip=True))).strip(" *|/:;-·")
            if _is_bad_at_ch_title(cand) or plz in cand or cand.lower() == city.lower():
                continue
            if parse_date_span(cand, ref_year)[0] and len(cand) < 42:
                continue
            raw_title = cand
            break
        if not raw_title:
            raw_title = f"Flohmarkt {city}"

        cat = classify_category(f"{raw_title} {text}", "flohmarkt", title=raw_title) or "flohmarkt"
        def_prefix = {"christmas": "Weihnachtsmarkt", "kids": "Kinderflohmarkt", "farmers": "Bauernmarkt", "craft": "Kunsthandwerkermarkt"}.get(cat, "Flohmarkt")
        street_hint = extract_clean_street(text, city=city)
        title = sanitize_title(raw_title, city, street_hint, default_prefix=def_prefix)
        venue = build_clean_venue(text, plz, city, street_hint, title=title)
        ev_u = event_link(block, page_url) or ("" if _is_bare_aggregator_url(page_url) else page_url)

        key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
        if key in seen:
            continue
        seen.add(key)
        results.append({
            "title": title,
            "city": city,
            "country": country,
            "plz": plz,
            "venue": venue or city,
            "date": start_d,
            "end_date": end_d or start_d,
            "time": parse_time(raw_ml),
            "indoor": detect_indoor(f"{title} {text}"),
            "category": cat,
            "description": "",
            "source": source_domain,
            "url": ev_u,
            "raw_text": text[:400],
        })
    return results


def _parse_christkindlmaerkte_at(soup: BeautifulSoup, page_url: str, ref_year: int) -> list[dict]:
    """Парсер рождественских ярмарок Австрии на christkindlmaerkte.com/oesterreich/<bundesland>/."""
    results = []
    seen = set()

    for block in soup.find_all(["article", "tr", "li", "div", "section"]):
        if len(block.find_all("article")) > 1 or len(block.find_all("tr")) > 2:
            continue
        if block.name in ("div", "section") and (block.find("article") is not None or len(block.find_all("li")) > 2):
            continue
        if len(block.find_all(["h2", "h3", "h4"])) > 2:
            continue

        raw_ml = block.get_text("\n", strip=True)
        text = re.sub(r"\s+", " ", raw_ml).strip()
        if len(text) < 22 or len(text) > 1000:
            continue
        low = text.lower()
        if "beendet" in low or "termin noch offen" in low or is_spam(text) or AT_FOREIGN_RE.search(text):
            continue

        start_d, end_d = parse_date_span(text, ref_year, max_span_days=95)
        if not start_d:
            continue

        plz = ""
        plz_city = ""
        m_plz = AT_CH_PLZ_CITY_RE.search(text)
        if m_plz:
            plz = m_plz.group(1)
            plz_city = m_plz.group(2)

        city = clean_at_ch_city(find_known_at_city(plz_city) or plz_city or find_known_at_city(text), "AT")
        if not city:
            continue

        raw_title = ""
        for tag in block.find_all(["h2", "h3", "h4", "strong", "a"]):
            cand = html.unescape(re.sub(r"\s+", " ", tag.get_text(" ", strip=True))).strip(" *|/:;-·")
            if _is_bad_at_ch_title(cand) or cand.lower() == city.lower():
                continue
            if plz and cand.startswith(plz):
                continue
            cand_clean = GERMAN_DATE_RE.split(cand)[0]
            cand_clean = DATE_RANGE_SHORT_RE.split(cand_clean)[0]
            cand_clean = AT_CH_PLZ_CITY_RE.split(cand_clean)[0].strip(" *|/:;-·(,")
            if not _is_bad_at_ch_title(cand_clean) and cand_clean.lower() != city.lower():
                raw_title = cand_clean
                break

        if not raw_title:
            raw_title = f"Weihnachtsmarkt {city}"

        street_hint = extract_clean_street(text, city=city)
        title = sanitize_title(raw_title, city, street_hint, default_prefix="Weihnachtsmarkt")
        venue = build_clean_venue(text, plz, city, street_hint, title=title)
        ev_u = event_link(block, page_url) or page_url

        key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
        if key in seen:
            continue
        seen.add(key)
        results.append({
            "title": title,
            "city": city,
            "country": "AT",
            "plz": plz,
            "venue": venue or city,
            "date": start_d,
            "end_date": end_d or start_d,
            "time": parse_time(raw_ml),
            "indoor": detect_indoor(f"{title} {text}"),
            "category": "christmas",
            "description": "",
            "source": "christkindlmaerkte.com",
            "url": ev_u,
            "raw_text": text[:450],
        })
    return results


def _parse_ch_generic(
    soup: BeautifulSoup,
    default_cat: str,
    source_domain: str,
    page_url: str,
    ref_year: int,
    strict_market: bool = False,
) -> list[dict]:
    """Универсальный парсер швейцарских каталогов (trovas.ch, thevintagemarketguide.com, pikitup.ch, fleafind.ch)."""
    results = []
    seen = set()
    seen_url_date = set()

    # 1. JSON-LD Event (если сайт отдаёт schema.org)
    for script_tag in soup.find_all("script", type="application/ld+json"):
        try:
            raw_json = script_tag.string or script_tag.get_text()
            if not raw_json:
                continue
            data = json.loads(raw_json)
            for node in _extract_jsonld_event_nodes(data):
                if not isinstance(node, dict) or "Event" not in str(node.get("@type", "")):
                    continue
                raw_title = html.unescape(re.sub(r"\s+", " ", str(node.get("name", "")))).strip()
                desc = re.sub(r"\s+", " ", str(node.get("description", ""))).strip()
                combined = f"{raw_title} {desc}"
                if _is_bad_at_ch_title(raw_title) or is_spam(combined, title=raw_title) or CH_FOREIGN_RE.search(combined):
                    continue
                try:
                    start_d = date.fromisoformat(str(node.get("startDate", ""))[:10])
                    end_raw = str(node.get("endDate", ""))[:10]
                    end_d = date.fromisoformat(end_raw) if end_raw else start_d
                except ValueError:
                    continue

                loc_obj = node.get("location") or {}
                loc_name = loc_obj.get("name", "") if isinstance(loc_obj, dict) else ""
                addr_obj = loc_obj.get("address", {}) if isinstance(loc_obj, dict) else {}
                city_cand = str(addr_obj.get("addressLocality", "")).strip() if isinstance(addr_obj, dict) else ""
                plz_cand = re.sub(r"\D+", "", str(addr_obj.get("postalCode", "")))[:4] if isinstance(addr_obj, dict) else ""
                street_str = str(addr_obj.get("streetAddress", "")).strip() if isinstance(addr_obj, dict) else str(addr_obj)
                city = clean_at_ch_city(find_known_ch_city(f"{city_cand} {loc_name} {combined}") or city_cand, "CH")
                if not city:
                    continue

                cat = classify_category(combined, "" if strict_market else default_cat, title=raw_title)
                if not cat:
                    continue
                title = sanitize_title(raw_title, city, default_prefix="Flohmarkt")
                venue_parts = [p for p in (loc_name, street_str, f"{plz_cand} {city}".strip()) if p]
                venue = ", ".join(dict.fromkeys(venue_parts))[:120] or city

                ev_url_ld = jsonld_event_url(node, page_url)
                norm_u_ld = ev_url_ld.rstrip("/").lower() if ev_url_ld and ev_url_ld.rstrip("/") != page_url.rstrip("/") else ""
                u_key_ld = (norm_u_ld, start_d.isoformat()) if norm_u_ld else None
                key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
                if key not in seen and not (u_key_ld and u_key_ld in seen_url_date):
                    seen.add(key)
                    if u_key_ld:
                        seen_url_date.add(u_key_ld)
                    results.append({
                        "title": title,
                        "city": city,
                        "country": "CH",
                        "plz": plz_cand,
                        "venue": venue,
                        "date": start_d,
                        "end_date": end_d if end_d >= start_d else start_d,
                        "time": parse_time(f"{node.get('startDate', '')} {combined}"),
                        "indoor": detect_indoor(combined),
                        "category": cat,
                        "description": "",
                        "source": source_domain,
                        "url": ev_url_ld,
                        "raw_text": combined[:400],
                    })
        except Exception:
            continue

    # 2. HTML-карточки, строки таблиц и ссылки-карточки
    for block in soup.find_all(["article", "li", "tr", "div", "a"]):
        raw_ml = block.get_text("\n", strip=True)
        text = re.sub(r"\s+", " ", raw_ml).strip()
        if len(text) < 18 or len(text) > 750:
            continue
        if len(block.find_all(["h2", "h3", "h4"])) > 2:
            continue
        if block.name == "div" and (len(block.find_all("article")) > 1 or len(block.find_all("li")) > 2):
            continue
        low = text.lower()
        if "termin folgt" in low or "beendet" in low or is_spam(text) or CH_FOREIGN_RE.search(text):
            continue

        start_d, end_d = parse_date_span(text, ref_year, max_span_days=120)
        if not start_d:
            d_cmp = _parse_compact_date(text, ref_year)
            if d_cmp:
                start_d = end_d = d_cmp
        if not start_d:
            continue

        plz = ""
        plz_city = ""
        m_plz = AT_CH_PLZ_CITY_RE.search(text)
        if m_plz:
            plz = m_plz.group(1)
            plz_city = m_plz.group(2)

        city = clean_at_ch_city(find_known_ch_city(plz_city) or plz_city or find_known_ch_city(text), "CH")
        if not city:
            continue

        raw_title = ""
        for tag in block.find_all(["h2", "h3", "h4", "strong", "a"]):
            cand = html.unescape(re.sub(r"\s+", " ", tag.get_text(" ", strip=True))).strip(" *|/:;-·")
            cand = re.sub(r"^\d{1,2}\.\d{1,2}\.20\d{2}\s+(?:\d{1,2}:\d{2}\s*[-–]\s*\d{1,2}:\d{2}\s+)?", "", cand).strip(" *|/:;-·")
            if _is_bad_at_ch_title(cand) or cand.lower() == city.lower():
                continue
            if parse_date_span(cand, ref_year)[0] and len(cand) < 42:
                continue
            raw_title = cand
            break

        if not raw_title:
            for ln in [x.strip() for x in raw_ml.splitlines() if x.strip()]:
                ln_clean = re.sub(r"^\d{1,2}\.\d{1,2}\.20\d{2}\s+(?:\d{1,2}:\d{2}\s*[-–]\s*\d{1,2}:\d{2}\s+)?", "", ln).strip(" *|/:;-·")
                if _is_bad_at_ch_title(ln_clean) or ln_clean.lower() == city.lower():
                    continue
                if parse_date_span(ln_clean, ref_year)[0] and len(ln_clean) < 42:
                    continue
                if _COMPACT_DM_RE.fullmatch(ln_clean):
                    continue
                raw_title = ln_clean
                break

        if not raw_title:
            if not strict_market:
                raw_title = f"Flohmarkt {city}"
            else:
                continue

        # Вычищаем приклеенную дату/город в конце строки на thevintagemarketguide.com
        raw_title = re.sub(r"\s+(?:\d{1,2}\.\s*[A-Za-zÄÖÜäöüß]+\.?(?:\s+20\d{2})?)\s*$", "", raw_title).strip(" ,.-–—")
        if _is_bad_at_ch_title(raw_title):
            continue

        cat = classify_category(f"{raw_title} {text}", "" if strict_market else default_cat, title=raw_title)
        if not cat:
            continue

        def_prefix = {"christmas": "Weihnachtsmarkt", "kids": "Kinderflohmarkt", "farmers": "Wochenmarkt", "craft": "Kunsthandwerkermarkt"}.get(cat, "Flohmarkt")
        street_hint = extract_clean_street(text, city=city)
        title = sanitize_title(raw_title, city, street_hint, default_prefix=def_prefix)
        venue = build_clean_venue(text, plz, city, street_hint, title=title)
        ev_u = event_link(block, page_url) or page_url

        norm_u = ev_u.rstrip("/").lower() if ev_u and ev_u.rstrip("/") != page_url.rstrip("/") else ""
        u_key = (norm_u, start_d.isoformat()) if norm_u else None
        key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
        if key in seen or (u_key and u_key in seen_url_date):
            continue
        seen.add(key)
        if u_key:
            seen_url_date.add(u_key)
        results.append({
            "title": title,
            "city": city,
            "country": "CH",
            "plz": plz,
            "venue": venue or city,
            "date": start_d,
            "end_date": end_d or start_d,
            "time": parse_time(raw_ml),
            "indoor": detect_indoor(f"{title} {text}"),
            "category": cat,
            "description": "",
            "source": source_domain,
            "url": ev_u,
            "raw_text": text[:400],
        })
    return results


def _parse_noe_farmers_at(soup: BeautifulSoup, page_url: str, ref_year: int) -> list[dict]:
    """Парсер календаря фермерских рынков Нижней Австрии (veranstaltungen.niederoesterreich.at)."""
    results = []
    seen = set()
    for block in soup.find_all(["article", "li", "div"]):
        raw_ml = block.get_text("\n", strip=True)
        text = re.sub(r"\s+", " ", raw_ml).strip()
        if len(text) < 25 or len(text) > 650:
            continue
        if block.name == "div" and (len(block.find_all("article")) > 1 or len(block.find_all("li")) > 2):
            continue
        low = text.lower()
        if "bauernmarkt" not in low and "wochenmarkt" not in low and "genussmarkt" not in low:
            continue
        if "mostheuriger" in low or is_spam(text):
            continue

        start_d, end_d = parse_date_span(text, ref_year, max_span_days=90)
        if not start_d:
            continue

        plz = ""
        plz_city = ""
        m_plz = AT_CH_PLZ_CITY_RE.search(text)
        if m_plz:
            plz = m_plz.group(1)
            plz_city = m_plz.group(2)
        city = clean_at_ch_city(find_known_at_city(plz_city) or plz_city or find_known_at_city(text), "AT")
        if not city:
            continue

        raw_title = ""
        for tag in block.find_all(["h2", "h3", "h4", "strong", "a"]):
            cand = html.unescape(re.sub(r"\s+", " ", tag.get_text(" ", strip=True))).strip(" *|/:;-·")
            if not _is_bad_at_ch_title(cand) and cand.lower() != city.lower():
                raw_title = cand
                break
        if not raw_title:
            raw_title = f"Bauernmarkt {city}"

        street_hint = extract_clean_street(text, city=city)
        title = sanitize_title(raw_title, city, street_hint, default_prefix="Bauernmarkt")
        venue = build_clean_venue(text, plz, city, street_hint, title=title)
        ev_u = event_link(block, page_url) or page_url

        key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
        if key in seen:
            continue
        seen.add(key)
        results.append({
            "title": title,
            "city": city,
            "country": "AT",
            "plz": plz,
            "venue": venue or city,
            "date": start_d,
            "end_date": end_d or start_d,
            "time": parse_time(raw_ml),
            "indoor": detect_indoor(text),
            "category": "farmers",
            "description": "",
            "source": "veranstaltungen.niederoesterreich.at",
            "url": ev_u,
            "raw_text": text[:400],
        })
    return results


def _find_flohmarkt_at_next_page(soup: BeautifulSoup, page_url: str) -> str:
    base_host = urlparse(page_url).netloc.lower()
    for a in soup.find_all("a", href=True):
        txt = a.get_text(" ", strip=True)
        href = a["href"].strip()
        if txt == "2" and href and not href.startswith(("#", "javascript:")):
            full = urljoin(page_url, href).split("#")[0]
            if urlparse(full).netloc.lower() == base_host and full != page_url:
                return full
    return ""


def _collect_at_or_ch(target_cc: str, today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает сырые события для Австрии (AT) или Швейцарии (CH)."""
    raw_items: list[dict] = []
    ref_year = today.year
    sources = list(AT_SOURCES if target_cc == "AT" else CH_SOURCES)
    if target_cc == "AT" and today.month in (10, 11, 12, 1):
        for slug in AT_STATE_SLUGS:
            sources.append(("at_ckm", "christmas", f"https://christkindlmaerkte.com/oesterreich/{slug}/", ""))

    stat_key = "at_sources" if target_cc == "AT" else "ch_sources"
    st = source_stats.setdefault(stat_key, {"ok_urls": 0, "total_urls": 0, "raw_found": 0})
    succeeded_domains: set[str] = set()
    failed_domains: set[str] = set()

    for mode, def_cat, url, fallback_city in sources:
        urls_to_fetch = [url]
        idx = 0
        paginated = False
        while idx < len(urls_to_fetch):
            fetch_url = urls_to_fetch[idx]
            idx += 1
            st["total_urls"] += 1
            domain = urlparse(fetch_url).netloc.lower().removeprefix("www.")
            try:
                resp = http_get(fetch_url, timeout=22)
                if resp is not None and resp.status_code == 200:
                    st["ok_urls"] += 1
                    soup = BeautifulSoup(resp.text, "html.parser")
                    if mode == "at_flohmarkt_at":
                        items = _parse_flohmarkt_at(soup, fetch_url, fallback_city, ref_year)
                        if not paginated and items:
                            paginated = True
                            p2 = _find_flohmarkt_at_next_page(soup, fetch_url)
                            if p2 and p2 not in urls_to_fetch:
                                urls_to_fetch.append(p2)
                    elif mode == "at_ckm":
                        items = _parse_christkindlmaerkte_at(soup, fetch_url, ref_year)
                    elif mode == "at_noe_farmers":
                        items = _parse_noe_farmers_at(soup, fetch_url, ref_year)
                    elif mode in ("at_mft", "at_krencky", "ch_mft", "ch_krencky"):
                        items = _parse_at_ch_mft_or_krencky(soup, target_cc, domain, fetch_url, ref_year)
                    else:
                        items = _parse_ch_generic(soup, def_cat, domain, fetch_url, ref_year)
                    if items:
                        succeeded_domains.add(domain)
                    else:
                        failed_domains.add(domain)
                    st["raw_found"] += len(items)
                    raw_items.extend(items)
                    print(f"[ok]   {target_cc.lower()}_market ({fetch_url}) -> найдено {len(items)}")
                else:
                    failed_domains.add(domain)
                    print(f"[skip] {target_cc.lower()}_market ({fetch_url}) -> HTTP {resp.status_code if resp is not None else 'ERR'}")
            except Exception as exc:
                failed_domains.add(domain)
                print(f"[err]  {target_cc.lower()}_market ({fetch_url}) -> {exc}")
            time.sleep(0.25)

    # Сохраняем актуальные будущие события из прошлой базы, если какой-то домен временно не ответил
    truly_failed = failed_domains - succeeded_domains
    if truly_failed:
        try:
            prev_events = load_existing_sharded_events()
            kept_by_src: dict[str, int] = {}
            for pev in prev_events:
                if (pev.get("country") or "DE").upper() != target_cc:
                    continue
                psrc = (pev.get("source") or "").lower().removeprefix("www.")
                if psrc not in truly_failed or pev.get("weekly") or pev.get("spots") or pev.get("dk") == "xmas_city":
                    continue
                try:
                    p_start = date.fromisoformat(str(pev.get("date", ""))[:10])
                    p_end = date.fromisoformat(str(pev.get("endDate") or pev.get("date", ""))[:10])
                except ValueError:
                    continue
                if p_end < today or p_start > max_date:
                    continue
                p_u = str(pev.get("u") or "").strip()
                if p_u and not p_u.startswith(("http://", "https://")):
                    p_u = "https://" + p_u
                item = {
                    "title": pev.get("title") or "",
                    "city": pev.get("city") or "",
                    "country": target_cc,
                    "plz": "",
                    "venue": pev.get("venue") or pev.get("city") or "",
                    "date": p_start,
                    "end_date": p_end,
                    "time": pev.get("time") or "",
                    "indoor": bool(pev.get("indoor")),
                    "category": pev.get("category") or "flohmarkt",
                    "description": pev.get("description") or "",
                    "source": psrc,
                    "url": p_u,
                    "raw_text": pev.get("title") or "",
                }
                if pev.get("lat") is not None and pev.get("lng") is not None:
                    item["preset_coords"] = (float(pev["lat"]), float(pev["lng"]))
                raw_items.append(item)
                kept_by_src[psrc] = kept_by_src.get(psrc, 0) + 1
            for k_src, k_cnt in sorted(kept_by_src.items()):
                print(f"[keep] {target_cc.lower()}_market ({k_src}) -> сохранено {k_cnt} актуальных событий из прошлой базы")
        except Exception as exc:
            print(f"[warn] Не удалось подхватить кэш для {sorted(truly_failed)}: {exc}")

    # Проверенные сезонные ярмарки
    for m_cc, m_city, m_title, m_venue, m_cat, m_indoor, m_time, m_start, m_end, m_src, m_url in MANUAL_AT_CH_EVENTS:
        if m_cc != target_cc:
            continue
        try:
            m_start_d = date.fromisoformat(m_start)
            m_end_d = date.fromisoformat(m_end)
        except (ValueError, TypeError) as exc:
            print(f"[warn] MANUAL_AT_CH_EVENTS: некорректная дата для '{m_title}' ({m_start}..{m_end}): {exc}")
            continue
        if m_end_d < m_start_d:
            m_end_d = m_start_d
        raw_items.append({
            "title": m_title,
            "city": m_city,
            "country": m_cc,
            "plz": "",
            "venue": m_venue,
            "date": m_start_d,
            "end_date": m_end_d,
            "time": m_time,
            "indoor": m_indoor,
            "category": m_cat,
            "description": "",
            "source": m_src,
            "url": m_url,
            "raw_text": m_title,
        })

    # Регулярные еженедельные рынки и культовые барахолки (на 28 дней вперёд)
    for w_cc, w_city, w_title, w_venue, w_cat, w_dow, w_time, w_indoor, w_src, w_url in AT_CH_WEEKLY_EVENTS:
        if w_cc != target_cc:
            continue
        if not isinstance(w_dow, int) or not (0 <= w_dow <= 6):
            print(f"[warn] AT_CH_WEEKLY_EVENTS: некорректный день недели ({w_dow}) для '{w_title}'")
            continue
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
                    "indoor": w_indoor,
                    "category": w_cat,
                    "weekly": (w_cat == "farmers"),
                    "description": "",
                    "source": w_src,
                    "url": w_url,
                    "raw_text": w_title,
                })

    return raw_items


def collect_at(today: date, max_date: date, source_stats: dict) -> list[dict]:
    return _collect_at_or_ch("AT", today, max_date, source_stats)


def collect_ch(today: date, max_date: date, source_stats: dict) -> list[dict]:
    return _collect_at_or_ch("CH", today, max_date, source_stats)
