"""Парсеры и сборщики мероприятий для Испании (ES) и Португалии (PT),
включая Балеарские и Канарские острова, Мадейру и Азорские острова."""

import calendar
import json
import re
import time
from datetime import date, timedelta
from urllib.parse import urljoin, urlparse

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
from scrapers.countries.es_pt_data import (
    ES_CITY_CANONICAL,
    ES_CITY_COORDS,
    ES_OSM_REGIONS,
    ES_PLZ2_COORDS,
    ES_POLYGON,
    ES_PT_MONTHLY_EVENTS,
    ES_PT_WEEKLY_EVENTS,
    ES_SOURCES,
    MANUAL_ES_PT_EVENTS,
    PT_CITY_CANONICAL,
    PT_CITY_COORDS,
    PT_OSM_REGIONS,
    PT_PLZ2_COORDS,
    PT_POLYGON,
    PT_SOURCES,
)

# Регистрируем Испанию (материк + Балеары + Канары) и Португалию (материк + Мадейра + Азоры)
register_country(
    "ES",
    {
        "name": "Spain",
        "bounds": (27.50, 43.85, -18.30, 4.45),
        "city_coords": ES_CITY_COORDS,
        "canonical_cities": ES_CITY_CANONICAL,
        "plz_coords": ES_PLZ2_COORDS,
        "default_osm_title": "Mercadillo",
        "xmas_city_prefix": "Mercados de Navidad",
        "min_fallback": 10,
    },
    polygon=ES_POLYGON,
    osm_regions=ES_OSM_REGIONS,
)

register_country(
    "PT",
    {
        "name": "Portugal",
        "bounds": (32.30, 42.20, -31.50, -6.15),
        "city_coords": PT_CITY_COORDS,
        "canonical_cities": PT_CITY_CANONICAL,
        "plz_coords": PT_PLZ2_COORDS,
        "default_osm_title": "Mercado Municipal",
        "xmas_city_prefix": "Mercados de Natal",
        "min_fallback": 8,
    },
    polygon=PT_POLYGON,
    osm_regions=PT_OSM_REGIONS,
)

# Предкомпилированные паттерны городов ES и PT
_ES_CITY_PATTERNS = [
    (k, re.compile(r"(?<![A-Za-zÀ-ÿ])" + re.escape(k) + r"(?![A-Za-zÀ-ÿ])", re.I))
    for k in sorted(ES_CITY_COORDS.keys(), key=len, reverse=True)
    if len(k) >= 4
]
_PT_CITY_PATTERNS = [
    (k, re.compile(r"(?<![A-Za-zÀ-ÿ])" + re.escape(k) + r"(?![A-Za-zÀ-ÿ])", re.I))
    for k in sorted(PT_CITY_COORDS.keys(), key=len, reverse=True)
    if len(k) >= 4
]

ES_POSTCODE_CITY_RE = re.compile(
    r"\b(0[1-9]\d{3}|[1-4]\d{4}|5[0-2]\d{3})\s+([A-ZÁÉÍÓÚÜÑÇ][A-Za-zÀ-ÿ\-' ]{2,36})"
)
PT_POSTCODE_CITY_RE = re.compile(
    r"\b([1-9]\d{3}-\d{3})\s+([A-ZÁÀÂÃÉÊÍÓÔÕÚÇ][A-Za-zÀ-ÿ\-' ]{2,36})"
)

ES_PT_JUNK_TITLE_RE = re.compile(
    r"^(?:ver\s+m[aá]s|leer\s+m[aá]s|saber\s+mais|ver\s+detalles|detalhes|contacto|contato|"
    r"cookies?|pol[ií]tica\s+de\s+privacidad[e]?|aviso\s+legal|inicio|in[ií]cio|buscar|"
    r"pesquisar|mapa|filtro|calendario|calend[aá]rio|programa|todos\s+los\s+mercadillos|"
    r"todas\s+as\s+feiras|añadir\s+mercadillo|publicar|newsletter|iniciar\s+sesi[oó]n)$",
    re.I,
)

MAX_DATES_PER_BLOCK = 8

_ES_PT_FAKE_CITIES = {
    "españa", "espana", "spain", "portugal", "fecha", "data", "horario", "horário",
    "domingo", "sábado", "sabado", "viernes", "jueves", "miércoles", "martes", "lunes",
    "segunda", "terça", "quarta", "quinta", "sexta", "mercadillo", "mercado", "rastro", "feira",
    "precio", "preço", "entrada", "gratis", "grátis", "gratuito", "gratuita",
    "ubicación", "ubicacion", "local", "localización", "localizacao",
    "dirección", "direccion", "morada", "programa", "cartel",
    "información", "informacion", "informação", "contacto", "contato", "detalles", "detalhes",
}

_ES_PT_MARKET_STRICT_RE = re.compile(
    r"(?:rastro|rastrillo|mercadillo|mercado\s+(?:de\s+navidad|de\s+natal|medieval|de\s+antig|de\s+artesan|de\s+segunda|de\s+productores|ecol[oó]gic|municipal|semanal|dominical)|"
    r"mercat|fira\s+(?:de\s+nadal|de\s+santa|de\s+reis|medieval|d'antig)|encants|almoneda|desembalaje|"
    r"feira\s+(?:da\s+ladra|da\s+vandoma|da\s+bagageira|de\s+velharias|de\s+antiguidades|de\s+artesanato|de\s+natal|semanal|mensal|medieval|tradicional)|"
    r"velharias|antig[uü]edades|antiguidades|flea\s+market)",
    re.I,
)

_ES_PT_RECURRING_SKIP_RE = re.compile(
    r"(?:cookies?|pol[ií]tica\s+de\s+privacidad|aviso\s+legal|"
    r"reg[ií]str(?:ar(?:se)?|o\s+de\s+usu[aá]rio|o\s+gratuito|e-?se)|newsletter|copyright|"
    r"todos\s+los\s+derechos|todos\s+os\s+direitos|iniciar\s+sesi[oó]n)",
    re.I,
)

_ES_PT_CITY_LOWER = {"de", "del", "la", "las", "los", "el", "y", "e", "da", "do", "das", "dos", "en", "i", "des", "ses", "a"}

# Паттерны дней недели и порядковых числительных для ES и PT
_ES_PT_DOW_PAT = {
    0: r"(?:lunes|segundas?(?:-feiras?)?|dilluns)",
    1: r"(?:martes|ter[çc]as?(?:-feiras?)?|dimarts)",
    2: r"(?:mi[eé]rcoles|quartas?(?:-feiras?)?|dimecres)",
    3: r"(?:jueves|quintas?(?:-feiras?)?|dijous)",
    4: r"(?:viernes|sextas?(?:-feiras?)?|divendres)",
    5: r"(?:s[aá]bados?|dissabtes?)",
    6: r"(?:domingos?|diumenges?)",
}

_ES_PT_WEEK_ORD_MAP = [
    (1, r"(?:(?i:primer[oa]?|primeir[oa]?)|\b1\.?[ºª°o]?|\b1er\b)"),
    (2, r"(?:(?i:segund[oa])|\b2\.?[ºª°o]?)"),
    (3, r"(?:(?i:tercer[oa]?|terceir[oa])|\b3\.?[ºª°o]?|\b3er\b)"),
    (4, r"(?:(?i:cuart[oa]|quart[oa])|\b4\.?[ºª°o]?)"),
    (-1, r"(?:(?i:[uú]ltim[oa]))"),
]


def _format_es_pt_city_name(name: str) -> str:
    clean = re.sub(r"\s+", " ", (name or "").strip(" ,.-|/:;"))
    if not clean:
        return ""

    def _cap(p: str, is_first: bool) -> str:
        low = p.lower()
        if not is_first and low in _ES_PT_CITY_LOWER:
            return low
        if "'" in low:
            a, b = low.split("'", 1)
            return a + "'" + (b[0].upper() + b[1:] if b else b)
        return low[0].upper() + low[1:] if low else low

    out = []
    for idx, w in enumerate(clean.split()):
        if "-" in w:
            out.append("-".join(_cap(p, idx == 0 and j == 0) for j, p in enumerate(w.split("-"))))
        else:
            out.append(_cap(w, idx == 0))
    return " ".join(out)


def find_known_es_city(text: str) -> str:
    if not text:
        return ""
    for k, pat in _ES_CITY_PATTERNS:
        if pat.search(text):
            return ES_CITY_CANONICAL.get(k) or _format_es_pt_city_name(k)
    return ""


def find_known_pt_city(text: str) -> str:
    if not text:
        return ""
    for k, pat in _PT_CITY_PATTERNS:
        if pat.search(text):
            return PT_CITY_CANONICAL.get(k) or _format_es_pt_city_name(k)
    return ""


def clean_es_pt_city(raw_city: str, country: str) -> str:
    c = re.sub(r"\s*\([^)]*\)", "", raw_city or "").strip(" ,.-|/:;")
    c = re.split(
        r"\b(?:España|Spain|Portugal|Provincia|Distrito|Comunidad|Horario|Horário|Fecha|Data|Dirección|Morada|"
        r"Mercadillo|Mercado|Rastro|Feira|Todos\s+los|Todos\s+os)\b",
        c,
        flags=re.I,
    )[0].strip(" ,.-|/:;")
    find_fn = find_known_es_city if country == "ES" else find_known_pt_city
    canon_map = ES_CITY_CANONICAL if country == "ES" else PT_CITY_CANONICAL
    known = find_fn(c)
    if known:
        return known
    res = c.strip(" ,.-|/:;")
    if not res or len(res.split()) > 4:
        return ""
    if len(res) > 38:
        cut = res[:38]
        res = (cut.rsplit(" ", 1)[0] if " " in cut else cut).strip(" ,.-|/:;")
    if not res or res.lower() in _ES_PT_FAKE_CITIES or re.search(r"\d", res):
        return ""
    if res.lower() in canon_map:
        return canon_map[res.lower()]
    if res.isupper() or res.islower():
        return _format_es_pt_city_name(res)
    return res


def _is_bad_es_pt_title(title: str) -> bool:
    t = (title or "").strip(" *|/:;-·")
    if len(t) < 4 or len(t) > 150:
        return True
    if ES_PT_JUNK_TITLE_RE.fullmatch(t):
        return True
    if re.fullmatch(r"[\d\s.,:\-–/]+", t):
        return True
    return False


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


def _extract_es_pt_recurring_dates(text: str, today: date, days_ahead: int = 60) -> list[date]:
    """Разворачивает испанские и португальские словесные расписания ('todos los domingos', 'sábados y domingos',
    'primer domingo de mes', 'terças e sábados', '1.º e 3.º domingo do mês', 'último sábado do mês') в даты."""
    raw_txt = text or ""
    low = raw_txt.lower()
    out: set[date] = set()
    limit_d = today + timedelta(days=days_ahead)

    months_to_check = []
    y_cur, m_cur = today.year, today.month
    for _ in range(3):
        months_to_check.append((y_cur, m_cur))
        m_cur += 1
        if m_cur > 12:
            m_cur = 1
            y_cur += 1

    matched_monthly = False
    _sec_ord = r"(?:(?i:primer[oa]?|primeir[oa]?|segund[oa]|tercer[oa]?|terceir[oa]|cuart[oa]|quart[oa]|[uú]ltim[oa])|\b[1-4]\.?[ºª°o]?)"

    # 1a. Ежемесячные выходные целиком ("primer fin de semana", "2.º fim de semana")
    for ord_val, ord_pat in _ES_PT_WEEK_ORD_MAP:
        pat_wk = re.compile(
            ord_pat + r"(?:\s*(?:(?i:y|e)|,)\s*" + _sec_ord + r")?\s+(?i:fin(?:es)?\s+de\s+semana|fim\s+de\s+semana)"
        )
        pat_wk2 = re.compile(
            r"(?:(?i:primer[oa]?|primeir[oa]?|segund[oa]|tercer[oa]?|terceir[oa])|\b[1-3]\.?[ºª°o]?)\s*(?:(?i:y|e)|,)\s*"
            + ord_pat + r"\s+(?i:fin(?:es)?\s+de\s+semana|fim\s+de\s+semana)"
        )
        if pat_wk.search(raw_txt) or pat_wk2.search(raw_txt):
            matched_monthly = True
            for yr, mn in months_to_check:
                for wk_dow in (5, 6):
                    ev_d = _nth_weekday_of_month(yr, mn, wk_dow, ord_val)
                    if ev_d and today <= ev_d <= limit_d:
                        out.add(ev_d)

    # 1b. Ежемесячные дни недели ("primer domingo de mes", "1.º e 3.º sábado do mês", "último domingo del mes")
    for dow, dow_pat in _ES_PT_DOW_PAT.items():
        dow_ci = r"(?i:" + dow_pat + r")"
        for ord_val, ord_pat in _ES_PT_WEEK_ORD_MAP:
            pat_combo = re.compile(
                ord_pat
                + r"(?:\s*(?:(?i:y|e)|,)\s*" + _sec_ord + r")?"
                + r"\s+(?:(?i:s[aá]bados?)\s*(?:(?i:y|e)|,)\s*)?"
                + dow_ci
                + r"(?:\s+(?i:de\s+cada\s+mes|del?\s+mes|do\s+m[eê]s|de\s+cada\s+m[eê]s))?"
            )
            pat_second = re.compile(
                r"(?:(?i:primer[oa]?|primeir[oa]?|segund[oa]|tercer[oa]?|terceir[oa])|\b[1-3]\.?[ºª°o]?)\s*(?:(?i:y|e)|,)\s*"
                + ord_pat
                + r"\s+(?:(?i:s[aá]bados?)\s*(?:(?i:y|e)|,)\s*)?"
                + dow_ci
            )
            if pat_combo.search(raw_txt) or pat_second.search(raw_txt):
                matched_monthly = True
                for yr, mn in months_to_check:
                    ev_d = _nth_weekday_of_month(yr, mn, dow, ord_val)
                    if ev_d and today <= ev_d <= limit_d:
                        out.add(ev_d)

    # 2. Еженедельные правила ("todos los domingos", "sábados y domingos", "terças e sábados", "todos os sábados")
    weekly_dows: set[int] = set()
    if not matched_monthly:
        if re.search(r"\bs[aá]bados?\s*(?:y|e|,)\s*domingos?\b|\bfines\s+de\s+semana\b|\bfins\s+de\s+semana\b", low):
            weekly_dows.update((5, 6))
        if re.search(r"\bter[çc]as?(?:-feiras?)?\s*(?:e|,)\s*s[aá]bados?\b", low):
            weekly_dows.update((1, 5))
        if re.search(r"\bmi[eé]rcoles\s*(?:y|,)\s*s[aá]bados?\b", low):
            weekly_dows.update((2, 5))
        if re.search(r"\bjueves\s*(?:y|,)\s*s[aá]bados?\b", low):
            weekly_dows.update((3, 5))
        if not weekly_dows:
            for dow, dow_pat in _ES_PT_DOW_PAT.items():
                if re.search(r"(?:todos\s+los|todos\s+os|todas\s+as|cada|los|os)\s+" + dow_pat + r"\b", low):
                    weekly_dows.add(dow)
    else:
        # Если в блоке уже есть ежемесячное правило, добираем еженедельные дни только по явному маркеру
        # ("todos los sábados", "cada domingo"), чтобы не размножать "primer domingo de mes".
        for dow, dow_pat in _ES_PT_DOW_PAT.items():
            if re.search(r"\b(?:todos\s+los|todos\s+os|todas\s+as|cada)\s+" + dow_pat + r"\b", low):
                weekly_dows.add(dow)

    if len(weekly_dows) > 2:
        pref = [d for d in (5, 6, 3, 2, 4, 1, 0) if d in weekly_dows]
        weekly_dows = set(pref[:2])
    for dow in weekly_dows:
        for offset in range(min(days_ahead, 28)):
            d_cand = today + timedelta(days=offset)
            if d_cand.weekday() == dow:
                out.add(d_cand)

    return sorted(out)


def _find_es_pt_subpages(soup: BeautifulSoup, page_url: str, country: str, max_pages: int = 22) -> list[str]:
    """Динамически находит реальные разделы провинций и островов на корневой странице каталога (без риска 404)."""
    base_host = urlparse(page_url).netloc.lower()
    found = []
    seen = {page_url.rstrip("/")}
    hints = (
        (
            "madrid", "barcelona", "valencia", "malaga", "sevilla", "alicante", "murcia",
            "baleares", "mallorca", "ibiza", "menorca", "tenerife", "gran-canaria", "las-palmas",
            "lanzarote", "fuerteventura", "cadiz", "granada", "cordoba", "almeria",
            "girona", "tarragona", "bilbao", "vizcaya", "bizkaia", "zaragoza", "asturias",
            "cantabria", "galicia", "coruna", "pontevedra", "navarra", "castellon",
            "rastro", "antiguedades", "mercadillos",
        )
        if country == "ES"
        else ("lisboa", "porto", "braga", "coimbra", "aveiro", "faro", "algarve", "madeira", "funchal", "acores", "velharias", "antiguidades", "feiras", "ladra")
    )
    scored = []
    for a in soup.find_all("a", href=True):
        href = str(a.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        full = urljoin(page_url, href).split("#")[0]
        parsed = urlparse(full)
        if parsed.netloc.lower() != base_host or not parsed.path.strip("/"):
            continue
        path_low = parsed.path.lower()
        if any(ext in path_low for ext in (".jpg", ".png", ".pdf", ".css", ".js", "contacto", "privacidad", "cookies", "login", "aviso")):
            continue
        norm = full.rstrip("/")
        if norm in seen:
            continue
        blob = f"{path_low} {a.get_text(' ', strip=True).lower()}"
        score = sum(1 for h in hints if h in blob)
        if score > 0:
            # Приоритет — обзорным страницам провинций/островов (/mercadillos/tenerife, /en.alicante)
            segs = [s for s in path_low.strip("/").split("/") if s]
            if (len(segs) == 2 and segs[0] == "mercadillos") or (len(segs) == 1 and segs[0].startswith("en.")):
                score += 4
            seen.add(norm)
            scored.append((score, full))
    scored.sort(key=lambda x: x[0], reverse=True)
    for _, u in scored[:max_pages]:
        found.append(u)
    return found


def parse_es_pt_generic(
    soup: BeautifulSoup,
    default_cat: str,
    source_domain: str,
    country: str,
    page_url: str,
    today: date,
    fallback_city: str = "",
    strict_market: bool = False,
) -> list[dict]:
    """Универсальный парсер для испанских и португальских сайтов (JSON-LD + конкретные даты + регулярные расписания)."""
    results = []
    seen = set()
    jsonld_url_dates = set()
    ref_year = today.year
    find_city_fn = find_known_es_city if country == "ES" else find_known_pt_city
    coords_map = ES_CITY_COORDS if country == "ES" else PT_CITY_COORDS
    psc_re = ES_POSTCODE_CITY_RE if country == "ES" else PT_POSTCODE_CITY_RE
    default_prefix = "Mercadillo" if country == "ES" else "Feira"

    # 1. JSON-LD Event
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
                if _is_bad_es_pt_title(raw_title) or is_spam(combined, title=raw_title):
                    continue
                if strict_market and not _ES_PT_MARKET_STRICT_RE.search(combined):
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
                ev_url_ld = (jsonld_event_url(node, page_url) if node.get("url") else "") or (
                    page_url if fallback_city and not _is_bare_aggregator_url(page_url) else ""
                )

                city = clean_es_pt_city(
                    find_city_fn(raw_title)
                    or city_cand
                    or find_city_fn(f"{loc_name} {street_str} {combined}")
                    or fallback_city,
                    country,
                )
                if not city:
                    continue
                cat = classify_category(combined, default_cat, title=raw_title) or default_cat
                title = sanitize_title(raw_title, city, default_prefix=default_prefix)
                venue_parts = [p for p in (loc_name, street_str, f"{plz_cand} {city}".strip()) if p]
                venue = ", ".join(dict.fromkeys(venue_parts))[:120] or city

                norm_u_ld = ev_url_ld.rstrip("/").lower() if ev_url_ld and ev_url_ld.rstrip("/") != page_url.rstrip("/") else ""
                key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
                u_key_ld = (norm_u_ld, start_d.isoformat()) if norm_u_ld else None
                if key not in seen and not (u_key_ld and u_key_ld in jsonld_url_dates):
                    seen.add(key)
                    if u_key_ld:
                        jsonld_url_dates.add(u_key_ld)
                    results.append({
                        "title": title,
                        "city": city,
                        "country": country,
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

    # 2. HTML-карточки (конкретные даты + регулярные словесные графики)
    for block in soup.find_all(["article", "li", "tr", "div", "p", "a"]):
        if block.name == "div" and (len(block.find_all("article")) > 1 or len(block.find_all("li")) > 2):
            continue
        raw_ml = block.get_text("\n", strip=True)
        text = re.sub(r"\s+", " ", raw_ml).strip()
        if len(text) < 18 or len(text) > 750:
            continue
        if len(block.find_all(["h2", "h3", "h4"])) > 2:
            continue
        if is_spam(text) or _ES_PT_RECURRING_SKIP_RE.search(text):
            continue
        if strict_market and not _ES_PT_MARKET_STRICT_RE.search(text):
            continue

        date_pairs: list[tuple[date, date]] = []
        s_d, e_d = parse_date_span(text, ref_year, max_span_days=90)
        if s_d:
            date_pairs.append((s_d, e_d or s_d))
        else:
            rec_dates = _extract_es_pt_recurring_dates(text, today, days_ahead=45)
            for rd in rec_dates:
                date_pairs.append((rd, rd))
        if not date_pairs:
            continue

        plz = ""
        plz_city = ""
        m_psc = psc_re.search(text)
        if m_psc:
            plz = m_psc.group(1)
            plz_city = m_psc.group(2)

        raw_title = ""
        for tag in block.find_all(["h1", "h2", "h3", "h4"]) + block.find_all(["strong", "b", "a"]):
            cand = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip(" *|/:;-·")
            if _is_bad_es_pt_title(cand) or cand.lower() in coords_map:
                continue
            if parse_date_span(cand, ref_year)[0] and len(cand) < 42:
                continue
            raw_title = cand
            break

        city = clean_es_pt_city(
            find_city_fn(raw_title) or plz_city or find_city_fn(text) or fallback_city,
            country,
        )
        if not city:
            continue
        if not raw_title or raw_title.lower() == city.lower() or len(raw_title) < 5:
            raw_title = f"{default_prefix} {city}"

        cat = classify_category(f"{raw_title} {text}", default_cat, title=raw_title) or default_cat
        title = sanitize_title(raw_title, city, default_prefix=default_prefix)
        ev_u = event_link(block, page_url) or (page_url if fallback_city and not _is_bare_aggregator_url(page_url) else "")
        venue = f"{plz} {city}".strip() if plz else city
        ev_time = parse_time(raw_ml)

        norm_u = ev_u.rstrip("/").lower() if ev_u and ev_u.rstrip("/") != page_url.rstrip("/") else ""
        for d_start, d_end in date_pairs[:MAX_DATES_PER_BLOCK]:
            key = (city.lower(), d_start.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
            u_key = (norm_u, d_start.isoformat()) if norm_u else None
            if key in seen or (u_key and u_key in jsonld_url_dates):
                continue
            seen.add(key)
            results.append({
                "title": title,
                "city": city,
                "country": country,
                "plz": plz,
                "venue": venue[:120],
                "date": d_start,
                "end_date": d_end,
                "time": ev_time,
                "indoor": detect_indoor(text),
                "category": cat,
                "description": "",
                "source": source_domain,
                "url": ev_u,
                "raw_text": text[:400],
            })
    return results


def _collect_es_or_pt(target_cc: str, today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает сырые события для Испании (ES) или Португалии (PT) — материк и все острова."""
    raw_items: list[dict] = []
    sources = ES_SOURCES if target_cc == "ES" else PT_SOURCES
    stat_key = "es_sources" if target_cc == "ES" else "pt_sources"
    st = source_stats.setdefault(stat_key, {"ok_urls": 0, "total_urls": 0, "raw_found": 0}) if sources else {"ok_urls": 0, "total_urls": 0, "raw_found": 0}
    succeeded_domains: set[str] = set()
    failed_domains: set[str] = set()
    seen_page_url_dates: set[tuple[str, str]] = set()

    for mode, def_cat, url, fallback_city in sources:
        urls_to_fetch = [url]
        idx = 0
        expanded = False
        while idx < len(urls_to_fetch):
            fetch_url = urls_to_fetch[idx]
            idx += 1
            st["total_urls"] += 1
            try:
                resp = http_get(fetch_url, timeout=15, retries=1)
                if resp is not None and resp.status_code == 200:
                    st["ok_urls"] += 1
                    domain = urlparse(fetch_url).netloc.lower().removeprefix("www.")
                    soup = BeautifulSoup(resp.text, "html.parser")
                    items = parse_es_pt_generic(
                        soup,
                        def_cat,
                        domain,
                        target_cc,
                        fetch_url,
                        today,
                        fallback_city=fallback_city,
                        strict_market=(mode in ("es_generic", "pt_generic")),
                    )
                    deduped_items = []
                    fetch_u_norm = fetch_url.rstrip("/").lower()
                    for it in items:
                        it_u = (it.get("url") or "").rstrip("/").lower()
                        it_ukey = (it_u, it["date"].isoformat()) if (it_u and it_u != fetch_u_norm) else None
                        if it_ukey and it_ukey in seen_page_url_dates:
                            continue
                        if it_ukey:
                            seen_page_url_dates.add(it_ukey)
                        deduped_items.append(it)
                    items = deduped_items
                    succeeded_domains.add(domain)
                    st["raw_found"] += len(items)
                    raw_items.extend(items)
                    print(f"[ok]   {target_cc.lower()}_market ({fetch_url}) -> найдено {len(items)}")
                    if not expanded and mode in ("es_mercadillosemanal", "pt_feiras"):
                        expanded = True
                        for sub_u in _find_es_pt_subpages(soup, fetch_url, target_cc, max_pages=22):
                            if sub_u not in urls_to_fetch:
                                urls_to_fetch.append(sub_u)
                else:
                    failed_domains.add(urlparse(fetch_url).netloc.lower().removeprefix("www."))
                    print(f"[skip] {target_cc.lower()}_market ({fetch_url}) -> HTTP {resp.status_code if resp is not None else 'ERR'}")
            except Exception as exc:
                failed_domains.add(urlparse(fetch_url).netloc.lower().removeprefix("www."))
                print(f"[err]  {target_cc.lower()}_market ({fetch_url}) -> {exc}")
            time.sleep(0.2)

    truly_failed = failed_domains - succeeded_domains
    if truly_failed:
        try:
            prev_events = load_existing_sharded_events()
            for pev in prev_events:
                if (pev.get("country") or "DE").upper() != target_cc:
                    continue
                psrc = (pev.get("source") or "").lower().removeprefix("www.")
                if psrc not in truly_failed or pev.get("weekly") or pev.get("spots"):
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
        except Exception as exc:
            print(f"[warn] Не удалось подхватить кэш для {sorted(truly_failed)}: {exc}")

    # 1. Проверенные сезонные ярмарки (материк + все острова)
    for m_cc, m_city, m_title, m_venue, m_cat, m_indoor, m_time, m_start, m_end, m_src, m_url in MANUAL_ES_PT_EVENTS:
        if m_cc != target_cc:
            continue
        try:
            m_start_d = date.fromisoformat(m_start)
            m_end_d = date.fromisoformat(m_end)
        except (ValueError, TypeError) as exc:
            print(f"[warn] MANUAL_ES_PT_EVENTS: некорректная дата для '{m_title}' ({m_start}..{m_end}): {exc}")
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
    for w_cc, w_city, w_title, w_venue, w_cat, w_dow, w_time, w_indoor, w_src, w_url in ES_PT_WEEKLY_EVENTS:
        if w_cc != target_cc:
            continue
        if not isinstance(w_dow, int) or not (0 <= w_dow <= 6):
            print(f"[warn] ES_PT_WEEKLY_EVENTS: некорректный день недели ({w_dow}) для '{w_title}'")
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

    # 3. Регулярные ежемесячные антикварные ярмарки (на 60 дней вперёд)
    months_to_check = []
    y_cur, m_cur = today.year, today.month
    for _ in range(3):
        months_to_check.append((y_cur, m_cur))
        m_cur += 1
        if m_cur > 12:
            m_cur = 1
            y_cur += 1

    limit_monthly = min(max_date, today + timedelta(days=60))
    for mo_cc, mo_city, mo_title, mo_venue, mo_cat, week_rule, w_dow, mo_time, mo_indoor, mo_src, mo_url in ES_PT_MONTHLY_EVENTS:
        if mo_cc != target_cc:
            continue
        if week_rule not in (1, 2, 3, 4, -1) or not isinstance(w_dow, int) or not (0 <= w_dow <= 6):
            print(f"[warn] ES_PT_MONTHLY_EVENTS: некорректное правило (week={week_rule}, dow={w_dow}) для '{mo_title}'")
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


def collect_es(today: date, max_date: date, source_stats: dict) -> list[dict]:
    return _collect_es_or_pt("ES", today, max_date, source_stats)


def collect_pt(today: date, max_date: date, source_stats: dict) -> list[dict]:
    return _collect_es_or_pt("PT", today, max_date, source_stats)
