#!/usr/bin/env python3
"""Автоматическая приёмка базы MarktRadar (папка шардов data/ или events.json)
с точечным откатом битых стран, ведением истории stats_history.json
и отправкой сводок в Telegram (текущая, еженедельная, ежемесячная).

Примеры запуска в GitHub Actions после scraper.py:
    python check_events.py data /tmp/prev_data --rollback --notify --history stats_history.json
    python check_events.py --scraper-failed /tmp/scraper.log --notify

Переменные окружения для Telegram (GitHub Secrets):
    TELEGRAM_BOT_TOKEN — токен бота от @BotFather
    TELEGRAM_CHAT_ID   — ID чата/пользователя

Коды возврата:
    0 — база валидна (или битые 1–2 страны безопасно откатились на прошлую копию)
    1 — критическая ошибка (коммит в GitHub Actions нужно остановить)
"""

import argparse
import collections
import html
import json
import os
import re
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from urllib.parse import urlparse
try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None

COUNTRY_BOUNDS = {
    "DE": (47.20, 55.10, 5.80, 15.10),
    "NL": (50.70, 53.70, 3.20, 7.30),
    "BE": (49.45, 51.55, 2.50, 6.45),
    "LU": (49.42, 50.22, 5.70, 6.56),
    "CZ": (48.55, 51.06, 12.09, 18.86),
    "SK": (47.73, 49.62, 16.83, 22.57),
    "PL": (49.00, 54.85, 14.12, 24.15),
    "AT": (46.37, 49.02, 9.53, 17.16),
    "FR": (41.30, 51.10, -5.20, 9.60),
    "CH": (45.80, 47.82, 5.95, 10.50),
    "ES": (27.45, 43.85, -18.35, 4.50),
    "PT": (32.25, 42.20, -31.55, -6.10),
    "IT": (36.55, 47.12, 6.60, 18.58),
    "SI": (45.40, 46.90, 13.35, 16.65),
    "HR": (42.35, 46.58, 13.45, 19.48),
    "HU": (45.70, 48.62, 16.08, 22.95),
    "RS": (41.85, 46.20, 18.80, 23.02),
    "BA": (42.54, 45.29, 15.72, 19.65),
    "ME": (41.82, 43.57, 18.42, 20.37),
    "RO": (43.60, 48.28, 20.22, 29.75),
    "BG": (41.20, 44.24, 22.33, 28.65),
    "MD": (45.45, 48.50, 26.60, 30.20),
    "GR": (34.78, 41.75, 19.30, 28.30),
    "AL": (39.60, 42.66, 19.25, 21.06),
    "MK": (40.85, 42.38, 20.45, 23.04),
    "MT": (35.78, 36.10, 14.16, 14.60),
    "CY": (34.55, 35.72, 32.22, 34.62),
    "GB": (49.85, 60.90, -8.20, 1.85),
    "IE": (51.35, 55.50, -10.70, -5.90),
    "DK": (54.52, 57.82, 7.95, 15.25),
    "SE": (55.30, 69.10, 10.95, 24.20),
    "NO": (57.90, 71.25, 4.45, 31.30),
    "FI": (59.75, 70.15, 19.15, 31.50),
    "IS": (63.30, 66.60, -24.60, -13.30),
    "LT": (53.88, 56.46, 20.90, 26.85),
    "LV": (55.65, 58.10, 20.90, 28.26),
    "EE": (57.50, 59.75, 21.70, 28.22),
    "UA": (44.35, 52.40, 22.12, 40.25),
}

SHARED_URL_ALLOW_PREFIXES = (
    "www.braunsmaerkte.de/",
    "donevents.nl/",
    "www.vdl.lu/",
    "agenda.esch.lu/",
    "sitraka.lu/",
    "www.bruxelles.be/",
    "www.antwerpen.be/",
    "www.liege.be/",
    "www.tongeren.be/",
    "www.dudelange.lu/",
    "ettelbruck.lu/",
    "www.diekirch.lu/",
    "www.openstreetmap.org/",
    "www.drensteinfurt.de/",
    "www.das-andere-holland.de/",
    "www.iamsterdam.com/",
    "www.uitzinnig.nl/",
    "www.greven.net/",
    "www.duelmen.de/",
    "www.billerbeck.de/",
    "www.kerstmarkten.net/",
    "www.bb-evenementen.nl/",
    "voorjaarsmarkten.nl/",
    "muntenmarkt.nl/",
    "www.antikport.cz/",
    "www.zberatelom.sk/",
    "burzoblsak.sk/",
    "staratrznica.sk/",
    "www.hobbyvystaviste.cz/",
    "ceskotvori.cz/",
    "www.folklorfest.sk/",
    "www.blesitrhy.cz/",
    "www.antiktrhy.cz/",
    "www.farmarsketrziste.cz/",
    "www.trhyjirak.cz/",
    "www.brno.cz/",
    "www.prague.eu/",
    "www.brnenskevanoce.cz/",
    "www.kudyznudy.cz/",
    "www.visitbratislava.com/",
    "www.visitkosice.org/",
    "www.mapafarem.cz/",
    "stankar.cz/",
    "trhovka.sk/",
    "antikmedia.sk/",
    "www.citylife.sk/",
    "www.gopresov.sk/",
    "www.flohmarkt.at/",
    "flohmarkt.at/",
    "trovas.ch/",
    "thevintagemarketguide.com/",
    "pikitup.ch/",
    "www.fleafind.ch/",
    "fleafind.ch/",
    "veranstaltungen.niederoesterreich.at/",
    "www.wien.info/",
    "www.salzburg.info/",
    "www.innsbruck.info/",
    "www.graztourismus.at/",
    "www.austria.info/",
    "www.basel.com/",
    "www.baslerwienachtsdorf.ch/",
    "www.zuerich.com/",
    "www.bern.com/",
    "www.geneve.com/",
    "www.montreuxnoel.com/",
    "bo-noel.ch/",
    "www.myswitzerland.com/",
    "brocabrac.fr/",
    "vide-greniers.org/",
    "www.jds.fr/",
    "jds.fr/",
    "www.noel.alsace/",
    "www.strasbourg.eu/",
    "www.tourisme-colmar.com/",
    "www.tourisme-metz.com/",
    "www.destination-nancy.com/",
    "www.reims-tourisme.com/",
    "www.lilletourism.com/",
    "www.paris.fr/",
    "www.lyon-france.com/",
    "www.annecy-ville.fr/",
    "www.bordeaux-tourisme.com/",
    "www.toulouse-tourisme.com/",
    "www.marseille-tourisme.com/",
    "www.nicetourisme.com/",
    "www.levoyageanantes.fr/",
    "www.tourisme-rennes.com/",
    "www.dijon.fr/",
    "www.rouen.fr/",
    "www.tours-tourisme.fr/",
    "www.montbeliard.fr/",
    "www.arras.fr/",
    "www.amiens-tourisme.com/",
    "www.mercadillosemanal.com/",
    "www.mercatiniantiquariato.it/",
    "www.trevisoeventi.com/",
    "www.turismoroma.it/",
    "www.feelflorence.it/",
    "www.yesmilano.it/",
    "www.bolognawelcome.com/",
    "www.riminiturismo.it/",
    "www.visitljubljana.com/",
    "www.visitmaribor.si/",
    "www.slovenia.info/",
    "manjjevec.si/",
    "www.agroklub.com/",
    "www.sajam-jakusevec.hr/",
    "www.trznice-zg.hr/",
    "visitsplit.com/",
    "visitrijeka.hr/",
    "www.tzosijek.hr/",
    "tzdubrovnik.hr/",
    "www.programturizmus.hu/",
    "ecseri.hu/",
    "bakancsospiac.hu/",
    "visitdebrecen.com/",
    "visitpecs.hu/",
    "hellogyor.hu/",
    "hellomiskolc.hu/",
    "visiteger.com/",
    "zalaegerszeg.hu/",
    "www.agroklub.rs/",
    "www.agroklub.ba/",
    "www.bgpijace.rs/",
    "www.nstrznica.co.rs/",
    "www.subotickapijaca.rs/",
    "www.trznicanis.rs/",
    "trznice.ba/",
    "pijacepg.me/",
    "bar.travel/",
    "ulcinj.travel/",
    "visitcluj.ro/",
    "visit-timisoara.com/",
    "www.visitoradea.com/",
    "www.visitsofia.bg/",
    "www.visitplovdiv.com/",
    "visit.varna.bg/",
    "www.gotoburgas.com/",
    "www.chisinau.md/",
    "balti.md/",
    "www.thisisathens.org/",
    "thessaloniki.travel/",
    "www.heraklion.gr/",
    "www.visit-tirana.com/",
    "skopje.gov.mk/",
    "www.visitmalta.com/",
    "www.visitgozo.com/",
    "www.visitcyprus.com/",
    "www.visitlimassol.com/",
    "larnakaregion.com/",
    "www.visitpafos.org.cy/",
    "carbootdirectory.co.uk/",
    "collectireland.com/",
    "oldspitalfieldsmarket.com/",
    "www.iacf.co.uk/",
    "www.lfm.org.uk/",
    "visitbelfast.com/",
    "www.visitdublin.com/",
    "www.themakersmarket.co.uk/",
    "markedskalenderen.dk/",
    "www.visitcopenhagen.com/",
    "www.visitaarhus.com/",
    "loppis.se/",
    "bondensegen.com/",
    "www.visitstockholm.com/",
    "kvibergsmarknad.se/",
    "bondensmarked.no/",
    "www.visitoslo.com/",
    "www.myhelsinki.fi/",
    "visitreykjavik.is/",
    "kolaportid.is/",
    "visitmalmo.se/",
    "www.goteborg.com/",
    "www.govilnius.lt/",
    "visit.kaunas.lt/",
    "www.urmas.net/",
    "klaipedatravel.lt/",
    "www.liveriga.com/",
    "www.rct.lv/",
    "agenskalnatirgus.lv/",
    "www.kalnciemaiela.lv/",
    "www.visittallinn.ee/",
    "astri.ee/",
    "visittartu.com/",
    "kyivcity.gov.ua/",
    "lviv.travel/",
    "omr.gov.ua/",
    "vsisvoi.ua/",
    "vdng.ua/",
)

BARE_AGGREGATOR_HOSTS = {
    "meine-flohmarkt-termine.de",
    "krencky24.de",
    "marktcom.de",
    "christkindlmaerkte.com",
    "rommelmarkten.nl",
    "vlooienmarktenkalender.nl",
    "rommelmarkten.be",
    "quefaire.be",
    "rodi.nl",
    "vide-greniers.org",
    "brocabrac.fr",
}

SEASONAL_XMAS_SOURCES = {
    "christkindlmaerkte.com",
    "kerstmarkten.net",
    "kerststadvalkenburg.nl",
    "regiofreizeit.de",
    "datteln-erleben.de",
    "nrw-tourismus.de",
}

SEASONAL_CALENDAR_SOURCES = {
    "donevents.nl",
    "najaarsmarkten.nl",
    "voorjaarsmarkten.nl",
}

CATEGORY_LABELS_RU = {
    "flohmarkt": "Барахолки",
    "christmas": "Рождественские",
    "farmers": "Фермерские",
    "craft": "Ремесленные",
    "kids": "Детские",
    "fair": "Ярмарки",
    "antique": "Антиквариат",
    "festival": "Ярмарки/фестивали",
}

MONTH_NAMES_RU = {
    1: "Январь",
    2: "Февраль",
    3: "Март",
    4: "Апрель",
    5: "Май",
    6: "Июнь",
    7: "Июль",
    8: "Август",
    9: "Сентябрь",
    10: "Октябрь",
    11: "Ноябрь",
    12: "Декабрь",
}

MOJIBAKE_RE = re.compile(r"Ã[¤¶¼Ÿ©¨ª¡³º]|â€[œž™“”–—]|Â[©®°±²³´µ¶·¸¹º»¼½¾]|ï»¿|\ufffd")
FAKE_CITIES_RE = re.compile(
    r"^(?:vandaag(?:\s+gesloten.*)?|samedi|vendredi|dimanche|rommelmarkten|pina's|"
    r"adresse|distance|newsletter|facebook|belgique|province|privacy|bergisch|schwäbisch|bad|st\.?)$",
    re.I,
)
JUNK_TITLES_RE = re.compile(
    r"^(?:bekijk\s+details|privacy|facebook|distance|plus\s+de\s+filtres|la\s+newsletter\b.*|"
    r"\[email\s+protected\]|tous\s+les\s+(?:lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche)s?|"
    r"nach\s+weihnachten\s+geöffnet\b.*|annuler|annul[eé]e?|abgesagt|geannuleerd|cancelled|entfällt)$",
    re.I,
)
CANCELLED_WORD_RE = re.compile(
    r"\b(?:annul[eé]r?|abgesagt|fällt\s+aus|geannuleerd|afgelast|entfällt)\b",
    re.I,
)
TRUNCATED_TITLE_RE = re.compile(
    r"(?:\.{2,}|…|\s+(?:und|oder|mit|neben|nähe|Nähe|seit|am|in|im|an|auf|für|von|dem|den|à|ne)|\s+[Ss]traße\s+des)$",
)


def send_telegram(text: str) -> bool:
    """Отправляет HTML-сообщение в Telegram без сторонних библиотек."""
    token = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
    if not token or not chat_id:
        print("[telegram] TELEGRAM_BOT_TOKEN или TELEGRAM_CHAT_ID не заданы — отправка пропущена.")
        return False

    if len(text) > 3950:
        text = text[:3900] + "\n…<i>(обрезано, подробности в логах GitHub Actions)</i>"

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = urllib.parse.urlencode(
        {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": "true",
        }
    ).encode("utf-8")

    req = urllib.request.Request(url, data=payload, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            if resp.status == 200:
                print("[telegram] Уведомление отправлено.")
                return True
            print(f"[telegram] Неожиданный статус HTTP {resp.status}")
            return False
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        print(f"[telegram] Ошибка отправки: {exc}")
        return False


def gh_run_url() -> str:
    server = os.environ.get("GITHUB_SERVER_URL")
    repo = os.environ.get("GITHUB_REPOSITORY")
    run_id = os.environ.get("GITHUB_RUN_ID")
    if server and repo and run_id:
        return f"{server}/{repo}/actions/runs/{run_id}"
    return ""


def resolve_shard_path(base_dir: str, meta_file: str, cc: str) -> str:
    """Находит путь к файлу шарда как в рабочей папке data/, так и в бэкапе /tmp/prev_data."""
    candidates = [
        os.path.join(base_dir, f"{cc.lower()}.json"),
        os.path.join(base_dir, os.path.basename(meta_file)) if meta_file else "",
        meta_file or "",
    ]
    for p in candidates:
        if p and os.path.exists(p):
            return p
    return candidates[0]


def load_dataset(
    path_or_dir: str,
    structural_errors: list[str] | None = None,
) -> tuple[dict, dict[str, list[dict]], dict[str, dict]]:
    """Загружает manifest/данные и раскладывает события по кодам стран."""
    errs = structural_errors if structural_errors is not None else []
    if os.path.isdir(path_or_dir):
        manifest_path = os.path.join(path_or_dir, "manifest.json")
        if not os.path.exists(manifest_path):
            errs.append(f"не найден {manifest_path}")
            return {}, {}, {}
        try:
            with open(manifest_path, encoding="utf-8") as f:
                manifest = json.load(f)
        except Exception as exc:
            errs.append(f"битый JSON {manifest_path}: {exc}")
            return {}, {}, {}
        countries = manifest.get("countries") or {}
        if not countries:
            errs.append("в manifest.json пустой список countries")
            return manifest, {}, {}

        by_cc: dict[str, list[dict]] = {}
        payloads: dict[str, dict] = {}
        total_loaded = 0
        for cc, meta in countries.items():
            cc_up = cc.upper()
            shard_path = resolve_shard_path(path_or_dir, meta.get("file", ""), cc_up)
            if not os.path.exists(shard_path):
                errs.append(f"отсутствует файл шарда для {cc_up}: {shard_path!r}")
                by_cc[cc_up] = []
                continue
            try:
                with open(shard_path, encoding="utf-8") as sf:
                    sdata = json.load(sf)
            except Exception as exc:
                errs.append(f"битый JSON шарда {cc_up}: {exc}")
                by_cc[cc_up] = []
                continue
            sevs = sdata.get("events", [])
            if len(sevs) != meta.get("count"):
                errs.append(f"шард {cc_up}: в manifest count={meta.get('count')}, а в файле {len(sevs)}")
            wrong_cc = [e for e in sevs if (e.get("country") or "DE").upper() != cc_up]
            if wrong_cc:
                errs.append(f"шард {cc_up}: найдены чужие страны ({len(wrong_cc)} шт.)")
            by_cc[cc_up] = sevs
            payloads[cc_up] = sdata
            total_loaded += len(sevs)

        if manifest.get("total") != total_loaded:
            errs.append(f"manifest total={manifest.get('total')} не совпадает с суммой шардов {total_loaded}")
        return manifest, by_cc, payloads

    with open(path_or_dir, encoding="utf-8") as f:
        data = json.load(f)
    by_cc = collections.defaultdict(list)
    for e in data.get("events", []):
        by_cc[(e.get("country") or "DE").upper()].append(e)
    return data, dict(by_cc), {}


def check_country_shard(
    cc: str,
    evs: list[dict],
    prev_evs: list[dict] | None,
    today_iso: str,
) -> tuple[list[str], list[str]]:
    """Проверяет отдельный шард страны. Возвращает (critical_reasons, warnings)."""
    crit: list[str] = []
    warns: list[str] = []

    n = len(evs)
    is_post_xmas = False
    try:
        _td = date.fromisoformat(today_iso)
        is_post_xmas = (_td.month == 12 and _td.day >= 23) or (_td.month == 1 and _td.day <= 12)
    except ValueError:
        pass

    if prev_evs is not None:
        prev_total = len(prev_evs)
        prev_active = sum(
            1 for e in prev_evs if (e.get("endDate") or e.get("date") or "") >= today_iso
        )
        prev_non_xmas = sum(
            1 for e in prev_evs
            if (e.get("endDate") or e.get("date") or "") >= today_iso and e.get("category") != "christmas"
        )
        cur_non_xmas = sum(1 for e in evs if e.get("category") != "christmas")

        if prev_active >= 5 and n == 0:
            crit.append(f"0 событий (актуальных было {prev_active}, всего {prev_total})")
        elif is_post_xmas and prev_active >= 30:
            # В период массового закрытия рождественских ярмарок (23 дек – 12 янв) проверяем просадку
            # по базовым (не-рождественским) событиям, а по общей базе даём сезонный допуск.
            if prev_non_xmas >= 25 and cur_non_xmas < 0.65 * prev_non_xmas:
                drop_nx = (1 - cur_non_xmas / prev_non_xmas) * 100
                crit.append(f"резкое падение (без рождеств.): {prev_non_xmas} -> {cur_non_xmas} (-{drop_nx:.0f}%)")
            elif n < 0.40 * prev_active:
                drop_pct = (1 - n / prev_active) * 100
                crit.append(f"резкое падение: {prev_active} акт. -> {n} (-{drop_pct:.0f}%)")
            elif n < 0.65 * prev_active:
                drop_pct = (1 - n / prev_active) * 100
                warns.append(f"{cc}: сезонный спад после Рождества: {prev_active} акт. -> {n} (-{drop_pct:.0f}%)")
        elif prev_active >= 30 and n < 0.65 * prev_active:
            drop_pct = (1 - n / prev_active) * 100
            crit.append(f"резкое падение: {prev_active} акт. -> {n} (-{drop_pct:.0f}%)")
        elif prev_total >= 40 and n > 2.5 * prev_total:
            keys = [
                (
                    (e.get("title") or "").strip().lower(),
                    (e.get("city") or "").strip().lower(),
                    e.get("date") or "",
                )
                for e in evs
            ]
            dup_ratio = 1 - (len(set(keys)) / max(1, len(keys)))
            if dup_ratio > 0.15:
                crit.append(
                    f"аномальный рост {prev_total} -> {n} (x{n / prev_total:.1f}) с дублями {dup_ratio:.0%}"
                )
            else:
                warns.append(
                    f"{cc}: сильный рост {prev_total} -> {n} (x{n / prev_total:.1f}; проверь, если не добавлял источники)"
                )

    if not evs:
        return crit, warns

    dump_str = json.dumps(evs, ensure_ascii=False)
    if MOJIBAKE_RE.search(dump_str):
        crit.append("артефакты кодировки (mojibake)")

    ids = collections.Counter(e.get("id") for e in evs)
    if any(not k or v > 1 for k, v in ids.items()):
        crit.append("дубли или пустые id")

    bounds = COUNTRY_BOUNDS.get(cc)
    bad_geo = 0
    for e in evs:
        lat, lng = e.get("lat"), e.get("lng")
        if not lat or not lng:
            bad_geo += 1
        elif bounds:
            lat_min, lat_max, lng_min, lng_max = bounds
            if not (lat_min <= lat <= lat_max and lng_min <= lng <= lng_max):
                bad_geo += 1
    if bad_geo:
        crit.append(f"координаты вне границ {cc}: {bad_geo} шт.")

    if any(e.get("endDate") and e.get("date") and e["endDate"] < e["date"] for e in evs):
        crit.append("endDate раньше date")

    if any(str(e.get("time", "")).startswith("с ") for e in evs):
        crit.append("русское «с» в поле time")

    dirty_cities = [
        e for e in evs
        if len(e.get("city", "")) > 38
        or ":" in e.get("city", "")
        or " OT " in e.get("city", "")
        or (e.get("city", "").isupper() and len(e.get("city", "")) > 2)
        or FAKE_CITIES_RE.match(e.get("city", "").strip())
        or re.search(r"\d{3,}|flohmarkt|trödel|schwarzm|veranstalt|eintritt|kostenlos", e.get("city", ""), re.I)
    ]
    if len(dirty_cities) > 5:
        crit.append(f"грязные названия городов: {len(dirty_cities)} (напр. {dirty_cities[0]['city']!r})")
    elif dirty_cities:
        warns.append(f"{cc}: единичные грязные города ({len(dirty_cities)}, напр. {dirty_cities[0]['city']!r})")

    junk_titles = [e for e in evs if JUNK_TITLES_RE.match((e.get("title") or "").strip())]
    if len(junk_titles) > 10:
        crit.append(f"мусорные заголовки: {len(junk_titles)} (напр. {junk_titles[0]['title']!r})")
    elif junk_titles:
        warns.append(f"{cc}: мусорные заголовки ({len(junk_titles)}, напр. {junk_titles[0]['title']!r})")

    for e in evs:
        u = e.get("u") or ""
        if u and not re.match(r"^[\w.-]+\.[a-z]{2,}", u):
            crit.append(f"некорректная ссылка в поле u: {u!r}")
            break

    return crit, warns


def rebuild_manifest_and_legacy(
    data_dir: str,
    manifest: dict,
    by_cc: dict[str, list[dict]],
    prev_manifest: dict,
    legacy_path: str = "events.json",
) -> None:
    """Пересобирает data/manifest.json и events.json после точечного отката шардов."""
    prev_countries = (prev_manifest.get("countries") or {}) if isinstance(prev_manifest, dict) else {}
    cur_countries = manifest.get("countries") or {}

    new_countries_meta: dict[str, dict] = {}
    all_events: list[dict] = []

    for cc in sorted(by_cc.keys()):
        evs = by_cc[cc]
        rel_path = os.path.join(data_dir, f"{cc.lower()}.json")
        if not os.path.exists(rel_path):
            continue
        base_meta = cur_countries.get(cc) or prev_countries.get(cc) or {}
        bounds = base_meta.get("bounds") or list(COUNTRY_BOUNDS.get(cc, (47.0, 55.0, 5.0, 15.0)))
        new_countries_meta[cc] = {
            "name": base_meta.get("name", cc),
            "file": base_meta.get("file", f"data/{cc.lower()}.json"),
            "count": len(evs),
            "bounds": list(bounds),
            "size_kb": round(os.path.getsize(rel_path) / 1024, 1),
        }
        all_events.extend(evs)

    all_events.sort(key=lambda e: (e.get("date", "9999-12-31"), e.get("city", "")))

    region_names = [new_countries_meta[cc]["name"] for cc in new_countries_meta]
    region_str = (
        ", ".join(region_names[:-1]) + f" & {region_names[-1]}"
        if len(region_names) > 1
        else (region_names[0] if region_names else "Europe")
    )

    manifest["region"] = region_str
    manifest["total"] = len(all_events)
    manifest["countries"] = new_countries_meta

    manifest_path = os.path.join(data_dir, "manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as mf:
        json.dump(manifest, mf, ensure_ascii=False, separators=(",", ":"))

    if legacy_path and os.path.exists(legacy_path):
        legacy_payload = {
            "updated_at": manifest.get("updated_at", ""),
            "region": region_str,
            "source_health": manifest.get("source_health") or {},
            "discovered_candidates_count": manifest.get("discovered_candidates_count", 0),
            "events": all_events,
        }
        with open(legacy_path, "w", encoding="utf-8") as lf:
            json.dump(legacy_payload, lf, ensure_ascii=False, separators=(",", ":"))


def format_delta(cur: int, prev: int | None) -> str:
    if prev is None:
        return ""
    diff = cur - prev
    if diff > 0:
        return f" (+{diff})"
    if diff < 0:
        return f" ({diff})"
    return " (0)"


def format_delta_pct(cur: int, prev: int | None) -> str:
    if prev is None:
        return ""
    diff = cur - prev
    sign = "+" if diff > 0 else ""
    if prev > 0:
        pct = (diff / prev) * 100
        return f"{sign}{diff} ({sign}{pct:.1f}%)"
    return f"{sign}{diff}"


def berlin_now() -> datetime:
    """Возвращает текущие дату и время по немецкому времени (Europe/Berlin)."""
    if ZoneInfo is not None:
        try:
            return datetime.now(ZoneInfo("Europe/Berlin"))
        except Exception:
            pass
    return datetime.now()


def berlin_today() -> date:
    """Возвращает текущую дату по немецкому времени (Europe/Berlin)."""
    return berlin_now().date()


def format_duration(seconds: int | None) -> str:
    """Форматирует длительность работы скрапера в компактный вид."""
    if seconds is None or seconds <= 0:
        return ""
    total_sec = int(seconds)
    hours, rem = divmod(total_sec, 3600)
    mins, secs = divmod(rem, 60)
    if hours:
        return f"{hours} ч {mins:02d} мин"
    if mins:
        return f"{mins} мин {secs:02d} сек"
    return f"{secs} сек"


def _read_log_tail(log_path: str, max_lines: int = 15) -> str:
    if not log_path or not os.path.exists(log_path):
        return ""
    try:
        with open(log_path, encoding="utf-8", errors="replace") as f:
            log_lines = f.read().splitlines()
        return "\n".join(log_lines[-max_lines:])
    except OSError as exc:
        return f"(не удалось прочитать лог: {exc})"


# === История метрик (stats_history.json) и периодические отчёты ===

def load_stats_history(path: str) -> dict:
    """Загружает stats_history.json (или возвращает пустую структуру)."""
    empty = {
        "updated_at": "",
        "last_weekly_report_iso": "",
        "last_monthly_report_ym": "",
        "daily": [],
    }
    if not path or not os.path.exists(path):
        return empty
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return empty
        daily = data.get("daily")
        if not isinstance(daily, list):
            daily = []
        return {
            "updated_at": str(data.get("updated_at") or ""),
            "last_weekly_report_iso": str(data.get("last_weekly_report_iso") or ""),
            "last_monthly_report_ym": str(data.get("last_monthly_report_ym") or ""),
            "daily": [d for d in daily if isinstance(d, dict) and d.get("date")],
        }
    except Exception as exc:
        print(f"[history] Не удалось прочитать {path}: {exc}")
        return empty


def save_stats_history(path: str, history: dict) -> None:
    if not path:
        return
    try:
        history["updated_at"] = berlin_now().strftime("%Y-%m-%d %H:%M %Z").strip()
        with open(path, "w", encoding="utf-8") as f:
            json.dump(history, f, ensure_ascii=False, indent=2)
    except OSError as exc:
        print(f"[history] Не удалось сохранить {path}: {exc}")


def update_stats_history(
    history: dict,
    today_iso: str,
    ev: list[dict],
    by_cc: dict[str, list[dict]],
    status: str,
    warns: list[str],
    rolled_back: list[tuple[str, str]],
    duration_sec: int | None,
    max_days: int = 400,
) -> dict:
    """Добавляет/обновляет снимок за today_iso и возвращает этот снимок."""
    cat_counts = collections.Counter((e.get("category") or "other").lower() for e in ev)
    src_counts = {e.get("source") for e in ev if e.get("source")}
    snapshot = {
        "date": today_iso,
        "total": len(ev),
        "countries": {cc: len(by_cc[cc]) for cc in sorted(by_cc.keys())},
        "categories": dict(sorted(cat_counts.items())),
        "sources_count": len(src_counts),
        "duration_sec": int(duration_sec) if duration_sec and duration_sec > 0 else 0,
        "status": status,
        "warns_count": len(warns),
        "rolled_back": [cc for cc, _ in rolled_back],
    }

    daily_by_date = {str(item["date"]): item for item in history.get("daily", [])}
    daily_by_date[today_iso] = snapshot
    sorted_dates = sorted(daily_by_date.keys())[-max_days:]
    history["daily"] = [daily_by_date[d] for d in sorted_dates]
    return snapshot


def find_snapshot_near(daily: list[dict], target_date: date, max_gap_days: int = 3) -> dict | None:
    """Ищет ближайший снимок к target_date в пределах max_gap_days."""
    best: dict | None = None
    best_dist = max_gap_days + 1
    for item in daily:
        try:
            d = date.fromisoformat(str(item.get("date", "")))
        except ValueError:
            continue
        dist = abs((d - target_date).days)
        if dist <= max_gap_days and dist < best_dist:
            best = item
            best_dist = dist
    return best


def _format_categories_line(categories: dict[str, int]) -> str:
    if not categories:
        return ""
    parts = []
    for cat, cnt in sorted(categories.items(), key=lambda x: (-x[1], x[0])):
        label = CATEGORY_LABELS_RU.get(cat, cat)
        parts.append(f"{label}: {cnt}")
    return " · ".join(parts)


def build_weekly_report(
    history: dict,
    today_d: date,
    unadded_count: int = 0,
    force: bool = False,
) -> tuple[str, str]:
    """Формирует еженедельный отчёт. Возвращает (html_text, iso_week_key)."""
    iso_year, iso_week, _ = today_d.isocalendar()
    week_key = f"{iso_year}-W{iso_week:02d}"
    if not force:
        if today_d.weekday() != 5:  # суббота
            return "", week_key
        if history.get("last_weekly_report_iso") == week_key:
            return "", week_key

    daily = history.get("daily") or []
    if not daily:
        return "", week_key

    start_d = today_d - timedelta(days=7)
    week_entries = []
    for item in daily:
        try:
            d = date.fromisoformat(str(item["date"]))
        except ValueError:
            continue
        if start_d <= d <= today_d:
            week_entries.append(item)

    if len(week_entries) < 2 and not force:
        return "", week_key

    latest = week_entries[-1] if week_entries else daily[-1]
    baseline = find_snapshot_near(daily, start_d, max_gap_days=3)
    if baseline is None or baseline.get("date") == latest.get("date"):
        baseline = week_entries[0] if len(week_entries) >= 2 else None

    cur_total = int(latest.get("total", 0))
    base_total = int(baseline.get("total", 0)) if baseline else None
    base_date_str = baseline.get("date", "") if baseline else ""

    lines = [
        f"📊 <b>MarktRadar: итоги недели ({start_d.strftime('%d.%m')} — {today_d.strftime('%d.%m.%Y')})</b>",
    ]
    if base_total is not None and base_date_str and base_date_str != latest.get("date"):
        lines.append(
            f"База: <b>{base_total} → {cur_total}</b> "
            f"({html.escape(format_delta_pct(cur_total, base_total))})"
        )
    else:
        lines.append(f"База: <b>{cur_total}</b> <i>(история только начала копиться)</i>")

    cur_cc = latest.get("countries") or {}
    base_cc = (baseline.get("countries") or {}) if baseline else {}
    all_ccs = sorted(set(cur_cc.keys()) | set(base_cc.keys()))
    cc_parts = []
    for cc in all_ccs:
        c_now = int(cur_cc.get(cc, 0))
        if baseline and cc in base_cc:
            cc_parts.append(f"{cc}: {c_now}{format_delta(c_now, int(base_cc[cc]))}")
        elif baseline and cc not in base_cc:
            cc_parts.append(f"{cc}: {c_now} (новая)")
        else:
            cc_parts.append(f"{cc}: {c_now}")
    if cc_parts:
        lines.append("<code>" + " | ".join(cc_parts) + "</code>")

    cat_line = _format_categories_line(latest.get("categories") or {})
    if cat_line:
        lines.append("")
        lines.append(f"<b>Категории:</b> {html.escape(cat_line)}")

    runs_cnt = len(week_entries)
    ok_cnt = sum(1 for x in week_entries if x.get("status") == "ok")
    warn_cnt = sum(1 for x in week_entries if x.get("status") == "warn")
    rb_cnt = sum(1 for x in week_entries if x.get("rolled_back"))
    durs = [int(x["duration_sec"]) for x in week_entries if int(x.get("duration_sec") or 0) > 0]
    avg_dur = format_duration(sum(durs) // len(durs)) if durs else ""

    stab_parts = [f"прогонов: {runs_cnt}", f"чистых: {ok_cnt}"]
    if warn_cnt:
        stab_parts.append(f"с пред.: {warn_cnt}")
    if rb_cnt:
        stab_parts.append(f"откатов: {rb_cnt}")
    if avg_dur:
        stab_parts.append(f"сред. время: {avg_dur}")
    lines.append(f"<b>Стабильность:</b> {html.escape(' · '.join(stab_parts))}")

    src_cnt = int(latest.get("sources_count") or 0)
    extra_parts = []
    if src_cnt:
        extra_parts.append(f"активных источников: {src_cnt}")
    if unadded_count:
        extra_parts.append(f"кандидатов в очереди: {unadded_count}")
    if extra_parts:
        lines.append(f"<b>Источники:</b> {html.escape(' · '.join(extra_parts))}")

    return "\n".join(lines), week_key


def build_monthly_report(
    history: dict,
    today_d: date,
    force: bool = False,
) -> tuple[str, str]:
    """Формирует ежемесячный отчёт за прошлый календарный месяц (или текущий при --force-monthly)."""
    prev_month_last = today_d.replace(day=1) - timedelta(days=1)
    prev_ym = prev_month_last.strftime("%Y-%m")
    cur_ym = today_d.strftime("%Y-%m")

    daily = history.get("daily") or []
    if not daily:
        return "", prev_ym

    target_ym = prev_ym
    if not force:
        if history.get("last_monthly_report_ym") == prev_ym:
            return "", prev_ym
        month_entries = [x for x in daily if str(x.get("date", "")).startswith(prev_ym + "-")]
        if not month_entries:
            return "", prev_ym
    else:
        month_entries = [x for x in daily if str(x.get("date", "")).startswith(prev_ym + "-")]
        if not month_entries:
            target_ym = cur_ym
            month_entries = [x for x in daily if str(x.get("date", "")).startswith(cur_ym + "-")]
        if not month_entries:
            return "", target_ym

    yr, mo = int(target_ym[:4]), int(target_ym[5:7])
    month_title = f"{MONTH_NAMES_RU.get(mo, target_ym)} {yr}"

    first_entry = month_entries[0]
    last_entry = month_entries[-1]
    start_total = int(first_entry.get("total", 0))
    end_total = int(last_entry.get("total", 0))
    totals = [int(x.get("total", 0)) for x in month_entries]
    min_t, max_t = min(totals), max(totals)

    lines = [
        f"🗓 <b>MarktRadar: итоги месяца — {html.escape(month_title)}</b>",
    ]
    if len(month_entries) >= 2:
        lines.append(
            f"База: <b>{start_total} → {end_total}</b> "
            f"({html.escape(format_delta_pct(end_total, start_total))})"
        )
        lines.append(f"Диапазон за месяц: мин <b>{min_t}</b> · макс <b>{max_t}</b>")
    else:
        lines.append(f"База: <b>{end_total}</b> <i>(1 снимок за месяц)</i>")

    first_cc = first_entry.get("countries") or {}
    last_cc = last_entry.get("countries") or {}
    all_ccs = sorted(set(first_cc.keys()) | set(last_cc.keys()))
    cc_parts = []
    for cc in all_ccs:
        c_end = int(last_cc.get(cc, 0))
        if len(month_entries) >= 2 and cc in first_cc:
            cc_parts.append(f"{cc}: {c_end}{format_delta(c_end, int(first_cc[cc]))}")
        elif len(month_entries) >= 2 and cc not in first_cc:
            cc_parts.append(f"{cc}: {c_end} (новая)")
        else:
            cc_parts.append(f"{cc}: {c_end}")
    if cc_parts:
        lines.append("<code>" + " | ".join(cc_parts) + "</code>")

    cat_line = _format_categories_line(last_entry.get("categories") or {})
    if cat_line:
        lines.append("")
        lines.append(f"<b>Категории на конец месяца:</b> {html.escape(cat_line)}")

    runs_cnt = len(month_entries)
    ok_cnt = sum(1 for x in month_entries if x.get("status") == "ok")
    rb_cnt = sum(1 for x in month_entries if x.get("rolled_back"))
    durs = [int(x["duration_sec"]) for x in month_entries if int(x.get("duration_sec") or 0) > 0]
    avg_dur = format_duration(sum(durs) // len(durs)) if durs else ""

    stab_parts = [f"прогонов: {runs_cnt}", f"чистых: {ok_cnt} ({ok_cnt * 100 // max(1, runs_cnt)}%)"]
    if rb_cnt:
        stab_parts.append(f"откатов: {rb_cnt}")
    if avg_dur:
        stab_parts.append(f"сред. время: {avg_dur}")
    lines.append(f"<b>Стабильность:</b> {html.escape(' · '.join(stab_parts))}")

    return "\n".join(lines), target_ym


def build_telegram_report(
    status: str,
    total: int,
    prev_total: int | None,
    by_cc: dict[str, list[dict]],
    prev_by_cc: dict[str, list[dict]] | None,
    rolled_back: list[tuple[str, str]],
    errors: list[str],
    warns: list[str],
    duration_sec: int | None = None,
    week_ago_total: int | None = None,
) -> str:
    """Формирует компактное HTML-сообщение для Telegram."""
    if status == "error":
        header = "🔴 <b>MarktRadar: СБОЙ — публикация остановлена</b>"
    elif status == "rollback":
        header = "🟡 <b>MarktRadar: частичный откат шардов (не критично, глянь лог)</b>"
    elif status == "warn":
        header = "🟡 <b>MarktRadar: обновлено с предупреждениями (не критично)</b>"
    else:
        header = "🟢 <b>MarktRadar: всё ок</b>"

    dur_str = format_duration(duration_sec)
    dur_part = f" · ⏱ {html.escape(dur_str)}" if dur_str else ""
    trend_part = (
        f" · 7д: {html.escape(format_delta_pct(total, week_ago_total))}"
        if week_ago_total is not None
        else ""
    )
    lines = [
        header,
        f"База: <b>{total}</b>{html.escape(format_delta(total, prev_total))}{trend_part}{dur_part}",
    ]

    cc_parts = []
    rolled_codes = {cc for cc, _ in rolled_back}
    for cc in sorted(by_cc.keys()):
        cnt = len(by_cc[cc])
        prev_cnt = len(prev_by_cc.get(cc, [])) if prev_by_cc is not None else None
        if cc in rolled_codes:
            cc_parts.append(f"{cc}: {cnt} ↩️")
        else:
            cc_parts.append(f"{cc}: {cnt}{format_delta(cnt, prev_cnt)}")
    if cc_parts:
        lines.append("<code>" + " | ".join(cc_parts) + "</code>")

    if rolled_back:
        lines.append("")
        lines.append("<b>Откат (на сайте оставлена прошлая рабочая версия):</b>")
        for cc, reason in rolled_back:
            lines.append(f"• <b>{html.escape(cc)}</b>: {html.escape(reason)}")

    if errors:
        lines.append("")
        lines.append("<b>Ошибки:</b>")
        for e in errors[:8]:
            lines.append(f"• {html.escape(e)}")
        if len(errors) > 8:
            lines.append(f"• …и ещё {len(errors) - 8}")

    if warns:
        lines.append("")
        lines.append("<b>Предупреждения:</b>")
        for w in warns[:8]:
            lines.append(f"• {html.escape(w)}")
        if len(warns) > 8:
            lines.append(f"• …и ещё {len(warns) - 8}")

    run_url = gh_run_url()
    if run_url:
        lines.append("")
        lines.append(f'<a href="{html.escape(run_url)}">Открыть лог GitHub Actions</a>')

    return "\n".join(lines)


def handle_scraper_failed(log_path: str, notify: bool, duration_sec: int | None = None) -> int:
    tail = _read_log_tail(log_path)
    dur_str = format_duration(duration_sec)
    status_line = "Данные на сайте <b>не изменены</b>."
    if dur_str:
        status_line += f" (⏱ {html.escape(dur_str)})"
    msg_lines = [
        "🔴 <b>MarktRadar: scraper.py аварийно завершился</b>",
        status_line,
    ]
    if tail:
        msg_lines.append("")
        msg_lines.append(f"<pre>{html.escape(tail[-1800:])}</pre>")
    run_url = gh_run_url()
    if run_url:
        msg_lines.append(f'<a href="{html.escape(run_url)}">Открыть лог GitHub Actions</a>')
    print("ERROR scraper.py аварийно завершился.")
    if notify:
        send_telegram("\n".join(msg_lines))
    return 1


def handle_push_failed(log_path: str, notify: bool) -> int:
    tail = _read_log_tail(log_path)
    msg_lines = [
        "🔴 <b>MarktRadar: ошибка отправки в GitHub (git push)</b>",
        "Скрапер и проверка прошли, но сохранить обновления в репозиторий не удалось — на сайте осталась прошлая версия.",
    ]
    if tail:
        msg_lines.append("")
        msg_lines.append(f"<pre>{html.escape(tail[-1800:])}</pre>")
    run_url = gh_run_url()
    if run_url:
        msg_lines.append(f'<a href="{html.escape(run_url)}">Открыть лог GitHub Actions</a>')
    print("ERROR git push завершился ошибкой.")
    if notify:
        send_telegram("\n".join(msg_lines))
    return 1


SKIP_CANDIDATE_STATUSES = {
    "added",
    "integrated",
    "ignored",
    "rejected",
    "disabled",
    "blacklisted",
    "skip",
    "skipped",
}


def normalize_host(value: str) -> str:
    """Извлекает нормализованный домен (без www. и порта) из URL или имени хоста."""
    raw = (value or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw
    try:
        parsed = urlparse(raw)
        host = (parsed.netloc or "").lower().split("@")[-1].split(":")[0]
        if host.startswith("www."):
            host = host[4:]
        return host
    except Exception:
        return ""


def normalize_url(value: str, fallback_host: str = "") -> str:
    """Приводит ссылку кандидата к валидному https:// URL для кликабельной ссылки в Telegram."""
    raw = (value or "").strip()
    if raw:
        if raw.startswith(("http://", "https://")):
            return raw
        return "https://" + raw.lstrip("/")
    if fallback_host:
        return f"https://{fallback_host}"
    return ""


def _to_float(val) -> float:
    if isinstance(val, bool) or val is None:
        return 0.0
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        m = re.search(r"-?\d+(?:[.,]\d+)?", val)
        if m:
            try:
                return float(m.group(0).replace(",", "."))
            except ValueError:
                return 0.0
    return 0.0


def collect_db_domains(events: list[dict]) -> set[str]:
    """Собирает все домены, которые уже присутствуют в актуальной базе событий."""
    domains: set[str] = set()
    for e in events:
        for field in ("source", "u"):
            h = normalize_host(str(e.get(field) or ""))
            if h:
                domains.add(h)
    return domains


def load_discovered_candidates(path: str) -> list[dict]:
    """Загружает кандидатов из discovered_sources.json в едином нормализованном формате."""
    if not path or not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except Exception as exc:
        print(f"[discovered] Не удалось прочитать {path}: {exc}")
        return []

    items = raw.get("candidates") if isinstance(raw, dict) else raw
    if isinstance(items, dict):
        expanded = []
        for k, v in items.items():
            if isinstance(v, dict):
                entry = dict(v)
                entry.setdefault("url", k)
                expanded.append(entry)
            else:
                expanded.append({"url": k})
        items = expanded
    if not isinstance(items, list):
        return []

    by_host: dict[str, dict] = {}
    for item in items:
        if isinstance(item, str):
            raw_url = item.strip()
            host = normalize_host(raw_url)
            if not host:
                continue
            cand = {
                "host": host,
                "url": normalize_url(raw_url, host),
                "country": "",
                "title": "",
                "score": 0.0,
                "events": 0.0,
                "dates": 0.0,
                "recurring": 0.0,
                "addresses": 0.0,
                "has_struct": 0,
            }
        elif isinstance(item, dict):
            status = str(item.get("status") or item.get("state") or "").strip().lower()
            if status in SKIP_CANDIDATE_STATUSES:
                continue
            raw_url = ""
            for k in ("url", "link", "site", "href", "u", "domain", "host"):
                if item.get(k):
                    raw_url = str(item[k]).strip()
                    break
            host = normalize_host(str(item.get("domain") or item.get("host") or raw_url))
            if not host:
                continue
            country = str(item.get("country") or item.get("cc") or "").strip().upper()
            title = str(
                item.get("page_title") or item.get("title") or item.get("name") or ""
            ).strip()
            score = max(
                _to_float(item.get("score")),
                _to_float(item.get("rating")),
                _to_float(item.get("priority")),
            )
            events_cnt = max(
                _to_float(item.get("events_found")),
                _to_float(item.get("events")),
                _to_float(item.get("count")),
                _to_float(item.get("raw_found")),
            )
            dates_cnt = max(
                _to_float(item.get("future_dates_found")),
                _to_float(item.get("dates_found")),
                _to_float(item.get("future_dates")),
                _to_float(item.get("matches")),
                _to_float(item.get("hits")),
            )
            recurring_cnt = max(
                _to_float(item.get("recurring_hints_found")),
                _to_float(item.get("season_hints_found")),
            )
            addresses_cnt = _to_float(item.get("plz_addresses_found"))
            has_struct = int(
                any(
                    bool(item.get(k))
                    for k in ("has_jsonld", "jsonld", "has_ical", "ical", "structured", "has_dates")
                )
            )
            cand = {
                "host": host,
                "url": normalize_url(raw_url, host),
                "country": country,
                "title": title,
                "score": score,
                "events": events_cnt,
                "dates": dates_cnt,
                "recurring": recurring_cnt,
                "addresses": addresses_cnt,
                "has_struct": has_struct,
            }
        else:
            continue

        prev = by_host.get(cand["host"])
        if prev is None or candidate_rank_key(cand) > candidate_rank_key(prev):
            by_host[cand["host"]] = cand

    return list(by_host.values())


def candidate_rank_key(c: dict) -> tuple:
    """Ключ качества кандидата для сортировки лучших (чем выше, тем лучше)."""
    return (
        c.get("score", 0.0),
        c.get("events", 0.0),
        c.get("dates", 0.0),
        c.get("has_struct", 0),
        c.get("recurring", 0.0),
        c.get("addresses", 0.0),
        1 if c.get("country") else 0,
    )


def format_candidate_line(c: dict, prefix: str = "•") -> str:
    host = html.escape(c["host"])
    url = html.escape(c["url"], quote=True)
    meta: list[str] = []
    if c.get("country"):
        meta.append(html.escape(c["country"]))
    if c.get("score", 0) > 0:
        sc = c["score"]
        meta.append(f"score {int(sc) if sc == int(sc) else round(sc, 1)}")
    if c.get("events", 0) > 0:
        meta.append(f"{int(c['events'])} соб.")
    elif c.get("dates", 0) > 0:
        meta.append(f"{int(c['dates'])} дат")
    elif c.get("recurring", 0) > 0:
        meta.append("регулярный")
    if c.get("title") and c["title"].lower() != c["host"].lower():
        short_title = c["title"][:42].rstrip() + ("…" if len(c["title"]) > 42 else "")
        meta.append(html.escape(short_title))
    suffix = f" — {' · '.join(meta)}" if meta else ""
    return f'{prefix} <a href="{url}">{host}</a>{suffix}'


def build_discovered_report(
    unadded: list[dict],
    new_unadded: list[dict],
    is_saturday: bool,
    top_n: int = 10,
) -> str:
    """Формирует отдельное сообщение Telegram по найденным сайтам, которых ещё нет в базе."""
    if not new_unadded and not (is_saturday and unadded):
        return ""

    new_sorted = sorted(new_unadded, key=lambda c: (candidate_rank_key(c), c["host"]), reverse=True)
    top_sorted = sorted(unadded, key=lambda c: (candidate_rank_key(c), c["host"]), reverse=True)

    new_hosts = {c["host"] for c in new_sorted}
    has_extra_backlog = is_saturday and any(c["host"] not in new_hosts for c in top_sorted)

    lines: list[str] = []
    if new_sorted and has_extra_backlog:
        lines.append("🔎 <b>MarktRadar: сайты-кандидаты (нет в базе)</b>")
        lines.append("")
        lines.append(f"<b>Новые за этот прогон (+{len(new_sorted)}):</b>")
        for c in new_sorted[:15]:
            lines.append(format_candidate_line(c, "•"))
        if len(new_sorted) > 15:
            lines.append(f"• …и ещё {len(new_sorted) - 15}")

        shown_top = top_sorted[:top_n]
        lines.append("")
        lines.append(f"<b>⭐ Субботний топ — лучшие недобавленные ({len(shown_top)} из {len(top_sorted)}):</b>")
        for idx, c in enumerate(shown_top, 1):
            lines.append(format_candidate_line(c, f"{idx}."))
    elif new_sorted:
        lines.append(f"🔎 <b>MarktRadar: найдены новые сайты (+{len(new_sorted)})</b>")
        lines.append("<i>Этих доменов ещё нет в базе:</i>")
        lines.append("")
        for c in new_sorted[:20]:
            lines.append(format_candidate_line(c, "•"))
        if len(new_sorted) > 20:
            lines.append(f"• …и ещё {len(new_sorted) - 20}")
    else:
        shown_top = top_sorted[:top_n]
        lines.append("⭐ <b>MarktRadar: лучшие недобавленные сайты (субботний топ)</b>")
        lines.append(f"<i>Этих доменов ещё нет в базе (показано {len(shown_top)} из {len(top_sorted)}):</i>")
        lines.append("")
        for idx, c in enumerate(shown_top, 1):
            lines.append(format_candidate_line(c, f"{idx}."))
        if len(top_sorted) > len(shown_top):
            lines.append(f"…и ещё {len(top_sorted) - len(shown_top)} в <code>discovered_sources.json</code>")

    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Проверка и защита базы MarktRadar")
    parser.add_argument(
        "target",
        nargs="?",
        default="data" if os.path.isdir("data") and os.path.exists("data/manifest.json") else "events.json",
        help="Путь к папке data/ или events.json",
    )
    parser.add_argument(
        "prev_path",
        nargs="?",
        default=None,
        help="Путь к предыдущему бэкапу (/tmp/prev_data или /tmp/prev_events.json)",
    )
    parser.add_argument(
        "--rollback",
        action="store_true",
        help="Автоматически откатывать отдельные сломанные шарды из prev_path, не блокируя здоровые страны",
    )
    parser.add_argument(
        "--notify",
        action="store_true",
        help="Отправлять сводку в Telegram при каждом запуске (🟢 / 🟡 / 🔴)",
    )
    parser.add_argument(
        "--always-notify",
        action="store_true",
        help="Отправлять сводку в Telegram всегда, даже если нет предупреждений",
    )
    parser.add_argument(
        "--scraper-failed",
        metavar="LOG_FILE",
        default=None,
        help="Отправить алерт о падении scraper.py с хвостом лога и выйти с кодом 1",
    )
    parser.add_argument(
        "--push-failed",
        metavar="LOG_FILE",
        default=None,
        help="Отправить алерт о сбое git push с хвостом лога и выйти с кодом 1",
    )
    parser.add_argument(
        "--duration",
        type=int,
        default=None,
        help="Длительность работы скрапера в секундах (по умолчанию берётся из SCRAPE_DURATION)",
    )
    parser.add_argument(
        "--discovered",
        default="discovered_sources.json",
        help="Путь к текущему discovered_sources.json",
    )
    parser.add_argument(
        "--prev-discovered",
        default=None,
        help="Путь к прошлому бэкапу discovered_sources.json (/tmp/prev_discovered_sources.json)",
    )
    parser.add_argument(
        "--top-discovered",
        type=int,
        default=10,
        help="Сколько лучших недобавленных сайтов слать в субботнем дайджесте",
    )
    parser.add_argument(
        "--history",
        default="stats_history.json",
        help="Путь к файлу истории метрик stats_history.json (пустая строка — отключить)",
    )
    parser.add_argument(
        "--force-weekly",
        action="store_true",
        help="Принудительно отправить еженедельный отчёт в Telegram",
    )
    parser.add_argument(
        "--force-monthly",
        action="store_true",
        help="Принудительно отправить ежемесячный отчёт в Telegram",
    )
    parser.add_argument(
        "--today",
        default=None,
        help="Переопределить сегодняшнюю дату YYYY-MM-DD (для тестов)",
    )
    args = parser.parse_args()

    duration_sec = args.duration
    if duration_sec is None:
        env_dur = (os.environ.get("SCRAPE_DURATION") or "").strip()
        if env_dur.isdigit():
            duration_sec = int(env_dur)

    if args.scraper_failed is not None:
        return handle_scraper_failed(
            args.scraper_failed,
            args.notify or args.always_notify,
            duration_sec=duration_sec,
        )
    if args.push_failed is not None:
        return handle_push_failed(args.push_failed, args.notify or args.always_notify)

    today = args.today or berlin_today().isoformat()
    try:
        today_d = date.fromisoformat(today)
    except ValueError:
        today_d = berlin_today()
        today = today_d.isoformat()

    errors: list[str] = []
    warns: list[str] = []
    rolled_back: list[tuple[str, str]] = []

    is_shards = os.path.isdir(args.target)
    data, by_cc, _ = load_dataset(args.target, errors)

    prev_data: dict = {}
    prev_by_cc: dict[str, list[dict]] | None = None
    prev_is_shards = bool(args.prev_path and os.path.isdir(args.prev_path))
    if args.prev_path and os.path.exists(args.prev_path):
        prev_load_errs: list[str] = []
        prev_data, prev_by_cc, _ = load_dataset(args.prev_path, prev_load_errs)
        if prev_load_errs:
            warns.append(f"проблемы при чтении бэкапа: {prev_load_errs[0]}")

    # 1. Пострановая проверка и точечный откат сломанных стран
    all_country_codes = sorted(set(by_cc.keys()) | (set(prev_by_cc.keys()) if prev_by_cc else set()))
    for cc in all_country_codes:
        evs_cc = by_cc.get(cc, [])
        prev_cc = prev_by_cc.get(cc) if prev_by_cc is not None else None
        crit_cc, warns_cc = check_country_shard(cc, evs_cc, prev_cc, today)
        warns.extend(warns_cc)

        if crit_cc:
            reason_str = "; ".join(crit_cc)
            can_rollback = (
                args.rollback
                and is_shards
                and prev_is_shards
                and prev_cc is not None
                and len(prev_cc) > 0
            )
            if can_rollback:
                prev_shard_file = resolve_shard_path(args.prev_path, "", cc)
                dst_shard_file = os.path.join(args.target, f"{cc.lower()}.json")
                if os.path.exists(prev_shard_file):
                    shutil.copy2(prev_shard_file, dst_shard_file)
                    by_cc[cc] = prev_cc
                    rolled_back.append((cc, reason_str))
                    continue
            errors.append(f"шард {cc}: {reason_str}")

    # Если были откаты — пересобираем manifest.json и events.json
    if rolled_back and is_shards:
        rebuild_manifest_and_legacy(args.target, data, by_cc, prev_data)
        if len(all_country_codes) >= 2 and len(rolled_back) >= (len(all_country_codes) + 1) // 2:
            errors.append(
                f"откачено слишком много стран ({len(rolled_back)} из {len(all_country_codes)}) — системный сбой"
            )

    # 2. Общие проверки собранной базы
    ev = [e for cc in sorted(by_cc.keys()) for e in by_cc[cc]]
    if len(ev) < 3000:
        errors.append(f"слишком мало событий: {len(ev)}")

    health = data.get("source_health") or {}
    for grp, st in health.items():
        if grp == "discovered_sites" or not isinstance(st, dict):
            continue
        tot = st.get("total_urls", 0)
        ok = st.get("ok_urls", 0)
        raw = st.get("raw_found", 0)
        if tot > 0 and raw == 0:
            warns.append(f"source_health[{grp}]: 0 событий (ok {ok}/{tot})")
        elif grp == "osm_overpass" and ok < tot:
            warns.append(f"source_health[osm_overpass]: не все регионы ответили (ok {ok}/{tot}, raw {raw})")
        elif tot >= 5 and ok / tot < 0.65:
            warns.append(f"source_health[{grp}]: много ошибок HTTP (ok {ok}/{tot}, raw {raw})")

    ids = collections.Counter(e["id"] for e in ev)
    if any(v > 1 for v in ids.values()):
        errors.append("дубли id между шардами")

    border_mismatch = []
    for e in ev:
        cc = (e.get("country") or "DE").upper()
        venue = e.get("venue") or ""
        u = (e.get("u") or "").lower()
        if cc == "DE" and (re.search(r"\b\d{4}\s?[A-Z]{2}\b", venue) or re.search(r"\.nl(?:/|$)", u)):
            border_mismatch.append(e)
        elif cc == "LU" and re.search(r"\.de(?:/|$)", u):
            border_mismatch.append(e)
    if border_mismatch:
        warns.append(
            f"подозрительная страна на границе: {len(border_mismatch)} "
            f"(напр. {border_mismatch[0].get('country')}/{border_mismatch[0].get('city')})"
        )

    past = [e for e in ev if (e.get("endDate") or e["date"]) < today]
    if past and not rolled_back:
        warns.append(f"прошедших событий: {len(past)}")

    city_cases = collections.defaultdict(set)
    for e in ev:
        c = (e.get("city") or "").strip()
        if c:
            city_cases[(e.get("country", "DE"), c.lower())].add(c)
    case_conflicts = [sorted(v) for v in city_cases.values() if len(v) > 1]
    if case_conflicts:
        warns.append(f"разный регистр одного города ({len(case_conflicts)} пар, напр. {case_conflicts[0]})")

    cancelled_titles = [e for e in ev if CANCELLED_WORD_RE.search(e.get("title") or "")]
    if cancelled_titles:
        warns.append(f"похоже на отменённое событие: {len(cancelled_titles)} (напр. {cancelled_titles[0]['title']!r})")

    trunc_titles = [e for e in ev if TRUNCATED_TITLE_RE.search((e.get("title") or "").strip())]
    if trunc_titles:
        warns.append(f"обрезанные заголовки: {len(trunc_titles)} (напр. {trunc_titles[0]['title']!r})")

    if ev:
        times = collections.Counter(e.get("time", "") for e in ev)
        top_t, top_n = times.most_common(1)[0]
        if top_t and top_n / len(ev) > 0.3:
            warns.append(f"подозрительно частое время {top_t!r}: {top_n / len(ev):.0%}")

    urls = collections.Counter(
        e["u"] for e in ev
        if e.get("u") and not e.get("weekly") and e.get("source") != "openstreetmap.org"
    )
    shared = [
        (u, n) for u, n in urls.items()
        if n > 10 and not any(u.startswith(pref) for pref in SHARED_URL_ALLOW_PREFIXES)
    ]
    if shared:
        shared.sort(key=lambda x: -x[1])
        warns.append(f"одна ссылка у многих событий ({len(shared)} шт., напр. {shared[0][0]} x{shared[0][1]})")

    bare_agg = []
    for e in ev:
        u = e.get("u") or ""
        if u:
            parsed = urlparse("https://" + u)
            host = parsed.netloc.lower().removeprefix("www.")
            if host in BARE_AGGREGATOR_HOSTS and not parsed.path.strip("/"):
                bare_agg.append((e.get("city"), u))
    if bare_agg:
        warns.append(f"ссылка ведёт на главную агрегатора: {len(bare_agg)} шт. (напр. {bare_agg[0][1]})")

    by_rec = collections.defaultdict(set)
    for e in ev:
        if e.get("spots") or e.get("weekly"):
            continue
        k = (
            e.get("country"),
            e.get("category"),
            (e.get("title") or "").strip().lower(),
            (e.get("city") or "").strip().lower(),
            (e.get("venue") or "").strip().lower(),
        )
        by_rec[k].add((e.get("lat"), e.get("lng")))
    drifted = sum(1 for pts in by_rec.values() if len(pts) > 1)
    if drifted:
        warns.append(f"повторяющиеся события с разными координатами: {drifted} групп")

    prev_total: int | None = None
    by_src = collections.Counter(e.get("source", "") for e in ev)
    if prev_by_cc is not None:
        prev_ev = [e for lst in prev_by_cc.values() for e in lst]
        prev_total = len(prev_ev)
        prev_active_total = sum(
            1 for e in prev_ev if (e.get("endDate") or e.get("date") or "") >= today
        )
        is_post_xmas_glob = (today_d.month == 12 and today_d.day >= 23) or (today_d.month == 1 and today_d.day <= 12)
        prev_active_non_xmas = sum(
            1 for e in prev_ev
            if (e.get("endDate") or e.get("date") or "") >= today and e.get("category") != "christmas"
        )
        cur_non_xmas_total = sum(1 for e in ev if e.get("category") != "christmas")
        if is_post_xmas_glob and prev_active_total >= 3000:
            if prev_active_non_xmas >= 2000 and cur_non_xmas_total < 0.7 * prev_active_non_xmas:
                errors.append(
                    f"резкое падение базовых событий (без рождеств.): {prev_active_non_xmas} -> {cur_non_xmas_total} (>30%)"
                )
            elif len(ev) < 0.45 * prev_active_total:
                errors.append(f"резкое падение общей базы: {prev_active_total} акт. -> {len(ev)} (>55%)")
            elif len(ev) < 0.7 * prev_active_total:
                warns.append(f"сезонный спад общей базы после Рождества: {prev_active_total} акт. -> {len(ev)}")
        elif prev_active_total >= 3000 and len(ev) < 0.7 * prev_active_total:
            errors.append(f"резкое падение общей базы: {prev_active_total} акт. -> {len(ev)} (>30%)")
        prev_src = collections.Counter(
            e.get("source", "") for e in prev_ev if (e.get("endDate") or e.get("date") or "") >= today
        )
        for src, n_prev in prev_src.items():
            if not src:
                continue
            if n_prev >= 20 and by_src.get(src, 0) < 0.7 * n_prev:
                if src in SEASONAL_XMAS_SOURCES:
                    tag = "сезонный спад? "
                elif src in SEASONAL_CALENDAR_SOURCES and today_d.month in (12, 1):
                    tag = "сезонная пауза / смена вёрстки? "
                else:
                    tag = ""
                warns.append(f"источник {src}: {n_prev} акт. -> {by_src.get(src, 0)} ({tag}падение >30%)")

    # 3. Статус и вывод в лог
    if errors:
        status = "error"
    elif rolled_back:
        status = "rollback"
    elif warns:
        status = "warn"
    else:
        status = "ok"

    cc_summary = " | ".join(f"{cc} {len(by_cc[cc])}" for cc in sorted(by_cc.keys()))
    mode_tag = "shards" if is_shards else "legacy"
    print(f"[{mode_tag}] events: {len(ev)} | {cc_summary}")
    for cc, reason in rolled_back:
        print(f"ROLLBACK {cc}: {reason}")
    for w in warns:
        print("WARN ", w)
    for e_ in errors:
        print("ERROR", e_)

    # 4. Обновление истории метрик (только если база не провалилась)
    history = load_stats_history(args.history) if args.history else None
    week_ago_total: int | None = None
    if history is not None and status != "error":
        week_snap = find_snapshot_near(history.get("daily", []), today_d - timedelta(days=7), max_gap_days=2)
        if week_snap and week_snap.get("date") != today:
            week_ago_total = int(week_snap.get("total", 0))
        update_stats_history(
            history=history,
            today_iso=today,
            ev=ev,
            by_cc=by_cc,
            status=status,
            warns=warns,
            rolled_back=rolled_back,
            duration_sec=duration_sec,
        )
        save_stats_history(args.history, history)
        print(f"[history] Обновлён {args.history} (дней в истории: {len(history['daily'])})")

    # 5. Уведомления в Telegram (текущее + новые сайты + недельный / месячный отчёты)
    should_notify = bool(args.notify or args.always_notify)
    if should_notify:
        msg = build_telegram_report(
            status=status,
            total=len(ev),
            prev_total=prev_total,
            by_cc=by_cc,
            prev_by_cc=prev_by_cc,
            rolled_back=rolled_back,
            errors=errors,
            warns=warns,
            duration_sec=duration_sec,
            week_ago_total=week_ago_total,
        )
        send_telegram(msg)

        db_domains = collect_db_domains(ev)
        cur_cands = load_discovered_candidates(args.discovered)
        unadded = [c for c in cur_cands if c["host"] not in db_domains]
        prev_hosts = (
            {c["host"] for c in load_discovered_candidates(args.prev_discovered)}
            if args.prev_discovered and os.path.exists(args.prev_discovered)
            else set()
        )
        new_unadded = [c for c in unadded if c["host"] not in prev_hosts]
        is_saturday = today_d.weekday() == 5
        disc_msg = build_discovered_report(
            unadded=unadded,
            new_unadded=new_unadded,
            is_saturday=is_saturday,
            top_n=args.top_discovered,
        )
        if disc_msg:
            send_telegram(disc_msg)
        else:
            print(f"[discovered] к отправке ничего нет (всего недобавленных: {len(unadded)}, новых: {len(new_unadded)})")

        if history is not None and status != "error":
            history_dirty = False
            weekly_msg, week_key = build_weekly_report(
                history=history,
                today_d=today_d,
                unadded_count=len(unadded),
                force=args.force_weekly,
            )
            if weekly_msg:
                if send_telegram(weekly_msg):
                    history["last_weekly_report_iso"] = week_key
                    history_dirty = True

            monthly_msg, month_key = build_monthly_report(
                history=history,
                today_d=today_d,
                force=args.force_monthly,
            )
            if monthly_msg:
                if send_telegram(monthly_msg):
                    history["last_monthly_report_ym"] = month_key
                    history_dirty = True

            if history_dirty:
                save_stats_history(args.history, history)

    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())

