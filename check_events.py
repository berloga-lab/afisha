#!/usr/bin/env python3
"""Автоматическая приёмка events.json. Запускать в GitHub Actions после scraper.py:
    python check_events.py [events.json] [prev_events.json]
Код возврата 1 — есть критические проблемы (workflow стоит остановить до коммита)."""
import json, re, sys, collections
from datetime import date

path = sys.argv[1] if len(sys.argv) > 1 else "events.json"
prev_path = sys.argv[2] if len(sys.argv) > 2 else None
data = json.load(open(path, encoding="utf-8"))
ev = data["events"]
today = date.today().isoformat()
errors, warns = [], []

def err(msg): errors.append(msg)
def warn(msg): warns.append(msg)

if len(ev) < 3000: err(f"слишком мало событий: {len(ev)}")
if re.search(r"Ã|â€|Â|\ufffd", json.dumps(ev, ensure_ascii=False)): err("артефакты кодировки (mojibake)")
ids = collections.Counter(e["id"] for e in ev)
if any(v > 1 for v in ids.values()): err("дубли id")
bad_geo = [e for e in ev if not e.get("lat") or not (
    (e["country"] == "DE" and 47.2 < e["lat"] < 55.1 and 5.8 < e["lng"] < 15.1) or
    (e["country"] == "NL" and 50.7 < e["lat"] < 53.7 and 3.2 < e["lng"] < 7.3))]
if bad_geo: err(f"координаты вне страны: {len(bad_geo)} (напр. {bad_geo[0]['city']})")
if any(e.get("endDate") and e["endDate"] < e["date"] for e in ev): err("endDate раньше date")
past = [e for e in ev if (e.get("endDate") or e["date"]) < today]
if past: warn(f"прошедших событий: {len(past)}")

dirty = [e for e in ev if len(e["city"]) > 34 or re.search(r"\d{3,}|flohmarkt|trödel|schwarzm|veranstalt|eintritt|kostenlos", e["city"], re.I)]
if len(dirty) > 5: err(f"грязные названия городов: {len(dirty)} (напр. {dirty[0]['city']!r})")

times = collections.Counter(e.get("time", "") for e in ev)
top_t, top_n = times.most_common(1)[0]
if top_t and top_n / len(ev) > 0.3: warn(f"подозрительно частое время {top_t!r}: {top_n/len(ev):.0%} (дефолт вместо данных?)")
if any(str(e.get("time", "")).startswith("с ") for e in ev): err("русское «с» в поле time")

urls = collections.Counter(e["u"] for e in ev if e.get("u"))
shared = [(u, n) for u, n in urls.items() if n > 3]
if shared: warn(f"одна ссылка у многих событий (возможна неверная привязка): {shared[0][0]} x{shared[0][1]}")
if any(e.get("u") and not re.match(r"^[\w.-]+\.[a-z]{2,}", e["u"]) for e in ev): err("некорректная ссылка в поле u")

by_src = collections.Counter(e["source"] for e in ev)
if prev_path:
    prev = collections.Counter(e["source"] for e in json.load(open(prev_path, encoding="utf-8"))["events"])
    for src, n_prev in prev.items():
        if n_prev >= 20 and by_src.get(src, 0) < 0.7 * n_prev:
            err(f"источник {src}: {n_prev} -> {by_src.get(src, 0)} (падение >30%)")

print(f"events: {len(ev)} | DE {sum(e['country']=='DE' for e in ev)} | NL {sum(e['country']=='NL' for e in ev)}")
for w in warns: print("WARN ", w)
for e_ in errors: print("ERROR", e_)
sys.exit(1 if errors else 0)
