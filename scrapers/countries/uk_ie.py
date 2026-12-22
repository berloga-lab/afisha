"""Сборщики мероприятий для Великобритании (GB) и Ирландии (IE)."""

from datetime import date, timedelta

from scrapers.core import register_country
from scrapers.countries.uk_ie_data import (
    GB_CITY_CANONICAL,
    GB_CITY_COORDS,
    GB_OSM_REGIONS,
    GB_POLYGON,
    IE_CITY_CANONICAL,
    IE_CITY_COORDS,
    IE_OSM_REGIONS,
    IE_POLYGON,
    MANUAL_UK_IE_EVENTS,
    UK_IE_HOLIDAYS,
    UK_IE_WEEKLY_EVENTS,
)

# Регистрируем Великобританию и Ирландию в едином реестре при импорте модуля
register_country(
    "GB",
    {
        "name": "United Kingdom",
        "bounds": (49.85, 60.90, -8.20, 1.85),
        "city_coords": GB_CITY_COORDS,
        "canonical_cities": GB_CITY_CANONICAL,
        "default_osm_title": "Local Market",
        "xmas_city_prefix": "Christmas Markets",
        "min_fallback": 15,
    },
    polygon=GB_POLYGON,
    osm_regions=GB_OSM_REGIONS,
)

register_country(
    "IE",
    {
        "name": "Ireland",
        "bounds": (51.35, 55.50, -10.70, -5.90),
        "city_coords": IE_CITY_COORDS,
        "canonical_cities": IE_CITY_CANONICAL,
        "default_osm_title": "Local Market",
        "xmas_city_prefix": "Christmas Markets",
        "min_fallback": 10,
    },
    polygon=IE_POLYGON,
    osm_regions=IE_OSM_REGIONS,
)


def _collect_country(target_cc: str, today: date, max_date: date, source_stats: dict) -> list[dict]:
    raw_items: list[dict] = []
    holidays = UK_IE_HOLIDAYS.get(target_cc, set())

    # 1. Проверенные сезонные ярмарки 2026/2027 и международные антикварные ярмарки (IACF)
    for m_cc, m_city, m_title, m_venue, m_cat, m_indoor, m_time, m_start, m_end, m_src, m_url in MANUAL_UK_IE_EVENTS:
        if m_cc != target_cc:
            continue
        try:
            m_start_d = date.fromisoformat(m_start)
            m_end_d = date.fromisoformat(m_end)
        except (ValueError, TypeError) as exc:
            print(f"[warn] MANUAL_UK_IE_EVENTS: некорректная дата для '{m_title}' ({m_start}..{m_end}): {exc}")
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

    # 2. Регулярные еженедельные барахолки, car boot sales, крафт- и фермерские рынки (на 28 дней вперёд, без госпраздников)
    for w_cc, w_city, w_title, w_venue, w_cat, w_dow, w_time, w_indoor, w_src, w_url in UK_IE_WEEKLY_EVENTS:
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


def collect_gb(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает мероприятия Великобритании (GB): рождественские, антикварные IACF, барахолки, car boot sales, крафт и рынки."""
    return _collect_country("GB", today, max_date, source_stats)


def collect_ie(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает мероприятия Ирландии (IE): рождественские, барахолки, car boot sales, крафт и фермерские рынки."""
    return _collect_country("IE", today, max_date, source_stats)
