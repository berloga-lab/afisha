"""Реестр сборщиков по странам для MarktRadar."""

from scrapers.countries.at_ch import collect_at, collect_ch
from scrapers.countries.benelux import collect_be, collect_lu, collect_nl
from scrapers.countries.cz_sk import collect_cz, collect_sk
from scrapers.countries.de import collect_de
from scrapers.countries.fr import collect_fr


def get_collectors() -> dict:
    return {
        "DE": collect_de,
        "NL": collect_nl,
        "BE": collect_be,
        "LU": collect_lu,
        "CZ": collect_cz,
        "SK": collect_sk,
        "AT": collect_at,
        "CH": collect_ch,
        "FR": collect_fr,
    }
