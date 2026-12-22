"""Парсеры и сборщики мероприятий для Словении (SI) и Хорватии (HR)."""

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
from scrapers.countries.si_hr_data import (
    HR_CITY_CANONICAL,
    HR_CITY_COORDS,
    HR_OSM_REGIONS,
    HR_PLZ2_COORDS,
    HR_POLYGON,
    MANUAL_SI_HR_EVENTS,
    SI_CITY_CANONICAL,
    SI_CITY_COORDS,
    SI_HR_FIXED_DAY_EVENTS,
    SI_HR_HOLIDAYS,
    SI_HR_MONTHLY_EVENTS,
    SI_HR_SOURCES,
    SI_HR_WEEKLY_EVENTS,
    SI_OSM_REGIONS,
    SI_PLZ2_COORDS,
    SI_POLYGON,
)

# Регистрируем Словению и Хорватию в едином реестре при импорте модуля
register_country(
    "SI",
    {
        "name": "Slovenia",
        "bounds": (45.40, 46.90, 13.35, 16.65),
        "city_coords": SI_CITY_COORDS,
        "canonical_cities": SI_CITY_CANONICAL,
        "plz_coords": SI_PLZ2_COORDS,
        "default_osm_title": "Tedenska tržnica",
        "xmas_city_prefix": "Božični sejmi",
        "min_fallback": 4,
    },
    polygon=SI_POLYGON,
    osm_regions=SI_OSM_REGIONS,
)

register_country(
    "HR",
    {
        "name": "Croatia",
        "bounds": (42.35, 46.58, 13.45, 19.48),
        "city_coords": HR_CITY_COORDS,
        "canonical_cities": HR_CITY_CANONICAL,
        "plz_coords": HR_PLZ2_COORDS,
        "default_osm_title": "Tjedna tržnica",
        "xmas_city_prefix": "Adventski sajmovi",
        "min_fallback": 8,
    },
    polygon=HR_POLYGON,
    osm_regions=HR_OSM_REGIONS,
)

_SI_HR_CITY_PATS = {
    "SI": [
        (k, re.compile(r"(?<![A-Za-zČŠŽčšž])" + re.escape(k) + r"(?![A-Za-zČŠŽčšž])", re.I))
        for k in sorted(SI_CITY_COORDS.keys(), key=len, reverse=True)
        if len(k) >= 4
    ],
    "HR": [
        (k, re.compile(r"(?<![A-Za-zČĆĐŠŽčćđšž])" + re.escape(k) + r"(?![A-Za-zČĆĐŠŽčćđšž])", re.I))
        for k in sorted(HR_CITY_COORDS.keys(), key=len, reverse=True)
        if len(k) >= 3
    ],
}

_SI_HR_MARKET_RE = re.compile(
    r"(?:sejem|sajam|bolšj|bolsj|buvljak|starin|antikvit|tržnic|trznic|pazar|pijac|opg|eko\s*proizv|domač|domac|obrt|advent|božič|bozic)",
    re.I,
)


def _find_si_hr_city(cc: str, text: str) -> str:
    if not text:
        return ""
    canon = SI_CITY_CANONICAL if cc == "SI" else HR_CITY_CANONICAL
    for k, pat in _SI_HR_CITY_PATS.get(cc, ()):
        if pat.search(text):
            return canon.get(k) or (k[0].upper() + k[1:])
    return ""


def _parse_si_hr_calendar(soup: BeautifulSoup, cc: str, default_cat: str, source_domain: str, page_url: str, today: date, max_date: date) -> list[dict]:
    results: list[dict] = []
    seen = set()
    ref_year = today.year

    for block in soup.find_all(["article", "li", "tr", "div"]):
        if block.name == "div" and (len(block.find_all("article")) > 1 or len(block.find_all("li")) > 3):
            continue
        raw_ml = block.get_text("\n", strip=True)
        text = re.sub(r"\s+", " ", raw_ml).strip()
        if len(text) < 20 or len(text) > 750 or is_spam(text):
            continue
        if not _SI_HR_MARKET_RE.search(text):
            continue
        s_d, e_d = parse_date_span(text, ref_year, max_span_days=45)
        if not s_d or (e_d or s_d) < today or s_d > max_date:
            continue
        city = _find_si_hr_city(cc, text)
        if not city:
            continue
        raw_title = ""
        for tag in block.find_all(["h1", "h2", "h3", "h4", "strong", "a"]):
            cand = html.unescape(re.sub(r"\s+", " ", tag.get_text(" ", strip=True))).strip(" *|/:;-·")
            if 4 <= len(cand) <= 120 and cand.lower() != city.lower():
                raw_title = cand
                break
        if not raw_title or not _SI_HR_MARKET_RE.search(f"{raw_title} {text}"):
            continue
        if is_spam(f"{raw_title} {text}", title=raw_title):
            continue
        cat = classify_category(f"{raw_title} {text}", default_cat, title=raw_title) or default_cat
        title = sanitize_title(raw_title, city, default_prefix="Sejem" if cc == "SI" else "Sajam")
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
    holidays = SI_HR_HOLIDAYS.get(target_cc, set())

    # 0. Живые веб-источники по стране
    cc_sources = [(s_cc, dc, u) for s_cc, dc, u in SI_HR_SOURCES if s_cc == target_cc]
    succeeded_domains: set[str] = set()
    failed_domains: set[str] = set()
    st = source_stats.setdefault(f"{target_cc.lower()}_sources", {"ok_urls": 0, "total_urls": 0, "raw_found": 0}) if cc_sources else None
    for s_cc, def_cat, url in cc_sources:
        st["total_urls"] += 1
        domain = urlparse(url).netloc.lower().removeprefix("www.")
        try:
            resp = http_get(url, timeout=16, retries=1)
            if resp is not None and resp.status_code == 200:
                st["ok_urls"] += 1
                soup = BeautifulSoup(resp.text, "html.parser")
                items = _parse_si_hr_calendar(soup, target_cc, def_cat, domain, url, today, max_date)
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
                print(f"[keep] {target_cc.lower()}_market ({sorted(truly_failed)}) -> сохранено {kept} актуальных событий из прошлой базы")
        except Exception as exc:
            print(f"[warn] Не удалось подхватить кэш {target_cc}: {exc}")

    # 1. Проверенные сезонные ярмарки (рождественские ярмарки 2026/2027)
    for m_cc, m_city, m_title, m_venue, m_cat, m_indoor, m_time, m_start, m_end, m_src, m_url in MANUAL_SI_HR_EVENTS:
        if m_cc != target_cc:
            continue
        try:
            m_start_d = date.fromisoformat(m_start)
            m_end_d = date.fromisoformat(m_end)
        except (ValueError, TypeError) as exc:
            print(f"[warn] MANUAL_SI_HR_EVENTS: некорректная дата для '{m_title}' ({m_start}..{m_end}): {exc}")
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

    # 2. Регулярные еженедельные барахолки и городские рынки (на 28 дней вперёд, с пропуском госпраздников)
    for w_cc, w_city, w_title, w_venue, w_cat, w_dow, w_time, w_indoor, w_src, w_url in SI_HR_WEEKLY_EVENTS:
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

    # 3. Ежемесячные антикварные ярмарки (на 60 дней вперёд, с пропуском госпраздников)
    months_to_check = []
    y_cur, m_cur = today.year, today.month
    for _ in range(3):
        months_to_check.append((y_cur, m_cur))
        m_cur += 1
        if m_cur > 12:
            m_cur = 1
            y_cur += 1

    limit_monthly = min(max_date, today + timedelta(days=60))
    for mo_cc, mo_city, mo_title, mo_venue, mo_cat, week_rule, w_dow, mo_time, mo_indoor, mo_src, mo_url in SI_HR_MONTHLY_EVENTS:
        if mo_cc != target_cc or week_rule not in (1, 2, 3, 4, -1) or not isinstance(w_dow, int) or not (0 <= w_dow <= 6):
            continue
        for yr, mn in months_to_check:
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

    # 4. Ежемесячные ярмарки по фиксированному дню месяца (например, Benkovački sajam каждого 10-го числа)
    for fx_cc, fx_city, fx_title, fx_venue, fx_cat, dom, fx_time, fx_indoor, fx_src, fx_url in SI_HR_FIXED_DAY_EVENTS:
        if fx_cc != target_cc or not (1 <= dom <= 28):
            continue
        for yr, mn in months_to_check:
            ev_d = date(yr, mn, dom)
            if today <= ev_d <= limit_monthly:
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


def collect_si(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает сырые события для Словении (SI)."""
    return _collect_country("SI", today, max_date, source_stats)


def collect_hr(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает сырые события для Хорватии (HR)."""
    return _collect_country("HR", today, max_date, source_stats)
