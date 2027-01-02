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
    assert len(collectors) >= 38, f"Ожидалось >= 38 стран, найдено: {len(collectors)}"

    # 1. Все города из справочников стран с полигонами должны лежать в своём полигоне
    #    (для ES/PT/IT острова проверяются отдельными прямоугольниками, поэтому тестируем материк)
    island_exceptions = {
        "IT": lambda lat, lng: (36.55 <= lat <= 38.35 and 12.35 <= lng <= 15.70)
        or (38.85 <= lat <= 41.32 and 8.10 <= lng <= 9.85),
        "ES": lambda lat, lng: (27.50 <= lat <= 29.50 and -18.30 <= lng <= -13.25)
        or (38.55 <= lat <= 40.20 and 1.05 <= lng <= 4.45),
        "PT": lambda lat, lng: (32.30 <= lat <= 33.20 and -17.40 <= lng <= -16.20)
        or (36.80 <= lat <= 39.85 and -31.50 <= lng <= -24.80),
        "GR": lambda lat, lng: (38.95 <= lat <= 39.42 and 25.80 <= lng <= 26.62)
        or (38.12 <= lat <= 38.62 and 25.82 <= lng <= 26.22)
        or (37.60 <= lat <= 37.84 and 26.55 <= lng <= 27.08)
        or (36.65 <= lat <= 37.02 and 26.90 <= lng <= 27.36)
        or (35.85 <= lat <= 36.48 and 27.65 <= lng <= 28.28),
    }

    for cc in ("SI", "HR", "HU", "RS", "BA", "ME", "RO", "BG", "MD", "GR", "AL", "MK", "MT", "CY", "GB", "IE", "DK", "SE", "NO", "FI", "IS", "LT", "LV", "EE", "UA", "IT"):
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
        ("Sofia", 42.6977, 23.3219, "BG", ("RS", "RO", "MK", "GR")),
        ("Ulcinj", 41.9294, 19.2244, "ME", ("AL",)),
        ("Shkodër", 42.0683, 19.5126, "AL", ("ME", "RS")),
        ("Kukës", 42.0769, 20.4219, "AL", ("RS", "MK")),
        ("Tirana", 41.3275, 19.8187, "AL", ("ME", "MK", "GR")),
        ("Sarandë", 39.8756, 20.0053, "AL", ("GR",)),
        ("Pogradec", 40.9025, 20.6525, "AL", ("MK", "GR")),
        ("Tetovo", 42.0097, 20.9715, "MK", ("RS", "AL")),
        ("Skopje", 41.9981, 21.4254, "MK", ("RS", "BG", "AL")),
        ("Delčevo", 41.9672, 22.7694, "MK", ("BG",)),
        ("Ohrid", 41.1231, 20.8016, "MK", ("AL", "GR")),
        ("Bitola", 41.0297, 21.3292, "MK", ("GR", "AL")),
        ("Strumica", 41.4375, 22.6433, "MK", ("BG", "GR")),
        ("Petrich", 41.3981, 23.2069, "BG", ("MK", "GR")),
        ("Blagoevgrad", 42.0209, 23.0943, "BG", ("MK",)),
        ("Kyustendil", 42.2869, 22.6939, "BG", ("MK", "RS")),
        ("Corfu", 39.6243, 19.9217, "GR", ("AL",)),
        ("Florina", 40.7820, 21.4098, "GR", ("MK", "AL")),
        ("Thessaloniki", 40.6401, 22.9444, "GR", ("MK", "BG")),
        ("Athens", 37.9838, 23.7275, "GR", ("AL", "MK", "MT", "CY")),
        ("Heraklion", 35.3387, 25.1442, "GR", ("MT", "CY")),
        ("Orestiada", 41.5031, 26.5289, "GR", ("BG",)),
        ("Edirne (TR)", 41.6771, 26.5557, None, ("GR", "BG")),
        ("Izmir (TR)", 38.4237, 27.1428, None, ("GR",)),
        ("Bodrum (TR)", 37.0344, 27.4305, None, ("GR",)),
        ("Valletta", 35.8989, 14.5146, "MT", ("IT", "GR")),
        ("Nicosia", 35.1856, 33.3823, "CY", ("GR",)),
        ("Limassol", 34.6786, 33.0413, "CY", ("GR",)),
        ("London", 51.5074, -0.1278, "GB", ("IE", "FR")),
        ("Dover", 51.1279, 1.3134, "GB", ("FR",)),
        ("Plymouth", 50.3755, -4.1427, "GB", ("FR",)),
        ("Edinburgh", 55.9533, -3.1883, "GB", ("IE",)),
        ("Belfast", 54.5973, -5.9301, "GB", ("IE",)),
        ("Derry", 54.9966, -7.3086, "GB", ("IE",)),
        ("Newry", 54.1751, -6.3402, "GB", ("IE",)),
        ("Enniskillen", 54.3449, -7.6410, "GB", ("IE",)),
        ("Armagh", 54.3503, -6.6528, "GB", ("IE",)),
        ("Dublin", 53.3498, -6.2603, "IE", ("GB",)),
        ("Letterkenny", 54.9558, -7.7342, "IE", ("GB",)),
        ("Buncrana", 55.1333, -7.4547, "IE", ("GB",)),
        ("Dundalk", 54.0008, -6.4059, "IE", ("GB",)),
        ("Monaghan", 54.2492, -6.9683, "IE", ("GB",)),
        ("Cork", 51.8985, -8.4756, "IE", ("GB",)),
        ("Galway", 53.2707, -9.0568, "IE", ("GB",)),
        ("Calais (FR)", 50.9513, 1.8587, None, ("GB",)),
        ("Cherbourg (FR)", 49.6337, -1.6221, None, ("GB",)),
        ("København", 55.6761, 12.5683, "DK", ("SE", "NO")),
        ("Helsingør", 56.0361, 12.6136, "DK", ("SE",)),
        ("Padborg", 54.8256, 9.3600, "DK", ("SE",)),
        ("Tønder", 54.9333, 8.8667, "DK", ("SE",)),
        ("Sønderborg", 54.9090, 9.7922, "DK", ("SE",)),
        ("Rønne (Bornholm)", 55.1009, 14.7066, "DK", ("SE",)),
        ("Flensburg (DE)", 54.7937, 9.4469, None, ("DK",)),
        ("Westerland/Sylt (DE)", 54.9079, 8.3097, None, ("DK",)),
        ("Glücksburg (DE)", 54.8350, 9.5420, None, ("DK",)),
        ("Fehmarn (DE)", 54.4367, 11.1966, None, ("DK",)),
        ("Sassnitz/Rügen (DE)", 54.5162, 13.6410, None, ("DK", "SE")),
        ("Malmö", 55.6050, 13.0038, "SE", ("DK", "NO")),
        ("Helsingborg", 56.0465, 12.6945, "SE", ("DK",)),
        ("Stockholm", 59.3293, 18.0686, "SE", ("FI", "NO")),
        ("Strömstad", 58.9383, 11.1792, "SE", ("NO", "DK")),
        ("Kiruna", 67.8558, 20.2253, "SE", ("NO", "FI")),
        ("Haparanda", 65.8358, 24.1369, "SE", ("FI",)),
        ("Halden", 59.1248, 11.3875, "NO", ("SE",)),
        ("Oslo", 59.9139, 10.7522, "NO", ("SE", "DK")),
        ("Narvik", 68.4385, 17.4273, "NO", ("SE", "FI")),
        ("Kirkenes", 69.7271, 30.0458, "NO", ("FI",)),
        ("Murmansk (RU)", 68.9585, 33.0827, None, ("NO", "FI")),
        ("Tornio", 65.8481, 24.1466, "FI", ("SE",)),
        ("Mariehamn", 60.0973, 19.9348, "FI", ("SE",)),
        ("Helsinki", 60.1699, 24.9384, "FI", ("SE",)),
        ("Tallinn (EE)", 59.4370, 24.7536, None, ("FI",)),
        ("Vyborg (RU)", 60.7105, 28.7495, None, ("FI",)),
        ("Reykjavík", 64.1466, -21.9426, "IS", ("NO", "GB")),
        ("Akureyri", 65.6885, -18.1262, "IS", ("NO",)),
        ("Vilnius", 54.6872, 25.2797, "LT", ("LV", "EE")),
        ("Klaipėda", 55.7033, 21.1443, "LT", ("LV",)),
        ("Nida", 55.3086, 21.0067, "LT", ("LV",)),
        ("Druskininkai", 54.0157, 23.9870, "LT", ("LV",)),
        ("Biržai", 56.2000, 24.7561, "LT", ("LV",)),
        ("Mažeikiai", 56.3092, 22.3415, "LT", ("LV",)),
        ("Kaliningrad (RU)", 54.7104, 20.4522, None, ("LT", "LV")),
        ("Sovetsk (RU)", 55.0839, 21.8831, None, ("LT",)),
        ("Suwałki (PL)", 54.1115, 22.9308, None, ("LT",)),
        ("Hrodna (BY)", 53.6694, 23.8131, None, ("LT",)),
        ("Rīga", 56.9496, 24.1052, "LV", ("LT", "EE")),
        ("Daugavpils", 55.8747, 26.5362, "LV", ("LT", "EE")),
        ("Liepāja", 56.5047, 21.0108, "LV", ("LT",)),
        ("Valka", 57.7752, 26.0101, "LV", ("EE",)),
        ("Ainaži", 57.8635, 24.3585, "LV", ("EE",)),
        ("Valga", 57.7778, 26.0473, "EE", ("LV",)),
        ("Tallinn", 59.4370, 24.7536, "EE", ("FI", "LV")),
        ("Narva", 59.3797, 28.1791, "EE", ("FI", "LV")),
        ("Kuressaare", 58.2528, 22.4864, "EE", ("LV", "FI")),
        ("Ivangorod (RU)", 59.3750, 28.2200, None, ("EE",)),
        ("Pskov (RU)", 57.8193, 28.3318, None, ("EE", "LV")),
        ("Київ", 50.4501, 30.5234, "UA", ("PL", "MD", "RO")),
        ("Львів", 49.8397, 24.0297, "UA", ("PL", "SK", "HU")),
        ("Одеса", 46.4825, 30.7233, "UA", ("MD", "RO")),
        ("Ужгород", 48.6208, 22.2879, "UA", ("SK", "HU", "PL")),
        ("Чернівці", 48.2921, 25.9358, "UA", ("RO", "MD")),
        ("Ізмаїл", 45.3502, 28.8364, "UA", ("RO", "MD")),
        ("Харків", 49.9935, 36.2304, "UA", ("PL", "MD")),
        ("Ялта", 44.4952, 34.1663, "UA", ("RO", "MD")),
        ("Chișinău (MD vs UA)", 47.0105, 28.8638, "MD", ("UA", "RO")),
        ("Tiraspol (MD vs UA)", 46.8403, 29.6433, "MD", ("UA",)),
        ("Przemyśl (PL)", 49.7839, 22.7678, None, ("UA",)),
        ("Brest (BY)", 52.0976, 23.7341, None, ("UA",)),
        ("Belgorod (RU)", 50.5997, 36.5983, None, ("UA",)),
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
        "GR": {"2026-12-25", "2026-12-26", "2027-01-01", "2027-01-06"},
        "AL": {"2026-12-25", "2027-01-01", "2027-01-02"},
        "MK": {"2027-01-01", "2027-01-07"},
        "MT": {"2026-12-25", "2027-01-01"},
        "CY": {"2026-12-25", "2026-12-26", "2027-01-01", "2027-01-06"},
        "GB": {"2026-12-25", "2026-12-26", "2026-12-28", "2027-01-01"},
        "IE": {"2026-12-25", "2026-12-26", "2027-01-01"},
        "DK": {"2026-12-24", "2026-12-25", "2026-12-26", "2027-01-01"},
        "SE": {"2026-12-24", "2026-12-25", "2026-12-26", "2027-01-01", "2027-01-06"},
        "NO": {"2026-12-25", "2026-12-26", "2027-01-01"},
        "FI": {"2026-12-24", "2026-12-25", "2026-12-26", "2027-01-01", "2027-01-06"},
        "IS": {"2026-12-24", "2026-12-25", "2026-12-26", "2027-01-01"},
        "LT": {"2026-12-24", "2026-12-25", "2026-12-26", "2027-01-01"},
        "LV": {"2026-12-24", "2026-12-25", "2026-12-26", "2027-01-01"},
        "EE": {"2026-12-24", "2026-12-25", "2026-12-26", "2027-01-01"},
        "UA": {"2026-12-25", "2027-01-01"},
    }
    for cc in ("SI", "HR", "HU", "RS", "BA", "ME", "RO", "BG", "MD", "GR", "AL", "MK", "MT", "CY", "GB", "IE", "DK", "SE", "NO", "FI", "IS", "LT", "LV", "EE", "UA"):
        stats = {}
        items = collectors[cc](ref_today, ref_max, stats)
        assert len(items) >= 20, f"[{cc}] Слишком мало событий: {len(items)}"
        known_cities = COUNTRY_CONFIG[cc]["city_coords"]
        seen_keys = set()
        for it in items:
            assert it["country"] == cc
            if it.get("source") not in ("programturizmus.hu", "agroklub.com", "agroklub.rs", "agroklub.ba"):
                assert it["city"].lower() in known_cities, f"[{cc}] Город '{it['city']}' отсутствует в city_coords"
            assert it["end_date"] >= it["date"], f"[{cc}] end_date < date для '{it['title']}'"
            if it["category"] != "christmas":
                assert it["date"].isoformat() not in expected_skipped_holidays[cc], (
                    f"[{cc}] Праздничная дата {it['date']} не пропущена для '{it['title']}'"
                )
            k = (it["city"].lower(), it["title"].lower(), it["date"].isoformat())
            assert k not in seen_keys, f"[{cc}] Дубль события: {k}"
            seen_keys.add(k)

    print(f"OK: проверено {len(collectors)} стран, полигоны, приграничные точки, города и праздники всех регионов!")


if __name__ == "__main__":
    _check_all_countries()

