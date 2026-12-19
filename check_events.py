#!/usr/bin/env python3
"""Автоматическая приёмка events.json. Запускать в GitHub Actions после scraper.py:
    python check_events.py [events.json] [prev_events.json]
Код возврата 1 — есть критические проблемы (workflow стоит остановить до коммита)."""
import collections
import json
import re
import sys
from datetime import date
from urllib.parse import urlparse

path = sys.argv[1] if len(sys.argv) > 1 else "events.json"
prev_path = sys.argv[2] if len(sys.argv) > 2 else None
data = json.load(open(path, encoding="utf-8"))
ev = data.get("events", [])
today = date.today().isoformat()
errors, warns = [], []


def err(msg):
    errors.append(msg)


def warn(msg):
    warns.append(msg)


# Новые страны (CZ, SK, PL, AT, FR, CH и т.д.) добавляются сюда одной строкой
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
}

SHARED_URL_ALLOW_PREFIXES = (
    "www.braunsmaerkte.de/",
    "donevents.nl/",
    "www.vdl.lu/",
    "agenda.esch.lu/",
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
)

# Голые домены-агрегаторы, которые не должны попадать в поле u вместо ссылки на карточку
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
}

SEASONAL_XMAS_SOURCES = {
    "christkindlmaerkte.com",
    "kerstmarkten.net",
    "kerststadvalkenburg.nl",
    "regiofreizeit.de",
    "datteln-erleben.de",
    "nrw-tourismus.de",
}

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

# 1. Базовая проверка объёма и кодировки
if len(ev) < 3000:
    err(f"слишком мало событий: {len(ev)}")

dump_str = json.dumps(ev, ensure_ascii=False)
if re.search(r"Ã[¤¶¼Ÿ©¨ª¡³º]|â€[œž™“”–—]|Â[©®°±²³´µ¶·¸¹º»¼½¾]|ï»¿|\ufffd", dump_str):
    err("артефакты кодировки (mojibake)")

# 2. Здоровье парсеров (source_health)
health = data.get("source_health") or {}
for grp, st in health.items():
    if grp == "discovered_sites" or not isinstance(st, dict):
        continue
    tot = st.get("total_urls", 0)
    ok = st.get("ok_urls", 0)
    raw = st.get("raw_found", 0)
    if tot > 0 and raw == 0:
        warn(f"source_health[{grp}]: 0 событий (ok {ok}/{tot})")
    elif grp == "osm_overpass" and ok < tot:
        warn(f"source_health[osm_overpass]: не все регионы ответили (ok {ok}/{tot}, raw {raw})")
    elif tot >= 5 and ok / tot < 0.65:
        warn(f"source_health[{grp}]: много ошибок HTTP (ok {ok}/{tot}, raw {raw})")

# 3. Дубли ID
ids = collections.Counter(e["id"] for e in ev)
if any(v > 1 for v in ids.values()):
    err("дубли id")

# 4. Координаты и пограничный пересорт стран
bad_geo = []
border_mismatch = []
for e in ev:
    lat, lng = e.get("lat"), e.get("lng")
    cc = (e.get("country") or "DE").upper()
    bounds = COUNTRY_BOUNDS.get(cc)
    if not lat or not lng:
        bad_geo.append(e)
    elif bounds:
        lat_min, lat_max, lng_min, lng_max = bounds
        if not (lat_min <= lat <= lat_max and lng_min <= lng <= lng_max):
            bad_geo.append(e)
    venue = e.get("venue") or ""
    u = (e.get("u") or "").lower()
    if cc == "DE" and (re.search(r"\b\d{4}\s?[A-Z]{2}\b", venue) or re.search(r"\.nl(?:/|$)", u)):
        border_mismatch.append(e)
    elif cc == "LU" and re.search(r"\.de(?:/|$)", u):
        border_mismatch.append(e)

if bad_geo:
    err(f"координаты вне страны: {len(bad_geo)} (напр. {bad_geo[0].get('country')}/{bad_geo[0].get('city')})")
if border_mismatch:
    warn(f"подозрительная страна на границе: {len(border_mismatch)} (напр. {border_mismatch[0].get('country')}/{border_mismatch[0].get('city')} — {border_mismatch[0].get('u')})")

# 5. Даты
if any(e.get("endDate") and e["endDate"] < e["date"] for e in ev):
    err("endDate раньше date")
past = [e for e in ev if (e.get("endDate") or e["date"]) < today]
if past:
    warn(f"прошедших событий: {len(past)}")

# 6. Города: грязь, двоеточия, ALL CAPS, разнобой регистра
dirty_cities = [
    e for e in ev
    if len(e.get("city", "")) > 38
    or ":" in e.get("city", "")
    or " OT " in e.get("city", "")
    or (e.get("city", "").isupper() and len(e.get("city", "")) > 2)
    or FAKE_CITIES_RE.match(e.get("city", "").strip())
    or re.search(r"\d{3,}|flohmarkt|trödel|schwarzm|veranstalt|eintritt|kostenlos", e.get("city", ""), re.I)
]
if len(dirty_cities) > 5:
    err(f"грязные названия городов: {len(dirty_cities)} (напр. {dirty_cities[0]['city']!r})")
elif dirty_cities:
    warn(f"единичные грязные города: {len(dirty_cities)} (напр. {dirty_cities[0]['city']!r})")

city_cases = collections.defaultdict(set)
for e in ev:
    c = (e.get("city") or "").strip()
    if c:
        city_cases[(e.get("country", "DE"), c.lower())].add(c)
case_conflicts = [sorted(v) for v in city_cases.values() if len(v) > 1]
if case_conflicts:
    warn(f"разный регистр одного города ({len(case_conflicts)} пар, напр. {case_conflicts[0]})")

# 7. Заголовки: мусор, отмены, обрывки
junk_titles = [e for e in ev if JUNK_TITLES_RE.match((e.get("title") or "").strip())]
if len(junk_titles) > 10:
    err(f"мусорные заголовки интерфейса: {len(junk_titles)} (напр. {junk_titles[0]['title']!r})")
elif junk_titles:
    warn(f"мусорные заголовки интерфейса: {len(junk_titles)} (напр. {junk_titles[0]['title']!r})")

cancelled_titles = [e for e in ev if CANCELLED_WORD_RE.search(e.get("title") or "")]
if cancelled_titles:
    warn(f"похоже на отменённое событие: {len(cancelled_titles)} (напр. {cancelled_titles[0]['title']!r})")

trunc_titles = [e for e in ev if TRUNCATED_TITLE_RE.search((e.get("title") or "").strip())]
if trunc_titles:
    warn(f"обрезанные заголовки: {len(trunc_titles)} (напр. {trunc_titles[0]['title']!r})")

# 8. Время (с защитой от пустого ev)
if ev:
    times = collections.Counter(e.get("time", "") for e in ev)
    top_t, top_n = times.most_common(1)[0]
    if top_t and top_n / len(ev) > 0.3:
        warn(f"подозрительно частое время {top_t!r}: {top_n/len(ev):.0%} (дефолт вместо данных?)")
    if any(str(e.get("time", "")).startswith("с ") for e in ev):
        err("русское «с» в поле time")

# 9. Ссылки: без шума от weekly/OSM, зато с контролем голых доменов агрегаторов
urls = collections.Counter(
    e["u"] for e in ev
    if e.get("u") and not e.get("weekly") and e.get("source") != "openstreetmap.org"
)
shared = [
    (u, n) for u, n in urls.items()
    if n > 3 and not any(u.startswith(pref) for pref in SHARED_URL_ALLOW_PREFIXES)
]
if shared:
    shared.sort(key=lambda x: -x[1])
    warn(f"одна ссылка у многих событий ({len(shared)} шт., напр. {shared[0][0]} x{shared[0][1]})")

bare_agg = []
for e in ev:
    u = e.get("u") or ""
    if u:
        if not re.match(r"^[\w.-]+\.[a-z]{2,}", u):
            err(f"некорректная ссылка в поле u: {u!r}")
            break
        parsed = urlparse("https://" + u)
        host = parsed.netloc.lower().removeprefix("www.")
        if host in BARE_AGGREGATOR_HOSTS and not parsed.path.strip("/"):
            bare_agg.append((e.get("city"), u))
if bare_agg:
    warn(f"ссылка ведёт на главную агрегатора вместо карточки: {len(bare_agg)} шт. (напр. {bare_agg[0][1]})")

# 10. Дрейф координат у повторяющихся событий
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
    warn(f"повторяющиеся события с разными координатами: {drifted} групп")

# 11. Сравнение с предыдущим запуском
by_src = collections.Counter(e.get("source", "") for e in ev)
if prev_path:
    prev_ev = json.load(open(prev_path, encoding="utf-8")).get("events", [])
    if len(prev_ev) >= 3000 and len(ev) < 0.7 * len(prev_ev):
        err(f"резкое падение общей базы: {len(prev_ev)} -> {len(ev)} (>30%)")
    prev_src = collections.Counter(e.get("source", "") for e in prev_ev)
    for src, n_prev in prev_src.items():
        if n_prev >= 20 and by_src.get(src, 0) < 0.7 * n_prev:
            tag = "сезонный спад? " if src in SEASONAL_XMAS_SOURCES else ""
            warn(f"источник {src}: {n_prev} -> {by_src.get(src, 0)} ({tag}падение >30%)")

by_cc = collections.Counter((e.get("country") or "DE").upper() for e in ev)
cc_summary = " | ".join(f"{cc} {by_cc[cc]}" for cc in sorted(by_cc.keys()))
print(f"events: {len(ev)} | {cc_summary}")
for w in warns:
    print("WARN ", w)
for e_ in errors:
    print("ERROR", e_)
sys.exit(1 if errors else 0)
