"""Парсеры и сборщики мероприятий для Балкан: Сербия (RS), Босния и Герцеговина (BA), Черногория (ME)."""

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
from scrapers.countries.balkans_data import (
    BA_CITY_CANONICAL,
    BA_CITY_COORDS,
    BA_OSM_REGIONS,
    BA_PLZ2_COORDS,
    BA_POLYGON,
    BALKANS_FIXED_DAY_EVENTS,
    BALKANS_HOLIDAYS,
    BALKANS_MONTHLY_EVENTS,
    BALKANS_SOURCES,
    BALKANS_WEEKLY_EVENTS,
    MANUAL_BALKANS_EVENTS,
    ME_CITY_CANONICAL,
    ME_CITY_COORDS,
    ME_OSM_REGIONS,
    ME_PLZ2_COORDS,
    ME_POLYGON,
    RS_CITY_CANONICAL,
    RS_CITY_COORDS,
    RS_OSM_REGIONS,
    RS_PLZ2_COORDS,
    RS_POLYGON,
)

# Регистрируем Сербию, Боснию и Герцеговину и Черногорию в едином реестре при импорте модуля
register_country(
    "RS",
    {
        "name": "Serbia",
        "bounds": (41.85, 46.20, 18.80, 23.02),
        "city_coords": RS_CITY_COORDS,
        "canonical_cities": RS_CITY_CANONICAL,
        "plz_coords": RS_PLZ2_COORDS,
        "default_osm_title": "Zelena pijaca",
        "xmas_city_prefix": "Zimski bazari",
        "min_fallback": 10,
    },
    polygon=RS_POLYGON,
    osm_regions=RS_OSM_REGIONS,
)

register_country(
    "BA",
    {
        "name": "Bosnia and Herzegovina",
        "bounds": (42.54, 45.29, 15.72, 19.65),
        "city_coords": BA_CITY_COORDS,
        "canonical_cities": BA_CITY_CANONICAL,
        "plz_coords": BA_PLZ2_COORDS,
        "default_osm_title": "Gradska pijaca",
        "xmas_city_prefix": "Zimski bazari",
        "min_fallback": 6,
    },
    polygon=BA_POLYGON,
    osm_regions=BA_OSM_REGIONS,
)

register_country(
    "ME",
    {
        "name": "Montenegro",
        "bounds": (41.82, 43.57, 18.42, 20.37),
        "city_coords": ME_CITY_COORDS,
        "canonical_cities": ME_CITY_CANONICAL,
        "plz_coords": ME_PLZ2_COORDS,
        "default_osm_title": "Gradska pijaca",
        "xmas_city_prefix": "Praznični pazari",
        "min_fallback": 5,
    },
    polygon=ME_POLYGON,
    osm_regions=ME_OSM_REGIONS,
)

_BALKANS_CITY_PATS = {
    "RS": [
        (k, re.compile(r"(?<![A-Za-zČĆĐŠŽčćđšžА-Яа-яЂЈЉЊЋЏђјљњћџ])" + re.escape(k) + r"(?![A-Za-zČĆĐŠŽčćđšžА-Яа-яЂЈЉЊЋЏђјљњћџ])", re.I))
        for k in sorted(RS_CITY_COORDS.keys(), key=len, reverse=True)
        if len(k) >= 3
    ],
    "BA": [
        (k, re.compile(r"(?<![A-Za-zČĆĐŠŽčćđšžА-Яа-яЂЈЉЊЋЏђјљњћџ])" + re.escape(k) + r"(?![A-Za-zČĆĐŠŽčćđšžА-Яа-яЂЈЉЊЋЏђјљњћџ])", re.I))
        for k in sorted(BA_CITY_COORDS.keys(), key=len, reverse=True)
        if len(k) >= 4
    ],
    "ME": [
        (k, re.compile(r"(?<![A-Za-zČĆĐŠŽčćđšžА-Яа-яЂЈЉЊЋЏђјљњћџ])" + re.escape(k) + r"(?![A-Za-zČĆĐŠŽčćđšžА-Яа-яЂЈЉЊЋЏђјљњћџ])", re.I))
        for k in sorted(ME_CITY_COORDS.keys(), key=len, reverse=True)
        if len(k) >= 3
    ],
}

_BALKANS_MARKET_RE = re.compile(
    r"(?:sajam|vašar|vasar|buvljak|pijac|pazar|bazar|tržnic|trznic|festival|dani\s+\w+|etno|agro|antikvit|starin|zimsk)",
    re.I,
)

# Иностранные страны в сводных календарях Agroklub (чтобы Болонья/Берлин/Будапешт не залетали в RS или BA)
_FOREIGN_COUNTRY_RE = {
    "RS": re.compile(
        r"\b(?:italij\w*|nemačk\w*|njemačk\w*|mađarsk\w*|hrvatsk\w*|slovenij\w*|belgij\w*|dansk\w*|"
        r"rumunij\w*|bugarsk\w*|francusk\w*|španij\w*|austrij\w*|bosn\w*|bih|republike\s+srpske|crn\w*\s+gor\w*|azerbajdžan\w*)\b",
        re.I,
    ),
    "BA": re.compile(
        r"\b(?:italij\w*|nemačk\w*|njemačk\w*|mađarsk\w*|hrvatsk\w*|slovenij\w*|belgij\w*|dansk\w*|"
        r"rumunij\w*|bugarsk\w*|francusk\w*|španij\w*|austrij\w*|srbij\w*|crn\w*\s+gor\w*|azerbajdžan\w*)\b",
        re.I,
    ),
}


def _find_balkans_city(cc: str, text: str) -> str:
    if not text:
        return ""
    canon = {"RS": RS_CITY_CANONICAL, "BA": BA_CITY_CANONICAL, "ME": ME_CITY_CANONICAL}.get(cc, {})
    for k, pat in _BALKANS_CITY_PATS.get(cc, ()):
        if pat.search(text):
            return canon.get(k) or (k[0].upper() + k[1:])
    return ""


def _parse_agroklub_calendar(
    soup: BeautifulSoup,
    cc: str,
    default_cat: str,
    source_domain: str,
    page_url: str,
    today: date,
    max_date: date,
) -> list[dict]:
    results: list[dict] = []
    seen = set()
    m_yr = re.search(r"/(20\d{2})/?$", page_url)
    ref_year = int(m_yr.group(1)) if m_yr else today.year
    foreign_re = _FOREIGN_COUNTRY_RE.get(cc)

    for block in soup.find_all(["article", "li", "tr", "div"]):
        if block.name == "div" and (len(block.find_all("article")) > 1 or len(block.find_all("li")) > 3):
            continue
        raw_ml = block.get_text("\n", strip=True)
        text = re.sub(r"\s+", " ", raw_ml).strip()
        if len(text) < 20 or len(text) > 750 or is_spam(text):
            continue
        if foreign_re and foreign_re.search(text):
            continue
        if not _BALKANS_MARKET_RE.search(text):
            continue
        s_d, e_d = parse_date_span(text, ref_year, max_span_days=45)
        if not s_d or (e_d or s_d) < today or s_d > max_date:
            continue
        city = _find_balkans_city(cc, text)
        if not city:
            continue
        raw_title = ""
        for tag in block.find_all(["h1", "h2", "h3", "h4", "strong", "a"]):
            cand = html.unescape(re.sub(r"\s+", " ", tag.get_text(" ", strip=True))).strip(" *|/:;-·")
            if 4 <= len(cand) <= 125 and cand.lower() != city.lower():
                raw_title = cand
                break
        if not raw_title or not _BALKANS_MARKET_RE.search(f"{raw_title} {text}"):
            continue
        if is_spam(f"{raw_title} {text}", title=raw_title):
            continue
        cat = classify_category(f"{raw_title} {text}", default_cat, title=raw_title) or default_cat
        title = sanitize_title(raw_title, city, default_prefix="Sajam")
        ev_u = event_link(block, page_url) or ("" if _is_bare_aggregator_url(page_url) else page_url)
        key = (city.lower(), s_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
        if key in seen:
            continue
        seen.add(key)
        results.append({
            "title": title,
            "city": city,
            "country": cc,
            "plz": "",
            "venue": city,
            "date": s_d,
            "end_date": e_d or s_d,
            "time": parse_time(raw_ml),
            "indoor": detect_indoor(f"{title} {text}"),
            "category": cat,
            "description": "",
            "source": source_domain,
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


def _collect_country(target_cc: str, today: date, max_date: date, source_stats: dict) -> list[dict]:
    raw_items: list[dict] = []
    holidays = BALKANS_HOLIDAYS.get(target_cc, set())

    # 0. Живые веб-источники по стране (если есть)
    cc_sources = [(s_cc, dc, u) for s_cc, dc, u in BALKANS_SOURCES if s_cc == target_cc]
    if cc_sources:
        st = source_stats.setdefault(f"{target_cc.lower()}_sources", {"ok_urls": 0, "total_urls": 0, "raw_found": 0})
        succeeded_domains: set[str] = set()
        failed_domains: set[str] = set()
        for _, def_cat, url in cc_sources:
            st["total_urls"] += 1
            domain = urlparse(url).netloc.lower().removeprefix("www.")
            try:
                resp = http_get(url, timeout=16, retries=1)
                if resp is not None and resp.status_code == 200:
                    st["ok_urls"] += 1
                    soup = BeautifulSoup(resp.text, "html.parser")
                    items = _parse_agroklub_calendar(soup, target_cc, def_cat, domain, url, today, max_date)
                    if items:
                        succeeded_domains.add(domain)
                    else:
                        failed_domains.add(domain)
                    st["raw_found"] += len(items)
                    raw_items.extend(items)
                    print(f"[ok]   {target_cc.lower()}_market ({url}) -> найдено {len(items)}")
                else:
                    failed_domains.add(domain)
                    print(f"[skip] {target_cc.lower()}_market ({url}) -> HTTP {resp.status_code if resp is not None else 'ERR'}")
            except Exception as exc:
                failed_domains.add(domain)
                print(f"[err]  {target_cc.lower()}_market ({url}) -> {exc}")
            time.sleep(0.25)

        truly_failed = failed_domains - succeeded_domains
        if truly_failed:
            try:
                prev_events = load_existing_sharded_events()
                kept = 0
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
                        "category": pev.get("category") or "fair",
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
                    print(f"[keep] {target_cc.lower()}_market ({sorted(truly_failed)}) -> сохранено {kept} актуальных событий из прошлой базы")
            except Exception as exc:
                print(f"[warn] Не удалось подхватить кэш {target_cc}: {exc}")

    # 1. Проверенные сезонные зимние ярмарки 2026/2027
    for m_cc, m_city, m_title, m_venue, m_cat, m_indoor, m_time, m_start, m_end, m_src, m_url in MANUAL_BALKANS_EVENTS:
        if m_cc != target_cc:
            continue
        try:
            m_start_d = date.fromisoformat(m_start)
            m_end_d = date.fromisoformat(m_end)
        except (ValueError, TypeError) as exc:
            print(f"[warn] MANUAL_BALKANS_EVENTS: некорректная дата для '{m_title}' ({m_start}..{m_end}): {exc}")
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
    for w_cc, w_city, w_title, w_venue, w_cat, w_dow, w_time, w_indoor, w_src, w_url in BALKANS_WEEKLY_EVENTS:
        if w_cc != target_cc or not isinstance(w_dow, int) or not (0 <= w_dow <= 6):
            continue
        for offset in range(28):
            d_cand = today + timedelta(days=offset)
            if d_cand.weekday() == w_dow and d_cand.isoformat() not in holidays:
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

    # 3. Ежемесячные традиционные ярмарки (вашари, на 60 дней вперёд, без госпраздников)
    months_to_check = []
    y_cur, m_cur = today.year, today.month
    for _ in range(3):
        months_to_check.append((y_cur, m_cur))
        m_cur += 1
        if m_cur > 12:
            m_cur = 1
            y_cur += 1

    limit_monthly = min(max_date, today + timedelta(days=60))
    for entry in BALKANS_MONTHLY_EVENTS:
        mo_cc, mo_city, mo_title, mo_venue, mo_cat, week_rule, w_dow, mo_time, mo_indoor, mo_src, mo_url, allowed_months = entry
        if mo_cc != target_cc or week_rule not in (1, 2, 3, 4, -1) or not isinstance(w_dow, int) or not (0 <= w_dow <= 6):
            continue
        for yr, mn in months_to_check:
            if allowed_months is not None and mn not in allowed_months:
                continue
            ev_d = _nth_weekday_of_month(yr, mn, w_dow, week_rule)
            if ev_d and today <= ev_d <= limit_monthly and ev_d.isoformat() not in holidays:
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

    # 4. Ежемесячные ярмарки по фиксированному числу месяца (Rumski vašar 3-го числа, Senćanski vašar 15-го числа)
    for fx_cc, fx_city, fx_title, fx_venue, fx_cat, dom, fx_time, fx_indoor, fx_src, fx_url in BALKANS_FIXED_DAY_EVENTS:
        if fx_cc != target_cc or not (1 <= dom <= 28):
            continue
        for yr, mn in months_to_check:
            ev_d = date(yr, mn, dom)
            if today <= ev_d <= limit_monthly and ev_d.isoformat() not in holidays:
                raw_items.append({
                    "title": fx_title,
                    "city": fx_city,
                    "country": fx_cc,
                    "plz": "",
                    "venue": fx_venue,
                    "date": ev_d,
                    "end_date": ev_d,
                    "time": fx_time,
                    "indoor": fx_indoor,
                    "category": fx_cat,
                    "description": "",
                    "source": fx_src,
                    "url": fx_url,
                    "raw_text": fx_title,
                })

    return raw_items


def collect_rs(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает сырые события для Сербии (RS)."""
    return _collect_country("RS", today, max_date, source_stats)


def collect_ba(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает сырые события для Боснии и Герцеговины (BA)."""
    return _collect_country("BA", today, max_date, source_stats)


def collect_me(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает сырые события для Черногории (ME)."""
    return _collect_country("ME", today, max_date, source_stats)
