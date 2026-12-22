"""Сборщики мероприятий для стран Балтии: Литвы (LT), Латвии (LV) и Эстонии (EE)."""

from datetime import date, timedelta

from scrapers.core import register_country
from scrapers.countries.baltics_data import (
    BALTICS_HOLIDAYS,
    BALTICS_WEEKLY_EVENTS,
    EE_CITY_CANONICAL,
    EE_CITY_COORDS,
    EE_OSM_REGIONS,
    EE_POLYGON,
    LT_CITY_CANONICAL,
    LT_CITY_COORDS,
    LT_OSM_REGIONS,
    LT_POLYGON,
    LV_CITY_CANONICAL,
    LV_CITY_COORDS,
    LV_OSM_REGIONS,
    LV_POLYGON,
    MANUAL_BALTICS_EVENTS,
)

# Регистрируем Литву, Латвию и Эстонию в едином реестре при импорте модуля
register_country(
    "LT",
    {
        "name": "Lithuania",
        "bounds": (53.88, 56.46, 20.90, 26.85),
        "city_coords": LT_CITY_COORDS,
        "canonical_cities": LT_CITY_CANONICAL,
        "default_osm_title": "Turgus",
        "xmas_city_prefix": "Kalėdų mugės",
        "min_fallback": 10,
    },
    polygon=LT_POLYGON,
    osm_regions=LT_OSM_REGIONS,
)

register_country(
    "LV",
    {
        "name": "Latvia",
        "bounds": (55.65, 58.10, 20.90, 28.26),
        "city_coords": LV_CITY_COORDS,
        "canonical_cities": LV_CITY_CANONICAL,
        "default_osm_title": "Tirgus",
        "xmas_city_prefix": "Ziemassvētku tirdziņi",
        "min_fallback": 10,
    },
    polygon=LV_POLYGON,
    osm_regions=LV_OSM_REGIONS,
)

register_country(
    "EE",
    {
        "name": "Estonia",
        "bounds": (57.50, 59.75, 21.70, 28.22),
        "city_coords": EE_CITY_COORDS,
        "canonical_cities": EE_CITY_CANONICAL,
        "default_osm_title": "Turg",
        "xmas_city_prefix": "Jõuluturud",
        "min_fallback": 10,
    },
    polygon=EE_POLYGON,
    osm_regions=EE_OSM_REGIONS,
)


def _collect_country(target_cc: str, today: date, max_date: date, source_stats: dict) -> list[dict]:
    raw_items: list[dict] = []
    holidays = BALTICS_HOLIDAYS.get(target_cc, set())

    # 1. Сезонные рождественские ярмарки 2026/2027
    for m_cc, m_city, m_title, m_venue, m_cat, m_indoor, m_time, m_start, m_end, m_src, m_url in MANUAL_BALTICS_EVENTS:
        if m_cc != target_cc:
            continue
        try:
            m_start_d = date.fromisoformat(m_start)
            m_end_d = date.fromisoformat(m_end)
        except (ValueError, TypeError) as exc:
            print(f"[warn] MANUAL_BALTICS_EVENTS: некорректная дата для '{m_title}' ({m_start}..{m_end}): {exc}")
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

    # 2. Регулярные еженедельные рынки, барахолки и ярмарки (на 28 дней вперёд, без госпраздников)
    for w_cc, w_city, w_title, w_venue, w_cat, w_dow, w_time, w_indoor, w_src, w_url in BALTICS_WEEKLY_EVENTS:
        if w_cc != target_cc or not (0 <= w_dow <= 6):
            continue
        for offset in range(28):
            d_cand = today + timedelta(days=offset)
            if d_cand.weekday() == w_dow and d_cand <= max_date:
                if d_cand.isoformat() in holidays:
                    continue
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

    source_stats[f"{target_cc.lower()}_curated"] = {
        "ok_urls": 1,
        "total_urls": 1,
        "raw_found": len(raw_items),
    }
    return raw_items


def collect_lt(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает мероприятия Литвы (LT)."""
    return _collect_country("LT", today, max_date, source_stats)


def collect_lv(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает мероприятия Латвии (LV)."""
    return _collect_country("LV", today, max_date, source_stats)


def collect_ee(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает мероприятия Эстонии (EE)."""
    return _collect_country("EE", today, max_date, source_stats)

