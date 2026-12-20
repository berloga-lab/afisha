"""Реестр сборщиков мероприятий по странам."""


def get_collectors() -> dict:
    """Возвращает словарь {код_страны: функция_сбора} всех подключённых стран.

    Ленивый импорт внутри функции исключает циклический импорт:
    scrapers.core сначала импортирует scrapers.countries.de_data,
    и только после полной инициализации core вызывается get_collectors().
    """
    from scrapers.countries.at_ch import collect_at, collect_ch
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
        "AT": collect_at,
        "CH": collect_ch,
    }
