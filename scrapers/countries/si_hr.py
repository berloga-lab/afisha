"""Сборщики мероприятий для Словении (SI) и Хорватии (HR)."""

import calendar
from datetime import date, timedelta

from scrapers.core import register_country
from scrapers.countries.si_hr_data import (
    HR_CITY_CANONICAL,
    HR_CITY_COORDS,
    HR_OSM_REGIONS,
    HR_PLZ2_COORDS,
    HR_POLYGON,
    MANUAL_SI_HR_EVENTS,
    SI_CITY_CANONICAL,
    SI_CITY_COORDS,
    SI_HR_HOLIDAYS,
    SI_HR_MONTHLY_EVENTS,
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

    return raw_items


def collect_si(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает сырые события для Словении (SI)."""
    return _collect_country("SI", today, max_date, source_stats)


def collect_hr(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает сырые события для Хорватии (HR)."""
    return _collect_country("HR", today, max_date, source_stats)
