#!/usr/bin/env python3
"""Автоматическая приёмка events.json. Запускать в GitHub Actions после scraper.py:
    python check_events.py [events.json] [prev_events.json]
Код возврата 1 — есть критические проблемы (workflow стоит остановить до коммита)."""
import collections
import json
import re
import sys
from datetime import date

path = sys.argv[1] if len(sys.argv) > 1 else "events.json"
prev_path = sys.argv[2] if len(sys.argv) > 2 else None
data = json.load(open(path, encoding="utf-8"))
ev = data["events"]
today = date.today().isoformat()
errors, warns = [], []


def err(msg):
    errors.append(msg)


def warn(msg):
    warns.append(msg)


COUNTRY_BOUNDS = {
    "DE": (47.2, 55.1, 5.8, 15.1),
    "NL": (50.7, 53.7, 3.2, 7.3),
    "BE": (49.45, 51.55, 2.50, 6.45),
    "LU": (49.42, 50.22, 5.70, 6.56),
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
)

SEASONAL_XMAS_SOURCES = {
    "christkindlmaerkte.com",
    "kerstmarkten.net",
    "kerststadvalkenburg.nl",
    "regiofreizeit.de",
    "datteln-erleben.de",
    "nrw-tourismus.de",
}

FAKE_CITIES_RE = re.compile(
    r"^(?:vandaag(?:\s+gesloten.*)?|samedi|vendredi|dimanche|rommelmarkten|pina's|adresse|distance|newsletter|facebook|belgique|province|privacy)$",
    re.I,
)
JUNK_TITLES_RE = re.compile(
    r"^(?:bekijk\s+details|privacy|facebook|distance|plus\s+de\s+filtres|la\s+newsletter\b.*|\[email\s+protected\]|tous\s+les\s+(?:lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche)s?|nach\s+weihnachten\s+geöffnet\b.*)$",
    re.I,
)

if len(ev) < 3000:
    err(f"слишком мало событий: {len(ev)}")

dump_str = json.dumps(ev, ensure_ascii=False)
if re.search(r"Ã[¤¶¼Ÿ©¨ª¡³º]|â€[œž™“”–—]|Â[©®°±²³´µ¶·¸¹º»¼½¾]|ï»¿|\ufffd", dump_str):
    err("артефакты кодировки (mojibake)")

ids = collections.Counter(e["id"] for e in ev)
if any(v > 1 for v in ids.values()):
    err("дубли id")

bad_geo = []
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
if bad_geo:
    err(f"координаты вне страны: {len(bad_geo)} (напр. {bad_geo[0].get('country')}/{bad_geo[0].get('city')})")

if any(e.get("endDate") and e["endDate"] < e["date"] for e in ev):
    err("endDate раньше date")
past = [e for e in ev if (e.get("endDate") or e["date"]) < today]
if past:
    warn(f"прошедших событий: {len(past)}")

dirty_cities = [
    e for e in ev
    if len(e.get("city", "")) > 38
    or FAKE_CITIES_RE.match(e.get("city", "").strip())
    or re.search(r"\d{3,}|flohmarkt|trödel|schwarzm|veranstalt|eintritt|kostenlos", e.get("city", ""), re.I)
]
if len(dirty_cities) > 5:
    err(f"грязные названия городов: {len(dirty_cities)} (напр. {dirty_cities[0]['city']!r})")
elif dirty_cities:
    warn(f"единичные грязные города: {len(dirty_cities)} (напр. {dirty_cities[0]['city']!r})")

junk_titles = [e for e in ev if JUNK_TITLES_RE.match((e.get("title") or "").strip())]
if len(junk_titles) > 10:
    err(f"мусорные заголовки интерфейса: {len(junk_titles)} (напр. {junk_titles[0]['title']!r})")
elif junk_titles:
    warn(f"мусорные заголовки интерфейса: {len(junk_titles)} (напр. {junk_titles[0]['title']!r})")

times = collections.Counter(e.get("time", "") for e in ev)
top_t, top_n = times.most_common(1)[0]
if top_t and top_n / len(ev) > 0.3:
    warn(f"подозрительно частое время {top_t!r}: {top_n/len(ev):.0%} (дефолт вместо данных?)")
if any(str(e.get("time", "")).startswith("с ") for e in ev):
    err("русское «с» в поле time")

urls = collections.Counter(e["u"] for e in ev if e.get("u"))
shared = [
    (u, n) for u, n in urls.items()
    if n > 3 and not any(u.startswith(pref) for pref in SHARED_URL_ALLOW_PREFIXES)
]
if shared:
    shared.sort(key=lambda x: -x[1])
    warn(f"одна ссылка у многих событий ({len(shared)} шт., напр. {shared[0][0]} x{shared[0][1]})")
if any(e.get("u") and not re.match(r"^[\w.-]+\.[a-z]{2,}", e["u"]) for e in ev):
    err("некорректная ссылка в поле u")

by_rec = collections.defaultdict(set)
for e in ev:
    if e.get("spots") or e.get("weekly"):
        continue
    k = (e.get("country"), e.get("category"), (e.get("title") or "").strip().lower(), (e.get("city") or "").strip().lower(), (e.get("venue") or "").strip().lower())
    by_rec[k].add((e.get("lat"), e.get("lng")))
drifted = sum(1 for pts in by_rec.values() if len(pts) > 1)
if drifted:
    warn(f"повторяющиеся события с разными координатами: {drifted} групп")

by_src = collections.Counter(e.get("source", "") for e in ev)
if prev_path:
    prev_ev = json.load(open(prev_path, encoding="utf-8"))["events"]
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
