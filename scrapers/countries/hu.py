"""Парсер и сборщик мероприятий для Венгрии (HU)."""

import calendar
import html
import re
import time
from datetime import date, timedelta
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from scrapers.core import (
    _is_bare_aggregator_url,
    classify_category,
    detect_indoor,
    event_link,
    http_get,
    is_spam,
    load_existing_sharded_events,
    parse_date_span,
    parse_time,
    register_country,
    sanitize_title,
)
from scrapers.countries.hu_data import (
    HU_CITY_CANONICAL,
    HU_CITY_COORDS,
    HU_HOLIDAYS,
    HU_MONTHLY_EVENTS,
    HU_OSM_REGIONS,
    HU_PLZ2_COORDS,
    HU_POLYGON,
    HU_SOURCES,
    HU_WEEKLY_EVENTS,
    MANUAL_HU_EVENTS,
)

# Регистрируем Венгрию в едином реестре при импорте модуля
register_country(
    "HU",
    {
        "name": "Hungary",
        "bounds": (45.70, 48.62, 16.08, 22.95),
        "city_coords": HU_CITY_COORDS,
        "canonical_cities": HU_CITY_CANONICAL,
        "plz_coords": HU_PLZ2_COORDS,
        "default_osm_title": "Heti piac",
        "xmas_city_prefix": "Karácsonyi vásárok",
        "min_fallback": 10,
    },
    polygon=HU_POLYGON,
    osm_regions=HU_OSM_REGIONS,
)

_HU_CITY_PATTERNS = [
    (k, re.compile(r"(?<![A-Za-zÁÉÍÓÖŐÚÜŰáéíóöőúüű])" + re.escape(k) + r"(?![A-Za-zÁÉÍÓÖŐÚÜŰáéíóöőúüű])", re.I))
    for k in sorted(HU_CITY_COORDS.keys(), key=len, reverse=True)
    if len(k) >= 3
]

_HU_COUNTY_CITY_RE = re.compile(
    r"\b(?:megye|vármegye)\s*[·|,-]?\s*([A-ZÁÉÍÓÖŐÚÜŰ][a-záéíóöőúüű\-]+(?:\s+[A-ZÁÉÍÓÖŐÚÜŰ][a-záéíóöőúüű\-]+)?)"
)


def _clean_hu_city(raw_city: str) -> str:
    cand = re.sub(r"\s+", " ", (raw_city or "").strip(" ,.-|:"))
    if not cand:
        return ""
    low = cand.lower()
    if low in HU_CITY_CANONICAL:
        return HU_CITY_CANONICAL[low]
    parts = cand.split()
    if len(parts) >= 2:
        p0, p1 = parts[0].lower(), parts[1].lower()
        if p1 == p0 or p1 == p0 + "i" or p0 in HU_CITY_COORDS:
            cand = parts[0]
            low = p0
    return HU_CITY_CANONICAL.get(low, cand)


def _find_hu_city(text: str) -> str:
    if not text:
        return ""
    for k, pat in _HU_CITY_PATTERNS:
        if pat.search(text):
            return HU_CITY_CANONICAL.get(k) or (k[0].upper() + k[1:])
    m_c = _HU_COUNTY_CITY_RE.search(text)
    if m_c:
        cand = _clean_hu_city(m_c.group(1))
        if 3 <= len(cand) <= 32 and cand.lower() not in ("programok", "események", "vásár", "bolhapiac", "régiségvásár"):
            return cand
    return ""


def _parse_programturizmus_hu(soup: BeautifulSoup, default_cat: str, page_url: str, today: date, max_date: date) -> list[dict]:
    """Парсер общевенгерских тематических страниц programturizmus.hu (bolhapiac / régiségvásár / kirakodóvásár)."""
    results: list[dict] = []
    seen = set()
    ref_year = today.year

    for block in soup.find_all(["article", "li", "div"]):
        if block.name == "div" and (len(block.find_all("article")) > 1 or len(block.find_all("li")) > 3):
            continue
        raw_ml = block.get_text("\n", strip=True)
        text = re.sub(r"\s+", " ", raw_ml).strip()
        if len(text) < 24 or len(text) > 850 or is_spam(text):
            continue
        s_d, e_d = parse_date_span(text, ref_year, max_span_days=65)
        if not s_d or (e_d or s_d) < today or s_d > max_date:
            continue
        city = _find_hu_city(text)
        if not city:
            continue
        raw_title = ""
        for tag in block.find_all(["h1", "h2", "h3", "h4", "strong", "a"]):
            cand = html.unescape(re.sub(r"\s+", " ", tag.get_text(" ", strip=True))).strip(" *|/:;-·")
            if 4 <= len(cand) <= 125 and cand.lower() != city.lower() and not re.fullmatch(r"20\d{2}\.\d{2}\.\d{2}\.?", cand):
                raw_title = cand
                break
        if not raw_title:
            raw_title = f"Vásár {city}"
        if is_spam(f"{raw_title} {text}", title=raw_title):
            continue
        cat = classify_category(f"{raw_title} {text}", default_cat, title=raw_title) or default_cat
        title = sanitize_title(raw_title, city, default_prefix="Bolhapiac" if cat == "flohmarkt" else "Vásár")
        ev_u = event_link(block, page_url) or ("" if _is_bare_aggregator_url(page_url) else page_url)
        key = (city.lower(), s_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
        if key in seen:
            continue
        seen.add(key)
        results.append({
            "title": title,
            "city": city,
            "country": "HU",
            "plz": "",
            "venue": city,
            "date": s_d,
            "end_date": e_d or s_d,
            "time": parse_time(raw_ml),
            "indoor": detect_indoor(f"{title} {text}"),
            "category": cat,
            "description": "",
            "source": "programturizmus.hu",
            "url": ev_u,
            "raw_text": text[:400],
        })
    return results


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


def collect_hu(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает сырые события для Венгрии (HU): живой каталог programturizmus.hu + сезонные, еженедельные и ежемесячные рынки."""
    raw_items: list[dict] = []
    st = source_stats.setdefault("hu_sources", {"ok_urls": 0, "total_urls": 0, "raw_found": 0})
    succeeded_domains: set[str] = set()
    failed_domains: set[str] = set()

    for mode, def_cat, url in HU_SOURCES:
        st["total_urls"] += 1
        domain = urlparse(url).netloc.lower().removeprefix("www.")
        try:
            resp = http_get(url, timeout=18, retries=1)
            if resp is not None and resp.status_code == 200:
                st["ok_urls"] += 1
                soup = BeautifulSoup(resp.text, "html.parser")
                items = _parse_programturizmus_hu(soup, def_cat, url, today, max_date)
                if items:
                    succeeded_domains.add(domain)
                else:
                    failed_domains.add(domain)
                st["raw_found"] += len(items)
                raw_items.extend(items)
                print(f"[ok]   hu_market ({url}) -> найдено {len(items)}")
            else:
                failed_domains.add(domain)
                print(f"[skip] hu_market ({url}) -> HTTP {resp.status_code if resp is not None else 'ERR'}")
        except Exception as exc:
            failed_domains.add(domain)
            print(f"[err]  hu_market ({url}) -> {exc}")
        time.sleep(0.25)

    # Кэш-фолбэк при временной недоступности веб-домена
    truly_failed = failed_domains - succeeded_domains
    if truly_failed:
        try:
            prev_events = load_existing_sharded_events()
            kept = 0
            for pev in prev_events:
                if (pev.get("country") or "DE").upper() != "HU":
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
                    "city": _clean_hu_city(pev.get("city") or ""),
                    "country": "HU",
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
                kept += 1
            if kept:
                print(f"[keep] hu_market ({sorted(truly_failed)}) -> сохранено {kept} актуальных событий из прошлой базы")
        except Exception as exc:
            print(f"[warn] Не удалось подхватить кэш HU: {exc}")

    # 1. Проверенные сезонные ярмарки (рождественские ярмарки 2026/2027)
    for m_cc, m_city, m_title, m_venue, m_cat, m_indoor, m_time, m_start, m_end, m_src, m_url in MANUAL_HU_EVENTS:
        try:
            m_start_d = date.fromisoformat(m_start)
            m_end_d = date.fromisoformat(m_end)
        except (ValueError, TypeError) as exc:
            print(f"[warn] MANUAL_HU_EVENTS: некорректная дата для '{m_title}' ({m_start}..{m_end}): {exc}")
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

    # 2. Регулярные еженедельные барахолки и городские рынки (на 28 дней вперёд, без госпраздников)
    for w_cc, w_city, w_title, w_venue, w_cat, w_dow, w_time, w_indoor, w_src, w_url in HU_WEEKLY_EVENTS:
        if not isinstance(w_dow, int) or not (0 <= w_dow <= 6):
            continue
        for offset in range(28):
            d_cand = today + timedelta(days=offset)
            if d_cand.weekday() == w_dow and d_cand.isoformat() not in HU_HOLIDAYS:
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

    # 3. Ежемесячные антикварные ярмарки и országos kirakodóvásár (на 60 дней вперёд, без госпраздников)
    months_to_check = []
    y_cur, m_cur = today.year, today.month
    for _ in range(3):
        months_to_check.append((y_cur, m_cur))
        m_cur += 1
        if m_cur > 12:
            m_cur = 1
            y_cur += 1

    limit_monthly = min(max_date, today + timedelta(days=60))
    for entry in HU_MONTHLY_EVENTS:
        mo_cc, mo_city, mo_title, mo_venue, mo_cat, week_rule, w_dow, mo_time, mo_indoor, mo_src, mo_url, allowed_months = entry
        if week_rule not in (1, 2, 3, 4, -1) or not isinstance(w_dow, int) or not (0 <= w_dow <= 6):
            continue
        for yr, mn in months_to_check:
            if allowed_months is not None and mn not in allowed_months:
                continue
            ev_d = _nth_weekday_of_month(yr, mn, w_dow, week_rule)
            if ev_d and today <= ev_d <= limit_monthly and ev_d.isoformat() not in HU_HOLIDAYS:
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

    deduped: list[dict] = []
    seen_hu: set[tuple[str, str, str]] = set()
    for it in raw_items:
        d_key = (
            (it.get("city") or "").strip().lower(),
            (it.get("title") or "").strip().lower(),
            it["date"].isoformat(),
        )
        if d_key in seen_hu:
            continue
        seen_hu.add(d_key)
        deduped.append(it)
    return deduped
