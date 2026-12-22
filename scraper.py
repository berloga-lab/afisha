#!/usr/bin/env python3
"""Точка входа сборщика MarktRadar (berloga-lab/afisha).

Примеры запуска:
  python scraper.py                    # полный сбор всех подключённых стран -> data/*.json + events.json
  python scraper.py --countries nl,be  # частичный сбор выбранных стран (остальные сохраняются из data/)
  python scraper.py --split-only       # разложить текущий events.json по шардам data/*.json без сети
"""

import argparse
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from scrapers.core import (
    BERLIN_DISTRICTS,
    COUNTRY_CONFIG,
    DATA_DIR,
    DE_FOREIGN_CITIES,
    DE_FOREIGN_TITLE_RE,
    Geocoder,
    HARD_DROP_TITLE_RE,
    KNOWN_DOMAINS,
    OUTPUT_FILE,
    TZ,
    _is_bare_aggregator_url,
    align_group_coordinates,
    apply_small_jitter,
    build_event_desc_meta,
    deduplicate_and_merge_events,
    discover_new_market_sites,
    fetch_overpass_weekly_markets,
    get_cached_tr,
    get_http_timing,
    http_get,
    is_bad_nl_title,
    is_nrw_plz,
    is_spam,
    is_weekly_farmers_market,
    load_existing_sharded_events,
    make_event_id,
    merge_city_christmas_markets,
    normalize_de_ascii,
    parse_time,
    reset_http_timing,
    save_geo_cache,
    split_existing_events_json,
    translate_batch,
    write_sharded_data,
)
from scrapers.countries import get_collectors
from scrapers.countries.benelux import parse_nl_markets
from scrapers.countries.cz_sk import parse_cz_sk_generic
from scrapers.countries.de import parse_mft
from scrapers.countries.es_pt import parse_es_pt_generic
from scrapers.countries.pl import parse_pl_generic


def run_pipeline(
    target_countries: list[str] | None = None,
    write_legacy_json: bool = False,
) -> dict:
    collectors = get_collectors()
    now_dt = datetime.now(TZ)
    today = now_dt.date()
    max_date = today + timedelta(days=120)

    if target_countries:
        selected = [c.upper() for c in target_countries if c.upper() in collectors]
    else:
        selected = list(collectors.keys())
    selected_set = set(selected)
    is_partial = selected_set != set(collectors.keys())

    reset_http_timing()
    pipeline_t0 = time.perf_counter()
    print(f"=== Старт обновления MarktRadar ({' + '.join(selected)}): {now_dt.strftime('%Y-%m-%d %H:%M %Z')} ===")

    raw_items: list[dict] = []
    source_stats: dict = {}
    country_timings: dict[str, tuple[float, int]] = {}

    def _run_country_collector(cc: str) -> tuple[str, list[dict], dict, float]:
        local_stats: dict = {}
        t0_cc = time.perf_counter()
        items = collectors[cc](today, max_date, local_stats)
        return cc, items, local_stats, round(time.perf_counter() - t0_cc, 2)

    if len(selected) <= 1:
        for cc in selected:
            try:
                _, items_cc, st_cc, dt_cc = _run_country_collector(cc)
                country_timings[cc] = (dt_cc, len(items_cc))
                raw_items.extend(items_cc)
                source_stats.update(st_cc)
            except Exception as exc:
                print(f"[err]  collector[{cc}] -> {exc}")
    else:
        max_workers = min(4, len(selected))
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {pool.submit(_run_country_collector, cc): cc for cc in selected}
            for fut in as_completed(futures):
                cc = futures[fut]
                try:
                    _, items_cc, st_cc, dt_cc = fut.result()
                    country_timings[cc] = (dt_cc, len(items_cc))
                    raw_items.extend(items_cc)
                    for sk, sv in st_cc.items():
                        if sk in source_stats and isinstance(sv, dict):
                            for mk in ("ok_urls", "total_urls", "raw_found"):
                                source_stats[sk][mk] = source_stats[sk].get(mk, 0) + sv.get(mk, 0)
                        else:
                            source_stats[sk] = sv
                except Exception as exc:
                    print(f"[err]  collector[{cc}] -> {exc}")

    osm_elapsed = 0.0
    osm_raw_count = 0
    t0_osm = time.perf_counter()
    try:
        osm_items, osm_stat = fetch_overpass_weekly_markets(
            today, days_ahead=28, target_countries=selected_set
        )
        source_stats["osm_overpass"] = osm_stat
        osm_raw_count = len(osm_items)
        raw_items.extend(osm_items)
    except Exception as exc:
        print(f"[err]  osm_overpass -> {exc}")
    osm_elapsed = round(time.perf_counter() - t0_osm, 2)

    discovered_info = {"candidates": []}
    discovered_elapsed = 0.0
    if not is_partial:
        t0_disc = time.perf_counter()
        discovered_info = discover_new_market_sites(today)
        st_disc = source_stats.setdefault("discovered_sites", {"ok_urls": 0, "total_urls": 0, "raw_found": 0})
        seen_disc_domains: set[str] = set()
        for cand in discovered_info.get("candidates", [])[:6]:
            c_url = cand.get("url", "")
            c_dom = urlparse(c_url).netloc.lower().removeprefix("www.") if c_url else ""
            if not c_url or not c_dom or c_dom in seen_disc_domains:
                continue
            if any(c_dom == kd or c_dom.endswith("." + kd) for kd in KNOWN_DOMAINS):
                continue
            c_country = (cand.get("country") or "DE").upper()
            if c_country not in selected_set:
                continue
            # Не тратим запросы на регулярные сайты без конкретных дат (для них нужен отдельный парсер)
            if cand.get("future_dates_found", 1) == 0 and cand.get("season_hints_found", 0) == 0:
                print(f"[skip] discovered ({c_dom}) -> нет конкретных дат (только регулярное расписание)")
                seen_disc_domains.add(c_dom)
                continue
            seen_disc_domains.add(c_dom)
            st_disc["total_urls"] += 1
            try:
                r_c = http_get(c_url, timeout=12)
                if r_c.status_code == 200:
                    st_disc["ok_urls"] += 1
                    c_soup = BeautifulSoup(r_c.text, "html.parser")
                    if c_country in ("NL", "BE", "LU"):
                        c_items = parse_nl_markets(
                            c_soup, "flohmarkt", c_dom, fallback_city="",
                            strict_market_filter=True, page_url=c_url, country=c_country,
                        )
                    elif c_country == "PL":
                        c_items = parse_pl_generic(
                            c_soup, "flohmarkt", c_dom, c_url, fallback_city="", strict_market=True
                        )
                    elif c_country in ("CZ", "SK"):
                        c_items = parse_cz_sk_generic(
                            c_soup, "flohmarkt", c_dom, c_country, c_url, fallback_city="", strict_market=True
                        )
                    elif c_country in ("ES", "PT"):
                        c_items = parse_es_pt_generic(
                            c_soup, "flohmarkt", c_dom, c_country, c_url, today, fallback_city="", strict_market=True
                        )
                    else:
                        c_items = parse_mft(c_soup, "flohmarkt", source_domain=c_dom, base_url=c_url)
                    st_disc["raw_found"] += len(c_items)
                    raw_items.extend(c_items)
                    print(f"[ok]   discovered ({c_dom}) -> найдено {len(c_items)}")
                time.sleep(0.2)
            except Exception:
                pass

    if not is_partial:
        discovered_elapsed = round(time.perf_counter() - t0_disc, 2)

    t0_post = time.perf_counter()
    geocoder = Geocoder(max_city_calls=180, max_street_calls=30)

    ru_texts_to_translate = []
    for it in raw_items:
        if it.get("lang_origin") == "ru":
            if it.get("title"):
                ru_texts_to_translate.append(it["title"])
            if it.get("description"):
                ru_texts_to_translate.append(it["description"])

    if ru_texts_to_translate:
        for tgt_lang in ("uk", "de", "nl"):
            if translate_batch(ru_texts_to_translate, "ru", tgt_lang, geocoder.cache):
                geocoder.dirty = True

    tr_store = geocoder.cache.get("__tr__", {})

    normalized: list[dict] = []
    seen_keys = set()
    spot_counts: dict = {}
    recurring_coords_cache: dict = {}

    for item in raw_items:
        ev_date = item["date"]
        ev_end = item.get("end_date") or ev_date
        if ev_end < today or ev_date > max_date:
            continue

        country = (item.get("country") or "DE").upper()
        if country not in selected_set:
            continue
        plz = item.get("plz", "")
        if country == "DE" and plz and not is_nrw_plz(plz):
            continue

        full_text = f"{item['title']} {item['venue']} {item.get('raw_text', '')}"
        if is_spam(full_text, title=item["title"]):
            continue

        city = item["city"].strip()
        if not city:
            continue
        if not item.get("title") or HARD_DROP_TITLE_RE.fullmatch(item["title"].strip()):
            continue
        if not item.get("time"):
            item["time"] = parse_time(f"{item.get('title', '')} {item.get('raw_text', '')}")

        if country == "DE" and city.lower() in BERLIN_DISTRICTS and (not plz or plz[:2] in ("10", "12", "13", "14")):
            if city.lower() not in (item.get("venue") or "").lower():
                item["venue"] = f"{city}, {item.get('venue', '')}".strip(", ")
            city = "Berlin"

        if (
            item["category"] == "christmas"
            and 2 <= ev_date.month <= 8
            and any(w in item["title"].lower() for w in ("weihnacht", "advent", "nikolaus", "christkind", "kerst"))
        ):
            continue

        if country == "DE":
            c_low = city.lower()
            if c_low in DE_FOREIGN_CITIES or normalize_de_ascii(c_low) in DE_FOREIGN_CITIES or DE_FOREIGN_TITLE_RE.search(item["title"]):
                continue

        norm_title = re.sub(r"\W+", "", item["title"].lower())[:26]
        dedup_key = (country, city.lower(), ev_date.isoformat(), norm_title)
        if dedup_key in seen_keys:
            continue

        norm_venue = re.sub(r"\W+", "", (item.get("venue") or "").lower())[:26]
        loc_cache_key = (country, city.lower(), norm_title, norm_venue)
        if loc_cache_key in recurring_coords_cache:
            lat, lng = recurring_coords_cache[loc_cache_key]
        else:
            coords = item.get("preset_coords") or geocoder.lookup(
                city, plz, item.get("venue", ""), country=country, title=item.get("title", "")
            )
            if not coords:
                continue
            base_lat, base_lng = coords
            if item.get("preset_coords"):
                lat, lng = round(base_lat, 5), round(base_lng, 5)
            else:
                spot_key = (round(base_lat, 3), round(base_lng, 3))
                idx = spot_counts.get(spot_key, 0)
                spot_counts[spot_key] = idx + 1
                lat, lng = apply_small_jitter(base_lat, base_lng, item["title"] + (item.get("venue") or ""), idx)
            recurring_coords_cache[loc_cache_key] = (lat, lng)

        seen_keys.add(dedup_key)

        dk, is_free, org_name = build_event_desc_meta(
            item["category"], item["indoor"], item.get("raw_text", ""), item["title"]
        )

        ev_obj = {
            "id": make_event_id(city, ev_date.isoformat(), item["title"], country=country),
            "country": country,
            "title": item["title"],
            "category": item["category"],
            "city": city,
            "venue": item["venue"],
            "date": ev_date.isoformat(),
            "time": item["time"],
            "indoor": item["indoor"],
            "lat": lat,
            "lng": lng,
            "dk": dk,
            "source": item.get("source", ""),
        }
        if item["category"] == "farmers" and is_weekly_farmers_market(item["title"], item.get("raw_text", "")):
            ev_obj["weekly"] = True
        if is_free:
            ev_obj["free"] = True
        if org_name:
            ev_obj["org"] = org_name
        if item.get("url") and not _is_bare_aggregator_url(item["url"]):
            ev_obj["u"] = re.sub(r"^https?://", "", item["url"])[:200]
        if item.get("description"):
            ev_obj["description"] = item["description"]
        if ev_end != ev_date:
            ev_obj["endDate"] = ev_end.isoformat()

        if item.get("lang_origin", "de") == "ru":
            ev_obj["title_ru"] = item["title"]
            for fld, tl in (("title_ua", "uk"), ("title_de", "de"), ("title_nl", "nl")):
                tr_v = get_cached_tr(tr_store, "ru", tl, item["title"])
                if tr_v:
                    ev_obj[fld] = tr_v
            if item["description"]:
                ev_obj["description_ru"] = item["description"]
                for fld, tl in (("description_ua", "uk"), ("description_de", "de"), ("description_nl", "nl")):
                    tr_d = get_cached_tr(tr_store, "ru", tl, item["description"])
                    if tr_d:
                        ev_obj[fld] = tr_d

        normalized.append(ev_obj)

    normalized = deduplicate_and_merge_events(normalized)
    normalized = align_group_coordinates(normalized)
    normalized = merge_city_christmas_markets(normalized)

    if geocoder.dirty:
        save_geo_cache(geocoder.cache)

    existing = load_existing_sharded_events(DATA_DIR)
    existing_future = []
    for ev in existing:
        try:
            d = date.fromisoformat(ev.get("endDate") or ev.get("date", ""))
        except ValueError:
            continue
        if d >= today:
            existing_future.append(ev)

    if is_partial:
        untouched = [ev for ev in existing_future if (ev.get("country") or "DE").upper() not in selected_set]
        normalized.extend(untouched)

    new_xmas_count = sum(1 for ev in normalized if ev.get("category") == "christmas")
    if new_xmas_count < 5 and not is_partial:
        existing_xmas = [ev for ev in existing_future if ev.get("category") == "christmas"]
        if existing_xmas:
            by_id_tmp = {ev["id"]: ev for ev in normalized}
            for ev in existing_xmas:
                by_id_tmp.setdefault(ev["id"], ev)
            normalized = list(by_id_tmp.values())

    print(f"Итого новых актуальных событий с сайтов: {len(normalized)}")

    for fb_cc, fb_cfg in COUNTRY_CONFIG.items():
        if fb_cc == "DE" or fb_cc not in selected_set:
            continue
        fb_min = fb_cfg.get("min_fallback", 5)
        new_cc_count = sum(1 for ev in normalized if (ev.get("country") or "DE").upper() == fb_cc)
        if new_cc_count < fb_min and existing_future:
            existing_cc = [
                ev for ev in existing_future
                if (ev.get("country") or "DE").upper() == fb_cc
                and not is_spam(f"{ev.get('title', '')} {ev.get('venue', '')}")
                and not is_bad_nl_title(ev.get("title", ""))
            ]
            if existing_cc:
                by_id_cc = {ev["id"]: ev for ev in normalized}
                for ev in existing_cc:
                    by_id_cc.setdefault(ev["id"], ev)
                normalized = list(by_id_cc.values())

    if len(normalized) >= 5:
        final_events = normalized
    else:
        print("[info] Мало новых событий — объединяем с актуальными из текущей базы.")
        by_id = {ev["id"]: ev for ev in existing_future}
        for ev in normalized:
            by_id[ev["id"]] = ev
        final_events = list(by_id.values())

    if not final_events and existing:
        final_events = existing

    final_events.sort(key=lambda e: (e.get("date", "9999-12-31"), e.get("city", "")))

    manifest = write_sharded_data(
        final_events=final_events,
        updated_at=now_dt.strftime("%Y-%m-%d %H:%M %Z"),
        source_stats=source_stats,
        discovered_count=len(discovered_info.get("candidates", [])),
        data_dir=DATA_DIR,
        write_legacy_events_json=write_legacy_json,
    )

    post_elapsed = round(time.perf_counter() - t0_post, 2)
    total_elapsed = round(time.perf_counter() - pipeline_t0, 2)

    print(f"\n=== Время прогона (всего {total_elapsed:.2f}s) ===")
    for cc_k, (dt_cc, cnt_cc) in sorted(country_timings.items(), key=lambda kv: kv[1][0], reverse=True):
        print(f"  {cc_k:<16s} {dt_cc:7.2f}s  (raw={cnt_cc})")
    print(f"  {'osm_overpass':<16s} {osm_elapsed:7.2f}s  (raw={osm_raw_count})")
    if not is_partial:
        print(f"  {'discovered':<16s} {discovered_elapsed:7.2f}s")
    print(
        f"  {'geo+postprocess':<16s} {post_elapsed:7.2f}s  "
        f"(nominatim city={geocoder.city_calls}, street={geocoder.street_calls})"
    )

    timing = get_http_timing()
    if timing:
        print("\n=== HTTP по хостам (топ-20 по времени) ===")
        for host, b in sorted(timing.items(), key=lambda kv: kv[1]["elapsed_sec"], reverse=True)[:20]:
            print(f"  {host:40s} calls={b['calls']:3d}  err={b['errors']:2d}  elapsed={b['elapsed_sec']:7.2f}s")

    shards_str = " | ".join(f"{cc}:{m['count']} ({m['size_kb']}KB)" for cc, m in manifest["countries"].items())
    print(f"\n=== Готово! Записано {len(final_events)} событий -> {DATA_DIR}/ [{shards_str}] ===")
    return manifest


def main():
    parser = argparse.ArgumentParser(description="MarktRadar European Market Scraper")
    parser.add_argument(
        "--countries",
        type=str,
        default="",
        help="Список кодов стран через запятую (например, de,nl). По умолчанию — все подключённые.",
    )
    parser.add_argument(
        "--split-only",
        action="store_true",
        help="Разложить существующий events.json по шардам data/<cc>.json + data/manifest.json без сетевых запросов.",
    )
    parser.add_argument(
        "--no-legacy-json",
        action="store_true",
        help="Не записывать монолитный events.json (поведение по умолчанию).",
    )
    parser.add_argument(
        "--write-legacy-json",
        action="store_true",
        help="Дополнительно записать монолитный events.json рядом с data/.",
    )
    args = parser.parse_args()

    if args.split_only:
        manifest = split_existing_events_json(OUTPUT_FILE, DATA_DIR)
        print(f"Разложено {manifest['total']} событий -> {DATA_DIR}/manifest.json ({', '.join(manifest['countries'].keys())})")
        return

    countries = [c.strip().upper() for c in args.countries.split(",") if c.strip()] if args.countries else None
    run_pipeline(target_countries=countries, write_legacy_json=bool(args.write_legacy_json and not args.no_legacy_json))


if __name__ == "__main__":
    main()

