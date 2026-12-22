"""Сборщики мероприятий для Греции (GR), Албании (AL), Северной Македонии (MK), Мальты (MT) и Кипра (CY)."""

from datetime import date, timedelta

from scrapers.core import register_country
from scrapers.countries.south_med_data import (
    AL_CITY_CANONICAL,
    AL_CITY_COORDS,
    AL_OSM_REGIONS,
    AL_PLZ2_COORDS,
    AL_POLYGON,
    CY_CITY_CANONICAL,
    CY_CITY_COORDS,
    CY_OSM_REGIONS,
    CY_PLZ2_COORDS,
    CY_POLYGON,
    GR_CITY_CANONICAL,
    GR_CITY_COORDS,
    GR_OSM_REGIONS,
    GR_PLZ2_COORDS,
    GR_POLYGON,
    MANUAL_SOUTH_MED_EVENTS,
    MK_CITY_CANONICAL,
    MK_CITY_COORDS,
    MK_OSM_REGIONS,
    MK_PLZ2_COORDS,
    MK_POLYGON,
    MT_CITY_CANONICAL,
    MT_CITY_COORDS,
    MT_OSM_REGIONS,
    MT_POLYGON,
    SOUTH_MED_HOLIDAYS,
    SOUTH_MED_WEEKLY_EVENTS,
)

# Регистрируем Грецию, Албанию, Северную Македонию, Мальту и Кипр в едином реестре при импорте модуля
register_country(
    "GR",
    {
        "name": "Greece",
        "bounds": (34.78, 41.75, 19.30, 28.30),
        "city_coords": GR_CITY_COORDS,
        "canonical_cities": GR_CITY_CANONICAL,
        "plz_coords": GR_PLZ2_COORDS,
        "default_osm_title": "Λαϊκή Αγορά",
        "xmas_city_prefix": "Χριστουγεννιάτικες αγορές",
        "min_fallback": 10,
    },
    polygon=GR_POLYGON,
    osm_regions=GR_OSM_REGIONS,
)

register_country(
    "AL",
    {
        "name": "Albania",
        "bounds": (39.60, 42.66, 19.25, 21.06),
        "city_coords": AL_CITY_COORDS,
        "canonical_cities": AL_CITY_CANONICAL,
        "plz_coords": AL_PLZ2_COORDS,
        "default_osm_title": "Tregu Agro-Ushqimor",
        "xmas_city_prefix": "Tregjet e Krishtlindjeve",
        "min_fallback": 5,
    },
    polygon=AL_POLYGON,
    osm_regions=AL_OSM_REGIONS,
)

register_country(
    "MK",
    {
        "name": "North Macedonia",
        "bounds": (40.85, 42.38, 20.45, 23.04),
        "city_coords": MK_CITY_COORDS,
        "canonical_cities": MK_CITY_CANONICAL,
        "plz_coords": MK_PLZ2_COORDS,
        "default_osm_title": "Градски пазар",
        "xmas_city_prefix": "Новогодишни базари",
        "min_fallback": 5,
    },
    polygon=MK_POLYGON,
    osm_regions=MK_OSM_REGIONS,
)

register_country(
    "MT",
    {
        "name": "Malta",
        "bounds": (35.78, 36.10, 14.16, 14.60),
        "city_coords": MT_CITY_COORDS,
        "canonical_cities": MT_CITY_CANONICAL,
        "default_osm_title": "Open-Air Market",
        "xmas_city_prefix": "Christmas Markets",
        "min_fallback": 5,
    },
    polygon=MT_POLYGON,
    osm_regions=MT_OSM_REGIONS,
)

register_country(
    "CY",
    {
        "name": "Cyprus",
        "bounds": (34.55, 35.72, 32.22, 34.62),
        "city_coords": CY_CITY_COORDS,
        "canonical_cities": CY_CITY_CANONICAL,
        "plz_coords": CY_PLZ2_COORDS,
        "default_osm_title": "Λαϊκή Αγορά",
        "xmas_city_prefix": "Χριστουγεννιάτικες αγορές",
        "min_fallback": 5,
    },
    polygon=CY_POLYGON,
    osm_regions=CY_OSM_REGIONS,
)


def _collect_country(target_cc: str, today: date, max_date: date, source_stats: dict) -> list[dict]:
    raw_items: list[dict] = []
    holidays = SOUTH_MED_HOLIDAYS.get(target_cc, set())

    # 1. Проверенные сезонные рождественские ярмарки 2026/2027
    for m_cc, m_city, m_title, m_venue, m_cat, m_indoor, m_time, m_start, m_end, m_src, m_url in MANUAL_SOUTH_MED_EVENTS:
        if m_cc != target_cc:
            continue
        try:
            m_start_d = date.fromisoformat(m_start)
            m_end_d = date.fromisoformat(m_end)
        except (ValueError, TypeError) as exc:
            print(f"[warn] MANUAL_SOUTH_MED_EVENTS: некорректная дата для '{m_title}' ({m_start}..{m_end}): {exc}")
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

    # 2. Регулярные еженедельные барахолки, крафт-базары и городские рынки (на 28 дней вперёд, без госпраздников)
    for w_cc, w_city, w_title, w_venue, w_cat, w_dow, w_time, w_indoor, w_src, w_url in SOUTH_MED_WEEKLY_EVENTS:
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


def collect_gr(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает сырые события для Греции (GR)."""
    return _collect_country("GR", today, max_date, source_stats)


def collect_al(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает сырые события для Албании (AL)."""
    return _collect_country("AL", today, max_date, source_stats)


def collect_mk(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает сырые события для Северной Македонии (MK)."""
    return _collect_country("MK", today, max_date, source_stats)


def collect_mt(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает сырые события для Мальты (MT)."""
    return _collect_country("MT", today, max_date, source_stats)


def collect_cy(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает сырые события для Кипра (CY)."""
    return _collect_country("CY", today, max_date, source_stats)
