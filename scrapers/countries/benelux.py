"""Парсеры и сборщики мероприятий для Нидерландов (NL), Бельгии (BE) и Люксембурга (LU)."""

import json
import re
import time
from datetime import date, datetime, timedelta
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from scrapers.core import (
    BAD_TITLE_RE,
    BE_LU_LANDMARK_RE,
    BE_PLZ_CITY_RE,
    FR_NL_STREET_RE,
    GERMAN_DATE_RE,
    LU_PLZ_CITY_RE,
    NL_DASH_DATE_RE,
    NL_FOREIGN_CITY_RE,
    NL_LANDMARK_RE,
    NL_NON_TITLE_CANDIDATE_RE,
    NL_PLZ_CITY_RE,
    NL_SLASH_DATE_RE,
    NL_STREET_RE,
    TIME_RE,
    TZ,
    _extract_jsonld_event_nodes,
    _is_bare_aggregator_url,
    classify_category,
    clean_be_city,
    clean_lu_city,
    clean_nl_city,
    clean_nl_title,
    detect_indoor,
    event_link,
    find_known_be_city_in_text,
    find_known_lu_city_in_text,
    find_known_nl_city_in_text,
    http_get,
    is_bad_nl_title,
    is_spam,
    jsonld_event_url,
    load_existing_sharded_events,
    parse_date_span,
    parse_time,
    sanitize_title,
)
from scrapers.countries.benelux_data import (
    BE_SOURCES,
    LU_SOURCES,
    MANUAL_BE_LU_EVENTS,
    MANUAL_NL_EVENTS,
    NL_SOURCES,
)

# Приграничные города и соседние страны, которые часто попадают в кросс-граничные афиши Люксембурга
LU_FOREIGN_CITY_RE = re.compile(
    r"\b(?:"
    r"trier|saarlouis|saarbrücken|saarbruecken|merzig|bitburg|perl|konz|wittlich|prüm|pruem|daun|kaiserslautern|koblenz|"
    r"metz|thionville|longwy|amnéville|amneville|nancy|yutz|audun-le-tiche|villerupt|hayange|forbach|sarreguemines|cattenom|sierck-les-bains|"
    r"arlon|bastogne|virton|aubange|messancy|athus|martelange|habay|florenville|étalle|etalle|houffalize|"
    r"deutschland|germany|allemagne|frankreich|france|belgien|belgium|belgique"
    r")\b",
    re.I,
)


def parse_nl_markets(soup: BeautifulSoup, default_cat: str, source_domain: str, fallback_city: str = "", strict_market_filter: bool = False, page_url: str = "", country: str = "NL") -> list[dict]:
    """Универсальный парсер барахолок, ярмарок и рождественских рынков Бенилюкса (NL / BE / LU)."""
    country = (country or "NL").upper()
    results = []
    seen_local = set()
    seen_url_date = set()
    ref_year = datetime.now(TZ).year
    base_u = page_url or f"https://{source_domain}/"
    if country == "BE":
        find_city_fn = find_known_be_city_in_text
        clean_city_fn = clean_be_city
        plz_re = BE_PLZ_CITY_RE
        street_re = FR_NL_STREET_RE
        lm_re = BE_LU_LANDMARK_RE
        def_prefix_map = {"christmas": "Kerstmarkt", "kids": "Kinderbeurs", "farmers": "Boerenmarkt", "craft": "Ambachtsmarkt", "fair": "Braderie"}
        def_floh_prefix = "Brocante" if any(k in source_domain for k in ("brocante", "brocabrac", "quefaire")) else "Rommelmarkt"
    elif country == "LU":
        find_city_fn = find_known_lu_city_in_text
        clean_city_fn = clean_lu_city
        plz_re = LU_PLZ_CITY_RE
        street_re = FR_NL_STREET_RE
        lm_re = BE_LU_LANDMARK_RE
        def_prefix_map = {"christmas": "Marché de Noël", "kids": "Bourse aux jouets", "farmers": "Marché fermier", "craft": "Marché artisanal", "fair": "Marché"}
        def_floh_prefix = "Brocante"
    else:
        find_city_fn = find_known_nl_city_in_text
        clean_city_fn = clean_nl_city
        plz_re = NL_PLZ_CITY_RE
        street_re = NL_STREET_RE
        lm_re = NL_LANDMARK_RE
        def_prefix_map = {"christmas": "Kerstmarkt", "kids": "Kinderbeurs", "farmers": "Boerenmarkt", "craft": "Ambachtsmarkt"}
        def_floh_prefix = "Rommelmarkt"

    # 1. Проверяем JSON-LD Event (visitzuidlimburg.nl, kerststadvalkenburg.nl и др.)
    for script_tag in soup.find_all("script", type="application/ld+json"):
        try:
            raw_json = script_tag.string or script_tag.get_text()
            if not raw_json:
                continue
            data = json.loads(raw_json)
            for node in _extract_jsonld_event_nodes(data):
                if not isinstance(node, dict):
                    continue
                if "Event" not in str(node.get("@type", "")):
                    continue
                raw_title = re.sub(r"\s+", " ", str(node.get("name", ""))).strip()
                desc = re.sub(r"\s+", " ", str(node.get("description", ""))).strip()
                combined = f"{raw_title} {desc}"
                if len(raw_title) < 4 or is_spam(combined, title=raw_title) or (country == "NL" and NL_FOREIGN_CITY_RE.search(raw_title)) or (country == "LU" and LU_FOREIGN_CITY_RE.search(combined)):
                    continue

                start_raw = str(node.get("startDate", ""))[:10]
                end_raw = str(node.get("endDate", ""))[:10] or start_raw
                try:
                    start_d = date.fromisoformat(start_raw)
                    end_d = date.fromisoformat(end_raw)
                except ValueError:
                    continue

                loc_obj = node.get("location") or {}
                loc_name = loc_obj.get("name", "") if isinstance(loc_obj, dict) else ""
                addr_obj = loc_obj.get("address", {}) if isinstance(loc_obj, dict) else {}
                city_cand = ""
                plz_cand = ""
                street_str = ""
                if isinstance(addr_obj, dict):
                    city_cand = str(addr_obj.get("addressLocality", "")).strip()
                    plz_cand = str(addr_obj.get("postalCode", "")).strip()
                    street_str = str(addr_obj.get("streetAddress", "")).strip()
                else:
                    street_str = str(addr_obj)

                city = clean_city_fn(find_city_fn(f"{city_cand} {loc_name} {combined}") or city_cand or fallback_city)
                if not city:
                    continue

                cleaned_j = clean_nl_title(raw_title, city)
                if is_bad_nl_title(cleaned_j):
                    continue
                cat = classify_category(combined, "" if strict_market_filter else default_cat, title=cleaned_j)
                if not cat:
                    continue
                def_prefix = def_prefix_map.get(cat, def_floh_prefix)
                title = sanitize_title(cleaned_j, city, default_prefix=def_prefix)
                venue_parts = [p for p in [loc_name, street_str, f"{plz_cand} {city}".strip()] if p]
                venue = ", ".join(dict.fromkeys(venue_parts))[:120]
                time_str = parse_time(f"{node.get('startDate', '')} {combined}", default_time="10:00 – 17:00")

                ev_url_ld = jsonld_event_url(node, base_u)
                norm_u_ld = ev_url_ld.rstrip("/").lower() if ev_url_ld and ev_url_ld.rstrip("/") != base_u.rstrip("/") else ""
                u_key_ld = (norm_u_ld, start_d.isoformat()) if norm_u_ld else None
                local_key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
                if local_key not in seen_local and not (u_key_ld and u_key_ld in seen_url_date):
                    seen_local.add(local_key)
                    if u_key_ld:
                        seen_url_date.add(u_key_ld)
                    results.append({
                        "title": title,
                        "city": city,
                        "country": country,
                        "plz": plz_cand,
                        "venue": venue,
                        "date": start_d,
                        "end_date": end_d if end_d >= start_d else start_d,
                        "time": time_str,
                        "indoor": detect_indoor(combined),
                        "category": cat,
                        "description": "",
                        "source": source_domain,
                        "url": ev_url_ld,
                        "raw_text": combined[:400],
                    })
        except Exception:
            continue

    # 2. Разбор HTML-карточек, таблиц и ссылок-карточек с отслеживанием заголовков дат дня
    current_date = None
    for block in soup.find_all(["h1", "h2", "h3", "h4", "h5", "time", "article", "li", "tr", "div", "a"]):
        raw_multiline = block.get_text("\n", strip=True)
        text = re.sub(r"\s+", " ", raw_multiline).strip()
        if not text:
            continue

        # Обновляем текущую дату дня, если встретили заголовок даты (например, "Zaterdag 19 december 2026")
        if len(text) <= 75 and (block.name in ("h1", "h2", "h3", "h4", "h5", "time") or not block.find(["h2", "h3", "h4"])):
            d_head, _ = parse_date_span(text, ref_year, max_span_days=120)
            if d_head:
                current_date = d_head
                if block.name in ("h1", "h2", "h3", "h4", "h5", "time") and len(text) <= 50:
                    continue

        if block.name not in ("article", "li", "tr", "div", "a"):
            continue
        if len(text) < 20 or len(text) > 950:
            continue
        # Пропускаем общие контейнеры списка (несколько карточек внутри одного div)
        if len(block.find_all(["h2", "h3", "h4"])) > 2:
            continue
        if block.name == "div" and (len(block.find_all("article")) > 1 or len(block.find_all("li")) > 2):
            continue
        low_text = text.lower()
        if is_spam(text) or any(w in low_text for w in ("geannuleerd", "afgelast", "abgesagt", "annulé", "annulee", "entfällt")):
            continue
        if country == "LU" and LU_FOREIGN_CITY_RE.search(text):
            continue

        start_d, end_d = parse_date_span(text, ref_year, max_span_days=120)
        if not start_d and current_date:
            start_d = end_d = current_date
        if not start_d:
            continue

        plz = ""
        plz_city = ""
        m_nl_plz = plz_re.search(text)
        if m_nl_plz:
            plz = m_nl_plz.group(1).strip()
            plz_city = clean_city_fn(m_nl_plz.group(2))

        title_hint_city = ""
        raw_title = ""
        for tag in block.find_all(["h1", "h2", "h3", "h4", "strong", "a"]):
            cand = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip(" *|/:;-·")
            if len(cand) < 4 or len(cand) > 160:
                continue
            if GERMAN_DATE_RE.fullmatch(cand) or NL_DASH_DATE_RE.fullmatch(cand) or NL_SLASH_DATE_RE.fullmatch(cand) or TIME_RE.fullmatch(cand):
                continue
            if BAD_TITLE_RE.fullmatch(cand) or re.search(r"\bmeer\s+informatie\b", cand, re.I):
                continue
            if NL_NON_TITLE_CANDIDATE_RE.fullmatch(cand):
                continue
            if country == "NL" and NL_FOREIGN_CITY_RE.search(cand):
                raw_title = "__FOREIGN__"
                break
            t_city = find_city_fn(cand)
            cand_cleaned = clean_nl_title(cand, t_city or plz_city or fallback_city)
            if len(cand_cleaned) >= 4 and not is_bad_nl_title(cand_cleaned) and not NL_NON_TITLE_CANDIDATE_RE.fullmatch(cand_cleaned):
                raw_title = cand_cleaned
                title_hint_city = t_city
                break

        if raw_title == "__FOREIGN__":
            continue

        city = clean_city_fn(title_hint_city or plz_city or find_city_fn(text) or fallback_city)
        if not city:
            continue

        if not raw_title:
            for ln_item in [x.strip() for x in raw_multiline.splitlines() if x.strip()]:
                if len(ln_item) >= 4 and len(ln_item) <= 160:
                    if BAD_TITLE_RE.fullmatch(ln_item) or NL_NON_TITLE_CANDIDATE_RE.fullmatch(ln_item) or re.search(r"\bmeer\s+informatie\b", ln_item, re.I) or ln_item.lower() == city.lower():
                        continue
                    if parse_date_span(ln_item, ref_year)[0] and len(ln_item) < 32:
                        continue
                    c_ln = clean_nl_title(ln_item, city)
                    if len(c_ln) >= 4 and not is_bad_nl_title(c_ln) and not NL_NON_TITLE_CANDIDATE_RE.fullmatch(c_ln):
                        raw_title = c_ln
                        break

        if not raw_title and block.name == "a":
            lines_a = [ln.strip() for ln in raw_multiline.splitlines() if ln.strip()]
            for ln_a in lines_a:
                if len(ln_a) >= 4 and not NL_NON_TITLE_CANDIDATE_RE.fullmatch(ln_a) and not parse_date_span(ln_a, ref_year)[0] and ln_a.lower() != city.lower():
                    raw_title = ln_a
                    break

        if not raw_title and "rommelmarkten.be" in source_domain:
            blk_url = event_link(block, base_u)
            m_slug = re.search(r"/rommelmarkt/\d+/([^/?#]+)", blk_url)
            if m_slug:
                slug_t = re.sub(r"-+", " ", m_slug.group(1)).strip().capitalize()
                if len(slug_t) >= 4:
                    raw_title = slug_t
        if not raw_title:
            if not strict_market_filter and default_cat == "flohmarkt":
                raw_title = f"{def_floh_prefix} {city}"
            else:
                continue

        cleaned_t = clean_nl_title(raw_title, city)
        if is_bad_nl_title(cleaned_t) or NL_NON_TITLE_CANDIDATE_RE.fullmatch(cleaned_t):
            if not strict_market_filter and default_cat == "flohmarkt":
                cleaned_t = f"{def_floh_prefix} {city}"
            else:
                continue
        combined = f"{cleaned_t} {text}"
        cat = classify_category(combined, "" if strict_market_filter else default_cat, title=cleaned_t)
        if not cat:
            continue
        def_prefix = def_prefix_map.get(cat, def_floh_prefix)
        title = sanitize_title(cleaned_t, city, default_prefix=def_prefix)

        nl_street = ""
        m_st = street_re.search(text)
        if m_st:
            nl_street = m_st.group(1).strip()
        nl_lm = ""
        m_lm = lm_re.search(text)
        if m_lm:
            cand_lm = m_lm.group(1).strip()
            if not (city.lower() != "valkenburg" and any(v in cand_lm.lower() for v in ("gemeentegrot", "fluweelengrot", "mergelrijk", "valkenburg"))):
                nl_lm = cand_lm

        venue_parts = []
        if nl_lm and nl_lm.lower() not in city.lower():
            venue_parts.append(nl_lm)
        if nl_street and nl_street.lower() not in city.lower():
            venue_parts.append(nl_street)
        venue_parts.append(f"{plz} {city}".strip())
        venue = ", ".join(dict.fromkeys(venue_parts))[:120]

        def_time = "11:00 – 20:00" if cat == "christmas" else "09:30 – 16:30"
        raw_ev_u = event_link(block, base_u) or ("" if _is_bare_aggregator_url(base_u) else base_u)
        if (
            ("donevents.nl/product/" in raw_ev_u.lower() and city.lower().split()[0] not in raw_ev_u.lower())
            or (country == "LU" and re.search(r"\.de(?:/|$)", raw_ev_u.lower()))
        ):
            ev_u = base_u
        else:
            ev_u = raw_ev_u

        norm_u = ev_u.rstrip("/").lower() if ev_u and ev_u.rstrip("/") != base_u.rstrip("/") else ""
        u_key = (norm_u, start_d.isoformat()) if norm_u else None
        local_key = (city.lower(), start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:26])
        if local_key in seen_local or (u_key and u_key in seen_url_date):
            continue
        seen_local.add(local_key)
        if u_key:
            seen_url_date.add(u_key)

        results.append({
            "title": title,
            "city": city,
            "country": country,
            "plz": plz,
            "venue": venue,
            "date": start_d,
            "end_date": end_d or start_d,
            "time": parse_time(raw_multiline, default_time=def_time),
            "indoor": detect_indoor(combined),
            "category": cat,
            "description": "",
            "source": source_domain,
            "url": ev_u,
            "raw_text": text[:400],
        })

    return results




def _restore_cached_benelux_events(
    target_cc: str,
    truly_failed: set[str],
    today: date,
    max_date: date,
) -> list[dict]:
    """Подхватывает актуальные события из прошлой базы для доменов, не вернувших ни одного события."""
    if not truly_failed:
        return []
    restored: list[dict] = []
    try:
        prev_events = load_existing_sharded_events()
        kept_by_src: dict[str, int] = {}
        for pev in prev_events:
            if (pev.get("country") or "DE").upper() != target_cc:
                continue
            psrc = (pev.get("source") or "").lower().removeprefix("www.")
            if psrc not in truly_failed:
                continue
            if pev.get("weekly") or pev.get("spots") or pev.get("dk") == "xmas_city":
                continue
            try:
                p_start = date.fromisoformat(str(pev.get("date", ""))[:10])
                p_end = date.fromisoformat(str(pev.get("endDate") or pev.get("date", ""))[:10])
            except ValueError:
                continue
            if p_end < today or p_start > max_date:
                continue
            p_u = str(pev.get("u") or "").strip()
            if p_u and not p_u.startswith(("http://", "https://")):
                p_u = "https://" + p_u
            item = {
                "title": pev.get("title") or "",
                "city": pev.get("city") or "",
                "country": target_cc,
                "plz": "",
                "venue": pev.get("venue") or pev.get("city") or "",
                "date": p_start,
                "end_date": p_end,
                "time": pev.get("time") or "",
                "indoor": bool(pev.get("indoor")),
                "category": pev.get("category") or "flohmarkt",
                "description": pev.get("description") or "",
                "source": psrc,
                "url": p_u,
                "raw_text": pev.get("title") or "",
            }
            if pev.get("lat") is not None and pev.get("lng") is not None:
                item["preset_coords"] = (float(pev["lat"]), float(pev["lng"]))
            restored.append(item)
            kept_by_src[psrc] = kept_by_src.get(psrc, 0) + 1
        for k_src, k_cnt in sorted(kept_by_src.items()):
            print(f"[keep] {target_cc.lower()}_market ({k_src}) -> сохранено {k_cnt} актуальных событий из прошлой базы")
    except Exception as exc:
        print(f"[warn] Не удалось подхватить кэш {target_cc} для {sorted(truly_failed)}: {exc}")
    return restored


def collect_nl(today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает сырые события по Нидерландам (NL)."""
    raw_items: list[dict] = []
    # 2b. Источники по Нидерландам (Лимбург / Валкенбюрг, рождественские рынки, все провинции NL)
    st_nl = source_stats.setdefault("nl_sources", {"ok_urls": 0, "total_urls": 0, "raw_found": 0})
    visited_nl_sub_urls = {u for _, _, u, _ in NL_SOURCES}
    succeeded_domains: set[str] = set()
    failed_domains: set[str] = set()

    for nl_mode, nl_cat, nl_url, nl_fallback_city in NL_SOURCES:
        st_nl["total_urls"] += 1
        use_strict = nl_mode == "nl_market_strict"
        domain = urlparse(nl_url).netloc.lower().removeprefix("www.")
        try:
            resp = http_get(nl_url, timeout=22)
            if resp is not None and resp.status_code == 200:
                st_nl["ok_urls"] += 1
                nl_soup = BeautifulSoup(resp.text, "html.parser")
                nl_items = parse_nl_markets(
                    nl_soup,
                    nl_cat,
                    domain,
                    fallback_city=nl_fallback_city,
                    strict_market_filter=use_strict,
                    page_url=nl_url,
                )
                # Заходим на внутренние страницы событий только для сайтов, где список требует добора подстраниц
                if any(k in domain for k in ("valkenburg", "rommelmarkten", "vlooienmarkten", "animo", "snuffelmarkt", "bb-evenementen")):
                    sub_links = []
                    for a_tag in nl_soup.find_all("a", href=True):
                        href_s = a_tag["href"]
                        low_s = href_s.lower()
                        if any(sk in low_s for sk in ("kerst", "grot", "markt", "event", "agenda", "valkenburg", "maastricht", "heerlen", "roermond", "venlo")):
                            full_s = urljoin(nl_url, href_s).split("#")[0]
                            if urlparse(full_s).netloc.endswith(domain) and full_s not in visited_nl_sub_urls and full_s not in sub_links:
                                sub_links.append(full_s)
                    for sub_u in sub_links[:15]:
                        visited_nl_sub_urls.add(sub_u)
                        try:
                            r_sub = http_get(sub_u, timeout=12)
                            if r_sub is not None and r_sub.status_code == 200:
                                sub_city = nl_fallback_city or find_known_nl_city_in_text(sub_u)
                                nl_items.extend(
                                    parse_nl_markets(
                                        BeautifulSoup(r_sub.text, "html.parser"),
                                        nl_cat,
                                        domain,
                                        fallback_city=sub_city,
                                        page_url=sub_u,
                                    )
                                )
                            time.sleep(0.15)
                        except Exception:
                            pass
                if nl_items:
                    succeeded_domains.add(domain)
                else:
                    failed_domains.add(domain)
                st_nl["raw_found"] += len(nl_items)
                raw_items.extend(nl_items)
                print(f"[ok]   nl_market ({nl_url}) -> найдено {len(nl_items)}")
            else:
                failed_domains.add(domain)
                print(f"[skip] nl_market ({nl_url}) -> HTTP {resp.status_code if resp is not None else 'ERR'}")
        except Exception as exc:
            failed_domains.add(domain)
            print(f"[err]  nl_market ({nl_url}) -> {exc}")
        time.sleep(0.25)

    raw_items.extend(_restore_cached_benelux_events("NL", failed_domains - succeeded_domains, today, max_date))

    # 2c. Вручную проверенные события по Нидерландам
    manual_nl_urls = {
        "das-andere-holland.de": "https://www.das-andere-holland.de/weihnachten/weihnachtsmarkte-in-holland",
        "kerstmarkten.net": "https://www.kerstmarkten.net/nederland/",
        "uitzinnig.nl": "https://www.uitzinnig.nl/kerstmarkten.aspx",
        "iamsterdam.com": "https://www.iamsterdam.com/uit/agenda",
        "visitoost.nl": "https://www.visitoost.nl/",
        "anwb.nl": "https://www.anwb.nl/",
        "rodi.nl": "https://www.rodi.nl/",
        "bartsboekje.com": "https://www.bartsboekje.com/",
        "yourlittleblackbook.me": "https://www.yourlittleblackbook.me/",
        "reischeck.nl": "https://www.reischeck.nl/",
    }
    for m_city, m_title, m_venue, m_cat, m_indoor, m_time, m_start, m_end, m_src in MANUAL_NL_EVENTS:
        try:
            m_start_d = date.fromisoformat(m_start)
            m_end_d = date.fromisoformat(m_end)
        except (ValueError, TypeError) as exc:
            print(f"[warn] MANUAL_NL_EVENTS: некорректная дата для '{m_title}' ({m_start}..{m_end}): {exc}")
            continue
        if m_end_d < m_start_d:
            m_end_d = m_start_d
        raw_items.append({
            "title": m_title,
            "city": m_city,
            "country": "NL",
            "plz": "",
            "venue": m_venue,
            "date": m_start_d,
            "end_date": m_end_d,
            "time": m_time,
            "indoor": m_indoor,
            "category": m_cat,
            "description": "",
            "source": m_src,
            "url": manual_nl_urls.get(m_src, f"https://{m_src}/"),
            "raw_text": m_title,
        })

    return raw_items


def _collect_be_or_lu(target_cc: str, today: date, max_date: date, source_stats: dict) -> list[dict]:
    """Собирает сырые события для Бельгии (BE) или Люксембурга (LU)."""
    raw_items: list[dict] = []
    succeeded_domains: set[str] = set()
    failed_domains: set[str] = set()
    if target_cc == "BE":
        b_configs = ((
            "BE",
            "be_sources",
            BE_SOURCES,
            ("rommelmarkten.be", "brocantes.be", "quefaire.be"),
            ("rommelmarkt", "brocantes/", "marches-de-noel", "marches-artisanaux", "kerstmarkt", "antwerpen", "gent", "brugge", "brussel"),
        ),)
    else:
        b_configs = ((
            "LU",
            "lu_sources",
            LU_SOURCES,
            (),
            (),
        ),)

    for b_country, b_stat_key, b_sources, b_sub_domains, b_sub_kw in b_configs:
        st_b = source_stats.setdefault(b_stat_key, {"ok_urls": 0, "total_urls": 0, "raw_found": 0})
        visited_b_sub = {u for _, _, u, _ in b_sources}
        find_b_city = find_known_be_city_in_text if b_country == "BE" else find_known_lu_city_in_text
        for b_mode, b_cat, b_url, b_fallback_city in b_sources:
            st_b["total_urls"] += 1
            use_strict_b = b_mode.endswith("_strict")
            domain = urlparse(b_url).netloc.lower().removeprefix("www.")
            try:
                resp = http_get(b_url, timeout=18)
                if resp is not None and resp.status_code == 200:
                    st_b["ok_urls"] += 1
                    b_soup = BeautifulSoup(resp.text, "html.parser")
                    b_items = parse_nl_markets(
                        b_soup, b_cat, domain,
                        fallback_city=b_fallback_city,
                        strict_market_filter=use_strict_b,
                        page_url=b_url, country=b_country,
                    )
                    if any(sd in domain for sd in b_sub_domains):
                        sub_links_b = []
                        for a_tag in b_soup.find_all("a", href=True):
                            href_s = a_tag["href"]
                            low_s = href_s.lower()
                            if any(sk in low_s for sk in b_sub_kw) and not low_s.endswith(".shtml") and "privacyverklaring" not in low_s and "email-protection" not in low_s:
                                full_s = urljoin(b_url, href_s).split("#")[0]
                                if urlparse(full_s).netloc.endswith(domain) and full_s not in visited_b_sub and full_s not in sub_links_b:
                                    sub_links_b.append(full_s)
                        for sub_u in sub_links_b[:8]:
                            visited_b_sub.add(sub_u)
                            try:
                                r_sub = http_get(sub_u, timeout=12)
                                if r_sub is not None and r_sub.status_code == 200:
                                    sub_city = b_fallback_city or find_b_city(sub_u)
                                    b_items.extend(
                                        parse_nl_markets(
                                            BeautifulSoup(r_sub.text, "html.parser"),
                                            b_cat, domain,
                                            fallback_city=sub_city,
                                            strict_market_filter=use_strict_b,
                                            page_url=sub_u, country=b_country,
                                        )
                                    )
                                time.sleep(0.15)
                            except Exception:
                                pass
                    if b_items:
                        succeeded_domains.add(domain)
                    else:
                        failed_domains.add(domain)
                    st_b["raw_found"] += len(b_items)
                    raw_items.extend(b_items)
                    print(f"[ok]   {b_country.lower()}_market ({b_url}) -> найдено {len(b_items)}")
                else:
                    failed_domains.add(domain)
                    print(f"[skip] {b_country.lower()}_market ({b_url}) -> HTTP {resp.status_code if resp is not None else 'ERR'}")
            except Exception as exc:
                failed_domains.add(domain)
                print(f"[err]  {b_country.lower()}_market ({b_url}) -> {exc}")
            time.sleep(0.25)

    raw_items.extend(_restore_cached_benelux_events(target_cc, failed_domains - succeeded_domains, today, max_date))

    for m_cc, m_city, m_title, m_venue, m_cat, m_indoor, m_time, m_start, m_end, m_src, m_url in MANUAL_BE_LU_EVENTS:
        if m_cc != target_cc:
            continue
        try:
            m_start_d = date.fromisoformat(m_start)
            m_end_d = date.fromisoformat(m_end)
        except (ValueError, TypeError) as exc:
            print(f"[warn] MANUAL_BE_LU_EVENTS: некорректная дата для '{m_title}' ({m_start}..{m_end}): {exc}")
            continue
        if m_end_d < m_start_d:
            m_end_d = m_start_d
        raw_items.append({
            "title": m_title, "city": m_city, "country": m_cc, "plz": "", "venue": m_venue,
            "date": m_start_d, "end_date": m_end_d,
            "time": m_time, "indoor": m_indoor, "category": m_cat, "description": "",
            "source": m_src, "url": m_url, "raw_text": m_title,
        })

    be_lu_weekly = [
        ("LU", "Luxembourg", "Stater Maart (Marché hebdomadaire)", "Place Guillaume II (Knuedler), Luxembourg", "farmers", 2, "07:30 – 14:00", "vdl.lu", "https://www.vdl.lu/fr/visiter/loisirs-et-divertissement/marches-et-brocantes/marches-de-la-ville"),
        ("LU", "Luxembourg", "Stater Maart (Marché hebdomadaire)", "Place Guillaume II (Knuedler), Luxembourg", "farmers", 5, "07:30 – 14:00", "vdl.lu", "https://www.vdl.lu/fr/visiter/loisirs-et-divertissement/marches-et-brocantes/marches-de-la-ville"),
        ("LU", "Luxembourg", "Floumaart — Brocante Place d'Armes", "Place d'Armes, Luxembourg", "flohmarkt", 5, "08:00 – 18:00", "vdl.lu", "https://www.vdl.lu/fr/visiter/loisirs-et-divertissement/marches-et-brocantes/marches-de-la-ville"),
        ("LU", "Esch-sur-Alzette", "Marché hebdomadaire d'Esch-sur-Alzette", "Place de l'Hôtel de Ville, Esch-sur-Alzette", "farmers", 1, "07:30 – 13:00", "esch.lu", "https://agenda.esch.lu/"),
        ("LU", "Esch-sur-Alzette", "Marché hebdomadaire d'Esch-sur-Alzette", "Place de l'Hôtel de Ville, Esch-sur-Alzette", "farmers", 4, "07:30 – 13:00", "esch.lu", "https://agenda.esch.lu/"),
        ("LU", "Dudelange", "Marché hebdomadaire de Dudelange", "Place de l'Hôtel de Ville, Dudelange", "farmers", 3, "08:00 – 12:30", "dudelange.lu", "https://www.dudelange.lu/"),
        ("LU", "Ettelbruck", "Marché hebdomadaire d'Ettelbruck", "Place de la Libération, Ettelbruck", "farmers", 4, "07:30 – 12:30", "ettelbruck.lu", "https://ettelbruck.lu/"),
        ("LU", "Diekirch", "Marché hebdomadaire de Diekirch", "Place Guillaume, Diekirch", "farmers", 1, "07:30 – 12:30", "diekirch.lu", "https://www.diekirch.lu/"),
        ("BE", "Brussel", "Vlooienmarkt Vossenplein / Jeu de Balle", "Place du Jeu de Balle, Brussel", "flohmarkt", 5, "06:00 – 15:00", "bruxelles.be", "https://www.bruxelles.be/"),
        ("BE", "Brussel", "Vlooienmarkt Vossenplein / Jeu de Balle", "Place du Jeu de Balle, Brussel", "flohmarkt", 6, "06:00 – 15:00", "bruxelles.be", "https://www.bruxelles.be/"),
        ("BE", "Tongeren", "Antiek- en Brocantemarkt Tongeren", "Leopoldwal & Veemarkt, Tongeren", "flohmarkt", 6, "07:00 – 13:00", "tongeren.be", "https://www.tongeren.be/"),
        ("BE", "Liège", "Marché de la Batte", "Quai de la Batte, Liège", "farmers", 6, "08:00 – 14:30", "liege.be", "https://www.liege.be/"),
        ("BE", "Antwerpen", "Vogelenmarkt Antwerpen", "Theaterplein, Antwerpen", "farmers", 6, "08:00 – 13:00", "antwerpen.be", "https://www.antwerpen.be/"),
    ]
    for w_cc, w_city, w_title, w_venue, w_cat, w_dow, w_time, w_src, w_url in be_lu_weekly:
        if w_cc != target_cc:
            continue
        if not isinstance(w_dow, int) or not (0 <= w_dow <= 6):
            print(f"[warn] be_lu_weekly: некорректный день недели ({w_dow}) для '{w_title}'")
            continue
        for offset in range(28):
            d_cand = today + timedelta(days=offset)
            if d_cand.weekday() == w_dow:
                raw_items.append({
                    "title": w_title, "city": w_city, "country": w_cc, "plz": "", "venue": w_venue,
                    "date": d_cand, "end_date": d_cand, "time": w_time, "indoor": False,
                    "category": w_cat, "weekly": True, "description": "",
                    "source": w_src, "url": w_url, "raw_text": w_title,
                })
    return raw_items


def collect_be(today: date, max_date: date, source_stats: dict) -> list[dict]:
    return _collect_be_or_lu("BE", today, max_date, source_stats)


def collect_lu(today: date, max_date: date, source_stats: dict) -> list[dict]:
    return _collect_be_or_lu("LU", today, max_date, source_stats)

