"""Автотесты для проверки справочников, полигонов, границ, дат и праздников стран MarktRadar.

Запуск из корня репозитория:
    python tests/test_countries.py
"""

import os
import sys
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from scrapers.core import COUNTRY_CONFIG, _COUNTRY_POLYGONS, _point_in_poly
from scrapers.countries import get_collectors


def _check_all_countries() -> None:
    collectors = get_collectors()
    assert len(collectors) >= 22, f"Ожидалось >= 22 стран, найдено: {len(collectors)}"

    # 1. Все города из справочников стран с полигонами должны лежать в своём полигоне
    #    (для ES/PT/IT острова проверяются отдельными прямоугольниками, поэтому тестируем материк)
    island_exceptions = {
        "IT": lambda lat, lng: (36.55 <= lat <= 38.35 and 12.35 <= lng <= 15.70)
        or (38.85 <= lat <= 41.32 and 8.10 <= lng <= 9.85),
        "ES": lambda lat, lng: (27.50 <= lat <= 29.50 and -18.30 <= lng <= -13.25)
        or (38.55 <= lat <= 40.20 and 1.05 <= lng <= 4.45),
        "PT": lambda lat, lng: (32.30 <= lat <= 33.20 and -17.40 <= lng <= -16.20)
        or (36.80 <= lat <= 39.85 and -31.50 <= lng <= -24.80),
    }

    for cc in ("SI", "HR", "HU", "RS", "BA", "ME", "RO", "BG", "MD", "IT"):
        poly = _COUNTRY_POLYGONS[cc]
        coords = COUNTRY_CONFIG[cc]["city_coords"]
        isl_fn = island_exceptions.get(cc, lambda lat, lng: False)
        outside = [
            (city, pt)
            for city, pt in coords.items()
            if not _point_in_poly(pt[0], pt[1], poly) and not isl_fn(pt[0], pt[1])
        ]
        assert not outside, f"[{cc}] Города вне своего полигона: {outside}"

    # 2. Критические приграничные города не должны утекать в соседние полигоны
    border_expectations = [
        ("Trieste", 45.6495, 13.7768, "IT", ("SI", "HR", "HU")),
        ("Muggia", 45.6033, 13.7676, "IT", ("SI", "HR", "HU")),
        ("Gorizia", 45.9409, 13.6217, "IT", ("SI", "HR", "HU")),
        ("Izola", 45.5369, 13.6619, "SI", ("HR", "HU")),
        ("Piran", 45.5283, 13.5683, "SI", ("HR", "HU")),
        ("Portorož", 45.5143, 13.5921, "SI", ("HR", "HU")),
        ("Savudrija", 45.4950, 13.5050, None, ("SI", "HU")),
        ("Umag", 45.4314, 13.5239, "HR", ("SI", "HU")),
        ("Zagreb", 45.8150, 15.9819, "HR", ("SI", "HU")),
        ("Ljubljana", 46.0569, 14.5058, "SI", ("HR", "HU")),
        ("Komárom", 47.7432, 18.1191, "HU", ("SI", "HR")),
        ("Komárno", 47.7636, 18.1226, "SK", ("HU",)),
        ("Bratislava", 48.1486, 17.1077, "SK", ("HU",)),
        ("Esztergom", 47.7928, 18.7415, "HU", ("SK",)),
        ("Sopron", 47.6817, 16.5845, "HU", ("AT",)),
        ("Eisenstadt", 47.8450, 16.5336, "AT", ("HU",)),
        ("Osijek", 45.5550, 18.6955, "HR", ("HU",)),
        ("Subotica", 46.1005, 19.6651, "RS", ("HU", "HR", "BA")),
        ("Beograd", 44.8125, 20.4612, "RS", ("BA", "HR", "HU", "ME")),
        ("Sarajevo", 43.8563, 18.4131, "BA", ("RS", "HR", "ME")),
        ("Neum", 42.9233, 17.6156, "BA", ("HR", "ME")),
        ("Orašje", 45.0337, 18.6933, "BA", ("HR", "RS")),
        ("Dubrovnik", 42.6507, 18.0944, "HR", ("BA", "ME")),
        ("Podgorica", 42.4304, 19.2594, "ME", ("BA", "RS", "HR")),
        ("Herceg Novi", 42.4531, 18.5375, "ME", ("HR", "BA")),
        ("Oradea", 47.0465, 21.9189, "RO", ("HU", "RS")),
        ("Timișoara", 45.7489, 21.2087, "RO", ("HU", "RS")),
        ("Drobeta-Turnu Severin", 44.6369, 22.6597, "RO", ("RS", "BG")),
        ("Iași", 47.1585, 27.6014, "RO", ("MD",)),
        ("Galați", 45.4353, 28.0080, "RO", ("MD",)),
        ("Ungheni", 47.2044, 27.7958, "MD", ("RO",)),
        ("Cahul", 45.9042, 28.1993, "MD", ("RO",)),
        ("Giurgiulești", 45.4810, 28.1980, "MD", ("RO",)),
        ("Chișinău", 47.0105, 28.8638, "MD", ("RO",)),
        ("Giurgiu", 43.9037, 25.9699, "RO", ("BG",)),
        ("Ruse", 43.8356, 25.9657, "BG", ("RO",)),
        ("Vidin", 43.9962, 22.8679, "BG", ("RO", "RS")),
        ("Calafat", 43.9912, 22.9333, "RO", ("BG", "RS")),
        ("Silistra", 44.1147, 27.2672, "BG", ("RO",)),
        ("Sofia", 42.6977, 23.3219, "BG", ("RS", "RO")),
    ]
    for name, lat, lng, expected_in, expected_out in border_expectations:
        if expected_in and expected_in in _COUNTRY_POLYGONS:
            assert _point_in_poly(lat, lng, _COUNTRY_POLYGONS[expected_in]), (
                f"{name} должен попадать в {expected_in}_POLYGON"
            )
        for bad_cc in expected_out:
            if bad_cc in _COUNTRY_POLYGONS:
                assert not _point_in_poly(lat, lng, _COUNTRY_POLYGONS[bad_cc]), (
                    f"{name} НЕ должен попадать в {bad_cc}_POLYGON"
                )

    # 3. Проверка сборщиков SI, HR, HU: праздники пропускаются, города валидны, дублей нет
    ref_today = date(2026, 12, 22)
    ref_max = ref_today + timedelta(days=90)
    expected_skipped_holidays = {
        "SI": {"2026-12-26", "2027-01-01", "2027-01-02"},
        "HR": {"2026-12-26", "2027-01-01", "2027-01-06"},
        "HU": {"2026-12-25", "2026-12-26", "2027-01-01"},
        "RS": {"2027-01-01", "2027-01-02", "2027-01-07"},
        "BA": {"2027-01-01", "2027-01-02", "2027-01-07"},
        "ME": {"2027-01-01", "2027-01-02", "2027-01-07"},
        "RO": {"2026-12-25", "2026-12-26", "2027-01-01", "2027-01-02"},
        "BG": {"2026-12-24", "2026-12-25", "2026-12-26", "2027-01-01"},
        "MD": {"2026-12-25", "2027-01-01", "2027-01-07", "2027-01-08"},
    }
    for cc in ("SI", "HR", "HU", "RS", "BA", "ME", "RO", "BG", "MD"):
        stats = {}
        items = collectors[cc](ref_today, ref_max, stats)
        assert len(items) >= 20, f"[{cc}] Слишком мало событий: {len(items)}"
        known_cities = COUNTRY_CONFIG[cc]["city_coords"]
        seen_keys = set()
        for it in items:
            assert it["country"] == cc
            assert it["city"].lower() in known_cities, f"[{cc}] Город '{it['city']}' отсутствует в city_coords"
            assert it["end_date"] >= it["date"], f"[{cc}] end_date < date для '{it['title']}'"
            if it["category"] != "christmas":
                assert it["date"].isoformat() not in expected_skipped_holidays[cc], (
                    f"[{cc}] Праздничная дата {it['date']} не пропущена для '{it['title']}'"
                )
            k = (it["city"].lower(), it["title"].lower(), it["date"].isoformat())
            assert k not in seen_keys, f"[{cc}] Дубль события: {k}"
            seen_keys.add(k)

    print(f"OK: проверено {len(collectors)} стран, полигоны, приграничные точки, города и праздники SI/HR/HU!")


if __name__ == "__main__":
    _check_all_countries()
