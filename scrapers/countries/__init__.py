"""Реестр страновых сборщиков MarktRadar.
Чтобы подключить новую страну (например, PL, AT, FR или CH):
1. Создайте модуль scrapers/countries/<cc>.py с функцией collect_<cc> и вызовом register_country().
2. Зарегистрируйте её внутри get_collectors() ниже.
"""


def get_collectors() -> dict:
    from scrapers.countries.benelux import collect_be, collect_lu, collect_nl
    from scrapers.countries.cz_sk import collect_cz, collect_sk
    from scrapers.countries.de import collect_de

    return {
        "DE": collect_de,
        "NL": collect_nl,
        "BE": collect_be,
        "LU": collect_lu,
        "CZ": collect_cz,
        "SK": collect_sk,
    }
