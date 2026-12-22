"""Сборщик мероприятий для Украины (UA)."""

from datetime import date, timedelta

from scrapers.core import register_country
from scrapers.countries.ua_data import (
    MANUAL_UA_EVENTS,
    UA_CITY_CANONICAL,
    UA_CITY_COORDS,
    UA_HOLIDAYS,
    UA_OSM_REGIONS,
    UA_POLYGON,
    UA_WEEKLY_EVENTS,
)

# Регистрируем Украину в едином реестре при импорте модуля
register_country(
    "UA",
    {
        "name": "Ukraine",
        "bounds": (44.35, 52.40, 22.12, 40.25),
        "city_coords": UA_CITY_COORDS,
        "canonical_cities": UA_CITY_CANONICAL,
        "default_osm_title": "Ринок",
        "xmas_city_prefix": "Різдвяні ярмарки",
        "min_fallback": 15,
    },
    polygon=UA_POLYGON,
    osm_regions=UA_OSM_REGIONS,
)


def collect_ua(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает мероприятия Украины (UA)."""
    raw_items: list[dict] = []
    holidays = UA_HOLIDAYS.get("UA", set())

    # 1. Сезонные рождественские и зимние ярмарки 2026/2027
    for m_cc, m_city, m_title, m_venue, m_cat, m_indoor, m_time, m_start, m_end, m_src, m_url in MANUAL_UA_EVENTS:
        try:
            m_start_d = date.fromisoformat(m_start)
            m_end_d = date.fromisoformat(m_end)
        except (ValueError, TypeError) as exc:
            print(f"[warn] MANUAL_UA_EVENTS: некорректная дата для '{m_title}' ({m_start}..{m_end}): {exc}")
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

    # 2. Регулярные еженедельные рынки, барахолки и крафтовые маркеты (на 28 дней вперёд, без госпраздников)
    for w_cc, w_city, w_title, w_venue, w_cat, w_dow, w_time, w_indoor, w_src, w_url in UA_WEEKLY_EVENTS:
        if not (0 <= w_dow <= 6):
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

    source_stats["ua_curated"] = {
        "ok_urls": 1,
        "total_urls": 1,
        "raw_found": len(raw_items),
    }
    return raw_items

