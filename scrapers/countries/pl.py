"""Парсеры и сборщик мероприятий для Польши (PL)."""

import calendar
import json
import re
import time
from datetime import date, datetime, timedelta
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from scrapers.core import (
    TZ,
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
from scrapers.countries.pl_data import (
    MANUAL_PL_EVENTS,
    PL_CITY_CANONICAL,
    PL_CITY_COORDS,
    PL_MONTHLY_EVENTS,
    PL_OSM_REGIONS,
    PL_PLZ2_COORDS,
    PL_POLYGON,
    PL_SOURCES,
    PL_WEEKLY_EVENTS,
)

# Регистрируем Польшу в едином реестре при импорте модуля
register_country(
    "PL",
    {
        "name": "Poland",
        "bounds": (49.00, 54.85, 14.12, 24.15),
        "city_coords": PL_CITY_COORDS,
        "canonical_cities": PL_CITY_CANONICAL,
        "plz_coords": PL_PLZ2_COORDS,
        "default_osm_title": "Targowisko",
        "xmas_city_prefix": "Jarmarki bożonarodzeniowe",
        "min_fallback": 10,
    },
    polygon=PL_POLYGON,
    osm_regions=PL_OSM_REGIONS,
)

# Предкомпилированные паттерны польских городов (от длинных названий к коротким)
_PL_CITY_PATTERNS = [
    (k, re.compile(r"(?<![A-Za-zÀ-žĄĆĘŁŃÓŚŹŻąćęłńóśźż])" + re.escape(k) + r"(?![A-Za-zÀ-žĄĆĘŁŃÓŚŹŻąćęłńóśźż])", re.I))
    for k in sorted(PL_CITY_COORDS.keys(), key=len, reverse=True)
    if len(k) >= 4
]

# Польский почтовый индекс: XX-XXX Город
PL_POSTCODE_CITY_RE = re.compile(
    r"\b(\d{2}-\d{3})\s+([A-ZĄĆĘŁŃÓŚŹŻ][A-Za-zĄĆĘŁŃÓŚŹŻąćęłńóśźż\- ]{2,36})"
)

PL_JUNK_TITLE_RE = re.compile(
    r"^(?:zobacz\s+więcej|czytaj\s+więcej|szczegóły|reklama|kontakt|cookies?|archiwum|"
    r"mapa|filtr|szukaj|strona\s+główna|dodaj\s+wydarzenie|kalendarz|program|"
    r"wszystkie\s+wydarzenia|wstęp\s+wolny|brak\s+danych|nabór\s+wystawców|"
    r"powiadomienia\s+o\s+jarmarkach.*|wybierz\s+województwo.*|tu\s+może\s+być\s+twój\s+sklep.*)$",
    re.I,
)

_PL_FAKE_CITIES = {
    "data", "adres", "powiat", "województwo", "reklama", "sobota", "niedziela",
    "piątek", "czwartek", "środa", "wtorek", "poniedziałek", "polska", "program",
    "targ", "targi", "jarmark", "giełda", "bazar", "rynek",
    "wstęp", "wstep", "wolny", "bezpłatny", "bezplatny", "cena", "bilet", "bilety",
    "miejsce", "lokalizacja", "godziny", "godzina", "termin", "terminy", "kontakt",
    "więcej", "wiecej", "szczegóły", "szczegoly", "mapa", "informacje", "info",
    "wydarzenie", "wydarzenia", "kategoria",
}

_PL_VOIVODESHIPS_PAT = (
    r"(?:dolnośląskie|dolnoslaskie|kujawsko-pomorskie|lubelskie|lubuskie|łódzkie|lodzkie|"
    r"małopolskie|malopolskie|mazowieckie|opolskie|podkarpackie|podlaskie|pomorskie|"
    r"śląskie|slaskie|świętokrzyskie|swietokrzyskie|warmińsko-mazurskie|warminsko-mazurskie|"
    r"wielkopolskie|zachodniopomorskie)"
)
PL_VOIVODESHIP_CITY_RE = re.compile(
    r"(?<![A-Za-zÀ-žĄĆĘŁŃÓŚŹŻąćęłńóśźż])"
    r"([A-ZĄĆĘŁŃÓŚŹŻ][A-Za-zĄĆĘŁŃÓŚŹŻąćęłńóśźż\- ]{2,28}?)"
    r"\s*(?:,|·|\(|\bwoj\.?\s*)\s*" + _PL_VOIVODESHIPS_PAT + r"\b",
    re.I,
)
_PL_RECURRING_SKIP_RE = re.compile(
    r"(?:cookies?|polityk[aę]\s+prywatno|regulamin|koszyk|logowanie|rejestracj|newsletter|"
    r"wszelkie\s+prawa\s+zastrzeżone|copyright|kontakt\s+z\s+nami|do\s+koszyka)",
    re.I,
)

_PL_MARKET_STRICT_RE = re.compile(
    r"(?:pchli\s+targ|giełd[ay]\s+staroci|gield[ay]\s+staroci|targ[i]?\s+staroci|"
    r"jarmark|targowisk|bazar|wyprzedaż\s+garażow|wyprzedaz\s+garazow|"
    r"targ\s+(?:śniadaniow|sniadaniow|roln|ekologiczn|rękodzieł|rekodziel)|"
    r"kiermasz|antyki|starocie|rękodzieł|rekodziel|ekobazar|biobazar|kolekcjonersk)",
    re.I,
)

# Паттерны польских регулярных расписаний (для starocia.com, empire-antyki.com, mapastaroci.pl, kochamantyki.pl)
_PL_DOW_PAT = {
    0: r"(?:poniedziałek|poniedzialek|poniedziałki)",
    1: r"(?:wtorek|wtorki)",
    2: r"(?:środ[aęy]|srod[aey])",
    3: r"(?:czwartek|czwartki)",
    4: r"(?:piątek|piatek|piątki)",
    5: r"(?:sobot[aęy]|soboty)",
    6: r"(?:niedziel[aęei]|niedziele)",
}
_PL_WEEK_ORD_MAP = [
    (1, r"(?:(?i:pierwsz[aeyą])|\b1\.?|\bI\b)"),
    (2, r"(?:(?i:drug[aiąe])|\b2\.?|\bII\b)"),
    (3, r"(?:(?i:trzeci[aąe])|\b3\.?|\bIII\b)"),
    (4, r"(?:(?i:czwart[aeyą])|\b4\.?|\bIV\b)"),
    (-1, r"(?:(?i:ostatni[aąe]))"),
]


_PL_CITY_LOWER = {"nad", "pod", "na", "w", "we", "z", "ze", "k.", "koło", "przy", "u", "i"}


def _format_pl_city_name(name: str) -> str:
    """Приводит польское название города к аккуратному регистру (без ALL CAPS и лишних заглавных в предлогах)."""
    clean = re.sub(r"\s+", " ", (name or "").strip(" ,.-|/:;"))
    if not clean:
        return ""

    def _cap_part(p: str, is_first: bool) -> str:
        low = p.lower()
        if not is_first and low in _PL_CITY_LOWER:
            return low
        return low[0].upper() + low[1:] if low else low

    out = []
    for idx, w in enumerate(clean.split()):
        if "-" in w:
            parts = w.split("-")
            out.append("-".join(_cap_part(p, idx == 0 and j == 0) for j, p in enumerate(parts)))
        else:
            out.append(_cap_part(w, idx == 0))
    return " ".join(out)


def find_known_pl_city(text: str) -> str:
    if not text:
        return ""
    for k, pat in _PL_CITY_PATTERNS:
        m = pat.search(text)
        if m:
            return PL_CITY_CANONICAL.get(k) or _format_pl_city_name(k)
    low = text.lower()
    decl_map = (
        ("warszawie", "Warszawa"),
        ("krakowie", "Kraków"),
        ("wrocławiu", "Wrocław"),
        ("wroclawiu", "Wrocław"),
        ("gdańsku", "Gdańsk"),
        ("gdansku", "Gdańsk"),
        ("poznaniu", "Poznań"),
        ("łodzi", "Łódź"),
        ("lodzi", "Łódź"),
        ("szczecinie", "Szczecin"),
        ("katowicach", "Katowice"),
        ("bydgoszczy", "Bydgoszcz"),
        ("lublinie", "Lublin"),
        ("białymstoku", "Białystok"),
        ("toruniu", "Toruń"),
        ("rzeszowie", "Rzeszów"),
        ("kielcach", "Kielce"),
        ("olsztynie", "Olsztyn"),
        ("opolu", "Opole"),
        ("gliwicach", "Gliwice"),
        ("bytomiu", "Bytom"),
        ("świdnicy", "Świdnica"),
        ("swidnicy", "Świdnica"),
        ("częstochowie", "Częstochowa"),
        ("gdyni", "Gdynia"),
        ("sopocie", "Sopot"),
        ("zielonej górze", "Zielona Góra"),
        ("jeleniej górze", "Jelenia Góra"),
        ("zakopanem", "Zakopane"),
        ("sandomierzu", "Sandomierz"),
        ("zamościu", "Zamość"),
        ("przemyślu", "Przemyśl"),
        ("tarnowie", "Tarnów"),
        ("kaliszu", "Kalisz"),
        ("legnicy", "Legnica"),
        ("kołobrzegu", "Kołobrzeg"),
        ("świnoujściu", "Świnoujście"),
        ("zgorzelcu", "Zgorzelec"),
        ("słubicach", "Słubice"),
        ("cieszynie", "Cieszyn"),
        ("wodzisławiu śląskim", "Wodzisław Śląski"),
        ("rudzie śląskiej", "Ruda Śląska"),
        ("dąbrowie górniczej", "Dąbrowa Górnicza"),
        ("bolesławcu", "Bolesławiec"),
        ("zabrzu", "Zabrze"),
        ("jaworze", "Jawor"),
        ("lądku-zdroju", "Lądek-Zdrój"),
        ("głogówku", "Głogówek"),
        ("głuchołazach", "Głuchołazy"),
        ("nysie", "Nysa"),
        ("błoniu", "Błonie"),
        ("kutnie", "Kutno"),
        ("pszczyński", "Pszczyna"),
        ("jarosławska", "Jarosław"),
        ("kamiennej górze", "Kamienna Góra"),
    )
    for form, canon in decl_map:
        if form in low:
            return canon
    return ""


def clean_pl_city(raw_city: str) -> str:
    c = re.sub(r"\s*\([^)]*\)", "", raw_city or "").strip(" ,.-|/:;")
    c = re.split(
        r"\b(?:woj\.|województwo|powiat|gmina|gm\.|Polska|Poland|PL|Adres|Data|Kontakt|"
        r"ul\.|al\.|pl\.|os\.|Rynek|Plac|Targ|Targi|Giełda|Gielda|Jarmark|Bazar|Hala|Park|Stadion|"
        r"sobota|niedziela|piątek|każda|co\s+niedziel)\b",
        c,
        flags=re.I,
    )[0].strip(" ,.-|/:;")
    known = find_known_pl_city(c)
    if known:
        return known
    res = c.strip(" ,.-|/:;")
    if not res or len(res.split()) > 3:
        return ""
    if len(res) > 36:
        cut = res[:36]
        res = (cut.rsplit(" ", 1)[0] if " " in cut else cut).strip(" ,.-|/:;")
    if not res or res.lower() in _PL_FAKE_CITIES or re.search(r"\d", res):
        return ""
    if res.lower() in PL_CITY_CANONICAL:
        return PL_CITY_CANONICAL[res.lower()]
    return _format_pl_city_name(res)


def _is_bad_pl_title(title: str) -> bool:
    t = (title or "").strip(" *|/:;-·")
    if len(t) < 4 or len(t) > 150:
        return True
    if PL_JUNK_TITLE_RE.fullmatch(t):
        return True
    if re.fullmatch(r"[\d\s.,:\-–/]+", t):
        return True
    return False


def _nth_weekday_of_month(year: int, month: int, weekday: int, week_rule: int) -> date | None:
    """Возвращает дату N-го (week_rule >= 1) или последнего (week_rule == -1) дня недели в месяце."""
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


def _extract_pl_recurring_dates(text: str, today: date, days_ahead: int = 60) -> list[date]:
    """Разворачивает польское словесное расписание ('każda niedziela', 'w soboty i niedziele',
    '1 i 3 niedziela miesiąca', 'pierwszy weekend miesiąca', 'ostatnia sobota') в ближайшие даты."""
    raw_txt = text or ""
    low = raw_txt.lower()
    out: set[date] = set()
    limit_d = today + timedelta(days=days_ahead)

    seasonal_summer = bool(
        re.search(
            r"od\s+(?:marca|kwietnia|maja|czerwca)\s+do\s+(?:września|wrzesnia|października|pazdziernika|listopada|sierpnia)",
            low,
        )
    )

    safe_txt = re.sub(
        r"\b(poniedziałek|poniedzialek|wtorek|środ[aęy]|srod[aey]|czwartek|piątek|piatek|sobot[aęy]|soboty)\s+I\s+(?=(?:wtorek|środ|srod|czwartek|piątek|piatek|sobot|niedziel))",
        r"\1 i ",
        raw_txt,
        flags=re.I,
    )

    months_to_check = []
    y_cur, m_cur = today.year, today.month
    for _ in range(3):
        months_to_check.append((y_cur, m_cur))
        m_cur += 1
        if m_cur > 12:
            m_cur = 1
            y_cur += 1

    matched_monthly = False
    _second_ord_pat = r"(?:(?i:pierwsz[aeyą]|drug[aiąe]|trzeci[aąe]|czwart[aeyą]|ostatni[aąe])|\b[1-4]\.?|\bII\b|\bIII\b|\bIV\b)"

    for ord_val, ord_pat in _PL_WEEK_ORD_MAP:
        pat_wknd = re.compile(
            ord_pat + r"(?:\s*(?:(?i:i|oraz)|,)\s*" + _second_ord_pat + r")?\s+(?i:weekend\w*)"
        )
        pat_wknd_second = re.compile(
            r"(?:(?i:pierwsz[aeyą]|drug[aiąe]|trzeci[aąe])|\b[1-3]\.?|\bI\b|\bII\b|\bIII\b)\s*(?:(?i:i|oraz)|,)\s*"
            + ord_pat + r"\s+(?i:weekend\w*)"
        )
        if pat_wknd.search(safe_txt) or pat_wknd_second.search(safe_txt):
            matched_monthly = True
            for yr, mn in months_to_check:
                if seasonal_summer and mn in (11, 12, 1, 2):
                    continue
                for wk_dow in (5, 6):
                    ev_d = _nth_weekday_of_month(yr, mn, wk_dow, ord_val)
                    if ev_d and today <= ev_d <= limit_d:
                        out.add(ev_d)

    for dow, dow_pat in _PL_DOW_PAT.items():
        dow_ci = r"(?i:" + dow_pat + r")"
        for ord_val, ord_pat in _PL_WEEK_ORD_MAP:
            pat_combo = re.compile(
                ord_pat
                + r"(?:\s*(?:(?i:i|oraz)|,)\s*" + _second_ord_pat + r")?"
                + r"\s+(?:(?i:piątek|piatek|sobot[aęy])\s*(?:(?i:i|oraz)|,)\s*)?"
                + dow_ci
            )
            pat_second = re.compile(
                r"(?:(?i:pierwsz[aeyą]|drug[aiąe]|trzeci[aąe])|\b[1-3]\.?|\bI\b|\bII\b|\bIII\b)\s*(?:(?i:i|oraz)|,)\s*"
                + ord_pat
                + r"\s+(?:(?i:piątek|piatek|sobot[aęy])\s*(?:(?i:i|oraz)|,)\s*)?"
                + dow_ci
            )
            if pat_combo.search(safe_txt) or pat_second.search(safe_txt):
                matched_monthly = True
                for yr, mn in months_to_check:
                    if seasonal_summer and mn in (11, 12, 1, 2):
                        continue
                    ev_d = _nth_weekday_of_month(yr, mn, dow, ord_val)
                    if ev_d and today <= ev_d <= limit_d:
                        out.add(ev_d)

    weekly_dows: set[int] = set()
    if not matched_monthly:
        if re.search(
            r"(?:każd[aąey]|kazd[aey]|co\s+tydzień\s+w|co)\s+(?:sobot[aęy]\s*(?:i|,)\s*(?:każd[aąey]\s+)?niedziel|weekend)"
            r"|\b(?:w\s+)?soboty\s*(?:i|,)\s*niedziele\b"
            r"|\bw\s+weekendy\b",
            low,
        ):
            weekly_dows.update((5, 6))
        elif re.search(
            r"(?:każd[aąey]|kazd[aey]|co)\s+piątek\s*(?:i|,)\s*(?:każd[aąey]\s+)?sobot|\bw\s+piątki\s*(?:i|,)\s*soboty\b",
            low,
        ):
            weekly_dows.update((4, 5))
        else:
            for dow, dow_pat in _PL_DOW_PAT.items():
                if re.search(r"(?:każd[aąey]|kazd[aey]|co\s+tydzień\s+w|co)\s+" + dow_pat, low):
                    weekly_dows.add(dow)
            if not weekly_dows:
                if re.search(r"\bw\s+niedziele\b", low):
                    weekly_dows.add(6)
                if re.search(r"\bw\s+soboty\b", low):
                    weekly_dows.add(5)
    else:
        # Если в блоке уже есть ежемесячное правило, добираем еженедельные дни только при строгом маркере
        # ("każda sobota", "co sobotę") прямо перед днём недели — "każda pierwsza niedziela" сюда не попадёт.
        for dow, dow_pat in _PL_DOW_PAT.items():
            if re.search(r"\b(?:każd[aąey]|kazd[aey]|co\s+tydzień\s+w|co)\s+" + dow_pat + r"\b", low):
                weekly_dows.add(dow)

    for dow in weekly_dows:
        for offset in range(min(days_ahead, 28)):
            d_cand = today + timedelta(days=offset)
            if seasonal_summer and d_cand.month in (11, 12, 1, 2):
                continue
            if d_cand.weekday() == dow:
                out.add(d_cand)

    return sorted(out)


def _extract_voivodeship_city(text: str) -> str:
    """Извлекает название любого польского города/гмины перед названием воеводства ('Płock, mazowieckie')."""
    m = PL_VOIVODESHIP_CITY_RE.search(text or "")
    if not m:
        return ""
    cand = m.group(1).strip(" ,.-|/:;·")
    if re.search(r"\b(?:jarmark|giełd|gield|targ|bazar|kiermasz|festiwal|imprez|wydarzen)\b", cand, re.I):
        return ""
    return clean_pl_city(cand)


def _parse_pl_recurring_catalog(
    soup: BeautifulSoup,
    default_cat: str,
    source_domain: str,
    page_url: str,
    today: date,
) -> list[dict]:
    """Парсер общепольских справочников регулярных барахолок (empire-antyki.com, kochamantyki.pl)."""
    results = []
    seen = set()

    for block in soup.find_all(["tr", "li", "p", "article", "div"]):
        if block.name == "div" and block.find(["tr", "li", "p", "article"]) is not None:
            continue
        raw_ml = block.get_text("\n", strip=True)
        text = re.sub(r"\s+", " ", raw_ml).strip()
        if len(text) < 14 or len(text) > 700:
            continue
        if is_spam(text) or _PL_RECURRING_SKIP_RE.search(text):
            continue

        dates = _extract_pl_recurring_dates(text, today, days_ahead=60)
        if not dates:
            continue

        plz = ""
        plz_city = ""
        m_psc = PL_POSTCODE_CITY_RE.search(text)
        if m_psc:
            plz = m_psc.group(1)
            plz_city = m_psc.group(2)

        cell_city_cand = ""
        if block.name == "tr":
            cells = [re.sub(r"\s+", " ", td.get_text(" ", strip=True)).strip() for td in block.find_all(["td", "th"])]
            if cells and 3 <= len(cells[0]) <= 36:
                cell_city_cand = cells[0]

        raw_title = ""
        for tag in block.find_all(["h1", "h2", "h3", "h4", "strong", "b", "a"]):
            cand = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip(" *|/:;-·")
            if _is_bad_pl_title(cand) or cand.lower() in PL_CITY_COORDS:
                continue
            if len(cand) >= 6:
                raw_title = cand
                break

        lead_city_cand = ""
        m_lead = re.match(r"^([A-ZĄĆĘŁŃÓŚŹŻ][A-Za-zĄĆĘŁŃÓŚŹŻąćęłńóśźż\- ]{2,26}?)\s*(?:[-–—:]|\()", text)
        if m_lead:
            lead_city_cand = m_lead.group(1).strip()

        city = clean_pl_city(
            find_known_pl_city(raw_title)
            or plz_city
            or find_known_pl_city(text)
            or _extract_voivodeship_city(text)
            or cell_city_cand
            or lead_city_cand
        )
        if not city:
            continue

        if not raw_title or raw_title.lower() == city.lower() or len(raw_title) < 6:
            raw_title = f"Giełda Staroci {city}"
        elif city.lower() not in raw_title.lower() and len(raw_title) < 42:
            raw_title = f"{raw_title} — {city}"

        cat = classify_category(f"{raw_title} {text}", default_cat, title=raw_title) or default_cat
        title = sanitize_title(raw_title, city, default_prefix="Giełda Staroci")

        m_addr = re.search(
            r"\b((?:ul\.|al\.|pl\.|os\.)\s*[A-ZĄĆĘŁŃÓŚŹŻa-ząćęłńóśźż0-9.\-/ ]{3,45}|Rynek(?:\s+Główny|\s+Staromiejski)?|Plac\s+[A-ZĄĆĘŁŃÓŚŹŻ][a-ząćęłńóśźż\- ]{2,28})",
            text,
        )
        addr_part = m_addr.group(1).strip(" ,.-;:") if m_addr else ""
        venue_parts = [p for p in (addr_part, f"{plz} {city}".strip()) if p]
        venue = ", ".join(dict.fromkeys(venue_parts))[:120] or city

        ev_u = event_link(block, page_url)
        ev_time = parse_time(text)

        for ev_d in dates:
            key = (city.lower(), ev_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
            if key in seen:
                continue
            seen.add(key)
            results.append({
                "title": title,
                "city": city,
                "country": "PL",
                "plz": plz,
                "venue": venue,
                "date": ev_d,
                "end_date": ev_d,
                "time": ev_time,
                "indoor": detect_indoor(text),
                "category": cat,
                "description": "",
                "source": source_domain,
                "url": ev_u,
                "raw_text": text[:400],
            })
    return results


def _find_pl_pagination_urls(soup: BeautifulSoup, page_url: str, max_extra: int = 3) -> list[str]:
    """Находит реальные ссылки пагинации (?strona=2, ?page=2, /page/2/) на польских агрегаторах."""
    base_host = urlparse(page_url).netloc.lower()
    found = []
    seen = {page_url.rstrip("/")}
    for a in soup.find_all("a", href=True):
        href = str(a.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:")):
            continue
        if not re.search(r"(?:[?&](?:strona|page|p)=[2-8]\b|/page/[2-8]/?$|/strona/[2-8]/?$)", href, re.I):
            continue
        full = urljoin(page_url, href)
        if urlparse(full).netloc.lower() != base_host:
            continue
        norm = full.rstrip("/")
        if norm not in seen:
            seen.add(norm)
            found.append(full)
        if len(found) >= max_extra:
            break
    return found


def parse_pl_generic(
    soup: BeautifulSoup,
    default_cat: str,
    source_domain: str,
    page_url: str,
    fallback_city: str = "",
    strict_market: bool = False,
) -> list[dict]:
    """Универсальный парсер для польских сайтов с конкретными датами (gdziejarmarki.pl, targstarociwroclaw.pl и др.)."""
    results = []
    seen = set()
    seen_url_date = set()
    ref_year = datetime.now(TZ).year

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
                if _is_bad_pl_title(raw_title) or is_spam(combined, title=raw_title):
                    continue
                if strict_market and not _PL_MARKET_STRICT_RE.search(combined):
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

                city = clean_pl_city(
                    find_known_pl_city(raw_title)
                    or city_cand
                    or find_known_pl_city(f"{loc_name} {street_str} {combined}")
                    or fallback_city
                )
                if not city:
                    continue
                cat = classify_category(combined, default_cat, title=raw_title) or default_cat
                title = sanitize_title(raw_title, city, default_prefix="Targ staroci")
                venue_parts = [p for p in (loc_name, street_str, f"{plz_cand} {city}".strip()) if p]
                venue = ", ".join(dict.fromkeys(venue_parts))[:120]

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
                        "country": "PL",
                        "plz": plz_cand,
                        "venue": venue or city,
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

    # 2. HTML-карточки
    for block in soup.find_all(["article", "li", "tr", "div", "a"]):
        raw_ml = block.get_text("\n", strip=True)
        text = re.sub(r"\s+", " ", raw_ml).strip()
        if len(text) < 20 or len(text) > 750:
            continue
        if len(block.find_all(["h2", "h3", "h4"])) > 2:
            continue
        if block.name == "div" and (len(block.find_all("article")) > 1 or len(block.find_all("li")) > 2):
            continue
        if is_spam(text):
            continue
        if strict_market and not _PL_MARKET_STRICT_RE.search(text):
            continue

        start_d, end_d = parse_date_span(text, ref_year, max_span_days=90)
        if not start_d:
            continue

        plz = ""
        plz_city = ""
        m_psc = PL_POSTCODE_CITY_RE.search(text)
        if m_psc:
            plz = m_psc.group(1)
            plz_city = m_psc.group(2)

        raw_title = ""
        for tag in block.find_all(["h1", "h2", "h3", "h4"]) + block.find_all(["strong", "a"]):
            cand = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip(" *|/:;-·")
            if _is_bad_pl_title(cand) or cand.lower() in PL_CITY_COORDS:
                continue
            if parse_date_span(cand, ref_year)[0] and len(cand) < 42:
                continue
            raw_title = cand
            break

        city = clean_pl_city(find_known_pl_city(raw_title) or plz_city or find_known_pl_city(text) or _extract_voivodeship_city(text) or fallback_city)
        if not city or not raw_title or raw_title.lower() == city.lower():
            continue

        cat = classify_category(f"{raw_title} {text}", default_cat, title=raw_title) or default_cat
        title = sanitize_title(raw_title, city, default_prefix="Targ staroci")
        ev_u = event_link(block, page_url) or (page_url if fallback_city and not _is_bare_aggregator_url(page_url) else "")
        venue = f"{plz} {city}".strip() if plz else city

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
            "country": "PL",
            "plz": plz,
            "venue": venue[:120],
            "date": start_d,
            "end_date": end_d or start_d,
            "time": parse_time(raw_ml),
            "indoor": detect_indoor(text),
            "category": cat,
            "description": "",
            "source": source_domain,
            "url": ev_u,
            "raw_text": text[:400],
        })
    return results


def collect_pl(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает события по Польше (веб-источники + сезонные ярмарки + еженедельные и ежемесячные рынки)."""
    raw_items: list[dict] = []
    st = source_stats.setdefault("pl_sources", {"ok_urls": 0, "total_urls": 0, "raw_found": 0})
    succeeded_domains: set[str] = set()
    failed_domains: set[str] = set()

    for mode, def_cat, url, fallback_city in PL_SOURCES:
        urls_to_fetch = [url]
        idx = 0
        paginated = False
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
                    if mode == "pl_recurring":
                        items = _parse_pl_recurring_catalog(soup, def_cat, domain, fetch_url, today)
                        # Также добираем конкретные даты, если они есть на этой же странице
                        items_dated = parse_pl_generic(soup, def_cat, domain, fetch_url, fallback_city=fallback_city, strict_market=True)
                        items.extend(items_dated)
                    else:
                        items = parse_pl_generic(
                            soup,
                            def_cat,
                            domain,
                            fetch_url,
                            fallback_city=fallback_city,
                            strict_market=(mode == "pl_strict"),
                        )
                    if items:
                        succeeded_domains.add(domain)
                    else:
                        failed_domains.add(domain)
                    st["raw_found"] += len(items)
                    raw_items.extend(items)
                    print(f"[ok]   pl_market ({fetch_url}) -> найдено {len(items)}")
                    if items and not paginated and mode == "pl_gdziejarmarki":
                        paginated = True
                        for ep in _find_pl_pagination_urls(soup, fetch_url, max_extra=4):
                            if ep not in urls_to_fetch:
                                urls_to_fetch.append(ep)
                else:
                    failed_domains.add(urlparse(fetch_url).netloc.lower().removeprefix("www."))
                    print(f"[skip] pl_market ({fetch_url}) -> HTTP {resp.status_code if resp is not None else 'ERR'}")
            except Exception as exc:
                failed_domains.add(urlparse(fetch_url).netloc.lower().removeprefix("www."))
                print(f"[err]  pl_market ({fetch_url}) -> {exc}")
            time.sleep(0.2)

    truly_failed = failed_domains - succeeded_domains
    if truly_failed:
        try:
            prev_events = load_existing_sharded_events()
            kept_by_src: dict[str, int] = {}
            for pev in prev_events:
                if (pev.get("country") or "DE").upper() != "PL":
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
                    "country": "PL",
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
                print(f"[keep] pl_market ({k_src}) -> сохранено {k_cnt} актуальных событий из прошлой базы")
        except Exception as exc:
            print(f"[warn] Не удалось подхватить кэш для {sorted(truly_failed)}: {exc}")

    # 1. Проверенные сезонные ярмарки (рождественские ярмарки 2026/2027)
    for m_cc, m_city, m_title, m_venue, m_cat, m_indoor, m_time, m_start, m_end, m_src, m_url in MANUAL_PL_EVENTS:
        try:
            m_start_d = date.fromisoformat(m_start)
            m_end_d = date.fromisoformat(m_end)
        except (ValueError, TypeError) as exc:
            print(f"[warn] MANUAL_PL_EVENTS: некорректная дата для '{m_title}' ({m_start}..{m_end}): {exc}")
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

    # 2. Регулярные еженедельные рынки и крупнейшие барахолки Польши (на 28 дней вперёд)
    for w_cc, w_city, w_title, w_venue, w_cat, w_dow, w_time, w_indoor, w_src, w_url in PL_WEEKLY_EVENTS:
        if not isinstance(w_dow, int) or not (0 <= w_dow <= 6):
            print(f"[warn] PL_WEEKLY_EVENTS: некорректный день недели ({w_dow}) для '{w_title}'")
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

    # 3. Ежемесячные крупные антикварные ярмарки (Giełdy Staroci, на 60 дней вперёд)
    months_to_check = []
    y_cur, m_cur = today.year, today.month
    for _ in range(3):
        months_to_check.append((y_cur, m_cur))
        m_cur += 1
        if m_cur > 12:
            m_cur = 1
            y_cur += 1

    limit_monthly = min(max_date, today + timedelta(days=60))
    for mo_cc, mo_city, mo_title, mo_venue, mo_cat, week_rule, w_dow, mo_time, mo_indoor, mo_src, mo_url in PL_MONTHLY_EVENTS:
        if week_rule not in (1, 2, 3, 4, -1) or not isinstance(w_dow, int) or not (0 <= w_dow <= 6):
            print(f"[warn] PL_MONTHLY_EVENTS: некорректное правило (week={week_rule}, dow={w_dow}) для '{mo_title}'")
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

