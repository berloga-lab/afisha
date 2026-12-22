"""Сборщики мероприятий для Румынии (RO), Болгарии (BG) и Молдовы (MD)."""

from datetime import date, timedelta

from scrapers.core import register_country
from scrapers.countries.ro_bg_md_data import (
    BG_CITY_CANONICAL,
    BG_CITY_COORDS,
    BG_OSM_REGIONS,
    BG_PLZ2_COORDS,
    BG_POLYGON,
    MANUAL_RO_BG_MD_EVENTS,
    MD_CITY_CANONICAL,
    MD_CITY_COORDS,
    MD_OSM_REGIONS,
    MD_PLZ2_COORDS,
    MD_POLYGON,
    RO_BG_MD_HOLIDAYS,
    RO_BG_MD_WEEKLY_EVENTS,
    RO_CITY_CANONICAL,
    RO_CITY_COORDS,
    RO_OSM_REGIONS,
    RO_PLZ2_COORDS,
    RO_POLYGON,
)

# Регистрируем Румынию, Болгарию и Молдову в едином реестре при импорте модуля
register_country(
    "RO",
    {
        "name": "Romania",
        "bounds": (43.60, 48.28, 20.22, 29.75),
        "city_coords": RO_CITY_COORDS,
        "canonical_cities": RO_CITY_CANONICAL,
        "plz_coords": RO_PLZ2_COORDS,
        "default_osm_title": "Piața Agroalimentară",
        "xmas_city_prefix": "Târguri de Crăciun",
        "min_fallback": 10,
    },
    polygon=RO_POLYGON,
    osm_regions=RO_OSM_REGIONS,
)

register_country(
    "BG",
    {
        "name": "Bulgaria",
        "bounds": (41.20, 44.24, 22.33, 28.65),
        "city_coords": BG_CITY_COORDS,
        "canonical_cities": BG_CITY_CANONICAL,
        "plz_coords": BG_PLZ2_COORDS,
        "default_osm_title": "Кооперативен пазар",
        "xmas_city_prefix": "Коледни базари",
        "min_fallback": 8,
    },
    polygon=BG_POLYGON,
    osm_regions=BG_OSM_REGIONS,
)

register_country(
    "MD",
    {
        "name": "Moldova",
        "bounds": (45.45, 48.50, 26.60, 30.20),
        "city_coords": MD_CITY_COORDS,
        "canonical_cities": MD_CITY_CANONICAL,
        "plz_coords": MD_PLZ2_COORDS,
        "default_osm_title": "Piața Centrală",
        "xmas_city_prefix": "Târguri de Crăciun",
        "min_fallback": 5,
    },
    polygon=MD_POLYGON,
    osm_regions=MD_OSM_REGIONS,
)


def _collect_country(target_cc: str, today: date, max_date: date, source_stats: dict) -> list[dict]:
    raw_items: list[dict] = []
    holidays = RO_BG_MD_HOLIDAYS.get(target_cc, set())

    # 1. Проверенные сезонные рождественские ярмарки 2026/2027
    for m_cc, m_city, m_title, m_venue, m_cat, m_indoor, m_time, m_start, m_end, m_src, m_url in MANUAL_RO_BG_MD_EVENTS:
        if m_cc != target_cc:
            continue
        try:
            m_start_d = date.fromisoformat(m_start)
            m_end_d = date.fromisoformat(m_end)
        except (ValueError, TypeError) as exc:
            print(f"[warn] MANUAL_RO_BG_MD_EVENTS: некорректная дата для '{m_title}' ({m_start}..{m_end}): {exc}")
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
    for w_cc, w_city, w_title, w_venue, w_cat, w_dow, w_time, w_indoor, w_src, w_url in RO_BG_MD_WEEKLY_EVENTS:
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

    return raw_items


def collect_ro(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает сырые события для Румынии (RO)."""
    return _collect_country("RO", today, max_date, source_stats)


def collect_bg(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает сырые события для Болгарии (BG)."""
    return _collect_country("BG", today, max_date, source_stats)


def collect_md(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает сырые события для Молдовы (MD)."""
    return _collect_country("MD", today, max_date, source_stats)
