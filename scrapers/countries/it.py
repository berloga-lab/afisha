"""Парсеры и сборщик мероприятий для Италии (IT),
включая материковую часть, Сицилию и Сардинию."""

import calendar
import html
import json
import re
import time
from datetime import date, timedelta
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from scrapers.core import (
    _extract_jsonld_event_nodes,
    _is_bare_aggregator_url,
    classify_category,
    detect_indoor,
    event_link,
    http_get,
    is_spam,
    jsonld_event_url,
    load_existing_sharded_events,
    parse_date_span,
    parse_time,
    register_country,
    sanitize_title,
)
from scrapers.countries.it_data import (
    IT_CITY_CANONICAL,
    IT_CITY_COORDS,
    IT_MONTHLY_EVENTS,
    IT_OSM_REGIONS,
    IT_PLZ2_COORDS,
    IT_POLYGON,
    IT_SOURCES,
    IT_WEEKLY_EVENTS,
    MANUAL_IT_EVENTS,
)

# Регистрируем Италию в едином реестре при импорте модуля
register_country(
    "IT",
    {
        "name": "Italy",
        "bounds": (36.55, 47.12, 6.60, 18.58),
        "city_coords": IT_CITY_COORDS,
        "canonical_cities": IT_CITY_CANONICAL,
        "plz_coords": IT_PLZ2_COORDS,
        "default_osm_title": "Mercato settimanale",
        "xmas_city_prefix": "Mercatini di Natale",
        "min_fallback": 12,
    },
    polygon=IT_POLYGON,
    osm_regions=IT_OSM_REGIONS,
)

_IT_CITY_PATTERNS = [
    (k, re.compile(r"(?<![A-Za-zÀ-ÿ])" + re.escape(k) + r"(?![A-Za-zÀ-ÿ])", re.I))
    for k in sorted(IT_CITY_COORDS.keys(), key=len, reverse=True)
    if len(k) >= 4
]

IT_CAP_CITY_RE = re.compile(
    r"\b((?:0\d|[1-9]\d)\d{3})\s+([A-ZÀ-ÿ][A-Za-zÀ-ÿ'’\- ]{2,36})"
)

_IT_MONTH_ABBR = {
    "gen": 1, "gennaio": 1,
    "feb": 2, "febbraio": 2,
    "mar": 3, "marzo": 3,
    "apr": 4, "aprile": 4,
    "mag": 5, "maggio": 5,
    "giu": 6, "giugno": 6,
    "lug": 7, "luglio": 7,
    "ago": 8, "agosto": 8,
    "set": 9, "sett": 9, "settembre": 9,
    "ott": 10, "ottobre": 10,
    "nov": 11, "novembre": 11,
    "dic": 12, "dicembre": 12,
}

_IT_DOW_MAP = {
    "lunedi": 0, "lunedì": 0,
    "martedi": 1, "martedì": 1,
    "mercoledi": 2, "mercoledì": 2,
    "giovedi": 3, "giovedì": 3,
    "venerdi": 4, "venerdì": 4,
    "sabato": 5, "sabati": 5,
    "domenica": 6, "domeniche": 6,
}

_IT_CITY_LOWER = {"di", "del", "della", "dello", "dei", "degli", "delle", "da", "in", "sul", "sulla", "a", "al", "con", "e", "d'"}

_IT_FAKE_CITIES = {
    "italia", "italy", "regione", "provincia", "localita", "località", "giorno", "mese",
    "mercatino", "mercatini", "mercato", "antiquariato", "collezionismo", "artigianato",
    "sabato", "domenica", "lunedì", "martedì", "mercoledì", "giovedì", "venerdì",
    "centro storico", "piazza", "via", "corso", "viale", "largo", "ingresso", "gratuito",
}

_IT_REGION_NAMES = (
    "ABRUZZO", "BASILICATA", "CALABRIA", "CAMPANIA", "EMILIA ROMAGNA", "EMILIA-ROMAGNA",
    "FRIULI VENEZIA GIULIA", "FRIULI-VENEZIA GIULIA", "LAZIO", "LIGURIA", "LOMBARDIA",
    "MARCHE", "MOLISE", "PIEMONTE", "PUGLIA", "SARDEGNA", "SICILIA", "TOSCANA",
    "TRENTINO ALTO ADIGE", "TRENTINO-ALTO ADIGE", "UMBRIA", "VALLE D'AOSTA", "VENETO",
)
_IT_REGION_PREFIX_RE = re.compile(
    r"^(?:" + "|".join(re.escape(r).replace("'", "['’]") for r in sorted(_IT_REGION_NAMES, key=len, reverse=True)) + r")\s*[-–—:]\s*([A-Z]{2})\s*[-–—:]\s*(.+)$",
    re.I,
)
_IT_PROV_LINE_RE = re.compile(
    r"^[-•*]?\s*([A-Z]{2})\s*[-–—]\s*([A-ZÀ-ÿ][A-Za-zÀ-ÿ'’\- ]{2,34}?)\s*[-–—]\s*(.+)$"
)


def _format_it_city_name(name: str) -> str:
    clean = re.sub(r"\s+", " ", html.unescape(name or "").strip(" ,.-|/:;"))
    if not clean:
        return ""
    low_full = clean.lower()
    if low_full in IT_CITY_CANONICAL:
        return IT_CITY_CANONICAL[low_full]

    def _cap(p: str, is_first: bool) -> str:
        low = p.lower()
        if "'" in low or "’" in low:
            sep = "’" if "’" in p else "'"
            a, b = p.split(sep, 1)
            return (a.upper() if is_first else a.lower()) + "'" + (_cap(b, True) if b else "")
        if not is_first and low in _IT_CITY_LOWER:
            return low
        return low[0].upper() + low[1:] if low else low

    out = []
    for idx, w in enumerate(clean.split()):
        if "-" in w:
            out.append("-".join(_cap(p, idx == 0 and j == 0) for j, p in enumerate(w.split("-"))))
        else:
            out.append(_cap(w, idx == 0))
    res = " ".join(out)
    return IT_CITY_CANONICAL.get(res.lower(), res)


def find_known_it_city(text: str) -> str:
    if not text:
        return ""
    for k, pat in _IT_CITY_PATTERNS:
        if pat.search(text):
            return IT_CITY_CANONICAL.get(k) or _format_it_city_name(k)
    return ""


def clean_it_city(raw_city: str) -> str:
    c = re.sub(r"\s*\([^)]*\)", "", html.unescape(raw_city or "")).strip(" ,.-|/:;")
    c = re.split(
        r"\b(?:piazza|piazzale|piazzetta|via|viale|corso|borgo|largo|centro\s+storico|"
        r"villa|parco|giardini|lungomare|passeggiata|sospeso|escluso)\b",
        c,
        flags=re.I,
    )[0].strip(" ,.-|/:;")
    known = find_known_it_city(c)
    if known:
        return known
    res = c.strip(" ,.-|/:;")
    if not res or len(res.split()) > 4:
        return ""
    if len(res) > 38:
        cut = res[:38]
        res = (cut.rsplit(" ", 1)[0] if " " in cut else cut).strip(" ,.-|/:;")
    if not res or len(res) < 2 or res.lower() in _IT_FAKE_CITIES or re.search(r"\d", res):
        return ""
    return _format_it_city_name(res)


def _nth_weekday_of_month(year: int, month: int, weekday: int, week_rule: int) -> date | None:
    last_day = calendar.monthrange(year, month)[1]
    days = [date(year, month, d) for d in range(1, last_day + 1) if date(year, month, d).weekday() == weekday]
    if not days:
        return None
    if week_rule == -1:
        return days[-1]
    idx = week_rule - 1
    if 0 <= idx < len(days):
        return days[idx]
    return None


def _parse_excluded_months(text: str) -> set[int]:
    """Извлекает исключённые месяцы из хвостов вроде 'no lug-ago', 'sospeso luglio - agosto - dicembre', 'escluso agosto'."""
    excluded: set[int] = set()
    m = re.search(r"\b(?:no|sospeso|sospesi|escluso|esclusi|tranne)\b(.+)$", text or "", re.I)
    if not m:
        return excluded
    tail = m.group(1).lower()
    for tok in re.findall(r"[a-z]{3,10}", tail):
        if tok in _IT_MONTH_ABBR:
            excluded.add(_IT_MONTH_ABBR[tok])
    return excluded


def _expand_it_schedule_label(label: str, excluded_months: set[int], today: date, days_ahead: int = 60) -> list[date]:
    """Разворачивает итальянскую метку расписания ('1° SABATO', '1° e 3° DOMENICA', '2° SABATO e DOMENICA', 'ULTIMA DOMENICA', 'OGNI SABATO') в даты."""
    low = (label or "").lower().strip()
    # Отсекаем хвост исключённых месяцев, чтобы 'no' / 'gen' не мешали поиску дней недели
    low_head = re.split(r"\b(?:no|sospeso|sospesi|escluso|esclusi|tranne)\b", low, maxsplit=1)[0].strip()

    dows: list[int] = []
    for k, v in _IT_DOW_MAP.items():
        if re.search(r"\b" + re.escape(k) + r"\b", low_head) and v not in dows:
            dows.append(v)
    if not dows and re.search(r"\bfine\s+settimana\b|\bweekend\b", low_head):
        dows = [5, 6]
    if not dows:
        return []
    dows.sort()

    week_rules: list[int] = []
    if re.search(r"(?:\b1\s*[°ºªa]?|\bprim[oaie]\b)", low_head):
        week_rules.append(1)
    if re.search(r"(?:\b2\s*[°ºªa]?|\bsecond[oaie]\b)", low_head):
        week_rules.append(2)
    if re.search(r"(?:\b3\s*[°ºªa]?|\bterz[oaie]\b)", low_head):
        week_rules.append(3)
    if re.search(r"(?:\b4\s*[°ºªa]?|\bquart[oaie]\b)", low_head):
        week_rules.append(4)
    if re.search(r"\bultim[oaie]\b", low_head):
        week_rules.append(-1)

    is_every_weekly = bool(re.search(r"\b(?:ogni|tutti\s+i|tutte\s+le|settimanale)\b", low_head))
    out_set: set[date] = set()
    limit_d = today + timedelta(days=days_ahead)

    if week_rules and not is_every_weekly:
        is_paired_weekend = (5 in dows and 6 in dows) and (
            re.search(r"sabato\s+e\s+domenica|domenica\s+successiv|weekend|fine\s+settimana", low_head) is not None
        )
        y_cur, m_cur = today.year, today.month
        for _ in range(3):
            if m_cur not in excluded_months:
                for wr in week_rules:
                    if is_paired_weekend:
                        ev_sat = _nth_weekday_of_month(y_cur, m_cur, 5, wr)
                        if ev_sat:
                            if today <= ev_sat <= limit_d:
                                out_set.add(ev_sat)
                            ev_sun = ev_sat + timedelta(days=1)
                            if today <= ev_sun <= limit_d and ev_sun.month not in excluded_months:
                                out_set.add(ev_sun)
                        for extra_dow in dows:
                            if extra_dow not in (5, 6):
                                ev_d = _nth_weekday_of_month(y_cur, m_cur, extra_dow, wr)
                                if ev_d and today <= ev_d <= limit_d:
                                    out_set.add(ev_d)
                    else:
                        for dw in dows:
                            ev_d = _nth_weekday_of_month(y_cur, m_cur, dw, wr)
                            if ev_d and today <= ev_d <= limit_d:
                                out_set.add(ev_d)
            m_cur += 1
            if m_cur > 12:
                m_cur = 1
                y_cur += 1
    else:
        for offset in range(min(days_ahead, 28)):
            d_cand = today + timedelta(days=offset)
            if d_cand.month in excluded_months:
                continue
            if d_cand.weekday() in dows:
                out_set.add(d_cand)
    return sorted(out_set)


def _parse_mercatiniantiquariato_it(soup: BeautifulSoup, page_url: str, today: date) -> list[dict]:
    """Парсер общеитальянской таблицы mercatiniantiquariato.it (GIORNO DEL MESE | REGIONE E LOCALITA')."""
    results: list[dict] = []
    seen = set()

    for tr in soup.find_all("tr"):
        cells = [re.sub(r"\s+", " ", td.get_text(" ", strip=True)).strip() for td in tr.find_all(["td", "th"])]
        if len(cells) < 2:
            continue
        day_col, loc_col = cells[0], cells[1]
        if not day_col or not loc_col or "giorno" in day_col.lower():
            continue

        excluded = _parse_excluded_months(day_col) | _parse_excluded_months(loc_col)
        dates = _expand_it_schedule_label(day_col, excluded, today, days_ahead=60)
        if not dates:
            continue

        m_reg = _IT_REGION_PREFIX_RE.match(loc_col)
        if not m_reg:
            continue
        rest = m_reg.group(2).strip()
        city = clean_it_city(rest)
        if not city:
            continue

        venue_part = re.sub(rf"^{re.escape(city)}\b[\s,\-–—]*", "", rest, flags=re.I).strip(" ,.-–—")
        venue_part = re.sub(r"\s*[-–—]?\s*(?:sospeso|escluso|no\s+[a-z]{3}).*$", "", venue_part, flags=re.I).strip(" ,.-–—")
        venue = f"{venue_part}, {city}" if venue_part else city
        title = sanitize_title(f"Mercatino dell'Antiquariato {city}", city, default_prefix="Mercatino dell'Antiquariato")

        for ev_d in dates:
            key = (city.lower(), ev_d.isoformat(), re.sub(r"\W+", "", venue.lower())[:24])
            if key in seen:
                continue
            seen.add(key)
            results.append({
                "title": title,
                "city": city,
                "country": "IT",
                "plz": "",
                "venue": venue[:120],
                "date": ev_d,
                "end_date": ev_d,
                "time": "",
                "indoor": detect_indoor(venue),
                "category": "flohmarkt",
                "description": "",
                "source": "mercatiniantiquariato.it",
                "url": event_link(tr, page_url),
                "raw_text": f"{day_col} | {loc_col}"[:300],
            })
    return results


def _parse_trevisoeventi_it(soup: BeautifulSoup, page_url: str, today: date) -> list[dict]:
    """Парсер регионального календаря Венето/Фриули/Трентино trevisoeventi.com/mercatini-antiquariato.html."""
    results: list[dict] = []
    seen = set()
    cur_schedule = ""
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in soup.get_text("\n", strip=True).splitlines() if ln.strip()]

    for ln in lines:
        if len(ln) <= 72 and re.search(r"(?:sabato|domenica|luned[iì]|marted[iì]|mercoled[iì]|gioved[iì]|venerd[iì])(?:\s+e\s+(?:sabato|domenica))?\s+del\s+mese", ln, re.I):
            cur_schedule = ln
            continue
        if not cur_schedule:
            continue
        m_p = _IT_PROV_LINE_RE.match(ln)
        if not m_p:
            continue
        city = clean_it_city(m_p.group(2))
        if not city:
            continue
        rest = m_p.group(3).strip()
        excluded = _parse_excluded_months(rest)
        dates = _expand_it_schedule_label(cur_schedule, excluded, today, days_ahead=60)
        if not dates:
            continue

        venue_clean = re.sub(r"\s*[-–—]?\s*(?:sospeso|escluso).*$", "", rest, flags=re.I).strip(" ,.-–—")
        venue = f"{venue_clean}, {city}" if venue_clean else city
        title = sanitize_title(f"Mercatino dell'Antiquariato {city}", city, default_prefix="Mercatino dell'Antiquariato")

        for ev_d in dates:
            key = (city.lower(), ev_d.isoformat(), re.sub(r"\W+", "", venue.lower())[:24])
            if key in seen:
                continue
            seen.add(key)
            results.append({
                "title": title,
                "city": city,
                "country": "IT",
                "plz": "",
                "venue": venue[:120],
                "date": ev_d,
                "end_date": ev_d,
                "time": "",
                "indoor": detect_indoor(venue),
                "category": "flohmarkt",
                "description": "",
                "source": "trevisoeventi.com",
                "url": "",
                "raw_text": f"{cur_schedule} | {ln}"[:300],
            })
    return results


def parse_it_generic(
    soup: BeautifulSoup,
    default_cat: str,
    source_domain: str,
    page_url: str,
    today: date,
    fallback_city: str = "",
) -> list[dict]:
    """Универсальный парсер итальянских страниц (JSON-LD + HTML-блоки с конкретными датами)."""
    results: list[dict] = []
    seen = set()
    jsonld_url_dates = set()
    ref_year = today.year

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
                if len(raw_title) < 4 or is_spam(combined, title=raw_title):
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
                plz_cand = str(addr_obj.get("postalCode", "")).strip() if isinstance(addr_obj, dict) else ""
                street_str = str(addr_obj.get("streetAddress", "")).strip() if isinstance(addr_obj, dict) else str(addr_obj)
                city = clean_it_city(find_known_it_city(raw_title) or city_cand or find_known_it_city(f"{loc_name} {combined}") or fallback_city)
                if not city:
                    continue
                cat = classify_category(combined, default_cat, title=raw_title) or default_cat
                title = sanitize_title(raw_title, city, default_prefix="Mercatino")
                venue_parts = [p for p in (loc_name, street_str, f"{plz_cand} {city}".strip()) if p]
                venue = ", ".join(dict.fromkeys(venue_parts))[:120] or city
                ev_url_ld = (jsonld_event_url(node, page_url) if node.get("url") else "") or (
                    "" if _is_bare_aggregator_url(page_url) else page_url
                )
                norm_u_ld = ev_url_ld.rstrip("/").lower() if ev_url_ld and ev_url_ld.rstrip("/") != page_url.rstrip("/") else ""
                u_key_ld = (norm_u_ld, start_d.isoformat()) if norm_u_ld else None
                key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
                if key not in seen and not (u_key_ld and u_key_ld in jsonld_url_dates):
                    seen.add(key)
                    if u_key_ld:
                        jsonld_url_dates.add(u_key_ld)
                    results.append({
                        "title": title,
                        "city": city,
                        "country": "IT",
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

    for block in soup.find_all(["article", "li", "tr", "div"]):
        if block.name == "div" and (len(block.find_all("article")) > 1 or len(block.find_all("li")) > 2):
            continue
        raw_ml = block.get_text("\n", strip=True)
        text = re.sub(r"\s+", " ", raw_ml).strip()
        if len(text) < 20 or len(text) > 750 or is_spam(text):
            continue
        s_d, e_d = parse_date_span(text, ref_year, max_span_days=90)
        if not s_d:
            continue
        plz = ""
        plz_city = ""
        m_cap = IT_CAP_CITY_RE.search(text)
        if m_cap:
            plz = m_cap.group(1)
            plz_city = m_cap.group(2)
        city = clean_it_city(plz_city or find_known_it_city(text) or fallback_city)
        if not city:
            continue
        raw_title = ""
        for tag in block.find_all(["h1", "h2", "h3", "h4", "strong", "a"]):
            cand = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip(" *|/:;-·")
            if 4 <= len(cand) <= 130 and cand.lower() != city.lower():
                raw_title = cand
                break
        if not raw_title:
            raw_title = f"Mercatino {city}"
        cat = classify_category(f"{raw_title} {text}", default_cat, title=raw_title) or default_cat
        title = sanitize_title(raw_title, city, default_prefix="Mercatino")
        ev_u = event_link(block, page_url) or ("" if _is_bare_aggregator_url(page_url) else page_url)
        norm_u = ev_u.rstrip("/").lower() if ev_u and ev_u.rstrip("/") != page_url.rstrip("/") else ""
        u_key = (norm_u, s_d.isoformat()) if norm_u else None
        key = (city.lower(), s_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
        if key in seen or (u_key and u_key in jsonld_url_dates):
            continue
        seen.add(key)
        results.append({
            "title": title,
            "city": city,
            "country": "IT",
            "plz": plz,
            "venue": f"{plz} {city}".strip() if plz else city,
            "date": s_d,
            "end_date": e_d or s_d,
            "time": parse_time(raw_ml),
            "indoor": detect_indoor(text),
            "category": cat,
            "description": "",
            "source": source_domain,
            "url": ev_u,
            "raw_text": text[:400],
        })
    return results


def collect_it(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает сырые события для Италии (IT): веб-каталоги + сезонные ярмарки + еженедельные и ежемесячные рынки."""
    raw_items: list[dict] = []
    st = source_stats.setdefault("it_sources", {"ok_urls": 0, "total_urls": 0, "raw_found": 0})
    succeeded_domains: set[str] = set()
    failed_domains: set[str] = set()

    for mode, def_cat, url, fallback_city in IT_SOURCES:
        st["total_urls"] += 1
        domain = urlparse(url).netloc.lower().removeprefix("www.")
        try:
            resp = http_get(url, timeout=18, retries=1)
            if resp is not None and resp.status_code == 200:
                st["ok_urls"] += 1
                soup = BeautifulSoup(resp.text, "html.parser")
                if mode == "it_mercatiniantiquariato":
                    items = _parse_mercatiniantiquariato_it(soup, url, today)
                elif mode == "it_trevisoeventi":
                    items = _parse_trevisoeventi_it(soup, url, today)
                else:
                    items = parse_it_generic(soup, def_cat, domain, url, today, fallback_city=fallback_city)
                if items:
                    succeeded_domains.add(domain)
                else:
                    failed_domains.add(domain)
                st["raw_found"] += len(items)
                raw_items.extend(items)
                print(f"[ok]   it_market ({url}) -> найдено {len(items)}")
            else:
                failed_domains.add(domain)
                print(f"[skip] it_market ({url}) -> HTTP {resp.status_code if resp is not None else 'ERR'}")
        except Exception as exc:
            failed_domains.add(domain)
            print(f"[err]  it_market ({url}) -> {exc}")
        time.sleep(0.25)

    # Кэш-фолбэк для временно недоступных доменов
    truly_failed = failed_domains - succeeded_domains
    if truly_failed:
        try:
            prev_events = load_existing_sharded_events()
            kept_by_src: dict[str, int] = {}
            for pev in prev_events:
                if (pev.get("country") or "DE").upper() != "IT":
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
                    "country": "IT",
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
                print(f"[keep] it_market ({k_src}) -> сохранено {k_cnt} актуальных событий из прошлой базы")
        except Exception as exc:
            print(f"[warn] Не удалось подхватить кэш IT для {sorted(truly_failed)}: {exc}")

    # 1. Проверенные сезонные ярмарки (рождественские ярмарки 2026/2027)
    for m_cc, m_city, m_title, m_venue, m_cat, m_indoor, m_time, m_start, m_end, m_src, m_url in MANUAL_IT_EVENTS:
        try:
            m_start_d = date.fromisoformat(m_start)
            m_end_d = date.fromisoformat(m_end)
        except (ValueError, TypeError) as exc:
            print(f"[warn] MANUAL_IT_EVENTS: некорректная дата для '{m_title}' ({m_start}..{m_end}): {exc}")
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

    # 2. Регулярные еженедельные барахолки и рынки (на 28 дней вперёд)
    for w_cc, w_city, w_title, w_venue, w_cat, w_dow, w_time, w_indoor, w_src, w_url in IT_WEEKLY_EVENTS:
        if not isinstance(w_dow, int) or not (0 <= w_dow <= 6):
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

    # 3. Ежемесячные крупнейшие антикварные ярмарки (на 60 дней вперёд)
    months_to_check = []
    y_cur, m_cur = today.year, today.month
    for _ in range(3):
        months_to_check.append((y_cur, m_cur))
        m_cur += 1
        if m_cur > 12:
            m_cur = 1
            y_cur += 1

    limit_monthly = min(max_date, today + timedelta(days=60))
    for mo_cc, mo_city, mo_title, mo_venue, mo_cat, week_rule, w_dow, mo_time, mo_indoor, mo_src, mo_url in IT_MONTHLY_EVENTS:
        if week_rule not in (1, 2, 3, 4, -1) or not isinstance(w_dow, int) or not (0 <= w_dow <= 6):
            continue
        for yr, mn in months_to_check:
            ev_d = _nth_weekday_of_month(yr, mn, w_dow, week_rule)
            if ev_d and today <= ev_d <= limit_monthly:
                raw_items.append({
                    "title": mo_title,
                    "city": mo_city,
                    "country": mo_cc,
                    "plz": "",
                    "venue": mo_venue,
                    "date": ev_d,
                    "end_date": ev_d,
                    "time": mo_time,
                    "indoor": mo_indoor,
                    "category": mo_cat,
                    "description": "",
                    "source": mo_src,
                    "url": mo_url,
                    "raw_text": mo_title,
                })

    return raw_items
