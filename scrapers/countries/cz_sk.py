"""Парсеры и сборщики мероприятий для Чехии (CZ) и Словакии (SK)."""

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

# Названия словацких краёв и округов — вырезаем перед поиском города в общем тексте карточки,
# чтобы "Prešovský kraj" или "okres Košice-okolie" не перебивали настоящий населённый пункт
_SK_KRAJ_OKRES_RE = re.compile(
    r"\b(?:prešovsk[ýé]|košick[ýé]|nitriansk[ýé]|bratislavsk[ýé]|trnavsk[ýé]|trenčiansk[ýé]|"
    r"žilinsk[ýé]|banskobystrick[ýé])\s+kraj\w*|\bokres(?:e|u)?\s+[A-ZÁČĎÉÍĽĹŇÓÔŘŠŤÚŮÝŽ][\w\-áäčďéíĺľňóôŕšťúýž]+(?:\s*-\s*okolie)?",
    re.I,
)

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
    r"všechny\s+trhy|trhy\s+v\s+určitý\s+den|pravidelný\s+termín|potvrzeno\s+na\s+webu.*|"
    r"dnes\s+je\b.*|dnes:|dnešní\b.*|osn\s+deň\b.*)$",
    re.I,
)

_CZ_SK_FAKE_CITIES = {
    "datum", "dátum", "adresa", "okres", "reklama", "sobota", "neděle", "nedeľa",
    "pátek", "piatok", "čtvrtek", "štvrtok", "středa", "streda", "úterý", "utorok",
    "pondělí", "pondelok", "bleší", "blší", "trhy", "burza", "jarmark", "jarmok",
    "slovensko", "česko", "česká republika", "slovenská republika", "program",
    "vstupné", "vstupne", "vstup", "zdarma", "zadarmo", "cena", "místo", "misto", "miesto",
    "kontakt", "info", "informace", "informácie", "čas", "cas", "kdy", "kedy", "kde",
    "více", "viac", "detail", "mapa", "kraj", "lokalita",
}

# Строгий фильтр только на реальные рынки, ярмарки и барахолки (БЕЗ голых "vianočn"/"advent" — иначе лезут концерты и театр)
_SK_MARKET_STRICT_RE = re.compile(
    r"(?:\btrh[yůa]?\b|\btrhovisk|\btržnic[ae]|\bburz[ay]|blš[áa]k|blš[íi]|bleš[íi]|bleš[áa]k|"
    r"jarmok|jarmark|jarmek|starožitn|bazar|bazár|farmářsk|farmársk|remeseln\w*\s+trh|"
    r"vianočn\w*\s+(?:trh|jarmok|jarmek|dedin|mestečk)|vánočn\w*\s+(?:trh|jarmark|městečk)|"
    r"adventn\w*\s+(?:trh|jarmok|jarmark)|street\s*food\s*(?:festival|market|park)|"
    r"dizajn\s*market|mint\s*market|swap\b)",
    re.I,
)

# Нерыночные культурные и развлекательные события, которые отсекаем на общих афишах (gopresov, citylife, folklorfest)
_CZ_SK_NON_MARKET_EVENT_RE = re.compile(
    r"(?:divadeln[éí]|\bdivadlo\b|predstaveni|stand-?up|\bkino\b|koncert|\bkapel[ao]|"
    r"výstav[ay]|vystav[ay]|galéri[ae]|sal[oó]n|ikony\s+sv\.|boney\s+m|rozprávk[ay]|"
    r"betlehem\s+v\s+divadl|vianočné\s+pocity|malý\s+mikuláš|přednášk|prednášk|beseda|"
    r"filmov[ýáé]|premiéra|muzikál|opera\b|balet\b|symfonick|filharmón|"
    r"zábav[ay]|zabav[ay]|\bples\b|párty|\bparty\b|diskoték|silvestr|silvester)",
    re.I,
)

# Глаголы начала чешского описания, приклеивающиеся к заголовку на ceskotvori.cz
_CZ_DESC_START_RE = re.compile(
    r"\s+(?:proběhnou|proběhne|poběží|spojují|spojuje|propojují|propojuje|zaplňují|zaplňuje|"
    r"začnou|začne|přinese|přinesou|jsou\s+adventní|jsou\s+hlavním|jsou\s+pro\s+sezonu|"
    r"je\s+komorní|je\s+předvánoční|sdružují|doprovázejí|se\s+v\s+roce|v\s+roce\s+20\d{2})\b.*$",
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
    r"pondelok|utorok|streda|štvrtok|piatok|nedeľa|"
    r"po|út|ut|st|čt|ct|št|pá|pa|pi|so|ne|dnes|zajtra|zítra)\s+\d{1,2}\.",
    re.I,
)
_DATE_LEADING_TITLE_RE = re.compile(
    r"^(?:(?:po|út|ut|st|čt|ct|št|pá|pa|pi|so|ne)\s+)?\d{1,2}\.\s*\d{1,2}\.\s*(?:20\d{2})?\s*(?:[–—/-]|$)",
    re.I,
)
_CESKOTVORI_PREFIX_RE = re.compile(
    r"^(?:po|út|ut|st|čt|ct|pá|pa|so|ne)\s+\d{1,2}\s+\d{1,2}\.\s*(?:trh|jarmark|festival|slavnost|akce|burza|trhy)?\s+",
    re.I,
)
_CZ_SK_URL_ONLY_RE = re.compile(r"^(?:https?://|www\.)\S+$|^[\w.-]+\.(?:cz|sk|com|eu)$", re.I)


_CZ_SK_CITY_LOWER = {"nad", "pod", "na", "v", "ve", "u", "z", "ze", "pri", "při", "o", "a", "i"}

_CZ_SK_DOW_PAT = {
    0: r"(?:pondělí|pondeli|pondělky|pondelok|pondelky)",
    1: r"(?:úterý|utery|úterky|utorok|utorky)",
    2: r"(?:střed[auy]|stred[auy])",
    3: r"(?:čtvrtek|ctvrtek|čtvrtky|štvrtok|stvrtok|štvrtky)",
    4: r"(?:pátek|patek|pátky|piatok|piatky)",
    5: r"(?:sobot[auy]|soboty)",
    6: r"(?:neděl[eií]|nedel[ei]|nedeľ[au]|nedele)",
}
_CZ_SK_WEEK_ORD_MAP = [
    (1, r"(?:(?i:první|prvni|prv(?:ý|á|é|ou|ú|u))|\b1\.|\bI\.)"),
    (2, r"(?:(?i:druh(?:ý|á|é|ou|ú|y|a|e|u))|\b2\.|\bII\.)"),
    (3, r"(?:(?i:třetí|treti|tret(?:í|i|ú|u))|\b3\.|\bIII\.)"),
    (4, r"(?:(?i:čtvrt(?:ý|á|é|ou|y|a|e|u)|štvrt(?:ý|á|é|ú|u))|\b4\.|\bIV\.)"),
    (-1, r"(?:(?i:posledn(?:í|i|ú|u)))"),
]
_CZ_SK_RECURRING_SKIP_RE = re.compile(
    r"(?:cookies?|ochran[au]\s+osobn|gdpr|přihlásit|prihlásiť|registrac|newsletter|"
    r"všechna\s+práva\s+vyhrazena|všetky\s+práva\s+vyhradené|copyright|košík|kosik)",
    re.I,
)
_CZ_SK_DAY_MONTH_NO_YEAR_RE = re.compile(
    r"(?:(?:po|út|ut|st|čt|ct|št|pá|pa|pi|so|ne|pondělí|úterý|středa|čtvrtek|pátek|sobota|neděle|"
    r"pondelok|utorok|streda|štvrtok|piatok|nedeľa)\s+)?"
    r"(?<!\d)(\d{1,2})\.\s*(\d{1,2})\.(?!\s*20\d{2}|\d)",
    re.I,
)


def _format_cz_sk_city_name(name: str) -> str:
    """Приводит чешское/словацкое название города к аккуратному регистру (без CAPS LOCK)."""
    clean = re.sub(r"\s+", " ", (name or "").strip(" ,.-|/:;"))
    if not clean:
        return ""

    def _cap_part(p: str, is_first: bool) -> str:
        low = p.lower()
        if not is_first and low in _CZ_SK_CITY_LOWER:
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


def _parse_cz_sk_date_span(text: str, ref_year: int, max_span_days: int = 120) -> tuple[date | None, date | None]:
    """Парсит даты с помощью parse_date_span() + fallback для чешских/словацких дат 'DD. MM.' без года."""
    s_d, e_d = parse_date_span(text, ref_year, max_span_days=max_span_days)
    if s_d:
        return s_d, e_d
    today_d = datetime.now(TZ).date()
    parsed = []
    for m in _CZ_SK_DAY_MONTH_NO_YEAR_RE.finditer(text or ""):
        # Пропускаем ложные совпадения, если перед цифрой стоит время/цена/размер
        d_n, m_n = int(m.group(1)), int(m.group(2))
        if not (1 <= d_n <= 31 and 1 <= m_n <= 12):
            continue
        yr = today_d.year + 1 if (today_d.month >= 10 and m_n <= 4) else today_d.year
        try:
            cand = date(yr, m_n, d_n)
            if today_d - timedelta(days=7) <= cand <= today_d + timedelta(days=max_span_days + 30):
                parsed.append(cand)
        except ValueError:
            continue
    if len(parsed) >= 2:
        lo, hi = min(parsed), max(parsed)
        if (hi - lo).days <= max_span_days:
            return lo, hi
        return lo, lo
    if len(parsed) == 1:
        return parsed[0], parsed[0]
    return None, None


def _extract_cz_sk_recurring_dates(text: str, today: date, days_ahead: int = 60) -> list[date]:
    """Разворачивает чешские и словацкие словесные расписания ('každou sobotu', 'každú nedeľu',
    '1. a 3. sobotu v měsíci', 'každou první neděli', 'poslednú nedeľu v mesiaci') в ближайшие даты."""
    raw_txt = text or ""
    low = raw_txt.lower()
    out: set[date] = set()
    limit_d = today + timedelta(days=days_ahead)

    seasonal_summer = bool(
        re.search(
            r"od\s+(?:března|brezna|dubna|května|kvetna|června|cervna|marca|apríla|aprila|mája|maja)\s+"
            r"do\s+(?:září|zari|října|rijna|listopadu|septembra|októbra|oktobra|novembra)",
            low,
        )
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
    _sec_ord = r"(?:(?i:první|prvni|prv(?:ý|á|é|ou|ú|u)|druh(?:ý|á|é|ou|ú|y|a|e|u)|třetí|treti|tret(?:í|i|ú|u)|čtvrt(?:ý|á|é|ou|y|a|e|u)|štvrt(?:ý|á|é|ú|u)|posledn(?:í|i|ú|u))|\b[1-4]\.|\bII\.|\bIII\.|\bIV\.)"

    # 1. Ежемесячные правила ("1. a 3. sobotu v měsíci", "každou první neděli", "poslednú sobotu v mesiaci")
    for dow, dow_pat in _CZ_SK_DOW_PAT.items():
        dow_ci = r"(?i:" + dow_pat + r")"
        for ord_val, ord_pat in _CZ_SK_WEEK_ORD_MAP:
            pat_combo = re.compile(
                ord_pat
                + r"(?:\s*(?:(?i:a|i)|,)\s*" + _sec_ord + r")?"
                + r"\s+(?:(?i:pátek|patek|piatok|sobot[auy])\s*(?:(?i:a|i)|,)\s*)?"
                + dow_ci
            )
            pat_second = re.compile(
                r"(?:(?i:první|prvni|prv(?:ý|á|é|ou|ú|u)|druh(?:ý|á|é|ou|ú|y|a|e|u)|třetí|treti|tret(?:í|i|ú|u))|\b[1-3]\.|\bI\.|\bII\.|\bIII\.)\s*(?:(?i:a|i)|,)\s*"
                + ord_pat
                + r"\s+(?:(?i:pátek|patek|piatok|sobot[auy])\s*(?:(?i:a|i)|,)\s*)?"
                + dow_ci
            )
            if pat_combo.search(raw_txt) or pat_second.search(raw_txt):
                matched_monthly = True
                for yr, mn in months_to_check:
                    if seasonal_summer and mn in (11, 12, 1, 2):
                        continue
                    ev_d = _nth_weekday_of_month(yr, mn, dow, ord_val)
                    if ev_d and today <= ev_d <= limit_d:
                        out.add(ev_d)

    # 2. Еженедельные правила ("každou sobotu", "každú nedeľu", "každou sobotu a neděli", "každý víkend")
    _kazdy_pat = r"(?:každ(?:ý|á|é|ou|ú|y|a|e|u)|kazd(?:y|a|e|ou|u))"
    weekly_dows: set[int] = set()
    if not matched_monthly:
        if re.search(
            _kazdy_pat + r"\s+(?:sobot[auy]\s*(?:a|i|,)\s*(?:" + _kazdy_pat + r"\s+)?(?:neděl|nedel|nedeľ)|víkend|vikend)"
            r"|\bsoboty\s+a\s+(?:neděle|nedele)\b",
            low,
        ):
            weekly_dows.update((5, 6))
        else:
            for dow, dow_pat in _CZ_SK_DOW_PAT.items():
                if re.search(_kazdy_pat + r"\s+" + dow_pat, low):
                    weekly_dows.add(dow)
    else:
        # Если в блоке уже есть ежемесячное правило, добираем еженедельные дни только при явном "každou/každú <день>"
        # прямо перед днём недели (фраза "každou první neděli" сюда не попадёт).
        for dow, dow_pat in _CZ_SK_DOW_PAT.items():
            if re.search(r"\b" + _kazdy_pat + r"\s+" + dow_pat + r"\b", low):
                weekly_dows.add(dow)

    for dow in weekly_dows:
        for offset in range(min(days_ahead, 28)):
            d_cand = today + timedelta(days=offset)
            if seasonal_summer and d_cand.month in (11, 12, 1, 2):
                continue
            if d_cand.weekday() == dow:
                out.add(d_cand)

    return sorted(out)


def _parse_cz_sk_recurring_catalog(
    soup: BeautifulSoup,
    default_cat: str,
    source_domain: str,
    country: str,
    page_url: str,
    today: date,
    fallback_city: str = "",
) -> list[dict]:
    """Парсер чешских/словацких страниц с регулярными словесными расписаниями (nedelni-trhy.cz, hobbyvystaviste.cz и др.)."""
    results = []
    seen = set()
    find_city_fn = find_known_cz_city if country == "CZ" else find_known_sk_city
    coords_map = CZ_CITY_COORDS if country == "CZ" else SK_CITY_COORDS

    for block in soup.find_all(["tr", "li", "p", "article", "div"]):
        if block.name == "div" and block.find(["tr", "li", "p", "article"]) is not None:
            continue
        raw_ml = block.get_text("\n", strip=True)
        text = re.sub(r"\s+", " ", raw_ml).strip()
        if len(text) < 16 or len(text) > 700:
            continue
        if is_spam(text) or _CZ_SK_RECURRING_SKIP_RE.search(text):
            continue
        if "mimo sezónu" in text.lower():
            continue

        dates = _extract_cz_sk_recurring_dates(text, today, days_ahead=60)
        if not dates:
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

        raw_title = ""
        for tag in block.find_all(["h1", "h2", "h3", "h4", "strong", "b", "a"]):
            cand = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip(" *|/:;-·")
            if _is_bad_cz_sk_title(cand) or cand.lower() in coords_map:
                continue
            if len(cand) >= 6:
                raw_title = cand
                break

        text_no_reg = _SK_KRAJ_OKRES_RE.sub(" ", text) if country == "SK" else text
        city = clean_cz_sk_city(
            find_city_fn(raw_title) or plz_city or find_city_fn(text_no_reg) or fallback_city,
            country,
        )
        if not city:
            continue

        prefix = "Bleší trh" if country == "CZ" else "Blší trh"
        if not raw_title or raw_title.lower() == city.lower():
            raw_title = f"{prefix} {city}"
        elif city.lower() not in raw_title.lower() and len(raw_title) < 42:
            raw_title = f"{raw_title} — {city}"

        cat = classify_category(f"{raw_title} {text}", default_cat, title=raw_title) or default_cat
        title = sanitize_title(raw_title, city, default_prefix=prefix)
        venue = f"{plz} {city}".strip() if plz else city
        ev_u = event_link(block, page_url) or (page_url if fallback_city else "")
        ev_time = parse_time(text)

        for ev_d in dates:
            key = (city.lower(), ev_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
            if key in seen:
                continue
            seen.add(key)
            results.append({
                "title": title,
                "city": city,
                "country": country,
                "plz": plz,
                "venue": venue[:120],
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

    # Резерв для одностраничных сайтов конкретной площадки (напр. nedelni-trhy.cz),
    # где расписание ("každou neděli") в шапке, а адрес/PSČ с городом — в подвале
    if not results:
        page_text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True)).strip()
        if page_text and not is_spam(page_text[:1500]):
            page_dates = _extract_cz_sk_recurring_dates(page_text[:4000], today, days_ahead=45)
            if page_dates:
                plz = ""
                plz_city = ""
                m_psc = CZ_SK_PSC_CITY_RE.search(page_text)
                if m_psc:
                    plz = re.sub(r"\s+", "", m_psc.group(1))
                    plz_city = m_psc.group(2)
                if _detect_cz_or_sk(page_text[:4000], plz, country) == country:
                    title_el = soup.find("h1") or soup.find("title")
                    raw_t = re.sub(r"\s+", " ", title_el.get_text(" ", strip=True)).strip(" *|/:;-·") if title_el else ""
                    if "|" in raw_t:
                        raw_t = raw_t.split("|", 1)[0].strip()
                    if " – " in raw_t and len(raw_t) > 55:
                        raw_t = raw_t.split(" – ", 1)[0].strip()
                    text_no_reg = _SK_KRAJ_OKRES_RE.sub(" ", page_text[:5000]) if country == "SK" else page_text[:5000]
                    city = clean_cz_sk_city(
                        find_city_fn(raw_t) or plz_city or find_city_fn(text_no_reg) or fallback_city,
                        country,
                    )
                    if city:
                        prefix = "Bleší trh" if country == "CZ" else "Blší trh"
                        if not raw_t or _is_bad_cz_sk_title(raw_t) or raw_t.lower() == city.lower():
                            raw_t = f"{prefix} {city}"
                        elif city.lower() not in raw_t.lower() and len(raw_t) < 42:
                            raw_t = f"{raw_t} — {city}"
                        cat = classify_category(f"{raw_t} {page_text[:1200]}", default_cat, title=raw_t) or default_cat
                        title = sanitize_title(raw_t, city, default_prefix=prefix)
                        venue = f"{plz} {city}".strip() if plz else city
                        ev_time = parse_time(page_text[:4000])
                        for ev_d in page_dates:
                            results.append({
                                "title": title,
                                "city": city,
                                "country": country,
                                "plz": plz,
                                "venue": venue[:120],
                                "date": ev_d,
                                "end_date": ev_d,
                                "time": ev_time,
                                "indoor": detect_indoor(page_text[:2500]),
                                "category": cat,
                                "description": "",
                                "source": source_domain,
                                "url": page_url,
                                "raw_text": page_text[:400],
                            })

    return results


def find_known_cz_city(text: str) -> str:
    if not text:
        return ""
    for k, pat in _CZ_CITY_PATTERNS:
        m = pat.search(text)
        if m:
            return CZ_CITY_CANONICAL.get(k) or _format_cz_sk_city_name(k)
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
        ("hradci králové", "Hradec Králové"),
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
        ("přerově", "Přerov"),
        ("hranicích", "Hranice"),
        ("chebské", "Cheb"),
        ("rakovnický", "Rakovník"),
        ("královédvorsk", "Dvůr Králové nad Labem"),
    )
    for form, canon in decl_map:
        if form in low:
            return canon
    return ""


def find_known_sk_city(text: str) -> str:
    if not text:
        return ""
    # Сначала ищем точные названия городов (более длинные и специфичные идут первыми)
    for k, pat in _SK_CITY_PATTERNS:
        m = pat.search(text)
        if m:
            return SK_CITY_CANONICAL.get(k) or _format_cz_sk_city_name(k)
    low = text.lower()
    # Только предложные падежи конкретных городов (БЕЗ краевых прилагательных вроде prešovsk / nitriansk)
    decl_map = (
        ("vranove nad topľou", "Vranov nad Topľou"),
        ("novom meste nad váhom", "Nové Mesto nad Váhom"),
        ("banskej bystrici", "Banská Bystrica"),
        ("bratislave", "Bratislava"),
        ("košiciach", "Košice"),
        ("kosiciach", "Košice"),
        ("žiline", "Žilina"),
        ("ziline", "Žilina"),
        ("nitre", "Nitra"),
        ("trnave", "Trnava"),
        ("trenčíne", "Trenčín"),
        ("trencine", "Trenčín"),
        ("prešove", "Prešov"),
        ("presove", "Prešov"),
        ("poprade", "Poprad"),
        ("zvolene", "Zvolen"),
        ("martine", "Martin"),
        ("piešťanoch", "Piešťany"),
        ("komárne", "Komárno"),
        ("michalovciach", "Michalovce"),
        ("senci", "Senec"),
        ("budimíre", "Budimír"),
        ("budimire", "Budimír"),
        ("bardejove", "Bardejov"),
        ("sabinove", "Sabinov"),
        ("humennom", "Humenné"),
        ("kežmarku", "Kežmarok"),
        ("levoči", "Levoča"),
        ("trebišove", "Trebišov"),
        ("stropkove", "Stropkov"),
        ("svidníku", "Svidník"),
    )
    for form, canon in decl_map:
        if form in low:
            return canon
    return ""


def _find_city_in_url_slug(url: str, country: str) -> str:
    """Извлекает точный населённый пункт из URL-слага (напр. trhovka.sk/trhy/1026-burza-starozitnosti-budimir -> Budimír)."""
    if not url:
        return ""
    path = urlparse(url).path
    slug_words = re.sub(r"[^a-zA-Z0-9]+", " ", path).strip()
    if not slug_words:
        return ""
    return find_known_cz_city(slug_words) if country == "CZ" else find_known_sk_city(slug_words)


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
    res = c.strip(" ,.-|/:;")
    if not res or len(res.split()) > 4:
        return ""
    if len(res) > 36:
        cut = res[:36]
        res = (cut.rsplit(" ", 1)[0] if " " in cut else cut).strip(" ,.-|/:;")
    if not res or res.lower() in _CZ_SK_FAKE_CITIES or re.search(r"\d{3,}", res):
        return ""
    if res.lower() in canon_map:
        return canon_map[res.lower()]
    if res.isupper() and len(res) > 2:
        return _format_cz_sk_city_name(res)
    return _format_cz_sk_city_name(res) if res.islower() else res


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
    if _DATE_LEADING_TITLE_RE.match(t):
        return True
    if _CZ_SK_WEEKDAY_DATE_RE.match(t) and len(t) < 55:
        return True
    if re.fullmatch(r"[\d\s.,:\-–/]+", t):
        return True
    if re.match(r"^(?:Datum|Dátum|Adresa|Kde|Upřesnění|Okres|GPS)\s*:", t, re.I):
        return True
    return False


_CZ_SK_KRAJ_ONLY_RE = re.compile(
    r"^(?:(?:hlavní\s+město\s+)?praha|(?:středočeský|jihočeský|plzeňský|karlovarský|ústecký|"
    r"liberecký|královéhradecký|pardubický|jihomoravský|olomoucký|zlínský|moravskoslezský|"
    r"bratislavský|trnavský|trenčiansky|nitriansky|žilinský|banskobystrický|prešovský|košický)"
    r"(?:\s+kraj)?|kraj\s+vysočina|vysočina|česká\s+republika|slovensko)$",
    re.I,
)


def _is_city_or_kraj_label(text: str, country: str) -> bool:
    """Проверяет, является ли строка просто названием города или края (а не заголовком события)."""
    s = re.sub(r"\s+", " ", (text or "")).strip(" *|/:;-·,")
    if not s:
        return True
    low = s.lower()
    if _CZ_SK_KRAJ_ONLY_RE.fullmatch(low):
        return True
    coords_map = CZ_CITY_COORDS if country == "CZ" else SK_CITY_COORDS
    if low in coords_map:
        return True
    # Город с индексом или районом ("Praha 1", "Brno-střed", "460 01 Liberec")
    s_no_psc = re.sub(r"^\d{3}\s?\d{2}\s+", "", low)
    s_no_num = re.sub(r"\s+\d{1,2}$", "", s_no_psc).strip()
    if s_no_num in coords_map:
        return True
    return False


def _strip_glued_cz_description(t: str) -> str:
    """Убирает приклеившийся первый абзац описания на ceskotvori.cz (напр. 'Berounské trhy Berounské trhy proběhnou...')."""
    if not t:
        return t
    # 1. Если заголовок продублирован ("X Y X Y proběhnou...") — отрезаем со второго вхождения
    words = t.split()
    if len(words) >= 6:
        for n in (4, 3, 2):
            prefix = " ".join(words[:n]).lower()
            rest = " ".join(words[n:])
            pos = rest.lower().find(prefix)
            if pos == 0 or (0 < pos <= 25 and rest[pos - 1] == " "):
                cand = " ".join(words[:n] + rest[:pos].split()).strip(" ,.-–—")
                if len(cand) >= 8:
                    return cand
    # 2. Отрезаем хвост, начиная с чешского описательного глагола
    m = _CZ_DESC_START_RE.search(t)
    if m and m.start() >= 10:
        head = t[:m.start()].strip(" ,.-–—")
        # Убираем висящий предлог/обрывок в конце ("v Domažlicích", "na náměstí", "Vánoce v")
        head = re.sub(r"\s+(?:v|ve|na|od|do|s|se|a|i|u|pro|při|který|která|kde)\s*$", "", head, flags=re.I).strip(" ,.-–—")
        if len(head) >= 8:
            return head
    # 3. Если в заголовке склеены два предложения через точку ("... v Blansku. Nabízejí...")
    if len(t) > 60 and ". " in t:
        first_s = t.split(". ", 1)[0].strip(" ,.-–—")
        if len(first_s) >= 10:
            return first_s
    return t


def _clean_cz_sk_card_title(raw_title: str, city: str, source_domain: str = "") -> str:
    """Вычищает встроенные даты, префиксы дней недели ('Pá 27 11. Trh '), хвосты и склеенное описание."""
    t = re.sub(r"\s+", " ", (raw_title or "")).strip(" *|/:;-·")
    t = _CESKOTVORI_PREFIX_RE.sub("", t).strip(" *|/:;-·")
    t = re.sub(r"\s+dílny\s+se\s+teprve\s+hlásí.*$", "", t, flags=re.I).strip(" *|/:;-·")
    if "·" in t:
        t = t.split("·", 1)[0].strip(" *|/:;-·")
    t = re.sub(r",?\s*\d{1,2}\.\s*(?:\d{1,2}\.\s*)?(?:20\d{2}\s*)?[–—-]\s*\d{1,2}\.\s*\d{1,2}\.(?:\s*20\d{2})?.*$", "", t).strip(" ,–—-·")
    t = re.sub(r",?\s*\d{1,2}\.\s*\d{1,2}\.\s*20\d{2}\s*$", "", t).strip(" ,–—-·")
    t = re.sub(
        r"^(?:(?:dnes|zajtra|zítra)\s+)?\d{1,2}\.\s*(?:[–—-]\s*\d{1,2}\.\s*)?[A-Za-zÁČĎÉĚÍĽĹŇÓÔŘŠŤÚŮÝŽáčďéěíľĺňóôřšťúůýž]+(?:\s+20\d{2})?\s+",
        "",
        t,
        flags=re.I,
    ).strip(" ,–—-")
    t = re.sub(r"\s*(?:Predĺžené\s+otváracie\s+hodiny|Vstup\s+voľný|Vstup\s+zdarma).*$", "", t, flags=re.I).strip(" ,–—-")
    t = re.sub(r"\s+(?:(?:PO|UT|ST|ŠT|PI|SO|NE)(?:/(?:PO|UT|ST|ŠT|PI|SO|NE))*\s+)?\d{1,2}:\d{2}\s*[–—-]\s*\d{1,2}:\d{2}.*$", "", t, flags=re.I).strip(" ,–—-")
    t = re.sub(r"\s*[–—-]\s*\d{1,2}\.\s*\d{1,2}\.(?:\s*20\d{2})?\s*$", "", t).strip(" ,–—-")
    if source_domain == "ceskotvori.cz" or len(t) > 55:
        t = _strip_glued_cz_description(t)
    if len(t) > 140:
        t = t[:140].rsplit(" ", 1)[0].strip(" ,.-–—")
    if city and t.lower() in ("vánoční trhy", "vianočné trhy", "adventní trhy", "adventné trhy", "jarmark", "jarmok", "trh", "trhy"):
        t = f"{t} {city}"
    return t


def _extract_tag_headline(tag, ref_year: int | None = None, source_domain: str = "", country: str = "CZ") -> str:
    """Безопасно берёт заголовок тега: если внутри <a> есть <h3>/<h4>/<strong>, берёт его;
    иначе перебирает строки (пропуская даты, бейджи и одиночные названия городов/краёв) и при необходимости откатывается на полный текст."""
    if ref_year is None:
        ref_year = datetime.now(TZ).year
    full_txt = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip()
    if tag.name == "a":
        for inner_h in tag.find_all(["h1", "h2", "h3", "h4", "strong"]):
            h_txt = _clean_cz_sk_card_title(re.sub(r"\s+", " ", inner_h.get_text(" ", strip=True)).strip(), "", source_domain)
            if _is_bad_cz_sk_title(h_txt) or _is_city_or_kraj_label(h_txt, country):
                continue
            if parse_date_span(h_txt, ref_year)[0] and len(h_txt) < 42:
                continue
            return h_txt
        lines = [re.sub(r"\s+", " ", ln).strip() for ln in tag.get_text("\n", strip=True).splitlines() if ln.strip()]
        for ln in lines:
            if len(ln) < 4 or re.fullmatch(r"(?:po|út|ut|st|čt|ct|pá|pa|so|ne|\d{1,2}\.?|trh|jarmark|jarmok|akce|festival|burza|trhy|vánoce|vianoce|advent)", ln, re.I):
                continue
            cleaned_ln = _clean_cz_sk_card_title(ln, "", source_domain)
            if _is_bad_cz_sk_title(cleaned_ln) or _is_city_or_kraj_label(cleaned_ln, country):
                continue
            if parse_date_span(cleaned_ln, ref_year)[0] and len(cleaned_ln) < 42:
                continue
            return cleaned_ln
    return full_txt


def _looks_like_address(cand: str, addr_raw: str) -> bool:
    """Проверяет, что строка является почтовым адресом или описанием проезда, а не названием ярмарки/барахолки."""
    c = (cand or "").strip()
    if not c:
        return True
    if addr_raw and (c.lower() == addr_raw.lower() or c.lower() in addr_raw.lower() or addr_raw.lower() in c.lower()):
        return True
    if CZ_SK_PSC_CITY_RE.search(c) or re.search(r"\b\d{3}\s?\d{2}\b", c):
        return True
    if "gps:" in c.lower():
        return True
    return False


def _parse_burzavhradci_cz(soup: BeautifulSoup, page_url: str, ref_year: int) -> list[dict]:
    """Парсер дат коллекционерской бурзы в Градце-Кралове (burzavhradci.cz)."""
    results = []
    seen = set()
    full_text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
    for d_s, m_s, y_s in re.findall(r"(?<!\d)(\d{1,2})\.\s*(\d{1,2})\.\s*(20\d{2})(?!\d)", full_text):
        try:
            ev_d = date(int(y_s), int(m_s), int(d_s))
        except ValueError:
            continue
        key = ev_d.isoformat()
        if key in seen:
            continue
        seen.add(key)
        results.append({
            "title": "Setkání sběratelů — Burza Hradec Králové",
            "city": "Hradec Králové",
            "country": "CZ",
            "plz": "50002",
            "venue": "Kulturní dům Střelnice, Střelecká 45/2, 500 02 Hradec Králové",
            "date": ev_d,
            "end_date": ev_d,
            "time": "08:00 – 12:00",
            "indoor": True,
            "category": "flohmarkt",
            "description": "",
            "source": "burzavhradci.cz",
            "url": page_url,
            "raw_text": "Setkání sběratelů v Hradci Králové — Burza",
        })
    return results


def _parse_antikport_cz(soup: BeautifulSoup, page_url: str, ref_year: int, target_country: str = "CZ") -> list[dict]:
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
        m_hint = re.search(r"Upřesnění adresy:\s*(.+?)(?:Zobrazit více|Zobrazit v mapě|$)", text)
        hint_raw = m_hint.group(1).strip(" ,;-") if m_hint else ""
        hint_clean = re.sub(r"\.?\s*GPS\s*:.*$", "", hint_raw, flags=re.I).strip(" ,;.-")

        plz = ""
        city_cand = ""
        m_psc = CZ_SK_PSC_CITY_RE.search(addr_raw)
        if m_psc:
            plz = re.sub(r"\s+", "", m_psc.group(1))
            city_cand = m_psc.group(2)

        country = _detect_cz_or_sk(f"{text} {addr_raw}", plz, "CZ")
        if country != target_country:
            continue
        find_ap_city = find_known_cz_city if target_country == "CZ" else find_known_sk_city
        city = clean_cz_sk_city(city_cand or find_ap_city(addr_raw) or find_ap_city(text), target_country)
        if not city:
            continue

        raw_title = ""
        for tag in block.find_all(["h1", "h2", "h3", "h4"]):
            cand = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip(" *|/:;-·")
            if _is_bad_cz_sk_title(cand) or cand.lower() == city.lower() or _looks_like_address(cand, addr_raw):
                continue
            if hint_raw and (cand.lower() == hint_raw.lower() or cand.lower() in hint_raw.lower()):
                continue
            if _SK_MARKET_STRICT_RE.search(cand):
                raw_title = cand
                break

        if not raw_title:
            low_t = text.lower()
            if "sběratel" in low_t or "burza" in low_t or "starožitn" in low_t:
                raw_title = f"Sběratelská burza {city}"
            else:
                raw_title = f"Bleší trh {city}"

        cat = classify_category(f"{raw_title} {text}", "flohmarkt", title=raw_title) or "flohmarkt"
        title = sanitize_title(raw_title, city, default_prefix="Bleší trh")
        addr_clean = re.sub(r"\s*\(okres:[^)]*\)", "", addr_raw).strip(" ,;-")
        if hint_clean and len(hint_clean) <= 55 and hint_clean.lower() not in addr_clean.lower():
            venue = f"{hint_clean}, {addr_clean}" if addr_clean else f"{hint_clean}, {city}"
        else:
            venue = addr_clean or city
        venue = venue[:120]

        ev_u = event_link(block, page_url) or page_url
        if "maps.google" in ev_u or "mapy.cz" in ev_u:
            ev_u = page_url

        key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", venue.lower())[:26])
        if key in seen:
            continue
        seen.add(key)
        results.append({
            "title": title,
            "city": city,
            "country": target_country,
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
    seen_keys = set()
    seen_urls = set()
    today_d = datetime.now(TZ).date()

    for block in soup.find_all(["li", "article", "div", "a"]):
        text = re.sub(r"\s+", " ", block.get_text(" ", strip=True)).strip()
        if len(text) < 22 or len(text) > 420:
            continue
        if block.name == "div" and (len(block.find_all("li")) > 1 or len(block.find_all("article")) > 1):
            continue
        low = text.lower()
        if any(skip in low for skip in ("mimo sezónu", "termínneznáme", "termín neznáme", "termín nevyhlášen", "zrušen")):
            continue
        if is_spam(text):
            continue

        dates_found: list[date] = []
        m_dt = _MAPAFAREM_DATE_RE.search(text)
        if m_dt:
            day_n = int(m_dt.group(1))
            mon_n = _CZ_SHORT_MONTHS.get(m_dt.group(2).lower(), 0)
            if mon_n and 1 <= day_n <= 31:
                yr = today_d.year + 1 if (today_d.month >= 10 and mon_n <= 3) else today_d.year
                try:
                    dates_found.append(date(yr, mon_n, day_n))
                except ValueError:
                    pass
        rec_dates = _extract_cz_sk_recurring_dates(text, today_d, days_ahead=28)
        for rd in rec_dates:
            if rd not in dates_found:
                dates_found.append(rd)
        if not dates_found:
            continue
        start_d = dates_found[0]

        city = clean_cz_sk_city(find_known_cz_city(text) or fallback_city, "CZ")
        if not city:
            continue

        raw_title = ""
        for tag in block.find_all(["h2", "h3", "h4", "strong", "a"]):
            cand = _extract_tag_headline(tag).strip(" *|/:;-·")
            cand = _MAPAFAREM_DATE_RE.sub("", cand).strip(" *|/:;-·.")
            if _is_bad_cz_sk_title(cand) or len(cand) < 5:
                continue
            if cand.lower() == city.lower() or cand.lower() in CZ_CITY_COORDS:
                continue
            raw_title = cand
            break
        if not raw_title and m_dt:
            after = text[m_dt.end():].strip(" .,-–—")
            cand = re.split(r"\.|\b(?:Každý|Každou|Každé|Pondělí|Úterý|Středa|Čtvrtek|Pátek|Sobota|Neděle|Celoročně|Sezóna)\b", after)[0].strip(" ,.-")
            if not _is_bad_cz_sk_title(cand) and cand.lower() != city.lower() and cand.lower() not in CZ_CITY_COORDS:
                raw_title = cand
        if not raw_title:
            raw_title = f"Farmářské trhy {city}"

        title = sanitize_title(raw_title, city, default_prefix="Farmářské trhy")
        if title.lower() == city.lower() or title.lower() in CZ_CITY_COORDS:
            title = f"Farmářské trhy {city}"
        ev_u = event_link(block, page_url)
        ev_time_mf = parse_time(text)
        for d_ev in dates_found:
            url_key = (ev_u, d_ev.isoformat())
            key = (city.lower(), d_ev.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
            if key in seen_keys or (ev_u and url_key in seen_urls):
                continue
            seen_keys.add(key)
            if ev_u:
                seen_urls.add(url_key)
            results.append({
                "title": title,
                "city": city,
                "country": "CZ",
                "plz": "",
                "venue": city,
                "date": d_ev,
                "end_date": d_ev,
                "time": ev_time_mf,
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

        start_d, end_d = _parse_cz_sk_date_span(text, ref_year, max_span_days=120)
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
        for tag in block.find_all(["h1", "h2", "h3", "h4"]) + block.find_all(["a"]):
            cand = _extract_tag_headline(tag).strip(" *|/:;-·")
            if _is_bad_cz_sk_title(cand) or cand.lower() == city.lower():
                continue
            if _MEC_DATE_RE.fullmatch(cand):
                continue
            raw_title = cand
            break
        raw_title = _clean_cz_sk_card_title(raw_title, city, "stankar.cz")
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
    for block in soup.find_all(["li", "tr", "p", "article", "div", "a"]):
        text = re.sub(r"\s+", " ", block.get_text(" ", strip=True)).strip()
        if len(text) < 16 or len(text) > 480:
            continue
        if block.name == "div" and (len(block.find_all("li")) > 1 or len(block.find_all("p")) > 2):
            continue
        if is_spam(text) or _CZ_SK_RECURRING_SKIP_RE.search(text):
            continue

        start_d, end_d = _parse_cz_sk_date_span(text, ref_year, max_span_days=120)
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
            (find_known_sk_city(_SK_KRAJ_OKRES_RE.sub(" ", text)) if country == "SK" else find_known_cz_city(text))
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
        raw_title = re.sub(r",\s*(?:CZ|SK)\s*$", "", raw_title).strip(" ,–—-")
        if country == "CZ":
            raw_title = re.sub(r"\bBlšie\s+trhy\b", "Bleší trhy", raw_title, flags=re.I)
            raw_title = re.sub(r"\bSobotné\s+blšie\s+trhy\b", "Sobotní bleší trhy", raw_title, flags=re.I)
            raw_title = re.sub(r"\bKarlove\s+Vary\b", "Karlovy Vary", raw_title, flags=re.I)
        venue_from_title = ""
        if " – " in raw_title and len(raw_title) > 36:
            t_head, t_tail = raw_title.split(" – ", 1)
            if len(t_head) >= 10:
                raw_title = t_head.strip(" ,–—-")
                venue_from_title = t_tail.strip(" ,–—-")

        cat = classify_category(text, "flohmarkt", title=raw_title) or "flohmarkt"
        title = sanitize_title(raw_title, city, default_prefix="Blší trh" if country == "SK" else "Bleší trh")
        venue = venue_from_title or city
        if venue != city and city.lower() not in venue.lower():
            venue = f"{venue}, {city}"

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
            "url": event_link(block, page_url),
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
    jsonld_url_dates = set()
    ref_year = datetime.now(TZ).year
    find_city_fn = find_known_cz_city if country == "CZ" else find_known_sk_city

    # 1. JSON-LD Event (если есть на странице)
    for script_tag in soup.find_all("script", type="application/ld+json"):
        try:
            raw_json = script_tag.string or script_tag.get_text()
            if not raw_json:
                continue
            data = json.loads(raw_json)
            nodes = _extract_jsonld_event_nodes(data)
            for node in nodes:
                if not isinstance(node, dict) or "Event" not in str(node.get("@type", "")):
                    continue
                raw_title = _clean_cz_sk_card_title(str(node.get("name", "")), "", source_domain)
                desc = re.sub(r"\s+", " ", str(node.get("description", ""))).strip()
                combined = f"{raw_title} {desc}"
                if _is_bad_cz_sk_title(raw_title) or is_spam(combined, title=raw_title):
                    continue
                if strict_market and (_CZ_SK_NON_MARKET_EVENT_RE.search(combined) or not _SK_MARKET_STRICT_RE.search(combined)):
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
                ev_url_ld = (jsonld_event_url(node, page_url) if node.get("url") else "") or (
                    page_url if fallback_city and not _is_bare_aggregator_url(page_url) else ""
                )

                detected_cc = _detect_cz_or_sk(f"{city_cand} {street_str} {combined}", plz_cand, country)
                if detected_cc != country:
                    continue
                clean_comb = _SK_KRAJ_OKRES_RE.sub(" ", f"{loc_name} {combined}") if country == "SK" else f"{loc_name} {combined}"
                city = clean_cz_sk_city(
                    find_city_fn(raw_title)
                    or city_cand
                    or _find_city_in_url_slug(ev_url_ld, country)
                    or find_city_fn(clean_comb)
                    or fallback_city,
                    country,
                )
                if not city:
                    continue
                cat = classify_category(combined, "" if strict_market else default_cat, title=raw_title) or default_cat
                title = sanitize_title(_clean_cz_sk_card_title(raw_title, city, source_domain), city)
                venue_parts = [p for p in (loc_name, street_str, f"{plz_cand} {city}".strip()) if p]
                venue = ", ".join(dict.fromkeys(venue_parts))[:120]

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
                        "venue": venue or city,
                        "date": start_d,
                        "end_date": end_d if end_d >= start_d else start_d,
                        "time": parse_time(f"{node.get('startDate', '')} {combined}", default_time="09:00 – 17:00"),
                        "indoor": detect_indoor(combined),
                        "category": cat,
                        "description": "",
                        "source": source_domain,
                        "url": ev_url_ld,
                        "raw_text": combined[:400],
                    })
        except Exception:
            continue

    # 2. HTML-карточки, строки таблиц и элементы списков
    for block in soup.find_all(["article", "li", "tr", "div", "p", "a"]):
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
        if strict_market and (_CZ_SK_NON_MARKET_EVENT_RE.search(text) or not _SK_MARKET_STRICT_RE.search(text)):
            continue
        if source_domain == "citylife.sk" and ("dnes je" in text.lower() or "osn deň" in text.lower()):
            continue

        start_d, end_d = _parse_cz_sk_date_span(text, ref_year, max_span_days=120)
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

        ev_u_cand = event_link(block, page_url) or (page_url if fallback_city and not _is_bare_aggregator_url(page_url) else "")
        if source_domain == "citylife.sk" and ev_u_cand.rstrip("/") == page_url.rstrip("/"):
            continue

        # Сначала извлекаем заголовок: приоритет у тегов h1-h4, затем strong/a (пропуская одиночные города и края)
        raw_title = ""
        for tag in block.find_all(["h1", "h2", "h3", "h4"]) + block.find_all(["strong", "a"]):
            cand = _clean_cz_sk_card_title(_extract_tag_headline(tag, ref_year, source_domain, country), "", source_domain)
            if _is_bad_cz_sk_title(cand) or _is_city_or_kraj_label(cand, country):
                continue
            if parse_date_span(cand, ref_year)[0] and len(cand) < 42:
                continue
            raw_title = cand
            break

        if not raw_title:
            for ln in [x.strip() for x in raw_ml.splitlines() if x.strip()]:
                cand = _clean_cz_sk_card_title(ln, "", source_domain)
                if _is_bad_cz_sk_title(cand) or _is_city_or_kraj_label(cand, country):
                    continue
                if parse_date_span(cand, ref_year)[0] and len(cand) < 42:
                    continue
                raw_title = cand
                break

        # Определяем город по приоритету: заголовок -> URL-слаг (trhovka.sk/trhy/...-budimir) -> PSČ -> текст без "kraj/okres" -> fallback
        text_no_region = _SK_KRAJ_OKRES_RE.sub(" ", text) if country == "SK" else text
        slug_city = _find_city_in_url_slug(ev_u_cand, country) if source_domain in ("trhovka.sk", "folklorfest.sk", "ceskotvori.cz") else ""
        city = clean_cz_sk_city(
            find_city_fn(raw_title)
            or slug_city
            or plz_city
            or find_city_fn(text_no_region)
            or fallback_city,
            country,
        )
        if not city:
            continue

        raw_title = _clean_cz_sk_card_title(raw_title, city, source_domain)
        if not raw_title or _is_bad_cz_sk_title(raw_title) or raw_title.lower() == city.lower():
            continue
        if strict_market and (_CZ_SK_NON_MARKET_EVENT_RE.search(raw_title) or not _SK_MARKET_STRICT_RE.search(f"{raw_title} {text}")):
            continue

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

        norm_u = ev_u_cand.rstrip("/").lower() if ev_u_cand and ev_u_cand.rstrip("/") != page_url.rstrip("/") else ""
        key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
        u_key = (norm_u, start_d.isoformat()) if norm_u else None
        if key in seen or (u_key and u_key in jsonld_url_dates):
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
    """Текущий месяц + 4 следующих месяца на antikport.cz (/kalendar/, /kalendar/MM-YYYY/) — полный горизонт 120 дней."""
    urls = [base_url]
    y, m = today.year, today.month
    for _ in range(4):
        m += 1
        if m > 12:
            m = 1
            y += 1
        urls.append(f"https://www.antikport.cz/kalendar/{m:02d}-{y}/")
    return urls


def _find_pagination_urls(soup: BeautifulSoup, page_url: str, max_extra: int = 3) -> list[str]:
    """Находит реальные ссылки пагинации (?page=2, ?strana=2, /page/2/) на странице агрегатора."""
    base_host = urlparse(page_url).netloc.lower()
    found = []
    seen = {page_url.rstrip("/")}
    for a in soup.find_all("a", href=True):
        href = str(a.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:")):
            continue
        if not re.search(r"(?:[?&](?:page|strana|stranka|p)=[2-8]\b|/page/[2-8]/?$|/strana/[2-8]/?$|/stranka/[2-8]/?$)", href, re.I):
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


def _collect_cz_or_sk(target_cc: str, today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает сырые события для Чехии (CZ) или Словакии (SK)."""
    raw_items: list[dict] = []
    ref_year = today.year
    sources = CZ_SOURCES if target_cc == "CZ" else SK_SOURCES
    stat_key = "cz_sources" if target_cc == "CZ" else "sk_sources"
    st = source_stats.setdefault(stat_key, {"ok_urls": 0, "total_urls": 0, "raw_found": 0})
    succeeded_domains: set[str] = set()
    failed_domains: set[str] = set()

    for mode, def_cat, url, fallback_city in sources:
        urls_to_fetch = _antikport_month_urls(url, today) if mode in ("cz_antikport", "sk_antikport") else [url]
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
                    if mode in ("cz_antikport", "sk_antikport"):
                        items = _parse_antikport_cz(soup, fetch_url, ref_year, target_country=target_cc)
                    elif mode == "cz_burzavhradci":
                        items = _parse_burzavhradci_cz(soup, fetch_url, ref_year)
                    elif mode == "cz_mapafarem":
                        items = _parse_mapafarem_cz(soup, fetch_url, ref_year, fallback_city=fallback_city)
                    elif mode == "cz_stankar":
                        items = _parse_stankar_cz(soup, def_cat, fetch_url, ref_year)
                    elif mode in ("cz_recurring", "sk_recurring"):
                        items = _parse_cz_sk_recurring_catalog(
                            soup, def_cat, domain, target_cc, fetch_url, today, fallback_city=fallback_city
                        )
                        items.extend(
                            parse_cz_sk_generic(
                                soup, def_cat, domain, target_cc, fetch_url, fallback_city=fallback_city, strict_market=True
                            )
                        )
                    elif mode in ("cz_hobby", "sk_hobby"):
                        items = parse_cz_sk_generic(
                            soup, def_cat, domain, target_cc, fetch_url, fallback_city=fallback_city, strict_market=False
                        )
                        items.extend(
                            _parse_cz_sk_recurring_catalog(
                                soup, def_cat, domain, target_cc, fetch_url, today, fallback_city=fallback_city
                            )
                        )
                    elif mode in ("cz_zberatelom", "sk_zberatelom"):
                        items = _parse_zberatelom_sk(soup, fetch_url, ref_year, target_country=target_cc)
                    elif mode == "sk_antikmedia":
                        items = _parse_antikmedia_sk(soup, fetch_url, ref_year)
                    elif mode == "sk_burzoblsak":
                        items = _parse_burzoblsak_sk(soup, fetch_url, ref_year)
                    elif mode in ("sk_staratrznica", "sk_gopresov", "sk_folklorfest_strict"):
                        items = parse_cz_sk_generic(
                            soup, def_cat, domain, "SK", fetch_url, fallback_city=fallback_city, strict_market=True
                        )
                    else:
                        items = parse_cz_sk_generic(
                            soup, def_cat, domain, target_cc, fetch_url, fallback_city=fallback_city, strict_market=False
                        )
                    if items:
                        succeeded_domains.add(domain)
                    else:
                        # Защита от "тихого нуля" при HTTP 200 (заглушка/антибот/сбой верстки):
                        # если ни одна страница домена не вернула событий, сработает откат на кэш.
                        failed_domains.add(domain)
                    st["raw_found"] += len(items)
                    raw_items.extend(items)
                    print(f"[ok]   {target_cc.lower()}_market ({fetch_url}) -> найдено {len(items)}")
                    # Безопасная динамическая пагинация (только по реальным ссылкам на странице)
                    if items and not paginated and mode in ("cz_ceskotvori", "cz_kudyznudy", "cz_zberatelom", "sk_trhovka", "sk_folklorfest", "sk_citylife", "sk_zberatelom"):
                        paginated = True
                        extra_pages = _find_pagination_urls(soup, fetch_url, max_extra=4)
                        for ep in extra_pages:
                            if ep not in urls_to_fetch:
                                urls_to_fetch.append(ep)
                else:
                    failed_domains.add(urlparse(fetch_url).netloc.lower().removeprefix("www."))
                    print(f"[skip] {target_cc.lower()}_market ({fetch_url}) -> HTTP {resp.status_code if resp is not None else 'ERR'}")
            except Exception as exc:
                failed_domains.add(urlparse(fetch_url).netloc.lower().removeprefix("www."))
                print(f"[err]  {target_cc.lower()}_market ({fetch_url}) -> {exc}")
            time.sleep(0.2)

    # Если какой-то источник не ответил по сети (таймаут/обрыв), сохраняем его ещё актуальные
    # будущие события из предыдущей базы вместо обнуления
    truly_failed = failed_domains - succeeded_domains
    if truly_failed:
        try:
            prev_events = load_existing_sharded_events()
            kept_by_src: dict[str, int] = {}
            for pev in prev_events:
                if (pev.get("country") or "DE").upper() != target_cc:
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

    # Проверенные сезонные события (рождественские ярмарки 2026/2027)
    for m_cc, m_city, m_title, m_venue, m_cat, m_indoor, m_time, m_start, m_end, m_src, m_url in MANUAL_CZ_SK_EVENTS:
        if m_cc != target_cc:
            continue
        try:
            m_start_d = date.fromisoformat(m_start)
            m_end_d = date.fromisoformat(m_end)
        except (ValueError, TypeError) as exc:
            print(f"[warn] MANUAL_CZ_SK_EVENTS: некорректная дата для '{m_title}' ({m_start}..{m_end}): {exc}")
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

    # Регулярные еженедельные рынки и крупнейшие барахолки (на 28 дней вперёд)
    for w_cc, w_city, w_title, w_venue, w_cat, w_dow, w_time, w_indoor, w_src, w_url in CZ_SK_WEEKLY_EVENTS:
        if w_cc != target_cc:
            continue
        if not isinstance(w_dow, int) or not (0 <= w_dow <= 6):
            print(f"[warn] CZ_SK_WEEKLY_EVENTS: некорректный день недели ({w_dow}) для '{w_title}'")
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

