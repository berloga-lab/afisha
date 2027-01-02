"""Парсеры и сборщики мероприятий для Франции (FR)."""

import html
import json
import re
import time
from datetime import date, timedelta
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from scrapers.core import (
    BAD_TITLE_RE,
    GERMAN_DATE_RE,
    NL_DASH_DATE_RE,
    NL_SLASH_DATE_RE,
    TIME_RE,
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
from scrapers.countries.fr_data import (
    FR_CITY_CANONICAL,
    FR_CITY_COORDS,
    FR_OSM_REGIONS,
    FR_PLZ2_COORDS,
    FR_POLYGON,
    FR_SOURCES,
    FR_WEEKLY_EVENTS,
    MANUAL_FR_EVENTS,
)

# Регистрируем Францию в едином реестре при импорте модуля
register_country(
    "FR",
    {
        "name": "France",
        "bounds": (41.30, 51.10, -5.20, 9.60),
        "city_coords": FR_CITY_COORDS,
        "canonical_cities": FR_CITY_CANONICAL,
        "plz_coords": FR_PLZ2_COORDS,
        "default_osm_title": "Marché hebdomadaire",
        "xmas_city_prefix": "Marchés de Noël",
        "min_fallback": 10,
    },
    polygon=FR_POLYGON,
    osm_regions=FR_OSM_REGIONS,
)

# 5-значный почтовый индекс метрополии Франции (01000–95999) + город
FR_PLZ_CITY_RE = re.compile(
    r"\b(?:(?:F|FR)-)?((?:0[1-9]|[1-8]\d|9[0-5])\d{3})\s+([A-ZÀ-ÿ][A-Za-zÀ-ÿ'’\- ]{1,38})"
)
# Формат «Ville (67)» или «Ville (67000)» на brocabrac.fr / vide-greniers.org
FR_CITY_DEPT_RE = re.compile(
    r"\b([A-ZÀ-ÿ][A-Za-zÀ-ÿ'’\- ]{2,34})\s*\(((?:0[1-9]|[1-8]\d|9[0-5])(?:\d{3})?)\)"
)
FR_STREET_RE = re.compile(
    r"\b((?:Rue|Avenue|Place|Boulevard|Cours|Quai|Allée|Allee|Esplanade|Parvis|Square|"
    r"Faubourg|Chemin|Route|Impasse|Halle|Parc\s+des\s+Expositions|Salle\s+des\s+Fêtes|"
    r"Salle\s+des\s+fetes|Salle\s+polyvalente|Espace)\s+[A-ZÀ-ÿa-zà-ÿ0-9'’\- ]{3,44})\b"
)
FR_TIME_H_RANGE_RE = re.compile(
    r"\b(?:de\s+)?([0-2]?\d)\s*[hH]\s*([0-5]\d)?\s*(?:à|a|[-–—])\s*([0-2]?\d)\s*[hH]\s*([0-5]\d)?\b"
)
FR_TIME_H_SINGLE_RE = re.compile(
    r"\b(?:dès|des|à\s+partir\s+de)\s+([0-2]?\d)\s*[hH]\s*([0-5]\d)?\b",
    re.I,
)

# Приграничные зарубежные города, которые отсекаем для чистоты шарда FR
FR_FOREIGN_RE = re.compile(
    r"\b(?:genève|geneve|bâle|basel|lausanne|neuchâtel|neuchatel|luxembourg|esch-sur-alzette|"
    r"kehl|freiburg|saarbrücken|saarbruecken|karlsruhe|offenburg|lörrach|loerrach|"
    r"bruxelles|brussel|tournai|mons|arlon|charleroi|namur|liège|liege|"
    r"ventimiglia|sanremo|torino|turin|san\s+sebasti[aá]n|ir[uú]n|figueres|girona|andorre|monaco)\b",
    re.I,
)

_FR_LOWER_WORDS = {
    "de", "du", "des", "la", "le", "les", "lès", "sur", "en", "sous",
    "aux", "au", "et", "à", "a", "d", "l",
}
_FR_AMBIGUOUS_CITIES = {"pau", "dax", "gap", "metz", "nice", "lens", "albi", "lyon", "toul", "dole", "laon", "sens"}

_FR_CITY_PATTERNS = []
for _k_fr in sorted(FR_CITY_COORDS.keys(), key=len, reverse=True):
    if len(_k_fr) < 3:
        continue
    if _k_fr in _FR_AMBIGUOUS_CITIES or len(_k_fr) <= 3:
        _p_fr = re.compile(r"\b" + re.escape(_k_fr.capitalize()) + r"\b")
    else:
        _p_fr = re.compile(r"(?<![A-Za-zÀ-ÿ])" + re.escape(_k_fr) + r"(?![A-Za-zÀ-ÿ])", re.I)
    _FR_CITY_PATTERNS.append((_k_fr, _p_fr))

_FR_FAKE_CITIES = {
    "france", "alsace", "lorraine", "bretagne", "normandie", "provence", "occitanie",
    "brocante", "brocantes", "vide-grenier", "vide-greniers", "vide grenier", "puces",
    "marché", "marche", "bourse", "foire", "agenda", "calendrier", "dimanche", "samedi",
    "vendredi", "jeudi", "mercredi", "mardi", "lundi", "aujourd'hui", "demain", "week-end",
    "gratuit", "payant", "infos", "détails", "details", "contact", "inscription", "accueil",
    "connexion", "recherche", "département", "departement", "région", "region",
    "prix", "tarif", "entrée", "entree", "horaire", "horaires", "lieu", "adresse",
    "programme", "catégorie", "categorie", "carte", "filtrer", "date", "dates", "heure", "heures",
}

_FR_JUNK_TITLE_RE = re.compile(
    r"^(?:accueil|recherche|connexion|inscription|contact|mentions\s+légales|politique\s+de\s+confidentialité|"
    r"voir\s+(?:plus|tout|la\s+suite|la\s+carte)|en\s+savoir\s+plus|plus\s+d['’]infos?|détails?|details?|"
    r"ajouter\s+(?:un\s+événement|une\s+brocante|votre\s+brocante)|signaler\s+.*|"
    r"toutes\s+les\s+brocantes\b.*|brocantes\s+et\s+vide-greniers\b.*|"
    r"calendrier\s+des\s+brocantes\b.*|agenda\s+des\s+brocantes\b.*|"
    r"vue\s+(?:de|du|d[\'’]|sur|depuis)\b.*|panoram[ae]\b.*|photo\s+d[\'’e]\b.*|crédit\s+photo\b.*|"
    r"(?:les\s+)?\d+\s+plus\s+beaux\b.*|top\s+\d+\b.*|les\s+meilleurs?\s+marchés?\b.*|"
    r"chasse\s+aux?\s+trésors?\b.*|"
    r"\d+\s+exposants?|gratuit|entrée\s+gratuite|annulé[e]?|reporté[e]?)$",
    re.I,
)

_FR_ARTICLE_URL_RE = re.compile(r"/(?:blog|actualites|articles?|magazine|dossiers?|guides?)/", re.I)


def format_fr_city_name(name: str) -> str:
    """Форматирует название французского города в единый регистр (Aix-en-Provence, Chalon-sur-Saône)."""
    s = html.unescape(name or "").strip(" ,.-|/:;*")
    if not s:
        return ""
    low_full = s.lower()
    if low_full in FR_CITY_CANONICAL:
        return FR_CITY_CANONICAL[low_full]

    def _cap_piece(p: str, is_first: bool) -> str:
        low = p.lower()
        if "'" in low or "’" in low:
            sep = "’" if "’" in p else "'"
            parts = p.split(sep, 1)
            p0 = parts[0].lower()
            p1 = _cap_piece(parts[1], True) if parts[1] else ""
            if p0 in ("d", "l") and not is_first:
                return f"{p0}'{p1}"
            return f"{p0.upper() if len(p0) == 1 else p0.capitalize()}'{p1}"
        if not is_first and low in _FR_LOWER_WORDS:
            return low
        return low[0].upper() + low[1:] if low else low

    words = []
    for wi, w in enumerate(s.split()):
        if "-" in w:
            sub = w.split("-")
            words.append("-".join(_cap_piece(sp, wi == 0 and si == 0) for si, sp in enumerate(sub)))
        else:
            words.append(_cap_piece(w, wi == 0))
    res = " ".join(words)
    return FR_CITY_CANONICAL.get(res.lower(), res)


def find_known_fr_city(text: str) -> str:
    if not text:
        return ""
    for k, pat in _FR_CITY_PATTERNS:
        m = pat.search(text)
        if m:
            return FR_CITY_CANONICAL.get(k, format_fr_city_name(m.group(0)))
    return ""


def clean_fr_city(raw_city: str) -> str:
    c = html.unescape(raw_city or "").strip(" ,.-|/:;*")
    c = re.sub(r"\s*\([^)]*\)", "", c).strip(" ,.-|/:;*")
    c = re.split(
        r"\b(?:France|Grand\s+Est|Alsace|Lorraine|Hauts-de-France|Île-de-France|Ile-de-France|"
        r"Auvergne-Rhône-Alpes|Occitanie|Nouvelle-Aquitaine|Bretagne|Normandie|Provence|"
        r"Brocante|Vide-greniers?|Marché\s+aux\s+puces|Bourse|Exposants?|Gratuit|Annulé)\b",
        c,
        flags=re.I,
    )[0].strip(" ,.-|/:;*")
    c = re.sub(r"\s+\d+.*$", "", c).strip(" ,.-|/:;*")
    known = find_known_fr_city(c)
    if known:
        return known
    res = c.strip(" ,.-|/:;*")
    if not res or len(res.split()) > 4:
        return ""
    if len(res) > 36:
        cut = res[:36]
        res = (cut.rsplit(" ", 1)[0] if " " in cut else cut).strip(" ,.-|/:;*")
    if not res or len(res) < 2 or res.lower() in _FR_FAKE_CITIES or re.search(r"\d{3,}", res):
        return ""
    return format_fr_city_name(res)


def _parse_fr_time(text: str) -> str:
    m = FR_TIME_H_RANGE_RE.search(text or "")
    if m:
        h1, m1 = int(m.group(1)), int(m.group(2) or 0)
        h2, m2 = int(m.group(3)), int(m.group(4) or 0)
        if 5 <= h1 <= 23 and 6 <= h2 <= 23 and (h2 > h1 or (h2 == h1 and m2 > m1)):
            return f"{h1:02d}:{m1:02d} – {h2:02d}:{m2:02d}"
    m1 = FR_TIME_H_SINGLE_RE.search(text or "")
    if m1:
        h1, min1 = int(m1.group(1)), int(m1.group(2) or 0)
        if 5 <= h1 <= 23:
            return f"{h1:02d}:{min1:02d}+"
    return parse_time(text)


def _is_bad_fr_title(title: str) -> bool:
    t = (title or "").strip(" *|/:;-·")
    if len(t) < 4 or len(t) > 145:
        return True
    if BAD_TITLE_RE.fullmatch(t) or _FR_JUNK_TITLE_RE.fullmatch(t):
        return True
    if GERMAN_DATE_RE.fullmatch(t) or NL_DASH_DATE_RE.fullmatch(t) or NL_SLASH_DATE_RE.fullmatch(t) or TIME_RE.fullmatch(t):
        return True
    if re.fullmatch(r"[\d\s.,:\-–/()]+", t):
        return True
    return False


def _is_bare_fr_city_or_arr(cand: str, city: str) -> bool:
    """Возвращает True для голых названий города/округа вроде «Lyon 01», «Paris 15e», «Marseille 6»."""
    s = html.unescape(cand or "").strip(" *|/:;-·")
    s_no_dept = re.sub(r"\s*\((?:0[1-9]|[1-8]\d|9[0-5])\d{0,3}\)\s*$", "", s).strip()
    if not s_no_dept:
        return True
    low = s_no_dept.lower()
    city_low = (city or "").strip().lower()
    if city_low and low == city_low:
        return True
    if city_low and re.fullmatch(rf"{re.escape(city_low)}\s+(?:0?[1-9]|1\d|20)(?:er|e|ème|eme)?", low):
        return True
    if re.fullmatch(r"(?:paris|lyon|marseille)\s+(?:0?[1-9]|1\d|20)(?:er|e|ème|eme)?", low):
        return True
    return False


def _clean_fr_title(raw_title: str, city: str, def_prefix: str = "Brocante") -> str:
    t = html.unescape(raw_title or "").replace("\u00ad", "")
    t = re.sub(r"\s+", " ", t).strip(" *|/:;-·")
    t = re.sub(r"\s+\d+\s+exposants?\b.*$", "", t, flags=re.I).strip(" ,.-|")
    t = re.sub(r"\s+(?:de\s+)?\d{1,2}h\d{0,2}\s*(?:à|a|[-–])\s*\d{1,2}h\d{0,2}.*$", "", t, flags=re.I).strip(" ,.-|")
    t = re.sub(r"\s*\((?:0[1-9]|[1-8]\d|9[0-5])\d{0,3}\)\s*$", "", t).strip(" ,.-|")
    t = re.sub(r"\s+(?:Gratuit|Entrée\s+gratuite|Intérieur|Extérieur)$", "", t, flags=re.I).strip(" ,.-|")
    t = re.sub(r"\bde\s+noël\b", "de Noël", t)
    if _is_bad_fr_title(t) or _is_bare_fr_city_or_arr(t, city):
        t = f"{def_prefix} {t}".strip() if (t and not _is_bad_fr_title(t) and t.lower() != (city or "").lower()) else f"{def_prefix} {city}".strip()
    return sanitize_title(t, city, default_prefix=def_prefix)


def _extract_fr_plz_and_city(text: str, fallback_city: str, dept_code: str) -> tuple[str, str]:
    plz = ""
    city_cand = ""
    m_plz = FR_PLZ_CITY_RE.search(text or "")
    if m_plz:
        plz = m_plz.group(1)
        city_cand = m_plz.group(2)
    else:
        m_cd = FR_CITY_DEPT_RE.search(text or "")
        if m_cd:
            city_cand = m_cd.group(1)
            raw_d = m_cd.group(2)
            plz = raw_d if len(raw_d) == 5 else f"{raw_d}000"

    city = clean_fr_city(find_known_fr_city(city_cand) or city_cand or find_known_fr_city(text) or fallback_city)
    if not plz and dept_code and len(dept_code) == 2 and dept_code.isdigit():
        plz = f"{dept_code}000"
    return plz, city


def _build_fr_venue(text: str, plz: str, city: str) -> str:
    street = ""
    m_st = FR_STREET_RE.search(text or "")
    if m_st:
        street = re.sub(r"\s+", " ", m_st.group(1)).strip(" ,.-")
    parts = []
    if street and street.lower() not in (city or "").lower():
        parts.append(street)
    city_part = f"{plz} {city}".strip() if (plz and not plz.endswith("000")) else city
    if city_part:
        parts.append(city_part)
    return ", ".join(dict.fromkeys(parts))[:120] or city


def _parse_fr_listing(
    soup: BeautifulSoup,
    default_cat: str,
    source_domain: str,
    page_url: str,
    fallback_city: str,
    dept_code: str,
    ref_year: int,
    strict_market: bool = False,
) -> list[dict]:
    """Универсальный парсер французских афиш (brocabrac.fr, vide-greniers.org, jds.fr)."""
    results = []
    seen = set()
    jsonld_url_dates = set()

    # 1. JSON-LD Event (jds.fr, vide-greniers.org и др.)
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
                if _is_bad_fr_title(raw_title) or is_spam(combined, title=raw_title) or FR_FOREIGN_RE.search(combined):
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
                city_raw = str(addr_obj.get("addressLocality", "")).strip() if isinstance(addr_obj, dict) else ""
                plz_raw = re.sub(r"\D+", "", str(addr_obj.get("postalCode", "")))[:5] if isinstance(addr_obj, dict) else ""
                street_str = str(addr_obj.get("streetAddress", "")).strip() if isinstance(addr_obj, dict) else str(addr_obj)

                city = clean_fr_city(find_known_fr_city(f"{city_raw} {loc_name} {combined}") or city_raw or fallback_city)
                if not city:
                    continue

                cat = classify_category(combined, "" if strict_market else default_cat, title=raw_title)
                if not cat:
                    continue
                if cat == "christmas" and 2 <= start_d.month <= 8:
                    continue

                def_pref = {"christmas": "Marché de Noël", "kids": "Bourse aux jouets", "farmers": "Marché fermier", "craft": "Marché artisanal", "fair": "Foire"}.get(cat, "Brocante")
                title = _clean_fr_title(raw_title, city, def_prefix=def_pref)
                venue_parts = [p for p in (loc_name, street_str, f"{plz_raw} {city}".strip()) if p]
                venue = ", ".join(dict.fromkeys(venue_parts))[:120] or city

                ev_url_ld = (jsonld_event_url(node, page_url) if node.get("url") else "") or (
                    "" if _is_bare_aggregator_url(page_url) else page_url
                )
                if ev_url_ld and _FR_ARTICLE_URL_RE.search(urlparse(ev_url_ld).path):
                    continue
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
                        "country": "FR",
                        "plz": plz_raw or (f"{dept_code}000" if dept_code else ""),
                        "venue": venue,
                        "date": start_d,
                        "end_date": end_d if end_d >= start_d else start_d,
                        "time": _parse_fr_time(f"{node.get('startDate', '')} {combined}"),
                        "indoor": detect_indoor(combined),
                        "category": cat,
                        "description": "",
                        "source": source_domain,
                        "url": ev_url_ld,
                        "raw_text": combined[:400],
                    })
        except Exception:
            continue

    # 2. HTML-блоки с отслеживанием заголовков дат дня (brocabrac.fr, vide-greniers.org, jds.fr)
    current_date = None
    for block in soup.find_all(["h1", "h2", "h3", "h4", "h5", "time", "article", "li", "tr", "div", "a"]):
        raw_ml = block.get_text("\n", strip=True)
        text = re.sub(r"\s+", " ", raw_ml).strip()
        if not text:
            continue

        if len(text) <= 75 and (block.name in ("h1", "h2", "h3", "h4", "h5", "time") or not block.find(["h2", "h3", "h4"])):
            d_head, _ = parse_date_span(text, ref_year, max_span_days=120)
            if d_head:
                current_date = d_head
                if block.name in ("h1", "h2", "h3", "h4", "h5", "time") and len(text) <= 55:
                    continue

        if block.name not in ("article", "li", "tr", "div", "a"):
            continue
        if len(text) < 18 or len(text) > 850:
            continue
        if len(block.find_all(["h2", "h3", "h4"])) > 2:
            continue
        if block.name == "div" and (len(block.find_all("article")) > 1 or len(block.find_all("li")) > 2):
            continue
        low = text.lower()
        if is_spam(text) or FR_FOREIGN_RE.search(text) or any(w in low for w in ("annulé", "annulee", "reporté", "complet")):
            continue

        start_d, end_d = parse_date_span(text, ref_year, max_span_days=120)
        if not start_d and current_date:
            start_d = end_d = current_date
        if not start_d:
            continue

        plz, city = _extract_fr_plz_and_city(text, fallback_city, dept_code)
        if not city:
            continue

        raw_title = ""
        for tag in block.find_all(["h2", "h3", "h4", "strong", "a"]):
            cand = html.unescape(re.sub(r"\s+", " ", tag.get_text(" ", strip=True))).strip(" *|/:;-·")
            if _is_bad_fr_title(cand) or _is_bare_fr_city_or_arr(cand, city):
                continue
            if parse_date_span(cand, ref_year)[0] and len(cand) < 40:
                continue
            raw_title = cand
            break

        if not raw_title:
            for ln in [x.strip() for x in raw_ml.splitlines() if x.strip()]:
                if _is_bad_fr_title(ln) or _is_bare_fr_city_or_arr(ln, city):
                    continue
                if parse_date_span(ln, ref_year)[0] and len(ln) < 40:
                    continue
                raw_title = ln
                break

        if not raw_title:
            if not strict_market:
                raw_title = f"Brocante {city}"
            else:
                continue

        combined = f"{raw_title} {text}"
        cat = classify_category(combined, "" if strict_market else default_cat, title=raw_title)
        if not cat:
            continue
        if cat == "christmas" and 2 <= start_d.month <= 8:
            continue

        def_pref = {"christmas": "Marché de Noël", "kids": "Bourse aux jouets", "farmers": "Marché fermier", "craft": "Marché artisanal", "fair": "Foire"}.get(cat, "Brocante")
        title = _clean_fr_title(raw_title, city, def_prefix=def_pref)
        venue = _build_fr_venue(text, plz, city)
        ev_u = event_link(block, page_url) or ("" if _is_bare_aggregator_url(page_url) else page_url)
        if ev_u and _FR_ARTICLE_URL_RE.search(urlparse(ev_u).path):
            continue

        norm_u = ev_u.rstrip("/").lower() if ev_u and ev_u.rstrip("/") != page_url.rstrip("/") else ""
        u_key = (norm_u, start_d.isoformat()) if norm_u else None
        key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
        if key in seen or (u_key and u_key in jsonld_url_dates):
            continue
        seen.add(key)
        results.append({
            "title": title,
            "city": city,
            "country": "FR",
            "plz": plz,
            "venue": venue,
            "date": start_d,
            "end_date": end_d or start_d,
            "time": _parse_fr_time(raw_ml),
            "indoor": detect_indoor(combined),
            "category": cat,
            "description": "",
            "source": source_domain,
            "url": ev_u,
            "raw_text": text[:400],
        })

    return results


def collect_fr(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает сырые события для Франции (FR)."""
    raw_items: list[dict] = []
    ref_year = today.year
    sources = list(FR_SOURCES)
    if today.month in (10, 11, 12, 1):
        sources.append(("fr_jds", "christmas", "https://www.jds.fr/marches-de-noel/", "", ""))

    st = source_stats.setdefault("fr_sources", {"ok_urls": 0, "total_urls": 0, "raw_found": 0})
    succeeded_domains: set[str] = set()
    failed_domains: set[str] = set()

    for mode, def_cat, url, fallback_city, dept_code in sources:
        st["total_urls"] += 1
        domain = urlparse(url).netloc.lower().removeprefix("www.")
        try:
            resp = http_get(url, timeout=18)
            if resp is not None and resp.status_code == 200:
                st["ok_urls"] += 1
                soup = BeautifulSoup(resp.text, "html.parser")
                items = _parse_fr_listing(
                    soup,
                    default_cat=def_cat,
                    source_domain=domain,
                    page_url=url,
                    fallback_city=fallback_city,
                    dept_code=dept_code,
                    ref_year=ref_year,
                    strict_market=(mode == "fr_jds" and def_cat == "fair"),
                )
                if items:
                    succeeded_domains.add(domain)
                else:
                    failed_domains.add(domain)
                st["raw_found"] += len(items)
                raw_items.extend(items)
                print(f"[ok]   fr_market ({url}) -> найдено {len(items)}")
            else:
                failed_domains.add(domain)
                print(f"[skip] fr_market ({url}) -> HTTP {resp.status_code if resp is not None else 'ERR'}")
        except Exception as exc:
            failed_domains.add(domain)
            print(f"[err]  fr_market ({url}) -> {exc}")
        time.sleep(0.2)

    # Сохраняем актуальные будущие события из прошлой базы, если какой-то домен временно не ответил
    truly_failed = failed_domains - succeeded_domains
    if truly_failed:
        try:
            prev_events = load_existing_sharded_events()
            kept_by_src: dict[str, int] = {}
            for pev in prev_events:
                if (pev.get("country") or "DE").upper() != "FR":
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
                    "country": "FR",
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
                print(f"[keep] fr_market ({k_src}) -> сохранено {k_cnt} актуальных событий из прошлой базы")
        except Exception as exc:
            print(f"[warn] Не удалось подхватить кэш для {sorted(truly_failed)}: {exc}")

    # Проверенные сезонные ярмарки
    for m_city, m_title, m_venue, m_cat, m_indoor, m_time, m_start, m_end, m_src, m_url in MANUAL_FR_EVENTS:
        try:
            m_start_d = date.fromisoformat(m_start)
            m_end_d = date.fromisoformat(m_end)
        except (ValueError, TypeError) as exc:
            print(f"[warn] MANUAL_FR_EVENTS: некорректная дата для '{m_title}' ({m_start}..{m_end}): {exc}")
            continue
        if m_end_d < m_start_d:
            m_end_d = m_start_d
        raw_items.append({
            "title": m_title,
            "city": m_city,
            "country": "FR",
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

    # Регулярные еженедельные блошиные и фермерские рынки (на 28 дней вперёд)
    for w_city, w_title, w_venue, w_cat, w_dow, w_time, w_indoor, w_src, w_url in FR_WEEKLY_EVENTS:
        if not isinstance(w_dow, int) or not (0 <= w_dow <= 6):
            print(f"[warn] FR_WEEKLY_EVENTS: некорректный день недели ({w_dow}) для '{w_title}'")
            continue
        for offset in range(28):
            d_cand = today + timedelta(days=offset)
            if d_cand.weekday() == w_dow:
                raw_items.append({
                    "title": w_title,
                    "city": w_city,
                    "country": "FR",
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
