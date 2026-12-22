"""Реестр сборщиков мероприятий по странам.

Импорты модулей стран выполняются лениво внутри get_collectors(), чтобы избежать
циклического импорта, когда scrapers.core загружает справочники из scrapers.countries.*_data.
"""


def get_collectors() -> dict:
    """Возвращает словарь {код_страны: функция_сборщика}."""
    from scrapers.countries.at_ch import collect_at, collect_ch
    from scrapers.countries.balkans import collect_ba, collect_me, collect_rs
    from scrapers.countries.benelux import collect_be, collect_lu, collect_nl
    from scrapers.countries.cz_sk import collect_cz, collect_sk
    from scrapers.countries.de import collect_de
    from scrapers.countries.es_pt import collect_es, collect_pt
    from scrapers.countries.fr import collect_fr
    from scrapers.countries.hu import collect_hu
    from scrapers.countries.it import collect_it
    from scrapers.countries.pl import collect_pl
    from scrapers.countries.ro_bg_md import collect_bg, collect_md, collect_ro
    from scrapers.countries.si_hr import collect_hr, collect_si
    from scrapers.countries.south_med import collect_al, collect_cy, collect_gr, collect_mk, collect_mt
    from scrapers.countries.uk_ie import collect_gb, collect_ie
    from scrapers.countries.nordics import collect_dk, collect_fi, collect_is, collect_no, collect_se
    from scrapers.countries.baltics import collect_ee, collect_lt, collect_lv
    from scrapers.countries.ua import collect_ua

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
        "PL": collect_pl,
        "ES": collect_es,
        "PT": collect_pt,
        "IT": collect_it,
        "SI": collect_si,
        "HR": collect_hr,
        "HU": collect_hu,
        "RS": collect_rs,
        "BA": collect_ba,
        "ME": collect_me,
        "RO": collect_ro,
        "BG": collect_bg,
        "MD": collect_md,
        "GR": collect_gr,
        "AL": collect_al,
        "MK": collect_mk,
        "MT": collect_mt,
        "CY": collect_cy,
        "GB": collect_gb,
        "IE": collect_ie,
        "DK": collect_dk,
        "SE": collect_se,
        "NO": collect_no,
        "FI": collect_fi,
        "IS": collect_is,
        "LT": collect_lt,
        "LV": collect_lv,
        "EE": collect_ee,
        "UA": collect_ua,
    }

