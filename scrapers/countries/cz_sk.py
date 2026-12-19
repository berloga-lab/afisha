"""Парсеры и сборщики мероприятий для Чехии (CZ) и Словакии (SK)."""

import json
import re
import time
from datetime import date, datetime, timedelta
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from scrapers.core import (
    TZ,
    _is_bare_aggregator_url,
    classify_category,
    detect_indoor,
    event_link,
    http_get,
    is_spam,
    jsonld_event_url,
    parse_date_span,
    parse_time,
    register_country,
    sanitize_title,
)
from scrapers.countries.cz_sk_data import (
    CZ_CITY_CANONICAL,
    CZ_CITY_COORDS,
    CZ_OSM_REGIONS,
    CZ_PLZ2_COORDS,
    CZ_POLYGON,
    CZ_SOURCES,
    CZ_SK_WEEKLY_EVENTS,
    MANUAL_CZ_SK_EVENTS,
    SK_CITY_CANONICAL,
    SK_CITY_COORDS,
    SK_OSM_REGIONS,
    SK_PLZ2_COORDS,
    SK_POLYGON,
    SK_SOURCES,
)

# Регистрируем Чехию и Словакию в едином реестре при импорте модуля
register_country(
    "CZ",
    {
        "name": "Czechia",
        "bounds": (48.55, 51.06, 12.09, 18.86),
        "city_coords": CZ_CITY_COORDS,
        "canonical_cities": CZ_CITY_CANONICAL,
        "plz_coords": CZ_PLZ2_COORDS,
        "default_osm_title": "Tržiště",
        "xmas_city_prefix": "Vánoční trhy",
        "min_fallback": 10,
    },
    polygon=CZ_POLYGON,
    osm_regions=CZ_OSM_REGIONS,
)

register_country(
    "SK",
    {
        "name": "Slovakia",
        "bounds": (47.73, 49.62, 16.83, 22.57),
        "city_coords": SK_CITY_COORDS,
        "canonical_cities": SK_CITY_CANONICAL,
        "plz_coords": SK_PLZ2_COORDS,
        "default_osm_title": "Trhovisko",
        "xmas_city_prefix": "Vianočné trhy",
        "min_fallback": 5,
    },
    polygon=SK_POLYGON,
    osm_regions=SK_OSM_REGIONS,
)

# Предкомпилированные паттерны городов CZ и SK (от длинных названий к коротким)
_CZ_CITY_PATTERNS = [
    (k, re.compile(r"(?<![A-Za-zÀ-ž])" + re.escape(k) + r"(?![A-Za-zÀ-ž])", re.I))
    for k in sorted(CZ_CITY_COORDS.keys(), key=len, reverse=True)
    if len(k) >= 4
]
_SK_CITY_PATTERNS = [
    (k, re.compile(r"(?<![A-Za-zÀ-ž])" + re.escape(k) + r"(?![A-Za-zÀ-ž])", re.I))
    for k in sorted(SK_CITY_COORDS.keys(), key=len, reverse=True)
    if len(k) >= 4
]

# PSČ в Чехии и Словакии: 5 цифр (19000 или 190 00, 949 01)
CZ_SK_PSC_CITY_RE = re.compile(
    r"\b([0-9]{3}\s?[0-9]{2})\s+([A-ZÁČĎÉĚÍĽĹŇÓÔŘŠŤÚŮÝŽ][A-Za-zÁČĎÉĚÍĽĹŇÓÔŘŠŤÚŮÝŽáčďéěíľĺňóôřšťúůýž\- ]{2,36})"
)

CZ_SK_JUNK_TITLE_RE = re.compile(
    r"^(?:zobrazit\s+více|zobrazit\s+v\s+mapě|reklama|súhlasím|nesúhlasím|registrovať\s+sa|"
    r"zistiť\s+viac|kontakt|cookies?|archiv|archív|staršie\s+podujatia|poslať\s+tip|"
    r"více\s+informací|viac\s+informácií|detail|mapa|filtr|hledat|hľadať|domov|domů|program|"
    r"cena\s+zlata|cena\s+striebra|kalendář|kalendár|chystáme|dnes|zajtra|všetky\s+udalosti|"
    r"přidat\s+trh|přidat\s+akci|vybrat\s+město|mimo\s+sezónu|termín\s*neznáme|termín\s+nevyhlášen|"
    r"všechny\s+trhy|trhy\s+v\s+určitý\s+den|pravidelný\s+termín|potvrzeno\s+na\s+webu.*)$",
    re.I,
)

_CZ_SK_FAKE_CITIES = {
    "datum", "dátum", "adresa", "okres", "reklama", "sobota", "neděle", "nedeľa",
    "pátek", "piatok", "čtvrtek", "štvrtok", "středa", "streda", "úterý", "utorok",
    "pondělí", "pondelok", "bleší", "blší", "trhy", "burza", "jarmark", "jarmok",
    "slovensko", "česko", "česká republika", "slovenská republika", "program",
}

_SK_MARKET_STRICT_RE = re.compile(
    r"(?:trh|tržnic|burz|blš[áa]k|blš[íi]|jarmok|jarmark|starožitn|vianočn|vánočn|advent|"
    r"street\s*food|remesel|řemesl|dizajn|hand\s*made|bazar|bazár|farmář|farmár|bleš[íi]|bleš[áa]k)",
    re.I,
)

_CZ_SHORT_MONTHS = {
    "led": 1, "úno": 2, "uno": 2, "bře": 3, "bre": 3, "dub": 4,
    "kvě": 5, "kve": 5, "čvn": 6, "cvn": 6, "čvc": 7, "cvc": 7,
    "srp": 8, "zář": 9, "zar": 9, "říj": 10, "rij": 10, "lis": 11, "pro": 12,
}
_CZ_SHORT_MON_PAT = "|".join(_CZ_SHORT_MONTHS.keys())
_MAPAFAREM_DATE_RE = re.compile(
    r"(?:^|\s)(?:po|út|ut|st|čt|ct|pá|pa|so|ne)\s*(\d{1,2})\s*(" + _CZ_SHORT_MON_PAT + r")(?![a-záčďéěíňóřšťúůýž])",
    re.I,
)
_MEC_DATE_RE = re.compile(
    r"\b(" + _CZ_SHORT_MON_PAT + r")\.?\s+(\d{1,2})\.?\s+(20\d{2})\b",
    re.I,
)

_CZ_SK_WEEKDAY_DATE_RE = re.compile(
    r"^(?:pondělí|úterý|středa|čtvrtek|pátek|sobota|neděle|"
    r"pondelok|utorok|streda|štvrtok|piatok|nedeľa|dnes|zajtra|zítra)\s+\d{1,2}\.",
    re.I,
)
_CZ_SK_URL_ONLY_RE = re.compile(r"^(?:https?://|www\.)\S+$|^[\w.-]+\.(?:cz|sk|com|eu)$", re.I)


def find_known_cz_city(text: str) -> str:
    if not text:
        return ""
    low = text.lower()
    decl_map = (
        ("praze", "Praha"),
        ("brně", "Brno"),
        ("brne", "Brno"),
        ("plzni", "Plzeň"),
        ("ostravě", "Ostrava"),
        ("ostrave", "Ostrava"),
        ("olomouci", "Olomouc"),
        ("liberci", "Liberec"),
        ("budějovicích", "České Budějovice"),
        ("pardubicích", "Pardubice"),
        ("králové", "Hradec Králové"),
        ("zlíně", "Zlín"),
        ("zline", "Zlín"),
        ("jihlavě", "Jihlava"),
        ("berouně", "Beroun"),
        ("rožnově", "Rožnov pod Radhoštěm"),
        ("jičíně", "Nový Jičín"),
        ("kyjově", "Kyjov"),
        ("blanenské", "Blansko"),
        ("mělnické", "Mělník"),
        ("benešovské", "Benešov"),
        ("dobříšské", "Dobříš"),
        ("znojemské", "Znojmo"),
        ("sobotecký", "Sobotka"),
    )
    for form, canon in decl_map:
        if form in low:
            return canon
    for k, pat in _CZ_CITY_PATTERNS:
        m = pat.search(text)
        if m:
            return CZ_CITY_CANONICAL.get(k, m.group(0)[0].upper() + m.group(0)[1:])
    return ""


def find_known_sk_city(text: str) -> str:
    if not text:
        return ""
    low = text.lower()
    decl_map = (
        ("bratislave", "Bratislava"),
        ("bratislavsk", "Bratislava"),
        ("košiciach", "Košice"),
        ("kosiciach", "Košice"),
        ("žiline", "Žilina"),
        ("ziline", "Žilina"),
        ("nitre", "Nitra"),
        ("nitriansk", "Nitra"),
        ("trnave", "Trnava"),
        ("trenčíne", "Trenčín"),
        ("trencine", "Trenčín"),
        ("prešove", "Prešov"),
        ("presove", "Prešov"),
        ("prešovsk", "Prešov"),
        ("banskej bystrici", "Banská Bystrica"),
        ("poprade", "Poprad"),
        ("zvolene", "Zvolen"),
        ("martine", "Martin"),
        ("piešťanoch", "Piešťany"),
        ("komárne", "Komárno"),
        ("michalovciach", "Michalovce"),
    )
    for form, canon in decl_map:
        if form in low:
            return canon
    for k, pat in _SK_CITY_PATTERNS:
        m = pat.search(text)
        if m:
            return SK_CITY_CANONICAL.get(k, m.group(0)[0].upper() + m.group(0)[1:])
    return ""


def clean_cz_sk_city(raw_city: str, country: str) -> str:
    c = re.sub(r"\s*\([^)]*\)", "", raw_city or "").strip(" ,.-|/:;")
    c = re.split(
        r"\b(?:okres|kraj|ČR|SR|CZ|SK|Upřesnění|Adresa|Datum|Dátum|Kontakt|bleší|blší|burza|trhy)\b",
        c,
        flags=re.I,
    )[0].strip(" ,.-|/:;")
    c = re.sub(r"\s+\d{1,2}$", "", c).strip()
    c = re.sub(r"-(?:město|mesto|venkov|vidiek|sever|jih|východ|západ|střed|stred)$", "", c, flags=re.I).strip()
    find_fn = find_known_cz_city if country == "CZ" else find_known_sk_city
    canon_map = CZ_CITY_CANONICAL if country == "CZ" else SK_CITY_CANONICAL
    known = find_fn(c)
    if known:
        return known
    res = c[:36].strip(" ,.-|/:;")
    if not res or res.lower() in _CZ_SK_FAKE_CITIES or re.search(r"\d{3,}", res):
        return ""
    if res.isupper() and len(res) > 2:
        res = res.title()
    return canon_map.get(res.lower(), res)


def _detect_cz_or_sk(text: str, plz: str, default_country: str) -> str:
    """Надёжно различает Чехию и Словакию на общих CZ/SK каталогах (zberatelom.sk, hobbyvystaviste.cz)."""
    t = text or ""
    if re.search(r"(?:,\s*CZ\b|\(CZ\)|\bČR\b|Česká\s+republika)", t):
        return "CZ"
    if re.search(r"(?:,\s*SK\b|\(SK\)|\bSR\b|Slovenská\s+republika|Slovensko)", t):
        return "SK"
    p_digits = re.sub(r"\D+", "", plz or "")
    if len(p_digits) == 5:
        if p_digits[0] in ("0", "8", "9"):
            return "SK"
        if p_digits[0] in ("1", "2", "3", "4", "5", "6", "7"):
            return "CZ"
    has_sk = bool(find_known_sk_city(t))
    has_cz = bool(find_known_cz_city(t))
    if has_sk and not has_cz:
        return "SK"
    if has_cz and not has_sk:
        return "CZ"
    return default_country


def _is_bad_cz_sk_title(title: str) -> bool:
    t = (title or "").strip(" *|/:;-·")
    if len(t) < 4 or len(t) > 150:
        return True
    if CZ_SK_JUNK_TITLE_RE.fullmatch(t):
        return True
    if _CZ_SK_URL_ONLY_RE.fullmatch(t):
        return True
    if _CZ_SK_WEEKDAY_DATE_RE.match(t) and len(t) < 42:
        return True
    if re.fullmatch(r"[\d\s.,:\-–/]+", t):
        return True
    if re.match(r"^(?:Datum|Dátum|Adresa|Kde|Upřesnění|Okres|GPS)\s*:", t, re.I):
        return True
    return False


def _looks_like_address(cand: str, addr_raw: str) -> bool:
    """Проверяет, что строка является почтовым адресом, а не названием ярмарки/барахолки."""
    c = (cand or "").strip()
    if not c:
        return True
    if addr_raw and (c.lower() == addr_raw.lower() or c.lower() in addr_raw.lower() or addr_raw.lower() in c.lower()):
        return True
    if CZ_SK_PSC_CITY_RE.search(c) or re.search(r"\b\d{3}\s?\d{2}\b", c):
        return True
    return False


def _parse_antikport_cz(soup: BeautifulSoup, page_url: str, ref_year: int) -> list[dict]:
    """Парсер карточек календаря antikport.cz/kalendar/ (включая помесячные страницы)."""
    results = []
    seen = set()
    for block in soup.find_all(["article", "div", "li", "section"]):
        text = re.sub(r"\s+", " ", block.get_text(" ", strip=True)).strip()
        if "Datum:" not in text or "Adresa:" not in text:
            continue
        if len(text) < 35 or len(text) > 950:
            continue
        if text.count("Datum:") > 1:
            continue
        if is_spam(text):
            continue

        m_date_part = re.search(r"Datum:\s*([^\n]{5,60}?)(?:Adresa:|$)", text)
        date_src = m_date_part.group(1) if m_date_part else text
        start_d, end_d = parse_date_span(date_src, ref_year, max_span_days=120)
        if not start_d:
            continue

        m_addr = re.search(r"Adresa:\s*(.+?)(?:Upřesnění adresy:|Zobrazit více|Zobrazit v mapě|$)", text)
        addr_raw = m_addr.group(1).strip(" ,;-") if m_addr else ""
        plz = ""
        city_cand = ""
        m_psc = CZ_SK_PSC_CITY_RE.search(addr_raw)
        if m_psc:
            plz = re.sub(r"\s+", "", m_psc.group(1))
            city_cand = m_psc.group(2)

        country = _detect_cz_or_sk(f"{text} {addr_raw}", plz, "CZ")
        if country != "CZ":
            continue
        city = clean_cz_sk_city(city_cand or find_known_cz_city(addr_raw) or find_known_cz_city(text), "CZ")
        if not city:
            continue

        raw_title = ""
        for tag in block.find_all(["h1", "h2", "h3", "h4", "strong", "a"]):
            cand = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip(" *|/:;-·")
            if _is_bad_cz_sk_title(cand) or cand.lower() == city.lower():
                continue
            if _looks_like_address(cand, addr_raw):
                continue
            if parse_date_span(cand, ref_year)[0] and len(cand) < 42:
                continue
            raw_title = cand
            break
        if not raw_title:
            before_datum = text.split("Datum:", 1)[0].strip(" *|/:;-·")
            before_datum = re.sub(
                r"^(?:pondělí|úterý|středa|čtvrtek|pátek|sobota|neděle)\s+\d{1,2}\.\s*\S+\s*20\d{2}\s*",
                "",
                before_datum,
                flags=re.I,
            ).strip(" *|/:;-·")
            if (
                before_datum
                and not _is_bad_cz_sk_title(before_datum)
                and not _looks_like_address(before_datum, addr_raw)
                and before_datum.lower() != city.lower()
            ):
                raw_title = before_datum
        if not raw_title:
            low_t = text.lower()
            if "sběratel" in low_t or "burza" in low_t or "starožitn" in low_t:
                raw_title = f"Sběratelská burza {city}"
            else:
                raw_title = f"Bleší trh {city}"

        cat = classify_category(f"{raw_title} {text}", "flohmarkt", title=raw_title) or "flohmarkt"
        title = sanitize_title(raw_title, city, default_prefix="Bleší trh")
        venue = re.sub(r"\s*\(okres:[^)]*\)", "", addr_raw).strip(" ,;-")[:120] or city
        ev_u = event_link(block, page_url) or page_url
        if "maps.google" in ev_u or "mapy.cz" in ev_u:
            ev_u = page_url

        key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
        if key in seen:
            continue
        seen.add(key)
        results.append({
            "title": title,
            "city": city,
            "country": "CZ",
            "plz": plz,
            "venue": venue,
            "date": start_d,
            "end_date": end_d or start_d,
            "time": parse_time(text, default_time="07:00 – 13:00"),
            "indoor": detect_indoor(text),
            "category": cat,
            "description": "",
            "source": "antikport.cz",
            "url": ev_u,
            "raw_text": text[:400],
        })
    return results


def _parse_mapafarem_cz(soup: BeautifulSoup, page_url: str, ref_year: int, fallback_city: str = "") -> list[dict]:
    """Парсер региональных страниц фермерских рынков mapafarem.cz/trhy/kraj/..."""
    results = []
    seen = set()
    today_d = datetime.now(TZ).date()

    for block in soup.find_all(["li", "article", "div", "a"]):
        text = re.sub(r"\s+", " ", block.get_text(" ", strip=True)).strip()
        if len(text) < 18 or len(text) > 420:
            continue
        if block.name == "div" and (len(block.find_all("li")) > 1 or len(block.find_all("article")) > 1):
            continue
        low = text.lower()
        if any(skip in low for skip in ("mimo sezónu", "termínneznáme", "termín neznáme", "termín nevyhlášen", "zrušen")):
            continue
        if is_spam(text):
            continue

        m_dt = _MAPAFAREM_DATE_RE.search(text)
        if not m_dt:
            continue
        day_n = int(m_dt.group(1))
        mon_n = _CZ_SHORT_MONTHS.get(m_dt.group(2).lower(), 0)
        if not mon_n or not (1 <= day_n <= 31):
            continue
        yr = today_d.year + 1 if (today_d.month >= 10 and mon_n <= 3) else today_d.year
        try:
            start_d = date(yr, mon_n, day_n)
        except ValueError:
            continue

        raw_title = ""
        for tag in block.find_all(["h2", "h3", "h4", "strong", "a"]):
            cand = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip(" *|/:;-·")
            cand = _MAPAFAREM_DATE_RE.sub("", cand).strip(" *|/:;-·.")
            if not _is_bad_cz_sk_title(cand) and len(cand) >= 5:
                raw_title = cand
                break
        if not raw_title:
            after = text[m_dt.end():].strip(" .,-–—")
            cand = re.split(r"\.|\b(?:Každý|Každou|Každé|Pondělí|Úterý|Středa|Čtvrtek|Pátek|Sobota|Neděle|Celoročně|Sezóna)\b", after)[0].strip(" ,.-")
            if not _is_bad_cz_sk_title(cand):
                raw_title = cand
        if not raw_title or _is_bad_cz_sk_title(raw_title):
            continue

        city = clean_cz_sk_city(find_known_cz_city(f"{raw_title} {text}") or fallback_city, "CZ")
        if not city:
            continue

        title = sanitize_title(raw_title, city, default_prefix="Farmářské trhy")
        ev_u = event_link(block, page_url) or page_url
        key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
        if key in seen:
            continue
        seen.add(key)
        results.append({
            "title": title,
            "city": city,
            "country": "CZ",
            "plz": "",
            "venue": city,
            "date": start_d,
            "end_date": start_d,
            "time": parse_time(text, default_time="08:00 – 14:00"),
            "indoor": detect_indoor(text),
            "category": "farmers",
            "description": "",
            "source": "mapafarem.cz",
            "url": ev_u,
            "raw_text": text[:350],
        })
    return results


def _parse_stankar_cz(soup: BeautifulSoup, default_cat: str, page_url: str, ref_year: int) -> list[dict]:
    """Парсер календаря ярмарок и фермерских рынков stankar.cz (Modern Events Calendar)."""
    results = []
    seen = set()
    for block in soup.find_all(["article", "li", "div"]):
        text = re.sub(r"\s+", " ", block.get_text(" ", strip=True)).strip()
        if len(text) < 20 or len(text) > 750:
            continue
        if block.name == "div" and (len(block.find_all("article")) > 1 or len(block.find_all("li")) > 2):
            continue
        if is_spam(text):
            continue

        start_d, end_d = parse_date_span(text, ref_year, max_span_days=120)
        if not start_d:
            mec_hits = _MEC_DATE_RE.findall(text)
            parsed_mec = []
            for m_str, d_str, y_str in mec_hits:
                mn = _CZ_SHORT_MONTHS.get(m_str.lower(), 0)
                if mn:
                    try:
                        parsed_mec.append(date(int(y_str), mn, int(d_str)))
                    except ValueError:
                        pass
            if parsed_mec:
                start_d = min(parsed_mec)
                end_d = max(parsed_mec) if (max(parsed_mec) - start_d).days <= 90 else start_d
        if not start_d:
            continue

        plz = ""
        m_psc = CZ_SK_PSC_CITY_RE.search(text)
        if m_psc:
            plz = re.sub(r"\s+", "", m_psc.group(1))
        city = clean_cz_sk_city(find_known_cz_city(text) or (m_psc.group(2) if m_psc else ""), "CZ")
        if not city:
            continue

        raw_title = ""
        for tag in block.find_all(["h1", "h2", "h3", "h4", "a"]):
            cand = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip(" *|/:;-·")
            if _is_bad_cz_sk_title(cand) or cand.lower() == city.lower():
                continue
            if _MEC_DATE_RE.fullmatch(cand):
                continue
            raw_title = cand
            break
        if not raw_title or _is_bad_cz_sk_title(raw_title):
            continue

        cat = classify_category(f"{raw_title} {text}", default_cat, title=raw_title) or default_cat
        title = sanitize_title(raw_title, city)
        ev_u = event_link(block, page_url) or page_url
        key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
        if key in seen:
            continue
        seen.add(key)
        results.append({
            "title": title,
            "city": city,
            "country": "CZ",
            "plz": plz,
            "venue": f"{plz} {city}".strip() if plz else city,
            "date": start_d,
            "end_date": end_d or start_d,
            "time": parse_time(text, default_time="09:00 – 17:00"),
            "indoor": detect_indoor(text),
            "category": cat,
            "description": "",
            "source": "stankar.cz",
            "url": ev_u,
            "raw_text": text[:350],
        })
    return results


def _parse_antikmedia_sk(soup: BeautifulSoup, page_url: str, ref_year: int) -> list[dict]:
    """Парсер годового расписания крупнейших словацких антикварно-фермерских ярмарок antikmedia.sk/terminy/."""
    results = []
    seen = set()
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in soup.get_text("\n", strip=True).splitlines() if ln.strip()]
    cur_city = ""
    cur_venue = ""
    cur_year = ref_year

    for ln in lines:
        m_hdr = re.search(r"([A-ZÁČĎÉÍĽĹŇÓÔŘŠŤÚŮÝŽ][A-Za-zÁČĎÉÍĽĹŇÓÔŘŠŤÚŮÝŽáčďéíľĺňóôřšťúůýž\- ]{2,26})\s+(20\d{2})(?:\s*[–—-]\s*(.+))?$", ln)
        if m_hdr:
            cand_city = find_known_sk_city(m_hdr.group(1))
            if cand_city:
                cur_city = cand_city
                cur_year = int(m_hdr.group(2))
                place = (m_hdr.group(3) or "").strip(" ,.-–—")
                cur_venue = f"{place}, {cur_city}" if place else cur_city
                continue

        if not cur_city:
            continue

        dm_matches = re.findall(r"(?<!\d)(\d{1,2})\.\s*(\d{1,2})\.(?:\s*(20\d{2}))?", ln)
        for d_s, m_s, y_s in dm_matches:
            try:
                ev_d = date(int(y_s) if y_s else cur_year, int(m_s), int(d_s))
            except ValueError:
                continue
            key = (cur_city.lower(), ev_d.isoformat())
            if key in seen:
                continue
            seen.add(key)
            results.append({
                "title": f"Burza starožitností a gazdovské trhy {cur_city}",
                "city": cur_city,
                "country": "SK",
                "plz": "",
                "venue": cur_venue or cur_city,
                "date": ev_d,
                "end_date": ev_d,
                "time": "07:00 – 13:00",
                "indoor": True,
                "category": "flohmarkt",
                "description": "",
                "source": "antikmedia.sk",
                "url": page_url,
                "raw_text": f"Burza starožitností a gazdovské trhy {cur_venue}",
            })
    return results


def _parse_zberatelom_sk(soup: BeautifulSoup, page_url: str, ref_year: int, target_country: str) -> list[dict]:
    """Парсер списка ближайших бурз и блошиных рынков на zberatelom.sk (поддерживает и SK, и CZ)."""
    results = []
    seen = set()
    for block in soup.find_all(["li", "tr", "p", "article", "div"]):
        text = re.sub(r"\s+", " ", block.get_text(" ", strip=True)).strip()
        if len(text) < 20 or len(text) > 450:
            continue
        if block.name == "div" and (len(block.find_all("li")) > 1 or len(block.find_all("p")) > 2):
            continue
        if is_spam(text) or not _SK_MARKET_STRICT_RE.search(text):
            continue

        start_d, end_d = parse_date_span(text, ref_year, max_span_days=120)
        if not start_d:
            continue

        plz = ""
        m_psc = CZ_SK_PSC_CITY_RE.search(text)
        if m_psc:
            plz = re.sub(r"\s+", "", m_psc.group(1))
        country = _detect_cz_or_sk(text, plz, "SK")
        if country != target_country:
            continue

        city = clean_cz_sk_city(
            (find_known_sk_city(text) if country == "SK" else find_known_cz_city(text))
            or (m_psc.group(2) if m_psc else ""),
            country,
        )
        if not city:
            continue

        raw_title = ""
        a_tag = block.find("a")
        if a_tag:
            cand = re.sub(r"\s+", " ", a_tag.get_text(" ", strip=True)).strip(" *|/:;-·")
            if not _is_bad_cz_sk_title(cand):
                raw_title = cand
        if not raw_title:
            raw_title = re.split(r"\s+[–—-]\s+|\s*,\s*\d{1,2}\.", text)[0].strip(" ,.-")
        if _is_bad_cz_sk_title(raw_title):
            raw_title = f"{'Blší trh' if country == 'SK' else 'Bleší trh'} {city}"

        raw_title = re.sub(r"[\U00010000-\U0010ffff]+", "", raw_title).strip(" ,–—-")
        raw_title = re.sub(r",?\s*\d{1,2}\.\s*(?:[–—-]\s*\d{1,2}\.\s*)?\d{1,2}\.\s*20\d{2}\s*$", "", raw_title).strip(" ,–—-")
        cat = classify_category(text, "flohmarkt", title=raw_title) or "flohmarkt"
        title = sanitize_title(raw_title, city, default_prefix="Blší trh" if country == "SK" else "Bleší trh")
        venue = re.sub(r"[\U00010000-\U0010ffff]+", "", text)
        venue = re.sub(r",?\s*(?:CZ|SK)?,?\s*\d{1,2}\.\s*(?:[–—-]\s*\d{1,2}\.\s*)?\d{1,2}\.\s*20\d{2}.*$", "", venue).strip(" ,–—-")
        if len(venue) > 110 or venue.lower() == title.lower() or title.lower() in venue.lower():
            venue = city

        key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
        if key in seen:
            continue
        seen.add(key)
        results.append({
            "title": title,
            "city": city,
            "country": country,
            "plz": plz,
            "venue": venue[:120],
            "date": start_d,
            "end_date": end_d or start_d,
            "time": parse_time(text, default_time="08:00 – 14:00"),
            "indoor": detect_indoor(text),
            "category": cat,
            "description": "",
            "source": "zberatelom.sk",
            "url": event_link(block, page_url) or page_url,
            "raw_text": text[:400],
        })
    return results


def _parse_burzoblsak_sk(soup: BeautifulSoup, page_url: str, ref_year: int) -> list[dict]:
    """Парсер дат Burzoblšák Bratislava (burzoblsak.sk)."""
    results = []
    seen = set()
    for block in soup.find_all(["li", "p", "div", "a"]):
        text = re.sub(r"\s+", " ", block.get_text(" ", strip=True)).strip()
        if len(text) < 15 or len(text) > 160 or "burzoblšák" not in text.lower():
            continue
        start_d, end_d = parse_date_span(text, ref_year, max_span_days=180)
        if not start_d:
            continue
        key = start_d.isoformat()
        if key in seen:
            continue
        seen.add(key)
        clean_t = re.sub(r"^\d{1,2}\.\d{1,2}\.20\d{2}\s*", "", text).strip(" -–—")
        if not clean_t or len(clean_t) < 6:
            clean_t = "Burzoblšák Bratislava"
        elif "bratislava" not in clean_t.lower():
            clean_t = f"{clean_t} Bratislava"
        results.append({
            "title": clean_t[:120],
            "city": "Bratislava",
            "country": "SK",
            "plz": "82101",
            "venue": "ZŠ Pavla Marcelyho, Drieňová 16, 821 01 Bratislava",
            "date": start_d,
            "end_date": end_d or start_d,
            "time": "08:00 – 14:00",
            "indoor": True,
            "category": "flohmarkt",
            "description": "",
            "source": "burzoblsak.sk",
            "url": page_url,
            "raw_text": text[:300],
        })
    return results


def parse_cz_sk_generic(
    soup: BeautifulSoup,
    default_cat: str,
    source_domain: str,
    country: str,
    page_url: str,
    fallback_city: str = "",
    strict_market: bool = False,
) -> list[dict]:
    """Универсальный парсер для чешских и словацких сайтов (ceskotvori.cz, hobbyvystaviste.cz, trhovka.sk, citylife.sk, gopresov.sk, staratrznica.sk, folklorfest.sk)."""
    results = []
    seen = set()
    ref_year = datetime.now(TZ).year
    find_city_fn = find_known_cz_city if country == "CZ" else find_known_sk_city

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
                if _is_bad_cz_sk_title(raw_title) or is_spam(combined):
                    continue
                if strict_market and not _SK_MARKET_STRICT_RE.search(combined):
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
                plz_cand = re.sub(r"\s+", "", str(addr_obj.get("postalCode", ""))) if isinstance(addr_obj, dict) else ""
                street_str = str(addr_obj.get("streetAddress", "")).strip() if isinstance(addr_obj, dict) else str(addr_obj)

                detected_cc = _detect_cz_or_sk(f"{city_cand} {street_str} {combined}", plz_cand, country)
                if detected_cc != country:
                    continue
                city = clean_cz_sk_city(city_cand or find_city_fn(f"{loc_name} {combined}") or fallback_city, country)
                if not city:
                    continue
                cat = classify_category(combined, "" if strict_market else default_cat, title=raw_title) or default_cat
                title = sanitize_title(raw_title, city)
                venue_parts = [p for p in (loc_name, street_str, f"{plz_cand} {city}".strip()) if p]
                venue = ", ".join(dict.fromkeys(venue_parts))[:120]

                key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
                if key not in seen:
                    seen.add(key)
                    results.append({
                        "title": title,
                        "city": city,
                        "country": country,
                        "plz": plz_cand,
                        "venue": venue or city,
                        "date": start_d,
                        "end_date": end_d if end_d >= start_d else start_d,
                        "time": parse_time(f"{node.get('startDate', '')} {combined}", default_time="09:00 – 17:00"),
                        "indoor": detect_indoor(combined),
                        "category": cat,
                        "description": "",
                        "source": source_domain,
                        "url": jsonld_event_url(node, page_url),
                        "raw_text": combined[:400],
                    })
        except Exception:
            continue

    for block in soup.find_all(["article", "li", "tr", "div", "p"]):
        raw_ml = block.get_text("\n", strip=True)
        text = re.sub(r"\s+", " ", raw_ml).strip()
        if len(text) < 18 or len(text) > 750:
            continue
        if len(block.find_all(["h2", "h3", "h4"])) > 2:
            continue
        if block.name == "div" and (len(block.find_all("article")) > 1 or len(block.find_all("li")) > 2):
            continue
        if is_spam(text):
            continue
        if strict_market and not _SK_MARKET_STRICT_RE.search(text):
            continue

        start_d, end_d = parse_date_span(text, ref_year, max_span_days=120)
        if not start_d:
            continue

        plz = ""
        plz_city = ""
        m_psc = CZ_SK_PSC_CITY_RE.search(text)
        if m_psc:
            plz = re.sub(r"\s+", "", m_psc.group(1))
            plz_city = m_psc.group(2)

        detected_cc = _detect_cz_or_sk(text, plz, country)
        if detected_cc != country:
            continue

        city = clean_cz_sk_city(plz_city or find_city_fn(text) or fallback_city, country)
        if not city:
            continue

        raw_title = ""
        for tag in block.find_all(["h1", "h2", "h3", "h4", "strong", "a"]):
            cand = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip(" *|/:;-·")
            if _is_bad_cz_sk_title(cand) or cand.lower() == city.lower():
                continue
            if parse_date_span(cand, ref_year)[0] and len(cand) < 28:
                continue
            raw_title = cand
            break

        if not raw_title:
            for ln in [x.strip() for x in raw_ml.splitlines() if x.strip()]:
                if _is_bad_cz_sk_title(ln) or ln.lower() == city.lower():
                    continue
                if parse_date_span(ln, ref_year)[0] and len(ln) < 28:
                    continue
                raw_title = ln
                break

        if not raw_title or _is_bad_cz_sk_title(raw_title):
            continue

        raw_title = re.sub(
            r"^(?:(?:dnes|zajtra|zítra)\s+)?\d{1,2}\.\s*(?:[–—-]\s*\d{1,2}\.\s*)?[A-Za-zÁČĎÉĚÍĽĹŇÓÔŘŠŤÚŮÝŽáčďéěíľĺňóôřšťúůýž]+(?:\s+20\d{2})?\s+",
            "",
            raw_title,
            flags=re.I,
        ).strip(" ,–—-")
        raw_title = re.sub(r"\s*(?:Predĺžené\s+otváracie\s+hodiny|Vstup\s+voľný|Vstup\s+zdarma).*$", "", raw_title, flags=re.I).strip(" ,–—-")
        raw_title = re.sub(r"\s+(?:(?:PO|UT|ST|ŠT|PI|SO|NE)(?:/(?:PO|UT|ST|ŠT|PI|SO|NE))*\s+)?\d{1,2}:\d{2}\s*[–—-]\s*\d{1,2}:\d{2}.*$", "", raw_title, flags=re.I).strip(" ,–—-")
        raw_title = re.sub(r"\s*[–—-]\s*\d{1,2}\.\s*\d{1,2}\.(?:\s*20\d{2})?\s*$", "", raw_title).strip(" ,–—-")
        if _is_bad_cz_sk_title(raw_title):
            continue

        ev_u_cand = event_link(block, page_url) or ("" if _is_bare_aggregator_url(page_url) else page_url)
        if raw_title.lower() in ("jarmark", "jarmok", "trh", "trhy"):
            if "vanocni" in ev_u_cand.lower():
                raw_title = f"Vánoční jarmark {city}"
            else:
                raw_title = f"{raw_title} {city}"

        cat = classify_category(f"{raw_title} {text}", "" if strict_market else default_cat, title=raw_title)
        if not cat:
            continue

        title = sanitize_title(raw_title, city)
        m_kde = re.search(r"Kde:\s*(.+?)(?:Kontakt:|http|$)", text)
        venue = m_kde.group(1).strip(" ,;-") if m_kde else (f"{plz} {city}".strip() if plz else city)
        venue = re.sub(r"\s*\(okres:[^)]*\)", "", venue).strip(" ,;-")[:120] or city

        key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
        if key in seen:
            continue
        seen.add(key)
        results.append({
            "title": title,
            "city": city,
            "country": country,
            "plz": plz,
            "venue": venue,
            "date": start_d,
            "end_date": end_d or start_d,
            "time": parse_time(raw_ml, default_time="10:00 – 18:00" if cat == "christmas" else "09:00 – 16:00"),
            "indoor": detect_indoor(text),
            "category": cat,
            "description": "",
            "source": source_domain,
            "url": ev_u_cand,
            "raw_text": text[:400],
        })
    return results


def _antikport_month_urls(base_url: str, today: date) -> list[str]:
    """Текущий месяц + 2 следующих месяца на antikport.cz (/kalendar/, /kalendar/MM-YYYY/)."""
    urls = [base_url]
    y, m = today.year, today.month
    for _ in range(2):
        m += 1
        if m > 12:
            m = 1
            y += 1
        urls.append(f"https://www.antikport.cz/kalendar/{m:02d}-{y}/")
    return urls


def _collect_cz_or_sk(target_cc: str, today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает сырые события для Чехии (CZ) или Словакии (SK)."""
    raw_items: list[dict] = []
    ref_year = datetime.now(TZ).year
    sources = CZ_SOURCES if target_cc == "CZ" else SK_SOURCES
    stat_key = "cz_sources" if target_cc == "CZ" else "sk_sources"
    st = source_stats.setdefault(stat_key, {"ok_urls": 0, "total_urls": 0, "raw_found": 0})

    for mode, def_cat, url, fallback_city in sources:
        urls_to_fetch = _antikport_month_urls(url, today) if mode == "cz_antikport" else [url]
        for fetch_url in urls_to_fetch:
            st["total_urls"] += 1
            try:
                resp = http_get(fetch_url, timeout=18)
                if resp.status_code == 200:
                    st["ok_urls"] += 1
                    domain = urlparse(fetch_url).netloc.lower().removeprefix("www.")
                    soup = BeautifulSoup(resp.text, "html.parser")
                    if mode == "cz_antikport":
                        items = _parse_antikport_cz(soup, fetch_url, ref_year)
                    elif mode == "cz_mapafarem":
                        items = _parse_mapafarem_cz(soup, fetch_url, ref_year, fallback_city=fallback_city)
                    elif mode == "cz_stankar":
                        items = _parse_stankar_cz(soup, def_cat, fetch_url, ref_year)
                    elif mode in ("cz_zberatelom", "sk_zberatelom"):
                        items = _parse_zberatelom_sk(soup, fetch_url, ref_year, target_country=target_cc)
                    elif mode == "sk_antikmedia":
                        items = _parse_antikmedia_sk(soup, fetch_url, ref_year)
                    elif mode == "sk_burzoblsak":
                        items = _parse_burzoblsak_sk(soup, fetch_url, ref_year)
                    elif mode in ("sk_staratrznica", "sk_gopresov"):
                        items = parse_cz_sk_generic(
                            soup, def_cat, domain, "SK", fetch_url, fallback_city=fallback_city, strict_market=True
                        )
                    else:
                        items = parse_cz_sk_generic(
                            soup, def_cat, domain, target_cc, fetch_url, fallback_city=fallback_city, strict_market=False
                        )
                    st["raw_found"] += len(items)
                    raw_items.extend(items)
                    print(f"[ok]   {target_cc.lower()}_market ({fetch_url}) -> найдено {len(items)}")
                else:
                    print(f"[skip] {target_cc.lower()}_market ({fetch_url}) -> HTTP {resp.status_code}")
            except Exception as exc:
                print(f"[err]  {target_cc.lower()}_market ({fetch_url}) -> {exc}")
            time.sleep(0.2)

    # Проверенные сезонные события (рождественские ярмарки 2026/2027)
    for m_cc, m_city, m_title, m_venue, m_cat, m_indoor, m_time, m_start, m_end, m_src, m_url in MANUAL_CZ_SK_EVENTS:
        if m_cc != target_cc:
            continue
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

    # Регулярные еженедельные рынки и крупнейшие барахолки (на 28 дней вперёд)
    for w_cc, w_city, w_title, w_venue, w_cat, w_dow, w_time, w_indoor, w_src, w_url in CZ_SK_WEEKLY_EVENTS:
        if w_cc != target_cc:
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


def collect_cz(today: date, max_date: date, source_stats: dict) -> list[dict]:
    return _collect_cz_or_sk("CZ", today, max_date, source_stats)


def collect_sk(today: date, max_date: date, source_stats: dict) -> list[dict]:
    return _collect_cz_or_sk("SK", today, max_date, source_stats)
