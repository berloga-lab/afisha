"""Реестр страновых сборщиков MarktRadar.
Чтобы подключить новую страну (например, CZ или SK):
1. Создайте модуль scrapers/countries/cz_sk.py с функцией collect_cz / collect_sk и вызовом register_country().
2. Зарегистрируйте её внутри get_collectors() ниже.
"""


def get_collectors() -> dict:
    from scrapers.countries.benelux import collect_be, collect_lu, collect_nl
    from scrapers.countries.de import collect_de

    return {
        "DE": collect_de,
        "NL": collect_nl,
        "BE": collect_be,
        "LU": collect_lu,
    }
