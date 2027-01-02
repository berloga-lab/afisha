"""Парсеры и сборщик мероприятий для Германии (DE)."""

import html
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from scrapers.core import (
    BAD_MUNICIPAL_TITLE_RE,
    BAD_TITLE_RE,
    BARE_TIME_LINE_RE,
    CHRISTMAS_KEYWORDS,
    CKM_BAD_TITLE_RE,
    DATE_RANGE_SHORT_RE,
    EXPLICIT_MARKET_TITLE_RE,
    GERMAN_DATE_RE,
    JUNK_BETEP_RE,
    MUNICIPAL_RELEVANT_WORDS,
    NL_CROSS_MONTH_RANGE_RE,
    NL_SAME_MONTH_RANGE_RE,
    PLZ_CITY_RE,
    RU_DATE_RANGE_RE,
    RU_MONTHS,
    TIME_RE,
    TIME_UHR_RE,
    TZ,
    _extract_jsonld_event_nodes,
    _is_bare_aggregator_url,
    _is_relevant_municipal_title,
    build_clean_venue,
    classify_category,
    clean_city_name,
    detect_indoor,
    event_link,
    extract_clean_street,
    extract_landmark,
    find_known_city_in_text,
    haversine_km,
    http_get,
    is_nrw_plz,
    is_spam,
    is_valid_de_plz,
    jsonld_event_url,
    load_existing_sharded_events,
    load_geo_cache,
    save_geo_cache,
    normalize_de_ascii,
    parse_any_german_date,
    parse_date_span,
    parse_german_date,
    parse_ical_events,
    parse_time,
    ru_city_to_de,
    sanitize_title,
)
from scrapers.countries.de_data import (
    ALL_DE_PLZ_PREFIXES,
    CITY_COORDS,
    DE_XMAS_STATE_SLUGS,
    LOCAL_PLZ3_PREFIXES,
    MAJOR_DE_PLZ_SET,
    MUNICIPAL_SOURCES,
    NRW_PLZ_SET,
    REGIONAL_SOURCES,
    RU_TO_DE_CITY,
    STATIC_SOURCES,
)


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
    ref_year = datetime.now(TZ).year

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
                d_cand = parse_any_german_date(lines[pos], ref_year=ref_year)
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
                if PLZ_CITY_RE.search(cand) or parse_any_german_date(cand, ref_year=ref_year):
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
        if is_spam(window_text, title=title):
            continue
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
    jsonld_url_dates = set()
    ref_year = datetime.now(TZ).year
    base_u = page_url or "https://www.weihnachtsmarkt-deutschland.de/"

    # 1. JSON-LD Event (если присутствует на странице каталога или детальной карточке)
    for script_tag in soup.find_all("script", type="application/ld+json"):
        try:
            raw_json = script_tag.string or script_tag.get_text()
            if not raw_json:
                continue
            data = json.loads(raw_json)
            for node in _extract_jsonld_event_nodes(data):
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
                ev_url_ld = jsonld_event_url(node, base_u)
                norm_u_ld = ev_url_ld.rstrip("/").lower() if ev_url_ld and ev_url_ld.rstrip("/") != base_u.rstrip("/") else ""
                u_key_ld = (norm_u_ld, start_d.isoformat()) if norm_u_ld else None
                local_key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:24])
                if local_key not in seen_local and not (u_key_ld and u_key_ld in jsonld_url_dates):
                    seen_local.add(local_key)
                    if u_key_ld:
                        jsonld_url_dates.add(u_key_ld)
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
                        "url": ev_url_ld,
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

        ev_u = event_link(block, base_u) or ("" if _is_bare_aggregator_url(base_u) else base_u)
        norm_u = ev_u.rstrip("/").lower() if ev_u and ev_u.rstrip("/") != base_u.rstrip("/") else ""
        u_key = (norm_u, start_d.isoformat()) if norm_u else None
        local_key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:24])
        if local_key in seen_local or (u_key and u_key in jsonld_url_dates):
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
            "url": ev_u,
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




def parse_christkindlmaerkte(
    soup: BeautifulSoup,
    page_url: str = "",
    source_domain: str = "christkindlmaerkte.com",
) -> list[dict]:
    """Парсер всегерманских каталогов рождественских ярмарок (christkindlmaerkte.com, alle-weihnachtsmaerkte.de)."""
    results = []
    seen_local = set()
    jsonld_url_dates = set()
    ref_year = datetime.now(TZ).year
    base_u = page_url or f"https://www.{source_domain}/"

    # 1. JSON-LD Event (если есть на странице)
    for script_tag in soup.find_all("script", type="application/ld+json"):
        try:
            raw_json = script_tag.string or script_tag.get_text()
            if not raw_json:
                continue
            data = json.loads(raw_json)
            for node in _extract_jsonld_event_nodes(data):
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
                ev_url_ld = jsonld_event_url(node, base_u)
                norm_u_ld = ev_url_ld.rstrip("/").lower() if ev_url_ld and ev_url_ld.rstrip("/") != base_u.rstrip("/") else ""
                u_key_ld = (norm_u_ld, start_d.isoformat()) if norm_u_ld else None
                local_key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
                if local_key not in seen_local and not (u_key_ld and u_key_ld in jsonld_url_dates):
                    seen_local.add(local_key)
                    if u_key_ld:
                        jsonld_url_dates.add(u_key_ld)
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
                        "url": ev_url_ld,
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

        norm_u = item_url.rstrip("/").lower() if item_url and item_url.rstrip("/") != base_u.rstrip("/") else ""
        u_key = (norm_u, start_d.isoformat()) if norm_u else None
        local_key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
        if local_key in seen_local or (u_key and u_key in jsonld_url_dates):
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



def parse_municipal_calendar(soup: BeautifulSoup, city: str, plz: str, source_domain: str, page_url: str = "") -> list[dict]:
    """Парсер официальных городских афиш:
    1) JSON-LD Event (schema.org)
    2) HTML-карточки как с датой внутри блока, так и с общим заголовком даты над списком дня (как на coesfeld.de)
    3) Резервный разбор целевой страницы одного крупного события (например, duelmen-marketing.de/duelmener-winter/)
    """
    results = []
    seen_local = set()
    jsonld_url_dates = set()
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

                ev_url_ld = jsonld_event_url(node, base_u)
                norm_u_ld = ev_url_ld.rstrip("/").lower() if ev_url_ld and ev_url_ld.rstrip("/") != base_u.rstrip("/") else ""
                u_key_ld = (norm_u_ld, start_d.isoformat()) if norm_u_ld else None
                local_key = (start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:28])
                if local_key not in seen_local and not (u_key_ld and u_key_ld in jsonld_url_dates):
                    seen_local.add(local_key)
                    if u_key_ld:
                        jsonld_url_dates.add(u_key_ld)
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
                        "url": ev_url_ld,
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
        if el.name == "div" and el.find("article") is not None:
            continue
        if (
            len(el.find_all("article")) > 1
            or len(el.find_all("tr")) > 2
            or len(el.find_all("li")) > 2
            or len(el.find_all(["h2", "h3", "h4"])) > 1
            or len(el.find_all("hr")) > 1
        ):
            continue
        if "abgesagt" in text.lower():
            continue

        start_d, end_d = parse_date_span(text, ref_year, max_span_days=120)
        if not start_d and current_date:
            start_d = end_d = current_date
        if not start_d:
            continue

        raw_title = ""
        title_tag = None
        for tag in el.find_all(["h2", "h3", "h4", "a", "strong"]):
            cand = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip(" *|/:;-·")
            if len(cand) < 5 or len(cand) > 125:
                continue
            if GERMAN_DATE_RE.fullmatch(cand) or TIME_RE.fullmatch(cand) or TIME_UHR_RE.fullmatch(cand):
                continue
            if BARE_TIME_LINE_RE.match(cand) or BAD_TITLE_RE.fullmatch(cand) or BAD_MUNICIPAL_TITLE_RE.fullmatch(cand):
                continue
            raw_title = cand
            title_tag = tag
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

        ev_u = ""
        if title_tag is not None:
            ev_u = event_link(title_tag, base_u)
            if not ev_u:
                parent_a = title_tag.find_parent("a", href=True)
                if parent_a is not None:
                    ev_u = event_link(parent_a, base_u)
        if not ev_u:
            ev_u = event_link(el, base_u)
        if cat != "farmers" and "wochenmarkt" in ev_u.lower():
            ev_u = ""
        ev_u = ev_u or base_u
        norm_u = ev_u.rstrip("/").lower() if ev_u and ev_u.rstrip("/") != base_u.rstrip("/") else ""
        u_key = (norm_u, start_d.isoformat()) if norm_u else None
        local_key = (start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:28])
        if local_key in seen_local or (u_key and u_key in jsonld_url_dates):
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
            "url": ev_u,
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
    jsonld_url_dates = set()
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
                ev_url_ld = jsonld_event_url(node, base_u)
                norm_u_ld = ev_url_ld.rstrip("/").lower() if ev_url_ld and ev_url_ld.rstrip("/") != base_u.rstrip("/") else ""
                u_key_ld = (norm_u_ld, start_d.isoformat()) if norm_u_ld else None
                local_key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
                if local_key not in seen_local and not (u_key_ld and u_key_ld in jsonld_url_dates):
                    seen_local.add(local_key)
                    if u_key_ld:
                        jsonld_url_dates.add(u_key_ld)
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
                        "url": ev_url_ld,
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

        norm_u = item_url.rstrip("/").lower() if item_url and item_url.rstrip("/") != base_u.rstrip("/") else ""
        u_key = (norm_u, start_d.isoformat()) if norm_u else None
        local_key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
        if local_key in seen_local or (u_key and u_key in jsonld_url_dates):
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
    bad_parts = (
        "impressum", "datenschutz", "kontakt", "melden", "eintragen", "anmeld",
        "login", "suche", ".pdf", "raeume", "räume", "raum", "stadthalle",
        "wirtschaftskalender", "abfall", "muell", "müll", "sitzung", "ferien", "schulkalender",
    )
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
            blob = f"{low_h} {txt}"
            if any(bad in blob for bad in bad_parts):
                continue
            if "veranstaltung" in low_h or "veranstaltung" in txt or "eventkalender" in low_h or "veranstaltungskalender" in low_h:
                full = urljoin(root, href).split("#")[0]
                if urlparse(full).netloc == parsed.netloc and full not in found:
                    found.append(full)
    except Exception:
        pass
    return found[:3]


def parse_betep_date_line(ln: str, ref_year: int) -> tuple[date | None, date | None, int]:
    today_cur = datetime.now(TZ).date()

    def _span_years(m1: int, m2: int, end_yr_raw: str | None) -> tuple[int, int]:
        if end_yr_raw:
            y2 = int(end_yr_raw)
            return (y2 - 1 if (m1 >= 10 and m2 <= 3) else y2), y2
        if m1 >= 10 and m2 <= 3:
            if ref_year == today_cur.year and today_cur.month <= 3:
                return ref_year - 1, ref_year
            return ref_year, ref_year + 1
        return ref_year, ref_year

    m_range = DATE_RANGE_SHORT_RE.search(ln)
    if m_range:
        try:
            d1, m1 = int(m_range.group(1)), int(m_range.group(2))
            d2, m2 = int(m_range.group(3)), int(m_range.group(4))
            y1, y2 = _span_years(m1, m2, m_range.group(5))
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
                y1, y2 = _span_years(m1, m2, m_ru.group(5))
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


def _has_next_page(soup: BeautifulSoup, next_page: int) -> bool:
    """Проверяет, есть ли на странице реальная ссылка на следующую страницу пагинации (page=2, 3, ...)."""
    link_next = soup.find("link", rel="next")
    if link_next and link_next.get("href"):
        return True
    pat_num = re.compile(rf"(?:[?&](?:page|seite|p)={next_page}(?:\D|$)|/page/{next_page}(?:\D|$))", re.I)
    pat_any_page = re.compile(r"(?:[?&](?:page|seite|p)=\d+|/page/\d+)", re.I)
    for a in soup.find_all("a", href=True):
        href = (a.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:")):
            continue
        cls = a.get("class") or []
        if isinstance(cls, str):
            cls = cls.split()
        if any("disabled" in c.lower() for c in cls) or str(a.get("aria-disabled", "")).lower() == "true":
            continue
        if pat_num.search(href):
            return True
        rel = a.get("rel") or []
        if isinstance(rel, str):
            rel = rel.split()
        if any(r.lower() == "next" for r in rel):
            return True
        txt = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).lower()
        if txt in ("weiter", "nächste", "nächste seite", "›", "»", "→", ">") and pat_any_page.search(href):
            return True
    return False



_MFT_404_LOCK = threading.Lock()
_MFT_404_CACHE: dict[str, str] = {}
_MFT_404_DIRTY = False
_MFT_404_HITS = 0
_MFT_404_TTL_DAYS = 7


def _load_mft_404_cache(today: date) -> None:
    global _MFT_404_CACHE, _MFT_404_DIRTY, _MFT_404_HITS
    with _MFT_404_LOCK:
        _MFT_404_DIRTY = False
        _MFT_404_HITS = 0
        raw = load_geo_cache().get("__mft_404__")
        if not isinstance(raw, dict):
            _MFT_404_CACHE = {}
            return
        fresh: dict[str, str] = {}
        for u, d_str in raw.items():
            try:
                if (today - date.fromisoformat(str(d_str)[:10])).days < _MFT_404_TTL_DAYS:
                    fresh[str(u)] = str(d_str)[:10]
            except ValueError:
                pass
        if len(fresh) != len(raw):
            _MFT_404_DIRTY = True
        _MFT_404_CACHE = fresh


def _save_mft_404_cache() -> None:
    global _MFT_404_DIRTY
    with _MFT_404_LOCK:
        hits = _MFT_404_HITS
        if hits:
            print(f"[cache] mft 404-кэш пропустил {hits} заведомо пустых запросов (экономия ~{hits * 1.1:.0f}s)")
        if not _MFT_404_DIRTY:
            return
        geo = load_geo_cache()
        geo["__mft_404__"] = dict(_MFT_404_CACHE)
        save_geo_cache(geo)
        _MFT_404_DIRTY = False


def _is_mft_404_cached(url: str) -> bool:
    global _MFT_404_HITS
    with _MFT_404_LOCK:
        if url in _MFT_404_CACHE:
            _MFT_404_HITS += 1
            return True
        return False


def _record_mft_404(url: str, today_iso: str) -> None:
    global _MFT_404_DIRTY
    with _MFT_404_LOCK:
        if _MFT_404_CACHE.get(url) != today_iso:
            _MFT_404_CACHE[url] = today_iso
            _MFT_404_DIRTY = True


def _fetch_source_page(
    source_type: str,
    default_cat: str,
    url: str,
    next_page: int | None = None,
) -> tuple[list[dict], bool, bool]:
    if source_type == "mft" and default_cat != "flohmarkt" and _is_mft_404_cached(url):
        return [], True, False
    try:
        resp = http_get(url, timeout=20)
        if resp is None:
            print(f"[skip] {source_type} ({url}) -> HTTP ERR")
            return [], False, False
        if resp.status_code == 404 and source_type == "mft" and default_cat != "flohmarkt":
            _record_mft_404(url, datetime.now(TZ).date().isoformat())
            print(f"[empty] {source_type}/{default_cat} ({url}) -> нет событий (HTTP 404)")
            return [], True, False
        if resp.status_code != 200:
            print(f"[skip] {source_type} ({url}) -> HTTP {resp.status_code}")
            return [], False, False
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
        has_next = _has_next_page(soup, next_page) if next_page is not None else False
        print(f"[ok]   {source_type} ({url}) -> найдено {len(items)}")
        return items, True, has_next
    except Exception as exc:
        print(f"[err]  {source_type} ({url}) -> {exc}")
        return [], False, False


def fetch_source(source_type: str, default_cat: str, url: str) -> tuple[list[dict], bool]:
    items, ok, _ = _fetch_source_page(source_type, default_cat, url, next_page=None)
    return items, ok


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
        need_next = (page + 1) if page < max_pages else None
        fetched, ok, has_next = _fetch_source_page(source_type, default_cat, url, next_page=need_next)
        st["total_urls"] += 1
        if ok:
            st["ok_urls"] += 1
        st["raw_found"] += len(fetched)
        collected.extend(fetched)
        time.sleep(0.2)

        if not ok or not fetched:
            break
        if page < max_pages and not has_next:
            break
        if default_cat != "flohmarkt" and len(fetched) < 8:
            break
        earliest_on_page = min(it["date"] for it in fetched)
        if earliest_on_page > max_date:
            break
    return collected



def collect_de(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает сырые события по Германии (DE): статичные, рождественские каталоги,
    региональные порталы, городские афиши и все 94 индексные зоны PLZ."""
    raw_items: list[dict] = []
    succeeded_domains: set[str] = set()
    failed_domains: set[str] = set()
    _load_mft_404_cache(today)

    # 1. Статичные источники (Brauns, Betep, Weihnachtsmarkt-Deutschland)
    for source_type, default_cat, url in STATIC_SOURCES:
        dom = urlparse(url).netloc.lower().removeprefix("www.")
        fetched, ok = fetch_source(source_type, default_cat, url)
        raw_items.extend(fetched)
        if fetched:
            succeeded_domains.add(dom)
        else:
            failed_domains.add(dom)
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
        if st_ckm["raw_found"] > 0:
            succeeded_domains.add("christkindlmaerkte.com")
        else:
            failed_domains.add("christkindlmaerkte.com")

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
                found_on_portal += try_regional_url(d_cat, d_url, d_is_xmas)
                time.sleep(0.2)
        if found_on_portal > 0:
            succeeded_domains.add(reg_domain)
        elif tried_reg:
            failed_domains.add(reg_domain)

    # 2. Официальные городские афиши (с автопоиском ссылки календаря на сайте города, если прямой путь изменился)
    st_mun = source_stats.setdefault("municipal", {"ok_urls": 0, "total_urls": 0, "raw_found": 0})
    for m_city, m_plz, m_urls in MUNICIPAL_SOURCES:
        city_found_any = False
        city_http_ok = False
        tried_urls = set()

        def try_municipal_url(target_url: str) -> int:
            nonlocal city_http_ok
            if target_url in tried_urls:
                return 0
            tried_urls.add(target_url)
            st_mun["total_urls"] += 1
            try:
                resp = http_get(target_url, timeout=15)
                if resp.status_code == 200:
                    city_http_ok = True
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

        if not city_found_any and not city_http_ok and m_urls:
            auto_urls = discover_municipal_calendar_urls(m_urls[0])
            for a_url in auto_urls:
                if try_municipal_url(a_url) > 0:
                    break
                time.sleep(0.2)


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
            lambda p, z: f"https://meine-flohmarkt-termine.de/veranstaltungsarten/wochenmarkt/plz-gebiet/{z}" if p == 1 else f"https://meine-flohmarkt-termine.de/veranstaltungsarten/wochenmarkt/plz-gebiet/{z}?page={p}",
            lambda p, z: f"https://meine-flohmarkt-termine.de/veranstaltungsarten/bauernmarkt/plz-gebiet/{z}" if p == 1 else f"https://meine-flohmarkt-termine.de/veranstaltungsarten/bauernmarkt/plz-gebiet/{z}?page={p}",
        ]),
        ("mft", "craft", [
            lambda p, z: f"https://meine-flohmarkt-termine.de/veranstaltungsarten/kunsthandwerkermarkt/plz-gebiet/{z}" if p == 1 else f"https://meine-flohmarkt-termine.de/veranstaltungsarten/kunsthandwerkermarkt/plz-gebiet/{z}?page={p}",
        ]),
    ]
    active_extra_feeds = []
    probed_done: set[tuple[str, str, str]] = set()
    seen_probe_sigs: dict[tuple[str, str], set[str]] = {}
    for src_t, cat_name, builders in EXTRA_CATEGORY_SPECS:
        for bld in builders:
            probe_ok = False
            for probe_z in ("48", "40"):
                p_items, ok_p, has_next_p = _fetch_source_page(src_t, cat_name, bld(1, probe_z), next_page=2)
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
                    if not has_next_p or len(p_items) < 8:
                        probed_done.add((src_t, cat_name, probe_z))
                    probe_ok = True
                    break
                time.sleep(0.15)
            if probe_ok:
                active_extra_feeds.append((src_t, cat_name, bld))
                print(f"[probe] Подключён раздел {src_t}/{cat_name}")
                break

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
            if (ex_src, ex_cat, plz2) in probed_done:
                continue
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

    for src_key, dom_name in (
        ("krencky", "krencky24.de"),
        ("marktcom", "marktcom.de"),
        ("mft", "meine-flohmarkt-termine.de"),
    ):
        if source_stats.get(src_key, {}).get("raw_found", 0) > 0:
            succeeded_domains.add(dom_name)
        elif source_stats.get(src_key, {}).get("total_urls", 0) > 0:
            failed_domains.add(dom_name)

    truly_failed = failed_domains - succeeded_domains
    if truly_failed:
        try:
            prev_events = load_existing_sharded_events()
            kept_by_src: dict[str, int] = {}
            for pev in prev_events:
                if (pev.get("country") or "DE").upper() != "DE":
                    continue
                psrc = (pev.get("source") or "").lower().removeprefix("www.")
                if psrc not in truly_failed:
                    continue
                if pev.get("weekly") or pev.get("spots") or pev.get("dk") == "xmas_city":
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
                    "country": "DE",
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
                print(f"[keep] de_market ({k_src}) -> сохранено {k_cnt} актуальных событий из прошлой базы")
        except Exception as exc:
            print(f"[warn] Не удалось подхватить кэш DE для {sorted(truly_failed)}: {exc}")

    _save_mft_404_cache()
    return raw_items
# de.py updated
