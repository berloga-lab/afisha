"""Сборщики мероприятий для Дании (DK), Швеции (SE), Норвегии (NO), Финляндии (FI) и Исландии (IS)."""

from datetime import date, timedelta

from scrapers.core import register_country
from scrapers.countries.nordics_data import (
    DK_CITY_CANONICAL,
    DK_CITY_COORDS,
    DK_OSM_REGIONS,
    DK_POLYGON,
    FI_CITY_CANONICAL,
    FI_CITY_COORDS,
    FI_OSM_REGIONS,
    FI_POLYGON,
    IS_CITY_CANONICAL,
    IS_CITY_COORDS,
    IS_OSM_REGIONS,
    IS_POLYGON,
    MANUAL_NORDICS_EVENTS,
    NO_CITY_CANONICAL,
    NO_CITY_COORDS,
    NO_OSM_REGIONS,
    NO_POLYGON,
    NORDICS_HOLIDAYS,
    NORDICS_WEEKLY_EVENTS,
    SE_CITY_CANONICAL,
    SE_CITY_COORDS,
    SE_OSM_REGIONS,
    SE_POLYGON,
)

# Регистрируем Данию, Швецию, Норвегию, Финляндию и Исландию в едином реестре при импорте модуля
register_country(
    "DK",
    {
        "name": "Denmark",
        "bounds": (54.52, 57.82, 7.95, 15.25),
        "city_coords": DK_CITY_COORDS,
        "canonical_cities": DK_CITY_CANONICAL,
        "default_osm_title": "Torvemarked",
        "xmas_city_prefix": "Julemarkeder",
        "min_fallback": 10,
    },
    polygon=DK_POLYGON,
    osm_regions=DK_OSM_REGIONS,
)

register_country(
    "SE",
    {
        "name": "Sweden",
        "bounds": (55.30, 69.10, 10.95, 24.20),
        "city_coords": SE_CITY_COORDS,
        "canonical_cities": SE_CITY_CANONICAL,
        "default_osm_title": "Torghandel",
        "xmas_city_prefix": "Julmarknader",
        "min_fallback": 10,
    },
    polygon=SE_POLYGON,
    osm_regions=SE_OSM_REGIONS,
)

register_country(
    "NO",
    {
        "name": "Norway",
        "bounds": (57.90, 71.25, 4.45, 31.30),
        "city_coords": NO_CITY_COORDS,
        "canonical_cities": NO_CITY_CANONICAL,
        "default_osm_title": "Torgmarked",
        "xmas_city_prefix": "Julemarkeder",
        "min_fallback": 8,
    },
    polygon=NO_POLYGON,
    osm_regions=NO_OSM_REGIONS,
)

register_country(
    "FI",
    {
        "name": "Finland",
        "bounds": (59.75, 70.15, 19.15, 31.50),
        "city_coords": FI_CITY_COORDS,
        "canonical_cities": FI_CITY_CANONICAL,
        "default_osm_title": "Kauppatori",
        "xmas_city_prefix": "Joulutorit",
        "min_fallback": 8,
    },
    polygon=FI_POLYGON,
    osm_regions=FI_OSM_REGIONS,
)

register_country(
    "IS",
    {
        "name": "Iceland",
        "bounds": (63.30, 66.60, -24.60, -13.30),
        "city_coords": IS_CITY_COORDS,
        "canonical_cities": IS_CITY_CANONICAL,
        "default_osm_title": "Markaður",
        "xmas_city_prefix": "Jólamarkaðir",
        "min_fallback": 5,
    },
    polygon=IS_POLYGON,
    osm_regions=IS_OSM_REGIONS,
)


def _collect_country(target_cc: str, today: date, max_date: date, source_stats: dict) -> list[dict]:
    raw_items: list[dict] = []
    holidays = NORDICS_HOLIDAYS.get(target_cc, set())

    # 1. Проверенные сезонные рождественские ярмарки 2026/2027
    for m_cc, m_city, m_title, m_venue, m_cat, m_indoor, m_time, m_start, m_end, m_src, m_url in MANUAL_NORDICS_EVENTS:
        if m_cc != target_cc:
            continue
        try:
            m_start_d = date.fromisoformat(m_start)
            m_end_d = date.fromisoformat(m_end)
        except (ValueError, TypeError) as exc:
            print(f"[warn] MANUAL_NORDICS_EVENTS: некорректная дата для '{m_title}' ({m_start}..{m_end}): {exc}")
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

    # 2. Регулярные еженедельные барахолки (loppemarked / loppis / kirppis / Kolaportið),
    #    рыночные залы и фермерские рынки (на 28 дней вперёд, без госпраздников)
    for w_cc, w_city, w_title, w_venue, w_cat, w_dow, w_time, w_indoor, w_src, w_url in NORDICS_WEEKLY_EVENTS:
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


def collect_dk(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает мероприятия Дании (DK)."""
    return _collect_country("DK", today, max_date, source_stats)


def collect_se(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает мероприятия Швеции (SE)."""
    return _collect_country("SE", today, max_date, source_stats)


def collect_no(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает мероприятия Норвегии (NO)."""
    return _collect_country("NO", today, max_date, source_stats)


def collect_fi(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает мероприятия Финляндии (FI)."""
    return _collect_country("FI", today, max_date, source_stats)


def collect_is(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает мероприятия Исландии (IS)."""
    return _collect_country("IS", today, max_date, source_stats)
