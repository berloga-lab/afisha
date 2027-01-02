"""Общее ядро сборщика MarktRadar:
HTTP-клиент, очистка заголовков/дат/времени, классификация, геокодер, OSM Overpass,
дедупликация, кластеризация рождественских ярмарок и экспорт шардов data/<cc>.json.
"""

import hashlib
import html
import json
import math
import os
import re
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, unquote, urljoin, urlparse
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter

# Принудительно используем IPv4: на раннерах GitHub Actions IPv6 часто не маршрутизируется,
# из-за чего чешские/словацкие сайты с AAAA-записями (trhovka.sk, ceskotvori.cz, burzavhradci.cz, antikmedia.sk)
# падают с "[Errno 101] Network is unreachable" или виснут по ConnectTimeoutError.
try:
    import urllib3.util.connection as _urllib3_cn
    _urllib3_cn.allowed_gai_family = lambda: socket.AF_INET
except Exception:
    pass

from scrapers.countries.de_data import (
    ALL_DE_PLZ_PREFIXES,
    BERLIN_DISTRICTS,
    CITY_COORDS,
    DE_FOREIGN_CITIES,
    DE_FOREIGN_TITLE_RE,
    DE_PLZ2_COORDS,
    INVALID_DE_PLZ2,
    LOCAL_PLZ3_PREFIXES,
    MAJOR_DE_PLZ_SET,
    NRW_PLZ3_COORDS,
    NRW_PLZ_PREFIXES,
    NRW_PLZ_SET,
    RU_TO_DE_CITY,
)
from scrapers.countries.benelux_data import (
    BE_CITY_CANONICAL,
    BE_CITY_COORDS,
    BE_PLZ2_COORDS,
    LU_CITY_CANONICAL,
    LU_CITY_COORDS,
    LU_PLZ1_COORDS,
    NL_CANONICAL_CITY_CASE,
    NL_CITY_COORDS,
    NL_PLZ2_COORDS,
)

TZ = ZoneInfo("Europe/Berlin")
OUTPUT_FILE = "events.json"
DATA_DIR = "data"
MANIFEST_FILE = os.path.join(DATA_DIR, "manifest.json")
GEO_CACHE_FILE = "geo_cache.json"
DISCOVERED_SOURCES_FILE = "discovered_sources.json"
OSM_MARKETS_CACHE_FILE = "osm_markets_cache.json"


HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "de-DE,de;q=0.9,ru;q=0.8,en;q=0.7",
}

_THREAD_LOCAL = threading.local()
_HOST_RATE_LOCK = threading.Lock()
_HOST_LAST_REQ: dict[str, float] = {}
# Минимальный интервал между запросами к одному хосту (общий для всех потоков),
# чтобы многопоточный обход не вызывал HTTP 429 Too Many Requests.
_HOST_MIN_INTERVAL = {
    "meine-flohmarkt-termine.de": 0.65,
    "marktcom.de": 0.25,
    "krencky24.de": 0.25,
}

# === HTTP TIMING (замер времени по хостам) ===
_HOST_TIMING_LOCK = threading.Lock()
_HOST_TIMING: dict[str, dict] = {}
_FAILED_HOSTS: set[str] = set()


def _record_http_timing(url: str, elapsed: float, status: int | None = None) -> None:
    host = urlparse(url).netloc.lower().removeprefix("www.")
    if not host:
        return
    with _HOST_TIMING_LOCK:
        b = _HOST_TIMING.setdefault(host, {"calls": 0, "elapsed_sec": 0.0, "errors": 0})
        b["calls"] += 1
        b["elapsed_sec"] = round(b["elapsed_sec"] + elapsed, 3)
        if status is None:
            b["errors"] += 1
            _FAILED_HOSTS.add(host)
        elif status >= 400:
            b["errors"] += 1
        else:
            _FAILED_HOSTS.discard(host)


def get_http_timing() -> dict[str, dict]:
    """Возвращает копию статистики HTTP по хостам: {host: {calls, elapsed_sec, errors}}."""
    with _HOST_TIMING_LOCK:
        return {k: dict(v) for k, v in _HOST_TIMING.items()}


def get_failed_hosts() -> set[str]:
    """Возвращает множество хостов, упавших по сети/таймауту в текущем прогоне без успешного ответа."""
    with _HOST_TIMING_LOCK:
        return set(_FAILED_HOSTS)


def reset_http_timing() -> None:
    """Сбрасывает накопленную статистику HTTP-замеров."""
    with _HOST_TIMING_LOCK:
        _HOST_TIMING.clear()
        _FAILED_HOSTS.clear()


def _throttle_host(url: str) -> None:
    host = urlparse(url).netloc.lower().removeprefix("www.")
    min_gap = _HOST_MIN_INTERVAL.get(host, 0.0)
    if min_gap <= 0:
        return
    with _HOST_RATE_LOCK:
        now = time.monotonic()
        wait = min_gap - (now - _HOST_LAST_REQ.get(host, 0.0))
        if wait > 0:
            time.sleep(wait)
            now = time.monotonic()
        _HOST_LAST_REQ[host] = now


def get_http_session() -> requests.Session:
    sess = getattr(_THREAD_LOCAL, "session", None)
    if sess is None:
        sess = requests.Session()
        adapter = HTTPAdapter(pool_connections=10, pool_maxsize=10)
        sess.mount("http://", adapter)
        sess.mount("https://", adapter)
        sess.headers.update(HEADERS)
        _THREAD_LOCAL.session = sess
    return sess


def http_get(url: str, timeout: int = 18, headers: dict = None, params: dict = None, retries: int = 2):
    sess = get_http_session()
    resp = None
    t0 = time.perf_counter()
    status = None
    try:
        for attempt in range(retries + 1):
            _throttle_host(url)
            cur_timeout = timeout + (7 if attempt > 0 else 0)
            status = None
            try:
                resp = sess.get(url, headers=headers, params=params, timeout=cur_timeout)
            except requests.exceptions.Timeout:
                if attempt < min(1, retries):
                    time.sleep(1.5)
                    continue
                raise
            status = resp.status_code
            if resp.status_code in (429, 502, 503, 504) and attempt < retries:
                retry_after = (resp.headers.get("Retry-After") or "").strip()
                if retry_after.isdigit():
                    sleep_s = max(1.0, min(8.0, float(retry_after)))
                else:
                    sleep_s = 2.5 * (attempt + 1)
                time.sleep(sleep_s)
                continue
            break
    finally:
        _record_http_timing(url, time.perf_counter() - t0, status)

    ctype = (resp.headers.get("Content-Type") or "").lower()
    if (
        ("text/" in ctype or "html" in ctype or "xml" in ctype or not ctype)
        and "charset=" not in ctype
        and (resp.encoding or "").lower() in ("iso-8859-1", "latin-1", "")
        and resp.content
    ):
        try:
            resp.content.decode("utf-8")
            resp.encoding = "utf-8"
        except UnicodeDecodeError:
            if resp.apparent_encoding:
                resp.encoding = resp.apparent_encoding
    return resp


def http_post(url: str, data=None, timeout: int = 45, headers: dict = None):
    sess = get_http_session()
    t0 = time.perf_counter()
    status = None
    try:
        resp = sess.post(url, data=data, headers=headers, timeout=timeout)
        status = resp.status_code
        return resp
    finally:
        _record_http_timing(url, time.perf_counter() - t0, status)


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlng / 2) ** 2
    )
    return r * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))

MONTHS_RU = [
    "", "янв", "фев", "мар", "апр", "май", "июн",
    "июл", "авг", "сен", "окт", "ноя", "дек",
]
WEEKDAYS_RU = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]


KNOWN_DOMAINS = {
    "braunsmaerkte.de", "betep.de", "krencky24.de", "marktcom.de",
    "meine-flohmarkt-termine.de", "meine-kinderflohmarkt-termine.de", "meine-kunsthandwerker-termine.de", "meine-kunsthandwerkertermine.de",
    "weihnachtsmarkt-deutschland.de", "christkindlmaerkte.com",
    "coesfeld.de", "senden-westfalen.de", "duelmen.de", "duelmen-marketing.de", "luedinghausen.de",
    "nottuln.de", "billerbeck.de", "havixbeck.de", "haltern-am-see.de",
    "stadt-muenster.de", "warendorf.de",
    "ascheberg.de", "nordkirchen.de", "olfen.de", "selm.de",
    "sendenhorst.de", "telgte.de", "everswinkel.de", "drensteinfurt.de",
    "datteln.de", "greven.net", "greven-marketing.de", "castrop-rauxel.de", "dorsten.de",
    "muensterland.com", "nrw-tourismus.de", "alle-weihnachtsmaerkte.de", "regiofreizeit.de", "datteln-erleben.de",
    "berlin.de", "visitberlin.de",
    "meukisleuk.nl", "vlooienmarktenkalender.nl", "rommelmarkten.nl",
    "dagjeweg.nl", "kerstmarkten.net",
    "kerststadvalkenburg.nl", "visitzuidlimburg.nl", "snuffelmarkt.nl",
    "donevents.nl", "org-buro-vitalis.nl", "animo-vlooienmarkten.nl",
    "bb-evenementen.nl", "mikado-markten.nl",
    "uitzinnig.nl", "kraam-huren.nl", "zwartemarkten.nl", "das-andere-holland.de",
    "najaarsmarkten.nl", "voorjaarsmarkten.nl", "muntenmarkt.nl", "kunstmarkten.nl", "boekenmarkten.nl", "antiekmarkten.nl", "kofferbakmarkten.nl",
    "rommelmarkten.be", "rommelmarkt.be", "brocantes.be", "brocabrac.fr", "quefaire.be", "uitinvlaanderen.be",
    "plaisirsdhiver.be", "visitantwerpen.be", "gentsewinterfeesten.be", "visitbruges.be", "villagedenoel.be",
    "winterland.be", "leuvensekerstmarkt.be", "visitoostende.be", "namur.be", "durbuy.be", "visitmons.be", "charleroi.be",
    "vdl.lu", "visitluxembourg.com", "esch.lu", "differdange.lu", "sitraka.lu",
    "antikport.cz", "ceskotvori.cz", "hobbyvystaviste.cz", "burzavhradci.cz", "blesitrhy.cz", "antiktrhy.cz", "nedelni-trhy.cz",
    "farmarsketrziste.cz", "trhyjirak.cz", "kudyznudy.cz", "prague.eu", "brnenskevanoce.cz", "brno.cz",
    "zberatelom.sk", "burzoblsak.sk", "staratrznica.sk", "folklorfest.sk",
    "mapafarem.cz", "stankar.cz", "trhovka.sk", "antikmedia.sk", "citylife.sk", "gopresov.sk", "expocenter.sk",
    "visitbratislava.com", "visitkosice.org", "presov.sk", "banskabystrica.sk", "zilina.sk", "trnava.sk", "nitra.sk",
    "jarmarkbozonarodzeniowy.com", "bozonarodzeniowy.pl", "jarmarkwarszawski.pl", "betlejempoznanskie.pl",
    "jarmarkslaski.pl", "kolorowaaleja.pl", "bazarnakole.pl", "biobazar.org.pl", "starykleparz.com",
    "targpietruszkowy.pl", "kiermusy.com.pl", "krakow.pl", "wroclaw.pl", "gdansk.pl", "poznan.pl",
    "lodz.pl", "bydgoszcz.pl", "lublin.eu", "torun.pl", "szczecin.eu", "katowice.eu", "zakopane.pl",
    "bytom.pl", "swidnica.pl", "sandomierz.eu", "um.warszawa.pl",
    "gdziejarmarki.pl", "starocia.com", "mapastaroci.pl", "empire-antyki.com",
    "kochamantyki.pl", "targstarociwroclaw.pl", "gieldastaroci.bielsko.pl",
    "rzeszow.pl", "erzeszow.pl", "czestochowa.pl", "opole.pl", "gdynia.pl",
    "mercadillosemanal.com", "elrastro.org", "encantsbarcelona.com", "esmadrid.com", "barcelona.cat",
    "visitvalencia.com", "visitasevilla.es", "malagaturismo.com", "turismodebilbao.com", "mercadodemotores.es",
    "mercantic.com", "lasdalias.es", "feiras.pt", "lisboa.pt", "visitlisboa.com", "visitporto.travel",
    "visitmadeira.com", "visitazores.com", "obidosvilanatal.pt", "wonderlandlisboa.pt", "mercadodobolhao.pt",
    "mercatiniantiquariato.it", "trevisoeventi.com", "trevisoinfo.it", "mercatinodinatalebz.it",
    "merano-suedtirol.it", "brixen.org", "bruneck.com", "vipiteno.com", "mercatinodinatale.tn.it",
    "visitlevicoterme.it", "nataleaverona.it", "yesmilano.it", "feelflorence.it", "turismoroma.it",
    "balon.it", "bolognawelcome.com", "veneziaunica.it", "riminiturismo.it", "navigliogrande.mi.it",
    "fieraantiquaria.org", "arezzocittadelnatale.it", "lovevda.it", "turismotorino.org",
    "programturizmus.hu", "agroklub.com", "manjjevec.si", "slovenia.info",
    "agroklub.rs", "agroklub.ba", "pijace.com", "bgpijace.rs", "nstrznica.co.rs", "subotickapijaca.rs",
    "trznicanis.rs", "zimskabajka.rs", "trznice.ba", "trznica-bl.com", "sdc.ba", "pijacepg.me", "podgorica.travel",
    "creart.ro", "targuldecraciun.ro", "piataoborbucuresti.ro", "visitcluj.ro", "visit-timisoara.com",
    "visitoradea.com", "visitsofia.bg", "visitplovdiv.com", "visit.varna.bg", "gotoburgas.com",
    "pazari-vazrajdane.com", "hrankoop.com", "chisinau.md", "piatacentrala.md", "ecolocal.md", "balti.md",
    "thisisathens.org", "snfcc.org", "thessaloniki.travel", "milosxotikon.gr", "heraklion.gr",
    "visit-tirana.com", "skopje.gov.mk", "visitmalta.com", "visitgozo.com",
    "visitcyprus.com", "visitlimassol.com", "larnakaregion.com", "visitpafos.org.cy",
    "iacf.co.uk", "carbootdirectory.co.uk", "findcarboot.co.uk", "wheresthemarket.ie", "collectireland.com",
    "hydeparkwinterwonderland.com", "southbankcentre.co.uk", "londonbridgecity.co.uk", "edwinterfest.com",
    "portobelloroad.co.uk", "oldspitalfieldsmarket.com", "camdenmarket.com", "boroughmarket.org.uk",
    "greenwichmarket.london", "sunburyantiques.com", "barrasmarket.com", "themakersmarket.co.uk",
    "visitbelfast.com", "visitdublin.com", "theblackrockmarket.com", "fairyhousemarket.ie", "milkmarketlimerick.ie", "winterval.ie",
    "tivoli.dk", "visitcopenhagen.com", "dengamleby.dk", "visitaarhus.com", "visitaalborg.com", "torvehallernekbh.dk", "markedskalenderen.dk",
    "stortorgetsjulmarknad.com", "skansen.se", "liseberg.se", "goteborg.com", "visitmalmo.se", "visitstockholm.com", "loppis.se", "kvibergsmarknad.se", "bondensegen.com",
    "julivinterland.no", "visitoslo.com", "bergenjulemarked.no", "julemarkedet-trondheim.no", "bondensmarked.no", "vestkanttorvet.net", "mathallenoslo.no",
    "tuomaanmarkkinat.fi", "myhelsinki.fi", "tampereenjoulutori.fi", "santaclausvillage.info", "vanhakauppahalli.fi", "hakaniemenkauppahalli.fi", "tampereenkauppahalli.fi",
    "visitreykjavik.is", "visithafnarfjordur.is", "kolaportid.is",
    "kaledossostineje.lt", "govilnius.lt", "visit.kaunas.lt", "klaipedatravel.lt", "halesturgus.lt", "urmas.net",
    "vzt.lv", "liveriga.com", "kalnciemaiela.lv", "rct.lv", "agenskalnatirgus.lv",
    "christmasmarket.ee", "visittallinn.ee", "visittartu.com", "astri.ee", "tartuturg.ee",
    "vdng.ua", "vsisvoi.ua", "lviv.travel", "kyivcity.gov.ua", "omr.gov.ua", "shuvar.com", "7km.net", "city.kharkiv.ua", "dniprorada.gov.ua",
    "flohmarkt.at", "trovas.ch", "thevintagemarketguide.com", "pikitup.ch", "fleafind.ch", "flohmarkttermine.ch",
    "gutesvombauernhof.at", "niederoesterreich.at", "austria.info", "wien.info", "salzburg.info", "innsbruck.info", "graztourismus.at",
    "baslerwienachtsdorf.ch", "myswitzerland.com", "zuerich.com", "basel.com", "bern.com", "geneve.com", "montreuxnoel.com", "bo-noel.ch",
    "vide-greniers.org", "jds.fr", "noel.alsace", "marches-de-noel.org", "paris.fr", "strasbourg.eu", "tourisme-colmar.com", "tourisme-metz.com", "destination-nancy.com", "reims-tourisme.com", "lilletourism.com", "lyon-france.com", "annecy-ville.fr", "bordeaux-tourisme.com", "toulouse-tourisme.com", "marseille-tourisme.com", "nicetourisme.com", "levoyageanantes.fr", "tourisme-rennes.com", "dijon.fr", "rouen.fr", "tours-tourisme.fr", "montbeliard.fr", "arras.fr", "amiens-tourisme.com",
    "facebook.com", "instagram.com", "youtube.com", "youtu.be", "wikipedia.org",
    "amazon.de", "amazon.nl", "amazon.com", "ebay.de", "kleinanzeigen.de",
    "google.com", "google.de", "google.nl", "goo.gl", "maps.app.goo.gl",
    "bing.com", "duckduckgo.com", "pinterest.de", "pinterest.com",
    "apple.com", "apps.apple.com", "play.google.com",
    "twitter.com", "x.com", "tiktok.com", "linkedin.com", "whatsapp.com", "t.me", "vimeo.com",
    "openstreetmap.org", "booking.com", "airbnb.com", "tripadvisor.de", "tripadvisor.nl", "tripadvisor.com",
    "eventim.de", "ticketmaster.de", "ticketmaster.nl", "paypal.com", "paypal.me",
    "wordpress.org", "wordpress.com", "cookiebot.com", "onetrust.com", "usercentrics.eu",
    "cloudflare.com", "w3.org", "creativecommons.org", "trustpilot.com",
    "doubleclick.net", "googleadservices.com", "googlesyndication.com",
    "komoot.de", "komoot.com", "fruehstueckstreff.de", "marktundkunst.com",
}

DISCOVERY_QUERIES = [
    ("de-de", "DE", "Flohmarkt Trödelmarkt Termine 48308 Senden Münsterland"),
    ("de-de", "DE", "Trödelmarkt Termine Dülmen Coesfeld Lüdinghausen aktuell"),
    ("de-de", "DE", "Weihnachtsmarkt Termine NRW Münsterland Ruhrgebiet"),
    ("nl-nl", "NL", "rommelmarkt vlooienmarkt agenda Limburg Valkenburg Maastricht"),
    ("nl-nl", "NL", "kerstmarkt kerststad Valkenburg Maastricht agenda"),
    ("nl-nl", "NL", "rommelmarkt vlooienmarkt Enschede Gelderland agenda"),
    ("nl-nl", "NL", "kerstmarkt Valkenburg Maastricht Heerlen Roermond Venlo 2026"),
    ("de-de", "DE", "Weihnachtsmarkt Koblenz Limburg Trier Marburg Eifel 2026"),
]


COUNTRY_CONFIG = {
    "DE": {
        "name": "Germany",
        "bounds": (47.20, 55.10, 5.80, 15.10),
        "city_coords": CITY_COORDS,
        "canonical_cities": {},
        "default_osm_title": "Wochenmarkt",
        "xmas_city_prefix": "Weihnachtsmärkte",
        "min_fallback": 100,
    },
    "NL": {
        "name": "Netherlands",
        "bounds": (50.70, 53.70, 3.20, 7.30),
        "city_coords": NL_CITY_COORDS,
        "canonical_cities": None,  # используется NL_CANONICAL_CITY_CASE
        "default_osm_title": "Weekmarkt",
        "xmas_city_prefix": "Kerstmarkten",
        "min_fallback": 15,
    },
    "BE": {
        "name": "Belgium",
        "bounds": (49.45, 51.55, 2.50, 6.45),
        "city_coords": BE_CITY_COORDS,
        "canonical_cities": BE_CITY_CANONICAL,
        "default_osm_title": "Wekelijkse markt",
        "xmas_city_prefix": "Kerstmarkten",
        "min_fallback": 5,
    },
    "LU": {
        "name": "Luxembourg",
        "bounds": (49.42, 50.22, 5.70, 6.56),
        "city_coords": LU_CITY_COORDS,
        "canonical_cities": LU_CITY_CANONICAL,
        "default_osm_title": "Marché hebdomadaire",
        "xmas_city_prefix": "Marchés de Noël",
        "min_fallback": 2,
    },
}

_BARE_AGGREGATOR_HOSTS = {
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
    "bartsboekje.com",
    "yourlittleblackbook.me",
    "mercatiniantiquariato.it",
    "trevisoeventi.com",
    "programturizmus.hu",
    "agroklub.com",
    "manjjevec.si",
    "agroklub.rs",
    "agroklub.ba",
}


def _is_bare_aggregator_url(u: str) -> bool:
    if not u:
        return True
    parsed = urlparse("https://" + u.removeprefix("https://").removeprefix("http://"))
    host = parsed.netloc.lower().removeprefix("www.")
    return host in _BARE_AGGREGATOR_HOSTS and not parsed.path.strip("/")


# Облегчённые контуры границ Бенилюкса для мгновенной и точной привязки OSM-точек без тяжёлого area-запроса Overpass
_COUNTRY_POLYGONS = {
    "LU": [
        (50.183, 6.025), (50.130, 6.138), (50.015, 6.140), (49.930, 6.235),
        (49.875, 6.320), (49.812, 6.445), (49.718, 6.531), (49.610, 6.425),
        (49.540, 6.375), (49.470, 6.368), (49.500, 6.250), (49.480, 6.090),
        (49.448, 6.030), (49.480, 5.950), (49.518, 5.885), (49.546, 5.818),
        (49.635, 5.890), (49.750, 5.830), (49.880, 5.740), (50.020, 5.850),
        (50.110, 5.910),
    ],
    "BE": [
        (51.365, 3.350), (51.230, 3.700), (51.240, 4.100), (51.380, 4.250),
        (51.460, 4.440), (51.450, 4.820), (51.340, 5.100), (51.300, 5.380),
        (51.250, 5.580), (51.180, 5.770), (51.100, 5.820), (50.970, 5.730),
        (50.875, 5.660), (50.765, 5.690), (50.765, 5.830), (50.755, 6.021),
        (50.700, 6.130), (50.610, 6.170), (50.480, 6.220), (50.400, 6.390),
        (50.250, 6.260), (50.130, 6.138), (50.183, 6.025), (50.110, 5.910),
        (50.020, 5.850), (49.880, 5.740), (49.750, 5.830), (49.635, 5.890),
        (49.546, 5.818), (49.495, 5.470), (49.700, 5.050), (50.000, 4.400),
        (50.320, 3.800), (50.550, 3.250), (50.750, 2.750), (51.080, 2.540),
        (51.350, 2.900),
    ],
    "NL": [
        (53.550, 4.700), (53.550, 6.950), (53.330, 6.990), (53.235, 7.210),
        (53.180, 7.210), (53.005, 7.215), (52.870, 7.090), (52.630, 7.055),
        (52.470, 6.700), (52.440, 6.950), (52.380, 7.065), (52.270, 7.040),
        (52.170, 6.900), (52.080, 6.720), (51.965, 6.810), (51.890, 6.620),
        (51.870, 6.400), (51.880, 6.230), (51.855, 6.120), (51.815, 5.960),
        (51.710, 6.020), (51.550, 6.150), (51.440, 6.210), (51.350, 6.220),
        (51.190, 6.110), (51.135, 6.160), (51.100, 6.080), (51.060, 5.950),
        (50.940, 6.030), (50.868, 6.085), (50.810, 6.035), (50.755, 6.021),
        (50.765, 5.830), (50.765, 5.690), (50.875, 5.660), (50.970, 5.730),
        (51.100, 5.820), (51.180, 5.770), (51.250, 5.580), (51.300, 5.380),
        (51.340, 5.100), (51.450, 4.820), (51.460, 4.440), (51.380, 4.250),
        (51.240, 4.100), (51.230, 3.700), (51.345, 3.360), (51.550, 3.200),
        (52.500, 3.800),
    ],
}


def _point_in_poly(lat: float, lng: float, poly: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        yi, xi = poly[i]
        yj, xj = poly[j]
        if ((yi > lat) != (yj > lat)) and (lng < (xj - xi) * (lat - yi) / (yj - yi + 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _detect_osm_country(lat: float, lng: float, tags: dict, fallback_cc: str) -> str:
    tag_cc = str(tags.get("addr:country", "")).strip().upper()
    if tag_cc:
        return tag_cc if tag_cc in COUNTRY_CONFIG else ""
    plz_raw = str(tags.get("addr:postcode", "")).strip().upper()
    web_raw = str(tags.get("website") or tags.get("contact:website") or "").lower()
    # Отсекаем явные соседние страны, которые не подключены (TR, RU, BY)
    if re.search(r"\.(?:tr|ru|by)(?:/|$)", web_raw):
        return ""
    if re.fullmatch(r"\d{2}-\d{3}", plz_raw):
        return "PL" if "PL" in COUNTRY_CONFIG else ""
    if re.search(r"\.pl(?:/|$)", web_raw):
        return "PL" if "PL" in COUNTRY_CONFIG else ""
    if re.fullmatch(r"\d{4}-\d{3}", plz_raw):
        return "PT" if "PT" in COUNTRY_CONFIG else ""
    if re.search(r"\.pt(?:/|$)", web_raw):
        return "PT" if "PT" in COUNTRY_CONFIG else ""
    if re.search(r"\.es(?:/|$)", web_raw):
        return "ES" if "ES" in COUNTRY_CONFIG else ""
    if re.search(r"\.it(?:/|$)", web_raw):
        return "IT" if "IT" in COUNTRY_CONFIG else ""
    if re.search(r"\.si(?:/|$)", web_raw):
        return "SI" if "SI" in COUNTRY_CONFIG else ""
    if re.search(r"\.hr(?:/|$)", web_raw):
        return "HR" if "HR" in COUNTRY_CONFIG else ""
    if re.search(r"\.hu(?:/|$)", web_raw):
        return "HU" if "HU" in COUNTRY_CONFIG else ""
    if re.search(r"\.rs(?:/|$)", web_raw):
        return "RS" if "RS" in COUNTRY_CONFIG else ""
    if re.search(r"\.ba(?:/|$)", web_raw):
        return "BA" if "BA" in COUNTRY_CONFIG else ""
    if re.search(r"\.me(?:/|$)", web_raw):
        return "ME" if "ME" in COUNTRY_CONFIG else ""
    if re.search(r"\.ro(?:/|$)", web_raw):
        return "RO" if "RO" in COUNTRY_CONFIG else ""
    if re.search(r"\.bg(?:/|$)", web_raw):
        return "BG" if "BG" in COUNTRY_CONFIG else ""
    if re.search(r"\.md(?:/|$)", web_raw):
        return "MD" if "MD" in COUNTRY_CONFIG else ""
    if re.search(r"\.gr(?:/|$)", web_raw):
        return "GR" if "GR" in COUNTRY_CONFIG else ""
    if re.search(r"\.al(?:/|$)", web_raw):
        return "AL" if "AL" in COUNTRY_CONFIG else ""
    if re.search(r"\.mk(?:/|$)", web_raw):
        return "MK" if "MK" in COUNTRY_CONFIG else ""
    if re.search(r"\.mt(?:/|$)", web_raw):
        return "MT" if "MT" in COUNTRY_CONFIG else ""
    if re.search(r"\.cy(?:/|$)", web_raw):
        return "CY" if "CY" in COUNTRY_CONFIG else ""
    if re.search(r"\.(?:co\.uk|org\.uk|gov\.uk|uk)(?:/|$)", web_raw):
        return "GB" if "GB" in COUNTRY_CONFIG else ""
    if re.search(r"\.ie(?:/|$)", web_raw):
        return "IE" if "IE" in COUNTRY_CONFIG else ""
    if re.fullmatch(r"[A-Z]{1,2}\d[A-Z\d]?\s?\d[A-Z]{2}", plz_raw):
        return "GB" if "GB" in COUNTRY_CONFIG else ""
    if re.fullmatch(r"[AC-FHKNPRTV-Y]\d[\dW]\s?[AC-FHKNPRTV-Y\d]{4}", plz_raw):
        return "IE" if "IE" in COUNTRY_CONFIG else ""
    if re.search(r"\.dk(?:/|$)", web_raw) or plz_raw.startswith("DK-"):
        return "DK" if "DK" in COUNTRY_CONFIG else ""
    if re.search(r"\.se(?:/|$)", web_raw) or plz_raw.startswith("SE-"):
        return "SE" if "SE" in COUNTRY_CONFIG else ""
    if re.search(r"\.no(?:/|$)", web_raw) or plz_raw.startswith("NO-"):
        return "NO" if "NO" in COUNTRY_CONFIG else ""
    if re.search(r"\.fi(?:/|$)", web_raw) or plz_raw.startswith("FI-"):
        return "FI" if "FI" in COUNTRY_CONFIG else ""
    if re.search(r"\.is(?:/|$)", web_raw) or plz_raw.startswith("IS-"):
        return "IS" if "IS" in COUNTRY_CONFIG else ""
    if re.search(r"\.lt(?:/|$)", web_raw) or plz_raw.startswith("LT-"):
        return "LT" if "LT" in COUNTRY_CONFIG else ""
    if re.search(r"\.lv(?:/|$)", web_raw) or plz_raw.startswith("LV-"):
        return "LV" if "LV" in COUNTRY_CONFIG else ""
    if re.search(r"\.ee(?:/|$)", web_raw) or plz_raw.startswith("EE-"):
        return "EE" if "EE" in COUNTRY_CONFIG else ""
    if re.search(r"\.ua(?:/|$)", web_raw) or plz_raw.startswith("UA-"):
        return "UA" if "UA" in COUNTRY_CONFIG else ""
    # Восточно-Эгейские острова Греции (Лесбос, Хиос, Самос, Кос, Родос) без захвата побережья Турции
    if "GR" in COUNTRY_CONFIG and (
        (38.95 <= lat <= 39.42 and 25.80 <= lng <= 26.62)
        or (38.12 <= lat <= 38.62 and 25.82 <= lng <= 26.22)
        or (37.60 <= lat <= 37.84 and 26.55 <= lng <= 27.08)
        or (36.65 <= lat <= 37.02 and 26.90 <= lng <= 27.36)
        or (35.85 <= lat <= 36.48 and 27.65 <= lng <= 28.28)
    ):
        return "GR"
    # Сицилия и Сардиния (IT)
    if "IT" in COUNTRY_CONFIG and (
        (36.55 <= lat <= 38.35 and 12.35 <= lng <= 15.70)
        or (38.85 <= lat <= 41.32 and 8.10 <= lng <= 9.85)
    ):
        return "IT"
    # Острова Испании и Португалии (Канары, Балеары, Мадейра, Азоры)
    if "ES" in COUNTRY_CONFIG and (
        (27.50 <= lat <= 29.50 and -18.30 <= lng <= -13.25)
        or (38.55 <= lat <= 40.20 and 1.05 <= lng <= 4.45)
    ):
        return "ES"
    if "PT" in COUNTRY_CONFIG and (
        (32.30 <= lat <= 33.20 and -17.40 <= lng <= -16.20)
        or (36.80 <= lat <= 39.85 and -31.50 <= lng <= -24.80)
    ):
        return "PT"
    if re.fullmatch(r"\d{4}\s?[A-Z]{2}", plz_raw):
        return "NL"
    if plz_raw.startswith("L-"):
        return "LU"
    if plz_raw.startswith(("A-", "AT-")):
        return "AT" if "AT" in COUNTRY_CONFIG else ""
    if plz_raw.startswith("CH-"):
        return "CH" if "CH" in COUNTRY_CONFIG else ""
    if plz_raw.startswith(("F-", "FR-")):
        return "FR" if "FR" in COUNTRY_CONFIG else ""
    if re.search(r"\.nl(?:/|$)", web_raw):
        return "NL"
    if re.search(r"\.lu(?:/|$)", web_raw):
        return "LU"
    if re.search(r"\.be(?:/|$)", web_raw):
        return "BE"
    if re.search(r"\.cz(?:/|$)", web_raw):
        return "CZ"
    if re.search(r"\.sk(?:/|$)", web_raw):
        return "SK"
    if re.search(r"\.at(?:/|$)", web_raw):
        return "AT" if "AT" in COUNTRY_CONFIG else ""
    if re.search(r"\.ch(?:/|$)", web_raw):
        return "CH" if "CH" in COUNTRY_CONFIG else ""
    if re.search(r"\.fr(?:/|$)", web_raw):
        return "FR" if "FR" in COUNTRY_CONFIG else ""
    if re.search(r"\.de(?:/|$)", web_raw):
        return "DE"
    # Саксонские индексы (01xxx–09xxx западнее 16.5° в.д.) — Германия, а не Чехия
    if re.fullmatch(r"0\d{4}", plz_raw) and lng < 16.5:
        return "DE"
    poly_order = [c for c in ("LU", "BE", "NL", "CH", "AT", "CZ", "SK", "SI", "HR", "HU", "ME", "BA", "RS", "MD", "BG", "RO", "MT", "CY", "AL", "MK", "GR", "IE", "GB", "IS", "DK", "NO", "SE", "FI", "EE", "LV", "LT", "PT", "ES", "FR", "PL", "IT", "UA") if c in _COUNTRY_POLYGONS] + [
        c for c in _COUNTRY_POLYGONS if c not in ("LU", "BE", "NL", "CH", "AT", "CZ", "SK", "SI", "HR", "HU", "ME", "BA", "RS", "MD", "BG", "RO", "MT", "CY", "AL", "MK", "GR", "IE", "GB", "IS", "DK", "NO", "SE", "FI", "EE", "LV", "LT", "PT", "ES", "FR", "PL", "IT", "UA")
    ]
    for cc_poly in poly_order:
        if _point_in_poly(lat, lng, _COUNTRY_POLYGONS[cc_poly]):
            return cc_poly
    # Если точка из прямоугольника страны с полигоном (CZ/SK/NL/BE/LU) не попала ни в один полигон —
    # это соседняя страна за границей (Польша, Венгрия, Австрия и т.д.), отбрасываем её
    if fallback_cc in _COUNTRY_POLYGONS:
        return ""
    if re.fullmatch(r"\d{5}", plz_raw) and is_valid_de_plz(plz_raw):
        return "DE"
    de_b = COUNTRY_CONFIG["DE"]["bounds"]
    if de_b[0] <= lat <= de_b[1] and de_b[2] <= lng <= de_b[3]:
        return "DE"
    return fallback_cc


HARD_SPAM_KEYWORDS = (
    "abgesagt", "winterpause", "fällt aus", "ausverkauft", "verschoben",
    "geannuleerd", "afgelast", "vervalt", "annulé", "annulée", "reporté",
    "zrušeno", "zruseno", "zrušené", "zrušený", "odloženo", "odložené", "vyprodáno", "vypredané",
    "odwołany", "odwołane", "odwołano", "odwolany", "przełożony", "wyprzedane",
    "cancelado", "cancelada", "suspendido", "suspendida", "aplazado", "aplazada", "adiado", "adiada", "esgotado",
    "annullato", "annullata", "cancellato", "cancellata", "rinviato", "rinviata", "sospeso", "sospesa", "esaurito",
    "urlaub", "weihnachtsurlaub", "betriebsferien", "geschlossen", "ruhetag",
    "kein flohmarkt", "kein trödel",
    "ü60", "seniorentreff", "schrottwichteln",
    "nachtwächter", "musikschule", "instagram-algorithmus",
    "weihnachtsfeier im drk", "kulturnacht", "stadt-dialog", "ehrenamtsbörse", "kunst im rahaus", "kunst im rathaus",
    "für singles", "singleparty", "singletreff", "single-dinner", "silvesterparty",
    "frühstückstreffen", "dating", "speeddating", "ü30 party", "ü40 party",
    "ratssitzung", "ausschuss", "sitzung des", "sprechstunde", "blutspende",
    "müllabfuhr", "schadstoffmobil", "impftermin",
    # Нерелевантные события DE/NL (катки, цирки, забеги, кино, концерты, мастер-классы, виджеты)
    "koopzondag", "best of idfa", "filmfestival", "cabaret", "comedy",
    "state of trance", "nieuwjaarsconcert", "workshop", "lampion maken",
    "versiering maken", "maak je eigen", "crea kidz", "schaatsclinic",
    "discoschaatsen", "kleuterschaatsen", "peuterschaatsen", "schaatsen in",
    "schaatsen bij", "ijsbaan", "schaatsbaan", " on ice", "ijsparadijs",
    "banenmarkt", "banenexpo", "banenbeurs", "geboorte event", "burnout poli",
    "buurtavond", "puzzelruil", "legpuzzelruil", "postzegelveiling",
    "paint tea", "carnavalsdisco", "carnavalsontbijt", "kikkerdag", "dag van de techniek",
    "midwinterhoorn", "borduurwerk", "privacy en cookies", "lijkt deze rommelmarkt",
    "paraview", "camperbeurs", "vakantiebeurs", "trouwbeurs", "woonbeurs",
    "motorbeurs", "huishoudbeurs", "fiets en wandelbeurs", "spirit beurs",
    "belly & baby", "master pullz", "pokedorkz", "cardmania", "cardview", "carddayz",
    "cardfanz", "bricktopia", "maakdagen", "rolschaatsen", "christmas carols",
    "tussen kunst en kerst", "verkoopexpositie", "winterlicht", "lichtkunstfestival",
    "kerstlunch", "knutseltafel", "kinderkledingruil", "kledingruil", "boekenruil",
    "clothing swap", "community swap", "winterglow vissen",
    "nieuwjaarsduik", "frisse duik", "anime gaming", "cosplay",
    "muizenjacht", "kerstvakantie in", "winterzirkus",
    "treintjes kijken", "swingend de kerst", "mehr erfahren",
    "weihnachtscircus", "kerstcircus", "eisvergnügen", "grömitzer eiszeit",
    "personen kijken momenteel", "persoon kijkt momenteel", "ijsbanen en schaatsbanen",
    "plaats dan hier", "zin om een markt", "gratis uitjes", "kerststallenroutes",
    "borgen in groningen", "santa run", "santa fun run", "fun run", "kerstwandeling", "kerstsamenzang",
    "heel veel aanbod", "mode bewonderen", "markeer zondag", "uw banner hier", "bewerbung für einen standplatz",
    "tentoonstelling", "new voices", "mondriaaan", "militaire muziek", "zet alvast in je agenda",
    "intratuin", "tuincentrum", "amsterdam light festival",
    "flohmarktladen", "regalvermietung", "shop-verkauf", "weihnachtsausstellung",
    "woon en tuinwinkel", "kerstwinkel", "bezoek onze",
    "winterfestival", "kever winterfestijn", "con-con", "carnavalssoos",
    "animation festival", "trouwbeleving",
    "annuler", "learn to skate", "groepsschaatslessen", "schaatslessen",
    "sleepover", "superjump", "mindful christmas", "christmas challenge",
    "atelier carte", "singles in", "kaffeetrinken", "wedding experience",
    "valentine special", "lovebee",
    "chasse aux trésors", "chasse aux tresors", "chasse au trésor", "chasse au tresor",
)

# Слова, которые считаются спамом ТОЛЬКО если в заголовке нет явного названия ярмарки/рынка
# (чтобы реальные ярмарки вроде «Auricher Weihnachtszauber» с катком Eisbahn или службой Gottesdienst не отбрасывались)
CONTEXT_SPAM_KEYWORDS = (
    "eisbahn", "frühstück", "lesung",
    "vorverkauf", "kartenvorverkauf", "ticketverkauf", "restkarten",
    "gottesdienst", "heilige messe", "eucharistiefeier", "rosenkranzgebet", "beichtgelegenheit",
    "schaatsen",
)

SPAM_KEYWORDS = HARD_SPAM_KEYWORDS + CONTEXT_SPAM_KEYWORDS

EXPLICIT_MARKET_TITLE_RE = re.compile(
    r"\b(?:weihnachtsmarkt|weihnachtszauber|weihnachtsdorf|weihnachtswelt|weihnachtstreff|"
    r"weihnachtszeit|weihnachtsstadt|weihnachtswäldchen|christkindl?e?s?markt|christkindchenmarkt|"
    r"adventsmarkt|adventszauber|adventsdorf|wintermarkt|winterdorf|winterzauber|winterwelt|"
    r"winterzeit|wintertraum|dülmener\s+winter|berkel-?winter|nikolausmarkt|nikolausdorf|"
    r"glühweindorf|glühweintreff|glühweinhütte|hüttenzauber|"
    r"lichtermarkt|krippenmarkt|sternlesmarkt|sternenmarkt|flohmarkt|trödelmarkt|trödel|"
    r"hallenflohmarkt|nachtflohmarkt|antikmarkt|kinderbasar|babybasar|kinderflohmarkt|kindertrödel|"
    r"bauernmarkt|hofmarkt|wochenmarkt|frischemarkt|regionalmarkt|erzeugermarkt|boerenmarkt|streekmarkt|"
    r"kunsthandwerkermarkt|handwerkermarkt|kreativmarkt|designmarkt|töpfermarkt|keramikmarkt|kunstmarkt|makersmarkt|"
    r"kerstmarkt|kerstfair|rommelmarkt|vlooienmarkt|snuffelmarkt|jaarmarkt|jahrmarkt|krammarkt|stadtfest|braderie)\b",
    re.I,
)

INDOOR_KEYWORDS = (
    "überdacht", "teilweise überdacht", "halle", "hallen", "indoor",
    "messe", "kongress", "bürgerhaus", "stadthalle", "sporthalle",
    "turnhalle", "mehrzweckhalle", "westfalenhalle", "vestlandhalle",
    "parkhaus", "einkaufszentrum", "eventcenter", "mensa", "seestadthalle",
    "schützenhalle", "ladenpassage", "trödelhalle", "trödelscheune",
    "wetterunabhängig", "overdekt", "binnen", "sporthal", "evenementenhal",
    "beurshal", "megaland", "mecc", "ijsselhallen", "brabanthallen", "jaarbeurs",
    "couvert", "couverte", "intérieur", "interieur", "beursgebouw", "luxexpo",
    "zadaszony", "pod dachem", "hala targowa", "centrum targowe",
    "cubierto", "cubierta", "pabellón", "pabellon", "coberto", "coberta", "pavilhão", "pavilhao", "mercado municipal",
    "al coperto", "mercato coperto", "padiglione",
    "vásárcsarnok", "vasarcsarnok", "piaccsarnok", "nagycsarnok", "csarnok", "fedett",
    "hala obor", "halele centrale", "hala mare", "hala centrală", "хали", "централни хали",
    "βαρβάκειος", "μοδιάνο", "δημοτική αγορά", "is-suq tal-belt",
    "market hall", "covered market", "corn exchange", "english market", "st george's market", "milk market", "indoor market",
    "torvehall", "saluhall", "mathall", "mathöll", "kauppahalli", "loppehal", "kolaportið", "loppemarkedshal",
    "halės turgus", "turuhoone", "centrāltirgus", "āgenskalna tirgus", "balti jaama turg", "paupio turgus", "benedikto turgus",
    "критий ринок", "критий павільйон", "бессарабський", "житній ринок", "сумський ринок", "критий",
    "крытой", "в залах", "павильон",
)

CHRISTMAS_KEYWORDS = (
    "weihnacht", "advent", "nikolaus", "christkind", "christmarkt", "glühwein",
    "winterdorf", "winterzauber", "winterwelt", "winterzeit", "dülmener winter", "berkel-winter",
    "hüttenzauber", "lichtermarkt", "sternenmarkt", "krippenmarkt",
    "wintermarkt", "kerstmarkt", "kerststad", "kerstbraderie", "kerstsfeer",
    "kerstwereld", "kersteditie", "kerstfabriek", "veldkerst", "kerstparade",
    "kerstfair", "kerstdorp", "kerstweekend", "kerstopenstelling", "kerstshoppen",
    "kerst in ", "kerst op ", "kerst bij ",
    "winterfair", "winterwonderland", "winter wonderland", "winterdroom", "wintertraum",
    "winterpaleis", "winterparadijs", "winterplein", "winterspektakel",
    "winterwarmte", "winterwärme", "winterliches", "winters ", "winterburg",
    "winterweken", "winterwochen", "brabantse winter", "decemberdagen",
    "magisch maastricht", "dickens", "kaarslicht", "ijsbeelden",
    "marché de noël", "marche de noel", "marchés de noël", "village de noël", "village de noel",
    "plaisirs d'hiver", "winterpret", "winterland", "winterlights", "wintergloed",
    "gentse winterfeesten", "chrëschtmaart", "chreschtmaart", "wantermaart", "niklosmaart",
    "vánoc", "vanoc", "vánočn", "vanocn", "vianoc", "vianočn", "vianocn",
    "adventní", "adventni", "adventné", "adventne",
    "mikulášsk", "mikulassk", "svařák", "punč",
    "wienachtsdorf", "wiehnachtsmärt", "christkindlimärt", "chlausmärt", "adventmarkt", "märlimarkt", "noël au quai", "bô noël",
    "bożonarodzeniow", "bozonarodzeniow", "jarmark świąteczny", "jarmark swiateczny",
    "betlejem poznańskie", "betlejem poznanskie", "mikołajkow",
    "mercado de navidad", "mercadillo de navidad", "mercadillo navideño", "mercadillo navideno", "navideñ", "naviden",
    "mercatino di natale", "mercatini di natale", "villaggio di natale", "fiera di natale", "mercatino natalizio",
    "božični sejem", "bozicni sejem", "praznični sejem", "praznicni sejem", "čarobni december", "advent u ", "božićni sajam", "bozicni sajam", "zimski festival",
    "karácsonyi vásár", "karacsonyi vasar", "karácsonyi hetek", "advent bazilika", "adventi vásár", "adventi kézműves",
    "zimska bajka", "beogradska zima", "zima na vilsu", "zimzobal", "zimzograd", "zima u tuzli", "podgorički pazar", "novogodišnji bazar", "novogodisnji bazar", "praznični bazar", "holiday market",
    "târgul de crăciun", "targul de craciun", "târg de crăciun", "коледен базар", "коледно градче", "christmas fest",
    "χριστουγεννιάτικ", "ονειρούπολη", "μύλος των ξωτικών", "παραμυθούπολη", "christmas factory", "christmas village", "christmas land", "christmas world",
    "krishtlindjeve", "зимска приказна", "новогодишен базар", "fairyland malta", "natalis notabilis", "bethlehem f'għajnsielem",
    "winter wonderland", "winterval", "yulefest", "twinkletown", "corkmas", "christkindelmarkt", "st nicholas fair",
    "julemarked", "julmarknad", "joulutori", "joulumarkkinat", "joulukylä", "tuomaan markkinat", "jólatorg", "jólaþorp", "jólahúsið", "vinterland", "jul i ", "jul på ", "peters jul", "santa claus village",
    "kalėdų miestelis", "kalėdų mugė", "kalėdin", "ziemassvētku tirdziņ", "jõuluturg", "jõululinn", "jõuluküla", "talveturg",
    "різдвян", "зимова країна", "зимовий ярмарок", "зимове містечко",
    "feria de navidad", "feria navideña", "feria del belén", "feria del belen", "muestra navideña",
    "fira de santa llúcia", "fira de santa llucia", "fira de nadal", "fira de reis", "mercat de nadal",
    "mercado de natal", "mercadinho de natal", "feira de natal", "vila natal", "aldeia de natal", "wonderland lisboa",
    "christmas", "x-mas", "xmas", "рождествен", "новогодн",
)

FAIR_KEYWORDS = (
    "jahrmarkt", "volksfest", "kirmes", "stadtfest", "frühjahrsmarkt",
    "herbstmarkt", "neujahrsmarkt", "ostermarkt", "pfingstmarkt",
    "verkaufsoffen", "schützenfest", "weinfest", "streetfood",
    "krammarkt", "rummel",
    "karneval", "fasching", "fastnacht", "weiberfastnacht", "rosenmontag", "rosenmontagszug", "rosenmontagsumzug", "karnevalsumzug", "faschingsumzug", "fastnachtsumzug", "karnevalszug", "carnavalsoptocht", "lichtjesoptocht", "optocht", "osterfeuer",
    "frühlingsfest", "herbstfest", "sommerfest", "open air", "open-air",
    "jaarmarkt", "braderie", "stadsfeest", "kermis", "carnaval", "vrijmarkt", "koningsdag",
    "boerenmarkt", "lentemarkt", "lentefair", "lente fair", "voorjaarsfair",
    "gezinsmarkt", "sunday market", "avondmarkt", "streekmarkt",
    "fantasymarkt", "zadenmarkt", "cadeaumarkt", "museum market",
    "foodfestival", "bierfestival", "whiskyfest", "tea festival",
    "chocolade festival", "festival markt", "japanse markt",
    "fête foraine", "fete foraine", "kermesse", "ducasse", "schueberfouer", "oktavmäertchen",
    "jarmark", "jarmok", "jarmarky", "jarmoky", "pouť", "pout", "hody", "slavnosti",
    "vinobraní", "vinobranie", "dožínky", "dožinky", "trh-piac-markt",
    "odpust", "dożynki", "dozynki", "kiermasz", "festyn",
    "mercado medieval", "feria medieval", "fira medieval", "feira medieval", "mercadillo", "feira mensal", "feira anual", "feira tradicional",
    "vašar", "vasar", "вашар", "rumski vašar", "šabački vašar", "sajam", "сајам",
    "ярмарок", "сорочинськ", "7-й кілометр", "барабашово", "калинівський",
    "design gipfel", "designfestival", "designmarkt", "kreativmarkt",
)

FLOHMARKT_KEYWORDS = (
    "flohmarkt", "trödel", "antik", "secondhand", "second-hand", "second hand",
    "kinderbasar", "basar", "kleidermarkt", "börse", "mädelsflohmarkt",
    "nachtflohmarkt", "hallenflohmarkt", "hoftrödel", "garagenflohmarkt",
    "schallplatten", "spielzeug", "modellbahn",
    "filmbörse", "comic", "retro games", "kleiderwirbel", "mädchen klamotte", "mädchenklamotte", "mädelsklamotte", "frauenflohmarkt", "keine neuware", "vlooien-", "verzamelmarkt",
    "rommelmarkt", "vlooienmarkt", "vooienmarkt", "kofferbakmarkt", "kofferbak",
    "curiosa", "brocante", "verzamelbeurs", "tweedehands",
    "boekenmarkt", "boekenbeurs", "boekverkoop", "platenbeurs", "platenmarkt",
    "vinyl", "snuffelmarkt", "vintage", "bazaar", "kledingbeurs",
    "neuzelbeurs", "carbootsale", "car boot", "bric à brac", "bric-a-brac",
    "collectors", "mineralenbeurs", "ansichtkaartenbeurs", "makersmarkt", "maker market",
    "creamarkt", "creabeurs", "ruilclub", "ruilbeurs", "stadjersmarkt", "antiek",
    "ij-hallen", "zwartemarkt", "zwarte markt",
    "modelspoor", "modelauto", "treinenbeurs", "muntenbeurs", "coin fair",
    "militariabeurs", "kaartenbeurs", "kristalbeurs", "handwerkbeurs",
    "miniaturenbeurs", "spellenbeurs", "lucifersbeurs",
    "vide-grenier", "vide-greniers", "vide grenier", "vide-dressing", "vide dressing",
    "marché aux puces", "marche aux puces", "floumaart", "antiquités", "antiquites", "bouquinistes",
    "bleší", "blesi", "blešák", "blesak", "blší", "blsi", "blšák", "blsak", "burzoblšák", "burzoblsak",
    "starožitnosti", "starozitnosti", "starožitnícke", "starozitnicke", "starožitností",
    "burza", "burzy", "sběratel", "sberatel", "zberateľ", "zberatel", "prodej z kufru", "všehotrhy",
    "flohmi", "flohmärt", "flohmäärt", "brocki", "mercatino", "mercatini", "trödlermarkt", "pfarrflohmarkt",
    "výměnná schůzka", "antiktrhy", "antik trhy", "bazárek", "bazár", "bazar",
    "pchli targ", "giełda staroci", "gielda staroci", "targ staroci", "targi staroci",
    "jarmark staroci", "wyprzedaż garażowa", "wyprzedaz garazowa", "starocie", "antyki",
    "rastro", "rastrillo", "encants", "almoneda", "desembalaje", "antigüedades", "antiguedades",
    "segunda mano", "segunda mão", "mercado de pulgas", "coleccionismo",
    "feira da ladra", "feira de velharias", "feira de antiguidades", "velharias", "antiguidades",
    "feira da bagageira", "feira da vandoma", "flea market",
    "antiquariato", "collezionismo", "modernariato", "mercatino delle pulci", "mercato delle pulci", "mercatino dell'usato", "fiera antiquaria", "rigattiere",
    "bolšji sejem", "bolsji sejem", "sejem starin", "buvljak", "sajam antikviteta", "sajam hrelić", "hrelić", "autopija", "antikvitet",
    "bolhapiac", "régiségvásár", "regisegvasar", "régiségpiac", "zsibogó", "zsibogo", "használtcikk", "ecseri", "kirakodóvásár",
    "бувљак", "najlon pijaca", "најлон пијаца", "auto-pijaca", "pijaca arizona", "šarena pijaca", "otc beograd", "stari bar",
    "talcioc", "oser", "vechituri", "antichități", "antichitati", "targul vitan", "târgul vitan", "valea cascadelor", "битак", "антикварен", "толкучка", "вещевой рынок",
    "παλαιοπωλ", "μοναστηράκι", "μπιτ παζάρ", "bit bazaar", "vjetërsir", "përdorur", "il-monti", "κυριακάτικο παζάρι",
    "antiques", "carboot", "boot sale", "boot fair", "jumble sale", "salvage", "rag market", "barras market",
    "loppemarked", "loppis", "loppmarknad", "bakluckeloppis", "bruktmarked", "frimarked", "antikkmarked", "kirppis", "kirpputori", "rompetori", "kolaportið", "antikmässa",
    "sendaikčių", "blusturgis", "blusu tirgus", "krāmu tirgus", "latgalīte", "kirbuturg", "kirbukas", "vanakraamiturg",
    "блошиний", "барахолка", "старокінний", "куренівськ", "антиквар", "старожитност", "букініст", "п'яний базар", "зліт колекціонерів",
)

STRICT_FLOH_TITLE_WORDS = (
    "flohmarkt", "floh- und trödelmarkt", "trödelmarkt", "trödel",
    "kleidermarkt", "mädelsflohmarkt", "mädchenklamotte", "mädelsklamotte", "frauenflohmarkt", "keine neuware", "nachtflohmarkt", "vlooien-", "verzamelmarkt",
    "hallenflohmarkt", "modellbahn", "schallplatten", "filmbörse",
    "rommelmarkt", "kerstrommelmarkt", "vlooienmarkt", "vooienmarkt",
    "kofferbakmarkt", "brocante", "snuffelmarkt", "antiekmarkt", "vintage",
    "neuzelbeurs", "boekenbeurs", "platenmarkt", "platenbeurs", "vinylmarkt",
    "kledingbeurs", "carbootsale", "bazaar", "ij-hallen",
    "vide-grenier", "vide-greniers", "vide grenier", "vide-dressing", "marché aux puces", "marche aux puces", "floumaart",
    "bleší", "blesi", "blešák", "blesak", "blší", "blsi", "blšák", "blsak", "burzoblšák", "burzoblsak",
    "flohmi", "flohmärt", "mercatino", "trödlermarkt", "pfarrflohmarkt",
    "starožitnosti", "starozitnosti", "starožitnícke", "burza", "sběratel", "zberateľ", "prodej z kufru",
    "pchli targ", "giełda staroci", "gielda staroci", "targ staroci", "targi staroci", "jarmark staroci", "wyprzedaż garażowa",
    "rastro", "rastrillo", "encants", "almoneda", "desembalaje", "mercadillo de antigüedades", "mercadillo de segunda mano",
    "feira da ladra", "feira de velharias", "feira de antiguidades", "feira da bagageira", "feira da vandoma", "flea market",
    "antiquariato", "collezionismo", "modernariato", "mercatino delle pulci", "mercato delle pulci", "mercatino dell'usato", "fiera antiquaria", "rigattiere",
    "bolšji sejem", "bolsji sejem", "sejem starin", "buvljak", "sajam antikviteta", "sajam hrelić", "hrelić", "autopija", "antikvitet",
    "bolhapiac", "régiségvásár", "regisegvasar", "régiségpiac", "zsibogó", "zsibogo", "használtcikk", "ecseri", "kirakodóvásár",
    "бувљак", "najlon pijaca", "најлон пијаца", "auto-pijaca", "pijaca arizona", "šarena pijaca", "otc beograd", "stari bar",
    "talcioc", "oser", "vechituri", "antichități", "antichitati", "targul vitan", "târgul vitan", "valea cascadelor", "битак", "антикварен", "толкучка", "вещевой рынок",
    "παλαιοπωλ", "μοναστηράκι", "μπιτ παζάρ", "bit bazaar", "vjetërsir", "përdorur", "il-monti", "κυριακάτικο παζάρι",
    "antiques", "carboot", "boot sale", "boot fair", "jumble sale", "salvage", "rag market", "barras market",
    "loppemarked", "loppis", "loppmarknad", "bakluckeloppis", "bruktmarked", "frimarked", "antikkmarked", "kirppis", "kirpputori", "rompetori", "kolaportið", "antikmässa",
    "sendaikčių", "blusturgis", "blusu tirgus", "krāmu tirgus", "latgalīte", "kirbuturg", "kirbukas", "vanakraamiturg",
    "блошиний", "барахолка", "старокінний", "куренівськ", "антиквар", "старожитност", "букініст", "п'яний базар", "зліт колекціонерів",
)

KIDS_KEYWORDS = (
    "kinderflohmarkt", "kindertrödel", "kindertroedel", "kinderbasar",
    "babybasar", "babyflohmarkt", "baby- und kind", "baby- & kind",
    "baby und kind", "baby & kind", "kindersachen", "kinderkleider",
    "kinderbekleidung", "kinderkleidung", "kinder- und baby", "kinder & baby",
    "kinder-flohmarkt", "kinder-trödel", "kinder-basar", "kinder-kleider",
    "spielzeugbasar", "spielzeugflohmarkt",
    "bambiniflohmarkt", "bambinibasar", "zwergenbasar", "zwergenmarkt",
    "mäusebasar", "kiddybörse", "kidsflohmarkt", "kidsbasar",
    "rund ums kind", "alles fürs kind", "alles für das kind",
    "kinderkledingbeurs", "kinderkledingmarkt", "kinderbeurs", "kinderrommelmarkt",
    "kindervlooienmarkt", "babybeurs", "speelgoedbeurs", "speelgoedmarkt", "tweedehandsbeurs gezinsbond",
    "bourse aux jouets", "bourse puériculture", "bourse puericulture", "puériculture", "vêtements enfants",
    "dětský bazárek", "dětská burza", "dětský blešák", "detská burza", "detský bazár", "pro děti", "pre deti",
    "dla dzieci", "giełda dziecięca", "gielda dziecieca", "ubranka dziecięce",
    "mercadillo infantil", "ropa infantil", "feira infantil",
    "дитяч", "детск",
)

MODEL_EXCLUDE_FOR_KIDS = (
    "modellbahn", "modelleisenbahn", "modellbau", "modelspoor", "modellauto", "modellspielzeug",
)

FARMERS_WEEKLY_KEYWORDS = (
    "wochenmarkt", "frischemarkt", "weekmarkt", "warenmarkt",
    "wöchentlicher", "wöchentliche", "wöchentlich", "wekelijkse", "wekelijks",
    "marché hebdomadaire", "marche hebdomadaire", "wochenmaart", "marché matinal",
    "trhovisko", "tržnice", "tržnica", "zelný trh", "farmářský trh", "farmárske trhy",
    "targowisko", "rynek", "hala targowa", "bazar smakoszy", "biobazar", "ekobazar", "ekotarg", "targ rolny",
    "mercadillo semanal", "mercado semanal", "mercado municipal", "mercado de abastos", "mercado del agricultor",
    "feira semanal", "mercado dos lavradores", "mercado da graça", "mercado do bolhão", "praça da fruta",
    "mercato settimanale", "mercato rionale", "mercato di rialto", "mercato storico", "mercato coperto", "mercato generale", "mercato giornaliero",
    "tedenska tržnica", "tjedna tržnica", "mestna tržnica", "gradska tržnica", "glavna tržnica", "osrednja ljubljanska tržnica", "stari pazar", "tržnica dolac", "samoborski plac", "trešnjevački plac",
    "heti piac", "vásárcsarnok", "piaccsarnok", "nagycsarnok", "nagypiac", "városi piac", "termelői piac",
    "zelena pijaca", "зелена пијаца", "gradska pijaca", "градска пијаца", "kalenić pijaca", "bajlonijeva pijaca", "zeleni venac", "markale", "tepa", "gintaš",
    "piața", "piata", "hala obor", "halele centrale", "женски пазар", "колхозен пазар", "кооперативен пазар", "централен пазар", "общински пазар", "четвъртък пазар", "зелёный рынок", "центральный рынок",
    "λαϊκή αγορά", "λαϊκή", "λαική", "laiki agora", "laiki", "βαρβάκειος", "καπάνι", "μοδιάνο", "δημοτική αγορά", "κεντρική αγορά", "αγορά",
    "local market", "open-air market", "farmers market", "farmers' market", "municipal market",
    "street market", "charter market", "general market", "covered market", "market hall", "country market", "produce market", "outdoor market", "indoor market", "borough market", "english market", "milk market",
    "torvemarked", "torvedag", "torvehall", "torghandel", "saluhall", "bondens egen marknad", "bondens marked", "mathall", "mathöll", "fisketorget", "kauppatori", "kauppahalli", "tammelantori", "grønt marked",
    "turgus", "turgelis", "tirgus", "centrāltirgus", "turg", "turuhoone", "avaturg", "taluturg", "keskturg",
    "ринок", "базар", "привоз", "озерка", "шувар", "фермерськ",
    "pazari i ri", "tregu", "зелен пазар", "градски пазар", "бит-пазар", "marsaxlokk", "is-suq",
)

FARMERS_KEYWORDS = (
    "bauernmarkt", "bauern- und", "hofmarkt", "hofladen", "regionalmarkt",
    "erzeugermarkt", "landmarkt", "frischemarkt", "wochenmarkt", "weekmarkt",
    "warenmarkt", "ökomarkt", "biomarkt", "bio-markt", "genussmarkt",
    "schlemmermarkt", "feinschmeckermarkt", "spargelmarkt", "erdbeermarkt",
    "apfelmarkt", "erntedankmarkt", "erntemarkt", "fischmarkt", "käsemarkt",
    "boerenmarkt", "streekmarkt", "streekproductenmarkt", "oogstmarkt",
    "boerderijmarkt", "biologische markt", "versmarkt", "pure markt",
    "marché fermier", "marche fermier", "marché du terroir", "marche du terroir",
    "marché bio", "marche bio", "marché hebdomadaire", "marche hebdomadaire",
    "producteurs locaux", "bauerenmaart", "wochenmaart",
    "farmářsk", "farmarsk", "farmársk", "trhovisko", "tržnice", "tržnica", "zelný trh", "trh-piac-markt",
    "targowisko", "targ śniadaniowy", "targ sniadaniowy", "targ rolny", "targ rolniczy",
    "biobazar", "ekobazar", "ekotarg", "bazar smakoszy", "bazar natury", "stary kleparz", "targ pietruszkowy",
    "mercado de productores", "mercado ecológico", "mercado ecologico", "mercado agrícola", "mercado agricola",
    "mercadillo del agricultor", "mercado de abastos", "mercadillo semanal", "mercado municipal",
    "mercado biológico", "mercado biologico", "feira semanal", "produtos regionais", "mercado dos lavradores", "praça da fruta",
    "mercato contadino", "mercato rionale", "mercato settimanale", "mercato coperto", "mercato di rialto", "mercato storico", "campagna amica",
    "tržnica", "trznica", "kmečka tržnica", "ekološka tržnica", "pazar", "pijaca", "plac",
    "piac", "vásárcsarnok", "piaccsarnok", "csarnok", "termelői piac", "őstermelői",
    "пијаца", "тржница", "пазар", "zelena pijaca", "gradska pijaca",
    "piața", "piata", "фермерски пазар", "зеленчуков пазар", "кооперативен пазар", "зелёный рынок", "рынок", "ecolocal",
    "λαϊκή αγορά", "αγορά", "pazari i ri", "tregu", "пазар", "farmers' market", "farmers market", "is-suq",
    "street market", "charter market", "covered market", "market hall", "country market", "food market", "produce market", "english market", "milk market", "borough market",
    "torvemarked", "torvedag", "torvehall", "torghandel", "saluhall", "bondens egen marknad", "bondens marked", "mathall", "mathöll", "fisketorget", "kauppatori", "kauppahalli", "grønt marked",
    "turgus", "turgelis", "tirgus", "centrāltirgus", "turg", "turuhoone", "avaturg", "taluturg", "keskturg", "ūkininkų",
    "ринок", "базар", "привоз", "озерка", "шувар", "фермерськ",
    "фермер",
)

CRAFT_KEYWORDS = (
    "kunsthandwerkermarkt", "kunsthandwerk", "handwerkermarkt", "handwerker-markt",
    "kreativmarkt", "kreativ-markt", "kreativmesse", "kreativbörse",
    "designmarkt", "design-markt", "design gipfel", "designfestival",
    "töpfermarkt", "toepfermarkt", "keramikmarkt", "kunstmarkt", "künstlermarkt",
    "kunst- und handwerk", "kunst & handwerk", "kunst und handwerk",
    "kunst & creatie", "kunst en creatie", "kunst- en creatie",
    "makersmarkt", "maker market", "makers market", "creamarkt", "creabeurs",
    "handgemacht", "handmade", "handgemaakt", "handwerkbeurs", "ambachtsmarkt",
    "manufakturmarkt", "geschenkemarkt", "kunstkaufhaus", "stoffmarkt", "nähmarkt",
    "marché artisanal", "marche artisanal", "marché d'artisans", "marché des créateurs",
    "marche des createurs", "ambachtenmarkt", "kunstambacht", "marché potier", "handwierk",
    "řemesln", "remesln", "remeseln", "hrnčířsk", "hrncirsk", "keramick", "rukoděln", "arttrh", "dizajn trh",
    "rękodzieł", "rekodziel", "rzemieśln", "rzemiesln", "targi rzemiosła", "targi designu", "ceramika",
    "mercado de artesanía", "mercado de artesania", "mercadillo artesanal", "feria de artesanía", "feria de artesania",
    "mercado de diseño", "feira de artesanato", "mercado de artesanato", "artesanato", "mercadillo hippy",
    "artigianato", "mercatino artigianale", "fatto a mano",
    "pazari i vjetër", "стара скопска чаршија", "crafts village", "traditional lace", "αγορά κυψέλης",
    "craft market", "makers market", "artisan market", "arts and crafts", "independent market", "designer mart",
    "kunsthåndværk", "konsthantverk", "hantverksmarknad", "håndverksmarked", "käsityömarkkinat", "designmarked", "søndagsmarkedet",
    "amatų mugė", "amatnieku tirdziņ", "käsitöölaat", "disainiturg",
    "вернісаж", "майстрів", "всі. свої", "вишиван", "крафтов", "косівський",
    "ремесл",
)

MUNICIPAL_RELEVANT_WORDS = (
    "weihnachtsmarkt", "weihnachtsdorf", "weihnachtszauber", "weihnachtswelt",
    "weihnachtstreff", "weihnachtszeit", "weihnachtsstadt", "weihnachtswäldchen",
    "weihnachtsalm", "adventsmarkt", "adventszauber", "adventsdorf", "nikolausmarkt", "nikolausdorf",
    "christkindlmarkt", "winterdorf", "winterzauber", "winterwelt", "winterzeit",
    "wintertraum", "dülmener winter", "berkel-winter", "hüttenzauber",
    "lichtermarkt", "lichterfest", "sternenmarkt", "krippenmarkt", "glühwein",
    "kunsthandwerkermarkt", "kunstmarkt", "designmarkt", "design gipfel",
    "jahrmarkt", "volksfest", "kirmes", "stadtfest", "stadtjubiläum", "frühjahrsmarkt",
    "herbstmarkt", "neujahrsmarkt", "ostermarkt", "pfingstmarkt",
    "verkaufsoffen", "schützenfest", "weinfest", "streetfood",
    "krammarkt", "wintermarkt", "rummel", "karneval", "rosenmontag",
    "frühlingsfest", "herbstfest", "sommerfest", "osterfeuer",
) + FLOHMARKT_KEYWORDS + KIDS_KEYWORDS + FARMERS_KEYWORDS + CRAFT_KEYWORDS

BAD_MUNICIPAL_TITLE_RE = re.compile(
    r"^(?:startseite|veranstaltung|veranstaltungen|veranstaltungskalender|event|events|"
    r"termin|termine|übersicht|kalender|aktuelles|märkte|marktplatz|"
    r"ehrenamt|tourismus\s*&\s*freizeit|kunst\s+im\s+rathaus|"
    r"ausstellung\b.*|vernissage\b.*|lesung\b.*|vortrag\b.*|führung\b.*|stadtführung\b.*|"
    r"konzert\b.*|theater\b.*|kabarett\b.*|comedy\b.*|kino\b.*|film\b.*|"
    r"workshop\b.*|kurs\b.*|seminar\b.*|blutspende\b.*|sprechstunde\b.*|"
    r"stadt\s+\S+|rathaus\s+\S+|kulturbahnhof\b.*|musikschule\b.*|religio\b.*|"
    r"weitere\s+adventssamstage|[\d\s\-/+()]{6,}|"
    r"\d{1,2}\.?\s+(?:januar|februar|märz|maerz|april|mai|juni|juli|august|september|oktober|november|dezember)(?:\s+\w{3,4})?)$",
    re.I,
)

NON_STREET_WORDS = {
    "verkaufsplatz", "parkplatz", "ausstellungsplatz", "standplatz",
    "flohmarktplatz", "veranstaltungsplatz", "rundweg", "fußweg",
    "radweg", "schleichweg", "ausweg", "umweg",
}

EVENT_WORDS_NOT_STREET = (
    "flohmarkt", "trödel", "weihnacht", "christkindl", "adventskalender", "jahrmarkt", "basar", "börse", "kirmes", "stadtfest",
)

MARKET_TITLE_WORDS = (
    "markt", "floh", "trödel", "basar", "börse", "messe", "fest",
    "kirmes", "advent", "weihnacht", "nikolaus", "klamotte", "antik",
    "vinyl", "bücher", "kleider", "kinder", "design", "gipfel",
    "preußenstadion", "stadion", "konzert", "singen", "karneval", "ярмар", "рынок", "барахол",
)

GERMAN_DATE_RE = re.compile(r"\b(\d{1,2})\.\s?(\d{1,2})\.\s?(20\d{2})\b")
FULL_DATE_RANGE_RE = re.compile(
    r"\b(\d{1,2})\.\s?(\d{1,2})\.\s?(20\d{2})\s*(?:[–—-]|\bbis\b|\bt/m\b|\btot(?:\s+en\s+met)?\b|\bdo\b)\s*(\d{1,2})\.\s?(\d{1,2})\.\s?(20\d{2})\b",
    re.I,
)
NL_DASH_RANGE_RE = re.compile(
    r"\b(\d{1,2})-(\d{1,2})-(20\d{2})\s*(?:[–—-]|\bbis\b|\bt/m\b|\btot(?:\s+en\s+met)?\b|\bdo\b)\s*(\d{1,2})-(\d{1,2})-(20\d{2})\b",
    re.I,
)
DATE_RANGE_SHORT_RE = re.compile(r"\b(\d{1,2})\.\s?(\d{1,2})\.?\s*(?:[–—-]|\bbis\b|\bdo\b)\s*(\d{1,2})\.\s?(\d{1,2})\.?(?:\s*(20\d{2}))?\b", re.I)
TIME_RE = re.compile(r"(?<!\d\.)\b([0-2]?\d[:.][0-5]\d)(?!\.\d)\s*(?:[-–—]|bis|до)\s*([0-2]?\d[:.][0-5]\d)(?!\.\d)\b", re.I)
TIME_UHR_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*Uhr\s*(?:[-–—]|bis)\s*(\d{1,2})(?::(\d{2}))?\s*Uhr\b", re.I)
TIME_SHORT_UHR_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*[-–—]\s*(\d{1,2})(?::(\d{2}))?\s*Uhr\b", re.I)
BEGINN_ENDE_TIME_RE = re.compile(r"\bbeginn\s*(\d{1,2})[:.](\d{2})\s*[/\-–—\s]+ende\s*(\d{1,2})[:.](\d{2})\b", re.I)
SINGLE_TIME_UHR_RE = re.compile(r"\b(?:ab\s+)?(\d{1,2})[:.](\d{2})\s*Uhr\b|\b(?:ab\s+)(\d{1,2})\s*Uhr\b", re.I)
BARE_TIME_LINE_RE = re.compile(r"^\s*(?:ab\s+|von\s+)?(\d{1,2})[:.](\d{2})(?:\s*(?:[-–—]|bis)\s*(\d{1,2})[:.](\d{2}))?(?:\s*Uhr)?[.,]?\s*$", re.I)
PLZ_CITY_RE = re.compile(r"\b(\d{5})[\s,\-–]+([A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-/() ]{1,45})")

STREET_RE = re.compile(
    r"\b((?:(?:[Aa]n\s+der|[Aa]m|[Aa]uf\s+der|[Aa]uf\s+dem|[Ii]m|[Ii]n\s+der|[Uu]nter\s+den|[Vv]or\s+dem|[Zz]u\s+den|[Zz]um|[Zz]ur)\s+)?"
    r"(?:[A-ZÄÖÜ][a-zäöüß\-]+\s+)?"
    r"[A-ZÄÖÜ][a-zäöüß\-]*(?:[Ss]traße|[Ss]trasse|[Ss]tr\.|[Ww]eg|[Pp]latz|[Aa]llee|[Rr]ing|[Dd]amm|[Cc]haussee|[Gg]asse|(?<![äÄ])[Uu]fer|[Bb]rücke|[Bb]ruecke|[Zz]iegelei)\b"
    r"(?:\s+[1-9]\d{0,3}(?!\d)[a-zA-Z]?(?!\w))?)"
)

STREET_WITH_NUM_RE = re.compile(
    r"\b((?:(?:[Aa]n\s+der|[Aa]m|[Aa]uf\s+der|[Aa]uf\s+dem|[Ii]m|[Ii]n\s+der)\s+)?"
    r"(?:[A-ZÄÖÜ][a-zäöüß\-]+\s+)?"
    r"[A-ZÄÖÜ][a-zäöüß\-]{2,}(?:kamp|garten|feld|berg|heide|tor|hof|park|pfad|steig|stiege|bogen|winkel|gürtel|promenade)"
    r"\s+[1-9]\d{0,3}(?!\d)[a-zA-Z]?(?!\w))"
)

LANDMARK_RE = re.compile(
    r"\b(Marktplatz|Kirchplatz|Rathausplatz|Schlossplatz|Domplatz|Prinzipalmarkt|Aegidiimarkt|"
    r"Überwasserkirche|Lambertikirchplatz|Mühlenhof|Alter\s+Markt|Roncalliplatz|Heumarkt|Neumarkt|"
    r"Rudolfplatz|Hansaplatz|CentrO|Preußenstadion|Franz-Rohls-Platz|Jakobikirche|St\.\s*Lamberti|"
    r"Anna\s+Katharina|Walkenbrückentor|Bürgerhalle|"
    r"Stadthalle\s+(?!Samstag\b|Sonntag\b|Montag\b|Dienstag\b|Mittwoch\b|Donnerstag\b|Freitag\b|die\b|der\b|das\b|und\b|mit\b|in\b|im\b|am\b|an\b|auf\b|Wand\b|alle\b)[A-ZÄÖÜ][a-zäöüß\-]+|"
    r"Westfalenhalle[n]?|Vestlandhalle|Zentralhallen|Halle\s+Münsterland|Jahrhunderthalle|"
    r"Sauerlandhalle|Eissporthalle|Halle\s+Gartlage|Veltins\s+Arena|Grotenburg[-\s]Stadion|"
    r"Trabrennbahn|Pferderennbahn|Rennbahn|Autokino|MediaPark|Kurpark|Schützenplatz|Schützenhalle|"
    r"Festplatz|Kirmesplatz|Ruhr[-\s]Universität|Ruhr\s+Uni|Messehalle|Areal\s+Böhler|"
    r"Schloss\s+Bad\s+[A-ZÄÖÜ][a-zäöüß\-]+|"
    r"Schloss\s+(?!alle\b|Bad\b|und\b|mit\b|in\b|im\b|am\b|an\b|auf\b|die\b|der\b|das\b|Weihnachtsmarkt\b|Weihnachts\w*\b|Romantischer\b)[A-ZÄÖÜ][a-zäöüß\-]+|"
    r"Burg\s+(?!alle\b|und\b|mit\b|in\b|im\b|am\b|an\b|auf\b|die\b|der\b|das\b)[A-ZÄÖÜ][a-zäöüß\-]+|"
    r"Möbel\s+Roller|Möbel\s+Ostermann|POCO|IKEA|Edeka\s+Center|Kaufland|Marktkauf|Globus|toom|OBI|Bauhaus|Hagebaumarkt|Hornbach|Real)\b",
    re.I,
)

BAD_TITLE_RE = re.compile(
    r"^\[?\s*(alle\s+)?(mehr(\s+(informatie|info|erfahren))?|details|info|karte|weiterlesen|bekijk(\s+(meer|evenement|details))?|toon\s+info|meer(\s+info)?|favorite_border|city|veranstaltung|veranstaltungen|подробности|privacy|facebook|newsletter|la\s+newsletter\b.*|plus\s+de\s+filtres|tous\s+les\s+(?:lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche)s?|nach\s+weihnachten\s+geöffnet\b.*|geöffnet\s+nach\s+weihnachten\b.*|distance|province|belgique|bruxelles|adresse|vendredi|samedi|dimanche|décembre|decembre|janvier|février|fevrier|mars|avril|vandaag|vandaag\s+gesloten|dans\s+la\s+même\s+catégorie|que\s+faire\s+à\s+proximité\??|suivez\s+quefaire\.be.*|\[email\s+protected\])\s*\]?$",
    re.I,
)
JUNK_BETEP_RE = re.compile(
    r"\(?\s*сайт организатора[^)]*\)?|\(?\s*откроется в новой вкладке\s*\)?",
    re.I,
)

GERMAN_MONTHS = {
    "januar": 1, "jänner": 1, "jaenner": 1, "jän": 1, "jaen": 1,
    "februar": 2, "märz": 3, "maerz": 3, "april": 4,
    "mai": 5, "juni": 6, "juli": 7, "august": 8,
    "september": 9, "oktober": 10, "november": 11, "dezember": 12,
    # Итальянские названия месяцев (Тичино / CH)
    "gennaio": 1, "gen": 1, "febbraio": 2, "marzo": 3, "aprile": 4, "mag": 5, "giu": 6, "lug": 7, "sett": 9, "ott": 10,
    "maggio": 5, "giugno": 6, "luglio": 7, "agosto": 8,
    "settembre": 9, "ottobre": 10, "dicembre": 12,
    # Нидерландские названия и сокращения месяцев
    "januari": 1, "jan": 1,
    "februari": 2, "feb": 2,
    "maart": 3, "mrt": 3,
    "apr": 4,
    "mei": 5,
    "jun": 6,
    "jul": 7,
    "augustus": 8, "aug": 8,
    "sep": 9, "sept": 9,
    "okt": 10,
    "nov": 11,
    "december": 12, "dec": 12, "dez": 12, "mär": 3, "mrz": 3,
    # Французские названия и сокращения месяцев (BE / LU)
    "janvier": 1, "janv": 1,
    "février": 2, "fevrier": 2, "févr": 2, "fevr": 2,
    "mars": 3,
    "avril": 4, "avr": 4,
    "juin": 6,
    "juillet": 7, "juil": 7,
    "août": 8, "aout": 8,
    "septembre": 9,
    "octobre": 10,
    "novembre": 11,
    "décembre": 12, "decembre": 12, "déc": 12,
    # Чешские названия и сокращения месяцев (именительный + родительный падеж + ASCII + 3-букв.)
    "leden": 1, "ledna": 1, "led": 1,
    "únor": 2, "února": 2, "unor": 2, "unora": 2, "úno": 2, "uno": 2,
    "březen": 3, "března": 3, "brezen": 3, "brezna": 3, "bře": 3, "bre": 3,
    "duben": 4, "dubna": 4, "dub": 4,
    "květen": 5, "května": 5, "kveten": 5, "kvetna": 5, "kvě": 5, "kve": 5,
    "červen": 6, "června": 6, "cerven": 6, "cervna": 6, "čvn": 6, "cvn": 6,
    "červenec": 7, "července": 7, "cervenec": 7, "cervence": 7, "čvc": 7, "cvc": 7,
    "srpen": 8, "srpna": 8, "srp": 8,
    "září": 9, "zari": 9, "zář": 9, "zar": 9,
    "říjen": 10, "října": 10, "rijen": 10, "rijna": 10, "říj": 10, "rij": 10,
    "listopad": 11, "listopadu": 11,
    "prosinec": 12, "prosince": 12, "pro": 12,
    # Словацкие названия месяцев (именительный + родительный падеж + ASCII)
    "január": 1, "januára": 1, "januara": 1,
    "február": 2, "februára": 2, "februara": 2,
    "marec": 3, "marca": 3,
    "apríl": 4, "apríla": 4, "aprila": 4,
    "máj": 5, "mája": 5, "maj": 5, "maja": 5,
    "jún": 6, "júna": 6, "juna": 6,
    "júl": 7, "júla": 7, "jula": 7,
    "augusta": 8,
    "septembra": 9,
    "október": 10, "októbra": 10, "oktobra": 10,
    "novembra": 11,
    "decembra": 12,
    # Польские названия и сокращения месяцев (именительный + родительный падеж + ASCII + 3-букв.)
    "styczeń": 1, "styczen": 1, "stycznia": 1, "sty": 1,
    "luty": 2, "lutego": 2, "lut": 2,
    "marzec": 3, "marca": 3, "mar": 3,
    "kwiecień": 4, "kwiecien": 4, "kwietnia": 4, "kwi": 4,
    "maja": 5,
    "czerwiec": 6, "czerwca": 6, "cze": 6,
    "lipiec": 7, "lipca": 7, "lip": 7,
    "sierpień": 8, "sierpien": 8, "sierpnia": 8, "sie": 8,
    "wrzesień": 9, "wrzesien": 9, "września": 9, "wrzesnia": 9, "wrz": 9,
    "październik": 10, "pazdziernik": 10, "października": 10, "pazdziernika": 10, "paź": 10, "paz": 10,
    "listopada": 11, "lis": 11,
    "grudzień": 12, "grudzien": 12, "grudnia": 12, "gru": 12,
    # Испанские, португальские и каталанские названия и сокращения месяцев
    "enero": 1, "ene": 1, "janeiro": 1, "gener": 1,
    "febrero": 2, "fevereiro": 2, "fev": 2, "febrer": 2,
    "marzo": 3, "março": 3, "marco": 3, "març": 3,
    "abril": 4, "abr": 4,
    "mayo": 5, "may": 5, "maio": 5, "mai": 5, "maig": 5,
    "junio": 6, "junho": 6, "juny": 6,
    "julio": 7, "julho": 7, "juliol": 7,
    "agosto": 8, "ago": 8, "agost": 8,
    "septiembre": 9, "setiembre": 9, "setembro": 9, "setembre": 9, "set": 9,
    "octubre": 10, "oct": 10, "outubro": 10, "out": 10,
    "noviembre": 11, "novembro": 11,
    "diciembre": 12, "dic": 12, "dezembro": 12, "desembre": 12,
    # Венгерские названия месяцев (HU)
    "március": 3, "marcius": 3, "április": 4, "aprilis": 4, "május": 5, "majus": 5,
    "június": 6, "junius": 6, "július": 7, "julius": 7, "augusztus": 8,
    "szeptember": 9, "szept": 9, "október": 10,
    # Хорватские и словенские названия месяцев (HR / SI)
    "siječanj": 1, "siječnja": 1, "sijecanj": 1, "sijecnja": 1,
    "veljača": 2, "veljače": 2, "veljaca": 2, "veljace": 2,
    "ožujak": 3, "ožujka": 3, "ozujak": 3, "ozujka": 3,
    "travanj": 4, "travnja": 4, "svibanj": 5, "svibnja": 5,
    "lipanj": 6, "lipnja": 6, "srpanj": 7, "srpnja": 7,
    "kolovoz": 8, "kolovoza": 8, "rujan": 9, "rujna": 9,
    "studeni": 11, "studenog": 11, "studenoga": 11,
    "prosinac": 12, "prosinca": 12,
    "januarja": 1, "februarja": 2, "junij": 6, "junija": 6,
    "julij": 7, "julija": 7, "avgust": 8, "avgusta": 8,
    "oktobra": 10, "decembra": 12,
    # Сербские / боснийские / черногорские названия месяцев (RS / BA / ME)
    "mart": 3, "marta": 3, "aprila": 4, "juna": 6, "jula": 7,
    "septembar": 9, "oktobar": 10, "novembar": 11, "decembar": 12,
    # Румынские / молдавские названия месяцев (RO / MD)
    "ianuarie": 1, "februarie": 2, "martie": 3, "aprilie": 4,
    "iunie": 6, "iulie": 7, "septembrie": 9, "octombrie": 10,
    "noiembrie": 11, "decembrie": 12,
    # Украинские названия месяцев (UA)
    "січень": 1, "січня": 1, "лютий": 2, "лютого": 2, "березень": 3, "березня": 3,
    "квітень": 4, "квітня": 4, "травень": 5, "травня": 5, "червень": 6, "червня": 6,
    "липень": 7, "липня": 7, "серпень": 8, "серпня": 8, "вересень": 9, "вересня": 9,
    "жовтень": 10, "жовтня": 10, "листопад": 11, "листопада": 11, "грудень": 12, "грудня": 12,
}

NL_WEEKDAY_RE = re.compile(
    r"\b(?:maandag|dinsdag|woensdag|donderdag|vrijdag|zaterdag|zondag|ma|di|wo|do|vr|za|zo)\b",
    re.I,
)
NL_SLASH_DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(20\d{2})\b")
ISO_DATE_RE = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")
HU_DOT_DATE_RE = re.compile(r"\b(20\d{2})\.(\d{2})\.(\d{2})\.?")
_MONTH_NAMES_PAT = "|".join(sorted(GERMAN_MONTHS.keys(), key=len, reverse=True))
GERMAN_NAMED_DATE_RE = re.compile(
    r"\b(\d{1,2})\.?\s+(?:(?:de|d['’])\s*)?(" + _MONTH_NAMES_PAT + r")\.?\s+(?:de\s+)?(20\d{2})\b",
    re.I,
)
GERMAN_NAMED_NO_YEAR_RE = re.compile(
    r"\b(\d{1,2})\.?\s+(?:(?:de|d['’])\s*)?(" + _MONTH_NAMES_PAT + r")\.?\b",
    re.I,
)
NL_DASH_DATE_RE = re.compile(r"\b(\d{1,2})-(\d{1,2})-(20\d{2})\b")
NL_SHORT_DASH_DATE_RE = re.compile(r"\b([0-3]\d)-([01]\d)(?!-\d|\.)\b")
NL_VANDAAG_UNTIL_RE = re.compile(
    r"\bvandaag\s*(?:t/m|tot\s+en\s+met|tot)\s*(\d{1,2})\.?\s+(" + _MONTH_NAMES_PAT + r")\.?(?:\s*['’]?(20\d{2}))?\b",
    re.I,
)
NL_CROSS_MONTH_RANGE_RE = re.compile(
    r"\b(\d{1,2})(?:er|\.)?\s+(?:(?:de|d['’])\s*)?(" + _MONTH_NAMES_PAT + r")\.?(?:\s*(?:de\s+)?(20\d{2}))?\s*(?:t/m|tot\s+en\s+met|tot|bis|au|jusqu['’]au|do|al|ao|a|[–—-])\s*(\d{1,2})(?:er|\.)?\s+(?:(?:de|d['’])\s*)?(" + _MONTH_NAMES_PAT + r")\.?(?:\s*(?:de\s+)?(20\d{2}))?\b",
    re.I,
)
NL_SAME_MONTH_RANGE_RE = re.compile(
    r"\b(\d{1,2})(?:er|\.)?\s*(?:t/m|tot\s+en\s+met|tot|bis|au|et|en|und|do|al|ao|y|e|i|a|\+|[–—-])\s*(\d{1,2})(?:er|\.)?\s+(?:(?:de|d['’])\s*)?(" + _MONTH_NAMES_PAT + r")\.?(?:\s*(?:de\s+)?['’]?(20\d{2}|\d{2}))?\b",
    re.I,
)
DOT_SAME_MONTH_RANGE_RE = re.compile(
    r"\b(\d{1,2})\.?\s*(?:[–—-]|\bi\b)\s*(\d{1,2})\.\s?(\d{1,2})\.\s?(20\d{2})\b",
    re.I,
)
NL_PLZ_CITY_RE = re.compile(r"\b(\d{4}\s?[A-Z]{2})[\s,\-–]+([A-Z][A-Za-zÀ-ÿ\-/() ']{1,42})")
NL_STREET_RE = re.compile(
    r"\b([A-ZÀ-ÿ][a-zà-ÿ\-]+(?:straat|laan|plein|weg|kade|singel|gracht|dreef|pad|hof|baan)(?:\s*\d{1,4}[a-zA-Z]?)?)\b"
)
NL_LANDMARK_RE = re.compile(
    r"\b(Gemeentegrot|Fluweelengrot|MergelRijk|Wilhelminagrot|Kerststad\s+Valkenburg|"
    r"Vrijthof|Marktplein|MECC\s+Maastricht|MECC|Brabanthallen|Jaarbeurs|IJsselhallen|Megaland)\b",
    re.I,
)
BE_PLZ_CITY_RE = re.compile(r"\b(?!20[23]\d\b)([1-9]\d{3})\s+([A-ZÀ-ÿ][A-Za-zÀ-ÿ\'\- ]{1,38})")
LU_PLZ_CITY_RE = re.compile(r"\b(?:L-)?(?!20[23]\d\b)([1-9]\d{3})\s+([A-ZÀ-ÿ][A-Za-zÀ-ÿ\'\- ]{1,38})")
FR_NL_STREET_RE = re.compile(
    r"\b((?:Rue|Avenue|Place|Boulevard|Chaussée|Chaussee|Quai|Grand-Place|Parvis|Allée|Esplanade)\s+[A-ZÀ-ÿa-zà-ÿ0-9\'\- ]{3,40}|"
    r"[A-ZÀ-ÿ][a-zà-ÿ\-]+(?:straat|laan|plein|weg|steenweg|kaai|dreef|markt|baan|kade|gracht)(?:\s*\d{1,4}[a-zA-Z]?)?)\b"
)
BE_LU_LANDMARK_RE = re.compile(
    r"\b(Grand-Place|Grote\s+Markt|Groenplaats|Sint-Baafsplein|Korenmarkt|Place\s+Saint-Lambert|"
    r"Place\s+d['’]Armes|Place\s+de\s+la\s+Constitution|Place\s+de\s+Paris|Place\s+Sainte-Catherine|"
    r"Kolonel\s+Dusartplein|Ladeuzeplein|Jeu\s+de\s+Balle|Vossenplein|Luxexpo|Brussels\s+Expo|Flanders\s+Expo|Antwerp\s+Expo)\b",
    re.I,
)

RU_MONTHS = {
    "января": 1, "янв": 1,
    "февраля": 2, "фев": 2,
    "марта": 3, "мар": 3,
    "апреля": 4, "апр": 4,
    "мая": 5, "май": 5,
    "июня": 6, "июн": 6,
    "июля": 7, "июл": 7,
    "августа": 8, "авг": 8,
    "сентября": 9, "сен": 9,
    "октября": 10, "окт": 10,
    "ноября": 11, "ноя": 11,
    "декабря": 12, "дек": 12,
}
RU_DATE_RANGE_RE = re.compile(
    r"\b(\d{1,2})\s+(" + "|".join(RU_MONTHS.keys()) + r")\.?\s*[–—-]\s*(\d{1,2})\s+(" + "|".join(RU_MONTHS.keys()) + r")\.?(?:\s*(20\d{2}))?\b",
    re.I,
)

CITY_STOP_RE = re.compile(
    r"\s+(?:Veranstalter|Verkaufsplatz|Parkplatz|Ausstellungsplatz|Floh|Trödel|Hallentrödel|"
    r"Volksflohmarkt|Rathaus-Flohmarkt|Antik|Weihnacht|Weiberkram|Geisweider|"
    r"Freigelände|überdacht|teilweise|Brauns|Krencky|Benu|K-Events|Höfges|Melan|DHD|"
    r"CTS-Märkte|Geide-Märkte|Rieder-Märkte|Adler-Märkte|Nori-Meier|Jomos|HECO|Zensen|"
    r"Werbe-|Verein|Hotel|Agentur|Events?|Märkte|Maerkte|Markt|GmbH|UG|GbR|Inh\.|Team|"
    r"Service|Promotion|Messe|Locatie|Binnen|Meer|Eintritt|Kostenlos|Kostenfrei|"
    r"Flohmartkt|Flohmarkthalle|Flohmärkte|Wöchentlicher|Serientermin|Marktorga|Fundgrube|"
    r"Festspielhaus|Trödelteam|Schatzkistchen|Rosenheinrich|Jeder|Jeden|Geöffnet|NICHT|"
    r"HANSEN|Gero|Friedt|Enkler|Rietz|Sehrt|Timke|Herzog|Showtechnik|Lübker|person|Udo|"
    r"Schäfer|Singh|Hofmann|Schweicher|Eventmanagement|Marktveranstaltung|Didis|"
    r"Frauenklamotte|Durus|Weiss|American|Bassi|Beauty|Veranstaltungsagentur|Keine|Firma|Marktagentur|Live|Fa\.|"
    r"ab|am|im|in|bei|von|bis|Uhr|Sa\.|So\.|Mo\.|Di\.|Mi\.|Do\.|Fr\.)\b",
    re.I,
)
# Хвосты, начинающиеся с основы слова (Flohmarkt, Frauenflohmarkt, Nord-Flohmarkt, Trödelmärkte, Schwarzmaerkte, Veranstaltungs-...).
# В CITY_STOP_RE такие слова не ловились: после альтернативы стоит \\b, а «Floh» внутри «Flohmarkt» границы слова не даёт.
CITY_STEM_RE = re.compile(
    r"\s+\S*(?:floh|trödel|troedel|schwarzm|veranstalt|antikm|weihnachtsm|plakatier)\S*.*$",
    re.I,
)
_CITY_PREFIX_WORDS = {
    "bad", "sankt", "st.", "neu", "groß", "gross", "klein", "hann.", "lutherstadt",
    "bergisch", "schwäbisch", "königs", "hohen", "ober", "unter", "nieder", "alt",
    "hansestadt", "heilbad", "ostseebad", "nordseebad", "seebad", "kloster", "markt",
    "kurort", "luftkurort", "flecken", "universitätsstadt",
}
_CITY_CONNECTORS = {
    "am", "an", "im", "in", "ob", "bei", "vor", "vorm", "vom", "zum", "zur", "der", "die", "den", "dem",
    "auf", "unter", "über", "ot", "(", "-", "/",
}
# безобидные вторые слова (части названия/района), которые не режем
_CITY_KEEP_SECOND = {"land", "tiengen", "nahe", "süd", "nord", "ost", "west", "mitte", "altstadt", "stadt"}


def _is_city_connector(tok: str) -> bool:
    low = tok.lower()
    return low in _CITY_CONNECTORS or len(low) == 1 or bool(re.match(r"^[a-zäöü]{1,2}\.", low))


def collapse_city_tail(city: str, aggressive: bool = False) -> str:
    """Отсекает хвост-организатора после названия города («Bad Dürkheim Andreas Hövelmeyer Neu» -> «Bad Dürkheim»).
    Допустимые хвосты: «am Main», «an der Weinstraße», «a.d. Isar», «(Bergstraße)», «OT ...» —
    связки плюс одно слово-название. aggressive=True режет и двухсловные остатки; нужен для источников,
    где за городом сразу идёт текст организатора (marktcom, meine-flohmarkt-termine, krencky, brauns)."""
    tokens = (city or "").replace(";", " ").split()
    if len(tokens) < 2:
        return " ".join(tokens)
    if normalize_de_ascii(" ".join(tokens).lower()) in CITY_COORDS:
        return " ".join(tokens)
    n_pref = 2 if tokens[0].lower() in _CITY_PREFIX_WORDS else 1
    if len(tokens) <= n_pref:
        return " ".join(tokens)
    head = tokens[:n_pref]
    rest = tokens[n_pref:]
    if rest[0].startswith("(") or _is_city_connector(rest[0]):
        keep, k = [], 0
        while k < len(rest) and (_is_city_connector(rest[k]) or rest[k].startswith("(")) and not re.search(r"\d", rest[k]):
            keep.append(rest[k]); k += 1
        if k < len(rest) and not re.search(r"\d", rest[k]) and not (keep and keep[-1].startswith("(")):
            keep.append(rest[k])
        return " ".join(head + keep)
    if any(re.search(r"\d", t) for t in rest):
        return " ".join(head)
    if len(rest) == 1 and rest[0].lower() in _CITY_KEEP_SECOND:
        return " ".join(tokens)
    if aggressive or len(rest) >= 2:
        return " ".join(head)
    return " ".join(tokens)


ALLCAPS_TAIL_RE = re.compile(r"\s+[A-ZÄÖÜ]{2,}(?:\s+[A-ZÄÖÜ]{2,})+.*$")

KNOWN_CITIES_BY_LEN = sorted(CITY_COORDS.keys(), key=len, reverse=True)
AMBIGUOUS_DE_CITIES = {"essen", "leer", "lage", "wehr", "halle"}
CITY_BOUNDARY_PATTERNS = []
for _known_de in KNOWN_CITIES_BY_LEN:
    if len(_known_de) < 4:
        continue
    if _known_de == "essen":
        _pat_de = re.compile(
            r"(?<!\b[Zz]um\s)(?<!\b[Bb]eim\s)(?<!\b[Ww]armes\s)(?<!\b[Ll]eckeres\s)(?<!\b[Gg]utes\s)(?<!\b[Ff]ür\s)"
            r"\bEssen\b"
            r"(?!\s*(?:und|&|trinken|Trinken|gibt|oder|gehen))",
        )
    elif _known_de in ("münster", "muenster"):
        _pat_de = re.compile(r"(?<!\b[Bb]ad\s)\b" + re.escape(_known_de) + r"\b", re.I)
    elif _known_de in AMBIGUOUS_DE_CITIES:
        _pat_de = re.compile(r"\b" + re.escape(_known_de.capitalize()) + r"\b")
    else:
        _pat_de = re.compile(r"\b" + re.escape(_known_de) + r"\b", re.I)
    CITY_BOUNDARY_PATTERNS.append((_known_de, _pat_de))

NL_CITIES_BY_LEN = sorted(NL_CITY_COORDS.keys(), key=len, reverse=True)
AMBIGUOUS_NL_CITIES = {"best", "echt", "heel", "goes", "born", "stein", "bergen", "hoorn", "houten"}
NL_CITY_BOUNDARY_PATTERNS = []
for _known in NL_CITIES_BY_LEN:
    if len(_known) < 4:
        continue
    if _known == "best":
        _pat = re.compile(r"(?<!\bDen\s)\bBest\b(?!\s+of\b)")
    elif _known == "houten":
        _pat = re.compile(
            r"(?<!\bmet\s)(?<!\bvan\s)(?<!\bde\s)(?<!\been\s)\bHouten\b"
            r"(?!\s+(?:kraam|kramen|kraampje|chalet|huisje|blokhut|speelgoed|stalletje|vloer|plank|kerst|beeld|markt))",
        )
    elif _known in AMBIGUOUS_NL_CITIES:
        _pat = re.compile(r"\b" + re.escape(_known.capitalize()) + r"\b")
    else:
        _pat = re.compile(r"\b" + re.escape(_known) + r"\b", re.I)
    NL_CITY_BOUNDARY_PATTERNS.append((_known, _pat))

NL_FOREIGN_CITY_RE = re.compile(
    r"\b(?:Manchester|Cochem|Keulen|Köln|Oberhausen|Düsseldorf|Aken|Aachen|Münster|"
    r"Antwerpen|Brugge|Brussel|Gent|Londen|Parijs|Praag|Wenen|Berlijn|"
    r"Dortmund|Essen|Duisburg|Bochum|Krefeld|Osnabrück|Bremen|Oldenburg|CentrO|Monschau|Rüdesheim)\b",
    re.I,
)


def find_known_nl_city_in_text(text: str) -> str:
    if not text:
        return ""
    for known, pat in NL_CITY_BOUNDARY_PATTERNS:
        m = pat.search(text)
        if m:
            matched = m.group(0)
            return matched[0].upper() + matched[1:]
    return ""


BE_CITIES_BY_LEN = sorted(BE_CITY_COORDS.keys(), key=len, reverse=True)
AMBIGUOUS_BE_CITIES = {"boom", "peer", "halle", "bergen", "forest", "mol", "ath", "huy", "spa", "asse", "bree", "pelt"}
BE_CITY_BOUNDARY_PATTERNS = []
for _known_be in BE_CITIES_BY_LEN:
    if len(_known_be) < 3:
        continue
    if _known_be in AMBIGUOUS_BE_CITIES or len(_known_be) <= 3:
        _pat_be = re.compile(r"\b" + re.escape(_known_be.capitalize()) + r"\b")
    else:
        _pat_be = re.compile(r"\b" + re.escape(_known_be) + r"\b", re.I)
    BE_CITY_BOUNDARY_PATTERNS.append((_known_be, _pat_be))

LU_CITIES_BY_LEN = sorted(LU_CITY_COORDS.keys(), key=len, reverse=True)
LU_CITY_BOUNDARY_PATTERNS = []
for _known_lu in LU_CITIES_BY_LEN:
    if len(_known_lu) < 4:
        continue
    _pat_lu = re.compile(r"\b" + re.escape(_known_lu) + r"\b", re.I)
    LU_CITY_BOUNDARY_PATTERNS.append((_known_lu, _pat_lu))


def find_known_be_city_in_text(text: str) -> str:
    if not text:
        return ""
    for known, pat in BE_CITY_BOUNDARY_PATTERNS:
        m = pat.search(text)
        if m:
            return BE_CITY_CANONICAL.get(known, m.group(0)[0].upper() + m.group(0)[1:])
    return ""


def find_known_lu_city_in_text(text: str) -> str:
    if not text:
        return ""
    for known, pat in LU_CITY_BOUNDARY_PATTERNS:
        m = pat.search(text)
        if m:
            return LU_CITY_CANONICAL.get(known, m.group(0)[0].upper() + m.group(0)[1:])
    return ""


_BE_LU_FAKE_CITIES = {
    "vandaag", "vandaag gesloten", "vandaag gesloten gratis", "vandaag gesloten betaald",
    "rommelmarkten", "rommelmarkt", "samedi", "vendredi", "dimanche", "pina's", "adresse",
    "distance", "décembre", "decembre", "janvier", "février", "newsletter", "facebook",
    "belgique", "province", "privacy",
}


def clean_be_city(raw_city: str) -> str:
    c = re.sub(r"\s*\([^)]*\)", "", raw_city or "").strip(" ,.-|/:;")
    c = re.split(r"\b(?:België|Belgie|Belgique|Belgium|Hainaut|Brabant\s+wallon|Vlaams-Brabant|Oost-Vlaanderen|West-Vlaanderen|Brocante|Rommelmarkt|Vlooienmarkt|Téléphone|Telephone|Partager)\b", c, flags=re.I)[0].strip(" ,.-|/:;")
    known = find_known_be_city_in_text(c)
    res = known or c[:38]
    if res.lower().strip() in _BE_LU_FAKE_CITIES or res.lower().startswith("vandaag "):
        return ""
    if res.isupper() and len(res) > 2:
        res = res.title()
    return BE_CITY_CANONICAL.get(res.lower(), res)


def clean_lu_city(raw_city: str) -> str:
    c = re.sub(r"\s*\([^)]*\)", "", raw_city or "").strip(" ,.-|/:;")
    c = re.split(r"\b(?:Grand-Duché|Brocante|Marché|Weihnachtsmarkt|Téléphone|Telephone)\b", c, flags=re.I)[0].strip(" ,.-|/:;")
    known = find_known_lu_city_in_text(c)
    res = known or c[:38]
    if res.lower().strip() in _BE_LU_FAKE_CITIES or res.lower().startswith("vandaag "):
        return ""
    if res.isupper() and len(res) > 2:
        res = res.title()
    return LU_CITY_CANONICAL.get(res.lower(), res)



def normalize_de_ascii(s: str) -> str:
    return (
        s.lower()
        .replace("ue", "ü")
        .replace("oe", "ö")
        .replace("ae", "ä")
    )


def find_known_city_in_text(text: str) -> str:
    if not text:
        return ""
    for known, pat in CITY_BOUNDARY_PATTERNS:
        m = pat.search(text)
        if m:
            matched = m.group(0)
            return matched[0].upper() + matched[1:]
    return ""


def is_valid_de_plz(plz: str) -> bool:
    if not plz or len(plz) != 5 or not plz.isdigit():
        return True
    p2 = plz[:2]
    return p2 not in INVALID_DE_PLZ2 and "01" <= p2 <= "99"


is_nrw_plz = is_valid_de_plz


def extract_clean_street(text: str, city: str = "") -> str:
    city_stem = re.split(r"[,(/\s\-]", (city or "").strip().lower())[0]
    for pattern in (STREET_RE, STREET_WITH_NUM_RE):
        for m in pattern.finditer(text or ""):
            cand = re.sub(r"\s+", " ", m.group(1)).strip(" ,.-")
            if re.search(r"[а-яА-ЯёЁ]", cand):
                continue
            low_c = cand.lower()
            if any(ew in low_c for ew in EVENT_WORDS_NOT_STREET) or "käufer" in low_c:
                continue
            words_clean = [re.sub(r"\W+", "", w).lower() for w in cand.split()]
            if any(w in NON_STREET_WORDS for w in words_clean):
                continue
            # Отсекаем ложные «улицы» вида «Alsfeld 19» / «Krefeld 27» / «Nürnberg 16» (город + число даты)
            if pattern is STREET_WITH_NUM_RE:
                stem_no_num = re.sub(r"\s+\d+[a-zA-Z]?$", "", low_c).strip()
                if (
                    (city_stem and (stem_no_num == city_stem or stem_no_num.endswith(" " + city_stem)))
                    or stem_no_num in CITY_COORDS
                    or normalize_de_ascii(stem_no_num) in CITY_COORDS
                ):
                    continue
            if len(cand) < 5:
                continue
            return cand[0].upper() + cand[1:]
    return ""


def extract_landmark(text: str) -> str:
    m = LANDMARK_RE.search(text or "")
    if m:
        return re.sub(r"\s+", " ", m.group(1)).strip(" ,.-")
    return ""


_DE_CITY_LOWER = {
    "am", "an", "im", "in", "ob", "bei", "vor", "vorm", "der", "die", "den",
    "dem", "des", "und", "unter", "über", "auf", "von", "vom", "zum", "zur",
    "a.d.", "i.d.", "v.d.", "b.",
    "de", "du", "le", "la", "les", "lès", "sur", "sous", "aux", "au", "en", "et",
}


def _format_de_city_name(name: str) -> str:
    if not name:
        return name

    def _cap_part(p: str, is_first: bool) -> str:
        low = p.lower()
        if not is_first and low in _DE_CITY_LOWER:
            return low
        if low.startswith("(") and len(low) > 1:
            return "(" + _cap_part(p[1:], True)
        return low[0].upper() + low[1:] if low else low

    out = []
    for idx, w in enumerate(name.split()):
        if "-" in w:
            parts = w.split("-")
            out.append("-".join(_cap_part(p, idx == 0 and j == 0) for j, p in enumerate(parts)))
        elif "/" in w:
            parts = w.split("/")
            out.append("/".join(_cap_part(p, idx == 0 and j == 0) for j, p in enumerate(parts)))
        else:
            out.append(_cap_part(w, idx == 0))
    return " ".join(out)


def clean_city_name(raw_city: str, strict: bool = False) -> str:
    city = html.unescape(raw_city or "").strip(" ,.-|/:;*")
    city = re.sub(
        r"^(?:Baden-Württemberg|Bayern|Brandenburg|Hessen|Mecklenburg-Vorpommern|"
        r"Niedersachsen|Nordrhein-Westfalen|Rheinland-Pfalz|Saarland|"
        r"Sachsen-Anhalt|Sachsen|Schleswig-Holstein|Thüringen)\s*[-–/:]\s*",
        "",
        city,
        flags=re.I,
    ).strip(" ,.-|/:;*")
    city = re.split(r"\s*:\s*|\s+OT\s+", city, maxsplit=1)[0].strip(" ,.-|/:;*")
    low_init = city.lower()
    low_init_uml = normalize_de_ascii(low_init)
    for known in KNOWN_CITIES_BY_LEN:
        if " " in known and (low_init == known or low_init.startswith(known + " ") or low_init_uml == known or low_init_uml.startswith(known + " ")):
            return _format_de_city_name(city[:len(known)].strip())
    city = CITY_STOP_RE.split(city)[0].strip(" ,.-|/:;*")
    city = CITY_STEM_RE.sub("", city).strip(" ,.-|/:;*")
    city = ALLCAPS_TAIL_RE.sub("", city).strip(" ,.-|/:;*")
    if strict:
        city = collapse_city_tail(city, aggressive=True)

    parts = [p.strip() for p in city.split(",") if p.strip()]
    if parts:
        city = parts[0]

    city = re.sub(r"\s*\([^)]*\)\s*(?=-)", " ", city)
    city = re.sub(r"\s+", " ", city).strip(" ,.-")

    low = city.lower()
    low_uml = normalize_de_ascii(low)
    for known in KNOWN_CITIES_BY_LEN:
        if low == known or low_uml == known:
            break
        if low.startswith(known + " ") or low_uml.startswith(known + " "):
            tail = low[len(known):].strip()
            if not tail.startswith(("-", "am ", "an ", "im ", "in ", "vor ", "ob ")):
                city = city[:len(known)].strip()
                break

    if " - " in city:
        main_p, sub_p = [x.strip() for x in city.split(" - ", 1)]
        sub_first = sub_p.split()[0] if sub_p else ""
        if sub_first:
            city = f"{main_p} - {sub_first}"
        else:
            city = main_p

    city = re.sub(r"\s+(?:Mo|Di|Mi|Do|Fr|Sa|So)\.?$", "", city).strip(" ,.-")
    city = re.sub(r"\s+(?:[A-Za-z]|a\.?\s*d\.?|i\.?\s*d\.?)$", "", city).strip(" ,.-")
    typos = {
        "regebsurg": "Regensburg",
        "bad kreuzanch": "Bad Kreuznach",
        "hann": "Hann. Münden",
        "osanbrück": "Osnabrück",
        "rothenburg o": "Rothenburg ob der Tauber",
        "rothenburg o. d": "Rothenburg ob der Tauber",
        "hamburg-st": "Hamburg",
        "berlin-prenzlauer": "Berlin",
        "haltern": "Haltern am See",
    }
    if city.lower() in typos:
        city = typos[city.lower()]
    if city.lower() in ("st", "bad", "am", "im", "an", "in", "bergisch", "schwäbisch", "schwaebisch", "wöchentlicher", "monatlicher", "jährlicher"):
        return ""
    # Выравниваем ALL CAPS и разнобой регистра («BREMEN», «Bad homburg», «Castrop-rauxel», «Frankfurt Am Main»)
    if city and (
        (city.isupper() and len(city) > 2)
        or any(
            (sub[0].islower() and sub.lower() not in _DE_CITY_LOWER)
            or (i > 0 and sub.lower() in ("am", "im", "in", "der", "an", "ob") and sub[0].isupper())
            for i, w in enumerate(city.split())
            for sub in re.split(r"[-/]", w)
            if sub and sub[0].isalpha()
        )
    ):
        city = _format_de_city_name(city)
    return city[:38]


# Районы/посёлки (Ortsteile), которые допустимо подставлять внутрь крупного/базового города
_SUB_DISTRICTS_DE = {
    "ottmarsbocholt", "bösensell", "venne", "seppenrade", "appelhülsen", "hiltrup",
    "rooxel", "gievenbeck", "wolbeck", "buldern", "rorup", "merfeld", "hiddingsel",
    "goxel", "lette", "osterwick", "darfeld", "herbern", "burgsteinfurt", "borghorst",
    "wanne-eickel", "wattenscheid", "buer", "kirchhellen", "neheim",
}


def find_district_in_text(text: str, city: str, country: str = "DE") -> str:
    """Находит в заголовке уточняющий район/посёлок (Ortsteil), например Ottmarsbocholt внутри 48308 Senden."""
    if not text or not city or (country or "DE").upper() != "DE":
        return ""
    city_low = normalize_de_ascii(city.strip().lower())
    city_base = re.split(r"[,(/]| - ", city_low)[0].strip()
    base_coords = CITY_COORDS.get(city_low) or CITY_COORDS.get(city_base)
    if not base_coords:
        return ""

    for known, pat in CITY_BOUNDARY_PATTERNS:
        if known not in _SUB_DISTRICTS_DE:
            continue
        if known == city_low or known == city_base or known in city_low:
            continue
        m = pat.search(text)
        if m:
            cand_coords = CITY_COORDS.get(known)
            if cand_coords and haversine_km(base_coords[0], base_coords[1], cand_coords[0], cand_coords[1]) <= 12.0:
                matched = m.group(0)
                return matched[0].upper() + matched[1:]
    return ""


def build_clean_venue(text: str, plz: str, city: str, street_hint: str = "", title: str = "") -> str:
    street = street_hint or extract_clean_street(text, city=city)
    landmark = extract_landmark(f"{title} {text}")
    district = find_district_in_text(title, city, country="DE") if not street else ""
    city_part = f"{plz} {city}".strip()

    parts = []
    if landmark and landmark.lower() not in (street or "").lower() and landmark.lower() not in city.lower():
        parts.append(landmark)
    if street and street.lower() not in city.lower() and (not plz or plz not in street):
        parts.append(street)
    if district and district.lower() not in (landmark or "").lower() and district.lower() not in (street or "").lower() and district.lower() not in city.lower():
        parts.append(district)
    if city_part:
        parts.append(city_part)

    return ", ".join(parts)[:120]



CKM_BAD_TITLE_RE = re.compile(
    r"^(?:mehr|mehr\s+infos?|details|info|zum\s+markt|zur\s+website|website|"
    r"routenplaner|route|karte|auf\s+der\s+karte|anzeigen|weiterlesen|"
    r"(?:alle\s+)?weihnachtsmärkte\s+in\s+.*|(?:alle\s+)?christkindlmärkte\s+in\s+.*|"
    r"(?:weihnachtsmarkt\s+)?am\s+wochenende\b.*|besonders\s+gefragt\b.*|"
    r"nach\s+(?:thema|datum|bundesland|region|ort|monat)\b.*|nach\s+weihnachten\b.*|"
    r"(?:heute|morgen|diese\s+woche|nächstes\s+wochenende|beliebteste\s+.*|alle\s+märkte)\b.*|"
    r"eintritt\s+frei|kostenlos|termine|öffnungszeiten)$",
    re.I,
)



def short_city_label(city: str) -> str:
    s = re.sub(r"\([^)]*\)", "", city or "")
    s = re.sub(r"\s*-\s*", "-", s)
    return re.sub(r"\s+", " ", s).strip(" ,.-")


# True = полностью удалять карточки с одиночным названием торговой сети (KAUFLAND, HORNBACH и т.п.)
# False = дополнять префиксом мероприятия и городом ("Trödelmarkt Kaufland Bergkamen"), чтобы не терять реальные рынки
DROP_BARE_CHAIN_TITLES = False

HARD_DROP_TITLE_RE = re.compile(
    r"^(?:brocantes?|google|de\s+loods|xxl-editie\b.*|trödelmarkt|troedelmarkt|flohmarkt|"
    r"veranstaltung\s+bearbeiten\b.*|accueil|recherche|connexion|"
    r"annuler|annul[eé]e?|abgesagt|geannuleerd|cancelled|entfällt)$",
    re.I,
)

CHAIN_STORE_ONLY_RE = re.compile(
    r"^(?:kaufland|hornbach|media\s*markt|toom(?:\s+baumarkt)?|möbel\s+höffner|moebel\s+hoeffner|"
    r"möbel\s+roller|moebel\s+roller|möbel\s+ostermann|marktkauf|globus(?:\s+baumarkt)?|"
    r"obi|bauhaus|hagebaumarkt|real|edeka(?:\s+center)?|ikea|poco)$",
    re.I,
)

KEEP_ABBR_CANON = {
    "xxl": "XXL", "xl": "XL", "dj": "DJ", "cd": "CD", "lp": "LP", "dvd": "DVD",
    "plz": "PLZ", "wc": "WC", "e-center": "E-Center", "ikea": "IKEA", "obi": "OBI",
    "poco": "POCO", "edeka": "EDEKA", "hit": "HIT", "abb": "ABB", "pfw": "PFW",
    "adac": "ADAC", "drk": "DRK", "tsv": "TSV", "vfl": "VfL", "mec": "MEC",
    "vip": "VIP", "nrw": "NRW", "ksm": "KSM", "sms": "SMS", "tsge": "TSGE",
    "brk": "BRK", "ge": "GE", "a6": "A6", "s&m": "S&M", "ü60": "Ü60",
}

LOWER_PARTICLES = {
    "in", "im", "am", "an", "auf", "der", "die", "das", "den", "dem", "des",
    "und", "oder", "mit", "für", "fuer", "von", "vom", "zu", "zum", "zur",
    "bei", "beim", "vor", "über", "unter", "neben", "nach", "aus", "um",
    "op", "de", "het", "van", "en", "bij", "te", "aan", "met", "voor",
    "le", "la", "les", "du", "et", "à", "au", "aux", "sur", "par",
}

TITLE_TAIL_JUNK_RE = re.compile(
    r"(?:\s*[/|\-–—,:!]+\s*|\s+)(?:"
    r"findet\s+(?:jeden\s+\w+\s+)?(?:st|stat|statt).*|"
    r"findet\s+jeden\s+\w+.*|"
    r"ohne\s+anmeldung.*|"
    r"ohne\s+termin.*|"
    r"einfach\s+vorbeikommen.*|"
    r"aussteller\s+bitte.*|"
    r"veranstaltung\s+bearbeiten.*|"
    r"es\s+wird\s+mild.*|"
    r"bleibt\s+hoffentlich.*|"
    r"jeder\s+stand\s+pauschal.*|"
    r"jeden\s+(?:samstag|sonntag|freitag|donnerstag|mittwoch|dienstag|montag)\b.*|"
    r"sonntag\s+oder\s+feiertag\b.*|"
    r"(?:samstag|sonntag|freitag|donnerstag|mittwoch|dienstag|montag),?\s+(?:(?:den|dem)\s+)?\d.*|"
    r"lfm\s*\d+\s*€.*|"
    r"beginn\s*\d{1,2}[:.]\d{2}.*|"
    r"von\s+\d{1,2}\s*[-–]\s*\d{1,2}\s*uhr.*|"
    r"\d{1,2}\s*[-–]\s*\d{1,2}\s*uhr.*"
    r")$",
    re.I,
)


def normalize_all_caps_title(text: str) -> str:
    """Переводит ALL CAPS заголовки в читаемый регистр, сохраняя короткие аббревиатуры и ß."""
    if not text:
        return text
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 6:
        return text
    upper_count = sum(1 for c in letters if c.isupper() or c == "ß")
    if upper_count / len(letters) < 0.72:
        return text

    def _cap_word(w: str, is_first: bool) -> str:
        low = w.lower()
        if low in KEEP_ABBR_CANON:
            return KEEP_ABBR_CANON[low]
        if not is_first and low in LOWER_PARTICLES:
            return low
        if "-" in w:
            parts = w.split("-")
            return "-".join(_cap_word(p, is_first and idx == 0) for idx, p in enumerate(parts))
        return low[0].upper() + low[1:] if low else low

    tokens = text.split()
    out = []
    for idx, tok in enumerate(tokens):
        m = re.match(r"^([^\wÄÖÜäöüß]*)(.*?)([^\wÄÖÜäöüß]*)$", tok)
        if not m or not m.group(2):
            out.append(tok)
            continue
        pref, core, suff = m.group(1), m.group(2), m.group(3)
        out.append(pref + _cap_word(core, is_first=(idx == 0)) + suff)
    return " ".join(out)


def sanitize_title(raw_title: str, fallback_city: str, street_hint: str = "", default_prefix: str = "Trödelmarkt") -> str:
    city_short = short_city_label(fallback_city)
    t = html.unescape(raw_title or "").replace("\u00ad", "")
    t = re.sub(r"[♥💛🎄⭐✨]+", " ", t)
    t = re.sub(r"\s*\[\s*mehr\s*\]\s*", " ", t, flags=re.I)
    t = JUNK_BETEP_RE.sub("", t)
    t = re.sub(r"(?<=\w)_(?=\w)", " ", t)
    t = re.sub(r"\s*//\s*", " – ", t)
    t = re.sub(r"\bE-\s+Center\b", "E-Center", t, flags=re.I)
    t = re.sub(r"^Auch\s+202\d[!:\s,-]*", "", t, flags=re.I)
    t = re.sub(r"^(\S+(?:\s+\S+)?)\s+\1\b[,:\s-]*", r"\1 ", t, flags=re.I)
    t = re.sub(
        r"([a-zäöüß])(Weihnachtsmarkt|Flohmarkt|Trödelmarkt|Jahrmarkt|Stadtfest|Wintermarkt|Nikolausmarkt)",
        r"\1 \2",
        t,
    )
    t = re.sub(r"\bHaltern\s+Am\s+See\b", "Haltern am See", t, flags=re.I)
    t = re.sub(r"\s+", " ", t).strip(" *|/:;-·")

    for _ in range(3):
        t_next = TITLE_TAIL_JUNK_RE.sub("", t).strip(" *|/:;-·!,")
        if t_next == t:
            break
        t = t_next

    t = re.sub(r"[\s,/\-–—]+\d{1,2}\.\d{1,2}\.(?:20\d{2})?(?:\s+\d{1,2}\s*[-–]\s*\d{0,2})?\.{0,3}$", "", t).strip(" *|/:;-·!,")
    if not re.search(r"\b(?:Straße|Strasse|Platz|Allee)\s+des\s+\d{1,2}\.?\s*(?:Juni|Mai|Oktober)\b", t, re.I):
        t = re.sub(r"[\s,/\-–—]+\d{1,2}\.?\s*(?:Januar|Februar|März|Maerz|April|Mai|Juni|Juli|August|September|Oktober|November|Dezember)\b.*$", "", t, flags=re.I).strip(" *|/:;-·!,")
    t = re.sub(r"[\s,/\-–—]+\d{1,2}-\d{1,2}-(?:\d{2,4})?\.{0,3}$", "", t).strip(" *|/:;-·!,")

    if re.search(r"(?:\.{2,}|…)\s*$", t):
        t = re.sub(r"(?:\s+\S*|\S*)(?:\.{2,}|…)\s*$", "", t).strip(" *|/:;-·!,(")
    if re.search(r"(?:\.{2,}|…)", t):
        t = re.sub(r"\s+\S*(?:\.{2,}|…)\s*", " ", t).strip(" *|/:;-·!,(")
        t = re.sub(r"(?:\.{2,}|…)", " ", t).strip(" *|/:;-·!,(")
        t = re.sub(r"\s+", " ", t)

    if "(" in t and t.count("(") > t.count(")"):
        t = re.sub(r"\s*\([^)]*$", "", t).strip(" *|/:;-·!,")

    t = normalize_all_caps_title(t)
    t = re.sub(r"(?<!\bStr)(?<!\bNr)\.$", "", t).strip()

    for _ in range(5):
        t_clean = re.sub(
            r"\s+(?:und|oder|mit|in|im|am|an|auf|für|von|neben|nähe|Nähe|seit|bei|zu|zum|zur|des|der|die|das|dem|den|"
            r"Samstag|Sonntag|Freitag|Donnerstag|Mittwoch|Dienstag|Montag|Sa|So|Fr|Do|Mi|Di|Mo|"
            r"kleinem|großem|großer|grosser|van|de|du|en|et|à|au|ne)$",
            "",
            t,
        ).strip(" *|/:;-·!,(")
        t_clean = re.sub(r"(?<!\bStr)(?<!\bNr)\.$", "", t_clean).strip()
        if t_clean == t:
            break
        t = t_clean

    if CHAIN_STORE_ONLY_RE.fullmatch(t):
        if DROP_BARE_CHAIN_TITLES:
            return ""
        store_disp = KEEP_ABBR_CANON.get(t.lower(), t.title())
        return f"{default_prefix} {store_disp} {city_short}".strip()[:120]

    if t.lower() in ("trödelmarkt", "troedelmarkt", "flohmarkt", "hallentrödelmarkt", "hallenflohmarkt"):
        extra = street_hint or city_short
        if extra:
            return f"{t} {extra}".strip()[:120]

    if not t or BAD_TITLE_RE.fullmatch(t) or len(t) < 3:
        if street_hint:
            return f"{default_prefix} {street_hint}"[:120]
        return f"{default_prefix} {city_short}".strip()[:120]

    t = t[0].upper() + t[1:]
    low_t = t.lower()
    has_market_word = any(w in low_t for w in MARKET_TITLE_WORDS)
    looks_like_bare_street = bool(
        STREET_RE.fullmatch(t)
        or re.match(r"^(?:Am|An\s+der|Auf\s+der|Auf\s+dem|Im|In\s+der|Ecke|Parkplatz)\b", t, re.I)
    )
    if not has_market_word and looks_like_bare_street:
        return f"{default_prefix} {t}"[:120]

    return t[:120]


def is_weekly_farmers_market(title: str, raw_text: str = "") -> bool:
    t_low = (title or "").lower()
    if any(k in t_low for k in FARMERS_WEEKLY_KEYWORDS):
        return True
    full_low = f"{t_low} {(raw_text or '').lower()}"
    if re.search(r"\b(?:wöchentlich\w*|wekelijks\w*)\b", full_low):
        return True
    if any(k in full_low for k in ("wochenmarkt", "weekmarkt")) and not any(
        w in t_low for w in ("bauernmarkt", "hofmarkt", "regionalmarkt", "boerenmarkt", "streekmarkt", "oogstmarkt")
    ):
        return True
    return False


def classify_category(text: str, default_cat: str, title: str = "") -> str:
    t_low = (title or "").lower()
    full_low = f"{t_low} {(text or '').lower()}"

    if t_low:
        has_xmas_in_title = any(k in t_low for k in CHRISTMAS_KEYWORDS)
        has_strict_floh_in_title = any(k in t_low for k in STRICT_FLOH_TITLE_WORDS)
        has_kids_in_title = any(k in t_low for k in KIDS_KEYWORDS) and not any(m in t_low for m in MODEL_EXCLUDE_FOR_KIDS)
        has_farmers_in_title = any(k in t_low for k in FARMERS_KEYWORDS)
        has_craft_in_title = any(k in t_low for k in CRAFT_KEYWORDS)

        if has_kids_in_title:
            return "kids"
        if has_xmas_in_title and not has_strict_floh_in_title:
            return "christmas"
        if has_farmers_in_title and not any(w in t_low for w in ("trödel", "flohmarkt", "rommelmarkt", "vlooienmarkt")):
            return "farmers"
        if has_craft_in_title and not any(w in t_low for w in ("trödelhalle", "trödelmarkt", "flohmarkt", "rommelmarkt", "vlooienmarkt")):
            return "craft"
        if has_strict_floh_in_title:
            return "flohmarkt"
        if has_farmers_in_title:
            return "farmers"
        if has_craft_in_title:
            return "craft"
        if any(k in t_low for k in FLOHMARKT_KEYWORDS):
            return "flohmarkt"
        if any(k in t_low for k in FAIR_KEYWORDS):
            return "fair"

    if any(k in full_low for k in CHRISTMAS_KEYWORDS):
        return "christmas"
    if default_cat in ("kids", "farmers", "craft"):
        if default_cat == "kids" and any(k in full_low for k in KIDS_KEYWORDS) and not any(m in full_low for m in MODEL_EXCLUDE_FOR_KIDS):
            return "kids"
        if default_cat == "farmers" and any(k in full_low for k in FARMERS_KEYWORDS):
            return "farmers"
        if default_cat == "craft" and any(k in full_low for k in CRAFT_KEYWORDS):
            return "craft"
    if any(k in full_low for k in FLOHMARKT_KEYWORDS):
        return "flohmarkt"
    if any(k in full_low for k in KIDS_KEYWORDS) and not any(m in full_low for m in MODEL_EXCLUDE_FOR_KIDS):
        return "kids"
    if any(k in full_low for k in FARMERS_KEYWORDS):
        return "farmers"
    if any(k in full_low for k in CRAFT_KEYWORDS):
        return "craft"
    if any(k in full_low for k in FAIR_KEYWORDS):
        return "fair"
    return default_cat


def build_event_desc_meta(category: str, indoor: bool, raw_text: str = "", title: str = "") -> tuple[str, bool, str]:
    """Возвращает компактный ключ описания (dk), флаг бесплатного входа (free) и организатора (org)."""
    title_low = (title or "").lower()
    combined = f"{title_low} {(raw_text or '').lower()}"

    if category == "christmas":
        if re.search(
            r"\b(?:fluweelengrot|gemeentegrot|mergelrijk|wilhelminagrot|kerstgrot|unterwelt|felsenkeller|tropfsteinhöhle|weihnachtsgrotte)\b",
            combined,
        ):
            dk = "xmas_cave"
        elif any(k in title_low for k in ("mittelalter", "dickens", "staufersaga", "piratenmärchen", "ritter")):
            dk = "xmas_medieval"
        elif any(
            k in title_low
            for k in (
                "waldweihnacht", "winterwald", "weihnachtswald", "märchenwald",
                "weihnachtswäldchen", "winterwäldchen", "adventswald", "waldgut", "tannentraum",
            )
        ):
            dk = "xmas_forest"
        elif re.search(
            r"\b(?:schloss|schloß|kasteel|kloster|abdij|residenz|hofgut|landgut|gut\s+(?!für\b|und\b|mit\b)[a-zäöüß]{4,}|burgweihnacht|weihnachtsburg|festungsweihnacht|schlossweihnacht|schlossmarkt)\b|\bburg\s+(?!auf\b)[a-zäöüß]{3,}",
            title_low,
        ):
            dk = "xmas_castle"
        elif any(
            k in title_low
            for k in (
                "kunsthandwerk", "handwerker", "künstler", "krippe",
                "ökomarkt", "duurzam", "fairer weihnacht", "makersmarkt", "kunstkerst", "spielzeugdorf",
            )
        ):
            dk = "xmas_craft"
        elif any(k in combined for k in ("konzert", "singen", "lieder", "orchester", "chor", "concert", "koor")):
            dk = "xmas_music"
        elif any(
            k in title_low
            for k in (
                "winterdorf", "winterwelt", "winterzauber", "wintertraum", "winterzeit",
                "winterparadijs", "winter wonderland", "winterwonderland", "winterdroom",
                "winterspektakel", "winterpaleis", "hüttenzauber", "lichterzauber",
                "lichtermarkt", "winterleuchten", "light safari", "feest van licht",
                "lumineuze nachten", "kaarslicht", "kaarsenfeest", "ijsbeelden",
                "eisbahn", "eislaufbahn", "schlittschuh",
            )
        ):
            dk = "xmas_winter"
        else:
            dk = "xmas"
    elif category == "kids":
        dk = "kids"
    elif category == "farmers":
        if is_weekly_farmers_market(title, raw_text):
            dk = "farmers_weekly"
        else:
            dk = "farmers"
    elif category == "craft":
        if any(k in title_low for k in ("töpfer", "toepfer", "keramik")):
            dk = "craft_pottery"
        elif any(k in title_low for k in ("design", "mode")):
            dk = "design"
        else:
            dk = "craft"
    elif category == "fair":
        if any(k in combined for k in ("karneval", "fasching", "fastnacht", "weiberfastnacht", "rosenmontag", "rosenmontagszug", "karnevalsumzug", "faschingsumzug", "karnevalszug", "carnavalsoptocht", "lichtjesoptocht", "optocht", "carnaval")):
            dk = "carnival"
        elif any(k in title_low for k in ("kunst", "creatie", "maker", "handwerk", "design", "mode")):
            dk = "fair_craft"
        elif any(
            k in title_low
            for k in ("streetfood", "street food", "foodfestival", "weinfest", "bierfestival", "genussmarkt", "bauernmarkt", "streekmarkt", "boerenmarkt")
        ):
            dk = "fair_food"
        elif any(k in title_low for k in ("krammarkt", "krämermarkt", "jaarmarkt", "braderie")):
            dk = "fair_kram"
        else:
            dk = "fair"
    else:
        if any(k in combined for k in ("mädels", "mädchen klamotte", "frauenflohmarkt", "kleiderwirbel", "kleidermarkt", "modeflohmarkt", "kledingbeurs")):
            dk = "women"
        elif any(k in combined for k in ("kinderbasar", "babybasar", "kindersachen", "kinderflohmarkt", "kinderkledingbeurs", "speelgoedbeurs")):
            dk = "kids"
        elif any(k in combined for k in ("modellbahn", "modellbau", "spielzeugbörse", "modelspoor")):
            dk = "model"
        elif any(k in combined for k in ("schallplatten", "vinyl", "comic", "filmbörse", "retro games", "platenbeurs", "stripbeurs")):
            dk = "vinyl"
        elif any(k in combined for k in ("bücher", "büchermarkt", "boekenmarkt")):
            dk = "books"
        elif any(k in combined for k in ("design", "handgemacht", "kunsthandwerk", "handgemaakt")):
            dk = "design"
        elif any(k in combined for k in ("nachtflohmarkt", "abendflohmarkt", "avondmarkt")):
            dk = "night"
        elif any(k in combined for k in ("kofferbak", "kofferflohmarkt", "carboot", "car boot", "autokino", "drive in", "drive-in")):
            dk = "floh_car"
        elif any(k in title_low for k in ("bauernmarkt", "lunchmarkt", "street food", "streetfood")):
            dk = "floh_food"
        elif any(k in title_low for k in ("sammler", "münzen", "briefmarken", "ansichtskarten", "mineralen", "militaria")):
            dk = "floh_collector"
        elif any(w in combined for w in ("antik", "antiek", "brocante", "curiosa", "staroci", "antyk", "antigüed", "antigued", "antiguidad", "velharias", "almoneda")):
            dk = "antik"
        else:
            dk = "floh"

    is_free = any(w in combined for w in ("eintritt frei", "бесплатно", "gratis entree", "gratis toegang", "entrée gratuite", "entree gratuite", "accès gratuit", "wstęp wolny", "wstep wolny", "wstęp bezpłatny", "entrada gratuita", "entrada libre", "entrada livre", "acceso gratuito"))
    org = ""
    m_org = re.search(r"Veranstalter\s*:\s*([A-Za-zÄÖÜäöüß0-9\-&., ]{3,95})", raw_text or "", re.I)
    if m_org:
        cand_org = re.split(
            r"\b(?:Alle\s+Termine|Weitere\s+Termine|Termine|Termin|Alle|Straße|Str\.|PLZ|Ort|Uhr|Details|Mehr|Zum|https?)\b",
            m_org.group(1),
            flags=re.I,
        )[0].strip(" ,.-|:")
        cand_org = re.sub(r"\s+(?:alle?|a\.)$", "", cand_org, flags=re.I).strip(" ,.-|:")
        if len(cand_org) > 52:
            cand_org = cand_org[:52].rsplit(" ", 1)[0].strip(" ,.-|:")
        if len(cand_org) >= 3 and cand_org.lower() not in ("https", "http", "www", "gmbh", "ug", "gbr", "e.v", "e. v", "verein", "markt"):
            org = cand_org

    return dk, is_free, org


def _core_title_norm(title: str) -> str:
    t = (title or "").replace("\u00ad", "").lower()
    t = re.sub(
        r"\b(?:großer|grosser|mega|vlooienmarkt|rommelmarkt|snuffelmarkt|flohmarkt|trödelmarkt|"
        r"floh-\s*und\s*trödelmarkt|weihnachtsmarkt|kerstmarkt|melan\s+trödelmarkt|melan\s+markt)\b",
        " ",
        t,
    )
    core = re.sub(r"\W+", "", t)
    if len(core) >= 5:
        return core[:24]
    return re.sub(r"\W+", "", (title or "").lower())[:24]


def event_location_fingerprint(ev: dict) -> str:
    combined = f"{ev.get('title', '')} {ev.get('venue', '')} {ev.get('description', '')}"
    st = extract_clean_street(combined)
    title_clean = _core_title_norm(ev.get("title", ""))
    if st:
        st_norm = st.lower().replace("straße", "str").replace("strasse", "str")
        st_norm = re.sub(r"\W+", "", st_norm)
        if len(st_norm) >= 5:
            return f"st:{st_norm}:{title_clean[:12]}"
    lm = extract_landmark(combined)
    if lm:
        lm_norm = re.sub(r"\W+", "", lm.lower())
        return f"lm:{lm_norm}:{title_clean[:12]}"
    venue_norm = re.sub(r"\W+", "", ev.get("venue", "").lower())[:26]
    return f"tt:{title_clean}:{venue_norm}"



def load_discovered_sources() -> dict:
    if os.path.exists(DISCOVERED_SOURCES_FILE):
        try:
            with open(DISCOVERED_SOURCES_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {"candidates": []}
        except Exception:
            return {"candidates": []}
    return {"candidates": []}


def save_discovered_sources(payload: dict) -> None:
    try:
        with open(DISCOVERED_SOURCES_FILE, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
    except Exception as exc:
        print(f"[warn] Не удалось сохранить {DISCOVERED_SOURCES_FILE}: {exc}")


def extract_real_url(href: str) -> str:
    if not href:
        return ""
    if "duckduckgo.com/l/?" in href:
        qs = parse_qs(urlparse(href).query)
        if "uddg" in qs and qs["uddg"]:
            return unquote(qs["uddg"][0])
    if href.startswith("http://") or href.startswith("https://"):
        return href
    return ""


SEED_CRAWL_PAGES = [
    ("RS", "https://www.agroklub.rs/raspored-sajmova/"),
    ("BA", "https://www.agroklub.ba/raspored-sajmova/"),
    ("HU", "https://www.programturizmus.hu/tema-bolhapiac-piac-program.html"),
    ("HU", "https://www.programturizmus.hu/kategoria-regisegvasar.html"),
    ("IT", "http://www.mercatiniantiquariato.it/"),
    ("ES", "https://www.mercadillosemanal.com/"),
    ("PL", "https://gdziejarmarki.pl/jarmarki"),
    ("PL", "https://www.empire-antyki.com/gieldy-staroci-i-antykow,63.html"),
    ("PL", "https://www.kochamantyki.pl/kalendarium/caloroczne-kalendarium-gield.html"),
    ("FR", "https://brocabrac.fr/67/"),
    ("FR", "https://www.jds.fr/brocantes-et-marches-aux-puces/"),
    ("AT", "https://www.flohmarkt.at/flohmaerkte/wien"),
    ("AT", "https://www.flohmarkt.at/flohmaerkte/steiermark"),
    ("CH", "https://www.fleafind.ch/de/flohmarkt-kalender-schweiz"),
    ("CH", "https://thevintagemarketguide.com/maerkte"),
    ("CZ", "https://www.antikport.cz/kalendar/"),
    ("CZ", "https://ceskotvori.cz/akce"),
    ("CZ", "https://www.hobbyvystaviste.cz/inpage/sberatelske-burzy-blesi-trhy-795/"),
    ("SK", "https://www.zberatelom.sk/najblizsie-udalosti/"),
    ("SK", "https://www.folklorfest.sk/jarmoky-trhy-a-hody/"),
    ("SK", "https://trhovka.sk/trhy"),
    ("SK", "https://antikmedia.sk/terminy/"),
    ("BE", "https://www.rommelmarkten.be/"),
    ("LU", "https://www.vdl.lu/fr/visiter/loisirs-et-divertissement/fetes-foires-et-marches"),
    ("NL", "https://www.rommelmarkten.nl/"),
    ("NL", "https://www.vlooienmarktenkalender.nl/"),
    ("NL", "https://www.kerstmarkten.net/"),
    ("DE", "https://www.braunsmaerkte.de/termine"),
    ("DE", "https://www.marktcom.de/termine/plz?q%5Bevent_plz_start%5D=48"),
    ("DE", "https://krencky24.de/troedelmarkt-flohmarkt_plzgebiet_48.html"),
    ("DE", "https://meine-flohmarkt-termine.de/de/plz-gebiet/48"),
]

_DISCOVER_BAD_DOMAIN_WORDS = (
    "fruehstueck", "dating", "single", "appstore", "cookie", "datenschutz", "impressum", "wetter",
    "shopify", "wixsite", "wordpress", "gravatar", "bootstrapcdn", "jsdelivr", "unpkg",
)
_DISCOVER_MARKET_WORDS = (
    "flohmarkt", "trödelmarkt", "troedelmarkt", "trödel", "weihnachtsmarkt",
    "christkindlmarkt", "adventsmarkt", "jahrmarkt", "krammarkt",
    "kinderflohmarkt", "kinderbasar", "babybasar", "kindersachen",
    "bauernmarkt", "hofmarkt", "wochenmarkt", "regionalmarkt", "boerenmarkt", "streekmarkt",
    "kunsthandwerk", "kreativmarkt", "designmarkt", "töpfermarkt", "makersmarkt",
    "rommelmarkt", "vlooienmarkt", "kerstmarkt", "snuffelmarkt", "kofferbakmarkt", "brocante",
    "bleší", "blesi", "blší", "blšák", "burza", "jarmark", "jarmok", "farmářské trhy", "starožitnosti", "vianočné trhy", "vánoční trhy",
    "pchli targ", "targ staroci", "jarmark bożonarodzeniowy", "bolha piac", "régiségvásár", "karácsonyi vásár",
    "marche de noel", "marché de noël", "vide-grenier", "vide grenier", "mercatino", "mercatini",
    "rastro", "mercadillo", "mercado medieval", "feira da ladra", "feira de velharias", "feira de natal",
)
_DISCOVER_RECURRING_HINTS = (
    "jeden samstag", "jeden sonntag", "jeden freitag", "jeden mittwoch", "jeden dienstag", "jeden montag",
    "jeden donnerstag", "wöchentlich", "monatlich", "elke zaterdag", "elke zondag", "elke woensdag",
    "wekelijks", "každou sobotu", "každou neděli", "každú sobotu", "každú nedeľu", "pravidelně", "pravidelne",
    "tous les samedis", "tous les dimanches", "chaque samedi", "chaque dimanche",
    "todos los domingos", "todos los sábados", "todos os domingos", "todos os sábados",
)
_DISCOVER_SEASON_HINTS = (
    "advent", "weihnacht", "christkind", "kerst", "vánočn", "vianočn", "noël", "noel",
    "ostermarkt", "frühlingsmarkt", "herbstmarkt", "vinobraní", "vinobranie", "hody", "jarmark", "jarmok",
)
_DISCOVER_LINK_HINTS = (
    "floh", "trödel", "troedel", "markt", "basar", "bazar", "börse", "boerse",
    "rommel", "vlooien", "kerst", "weihnacht", "kinder", "baby", "bauern",
    "boeren", "streek", "kunst", "kreativ", "handwerk", "design", "töpfer",
    "toepfer", "termin", "agenda", "kalender", "event",
    "trhy", "burz", "jarmark", "jarmok", "blsak", "blesi", "antik", "akce", "podujat",
    "targ", "piac", "vasar", "vásár", "brocante", "puces", "mercat", "rastro", "mercadillo", "feira", "velharia",
)


def _infer_domain_country(netloc: str, text_low: str, seed_country: str) -> str:
    m_tld = re.search(r"\.(at|ch|cz|sk|be|lu|nl|de|pl|hu|fr|it|es|pt|hr|si|dk|ro|bg|se|no|fi)(?::\d+)?$", netloc)
    if m_tld:
        tld = m_tld.group(1).upper()
        return "CZ" if tld == "CZ" else ("SK" if tld == "SK" else tld)
    if any(w in text_low for w in ("pchli targ", "targ staroci", "jarmark bożonarodzeniowy")):
        return "PL"
    if any(w in text_low for w in ("bolha piac", "régiségvásár", "karácsonyi vásár")):
        return "HU"
    if any(w in text_low for w in ("každou sobotu", "každou neděli", "vánoční trhy", "farmářské")):
        return "CZ"
    if any(w in text_low for w in ("každú sobotu", "každú nedeľu", "vianočné trhy")):
        return "SK"
    return seed_country


def discover_new_market_sites(today: date) -> dict:
    existing = load_discovered_sources()
    by_domain = {}
    for item in existing.get("candidates", []):
        dom = item.get("domain")
        if not dom:
            continue
        if any(dom == kd or dom.endswith("." + kd) for kd in KNOWN_DOMAINS):
            continue
        if any(bw in dom.lower() for bw in _DISCOVER_BAD_DOMAIN_WORDS):
            continue
        if is_spam(item.get("page_title", ""), title=item.get("page_title", "")):
            continue
        has_ev = (
            item.get("future_dates_found", 0) >= 1
            or item.get("recurring_hints_found", 0) >= 1
            or item.get("season_hints_found", 0) >= 1
        )
        if has_ev:
            by_domain[dom] = item

    candidate_urls = []
    t_disc_start = time.monotonic()
    disc_budget_sec = 75.0
    failed_hosts = get_failed_hosts()

    # Обход внешних ссылок на организаторов и площадки со страниц-источников (параллельно, с жёстким бюджетом времени)
    def _crawl_seed(seed_country: str, seed_url: str) -> list[tuple]:
        seed_host = urlparse(seed_url).netloc.lower().removeprefix("www.")
        if seed_host in failed_hosts:
            print(f"[discover] Пропуск недоступного в этом прогоне домена: {seed_host}")
            return []
        if (time.monotonic() - t_disc_start) > disc_budget_sec * 0.45:
            return []
        try:
            r_seed = http_get(seed_url, timeout=8, retries=0)
            if r_seed is None or r_seed.status_code != 200:
                return []
            s_soup = BeautifulSoup(r_seed.text, "html.parser")
            seed_picked = []
            seen_seed_doms = set()
            for a_tag in s_soup.find_all("a", href=True):
                raw_href = a_tag["href"].strip()
                if raw_href.startswith(("mailto:", "tel:", "javascript:", "#")):
                    continue
                full_u = urljoin(seed_url, raw_href)
                parsed_u = urlparse(full_u)
                if parsed_u.scheme not in ("http", "https"):
                    continue
                netloc = parsed_u.netloc.lower().removeprefix("www.")
                if (
                    not netloc
                    or netloc in seen_seed_doms
                    or any(netloc == kd or netloc.endswith("." + kd) for kd in KNOWN_DOMAINS)
                    or any(bw in netloc for bw in _DISCOVER_BAD_DOMAIN_WORDS)
                ):
                    continue
                if any(skip_ext in parsed_u.path.lower() for skip_ext in (".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".pdf", ".css", ".js")):
                    continue
                anchor_txt = re.sub(r"\s+", " ", a_tag.get_text(" ", strip=True)).lower()
                hint_blob = f"{netloc} {parsed_u.path.lower()} {anchor_txt}"
                score = sum(2 for h in _DISCOVER_LINK_HINTS if h in netloc) + sum(1 for h in _DISCOVER_LINK_HINTS if h in hint_blob)
                seen_seed_doms.add(netloc)
                seed_picked.append((score, netloc, full_u, f"seed:{urlparse(seed_url).netloc}", seed_country))
            seed_picked.sort(key=lambda x: x[0], reverse=True)
            return seed_picked[:12]
        except Exception as exc:
            print(f"[discover] Резервный обход '{seed_url}': {exc}")
            return []

    with ThreadPoolExecutor(max_workers=4) as spool:
        sfuts = [spool.submit(_crawl_seed, sc, su) for sc, su in SEED_CRAWL_PAGES]
        for sfut in as_completed(sfuts):
            try:
                candidate_urls.extend(sfut.result())
            except Exception:
                pass

    candidate_urls.sort(key=lambda x: x[0], reverse=True)
    failed_hosts = get_failed_hosts()
    to_check = []
    checked_domains = set()
    for _, domain, url, query_used, seed_country in candidate_urls:
        if domain in checked_domains or domain in failed_hosts or len(checked_domains) >= 40:
            continue
        checked_domains.add(domain)
        to_check.append((domain, url, query_used, seed_country))

    def _probe_candidate(domain: str, url: str, query_used: str, seed_country: str) -> tuple[str, dict] | None:
        if (time.monotonic() - t_disc_start) > disc_budget_sec:
            return None
        try:
            r = http_get(url, timeout=7, retries=0)
            if r is None or r.status_code != 200:
                return None
            page_soup = BeautifulSoup(r.text, "html.parser")
            title_tag = page_soup.find("title")
            page_title = re.sub(r"\s+", " ", title_tag.get_text(strip=True))[:100] if title_tag else domain
            if is_spam(page_title, title=page_title):
                return None
            text = re.sub(r"\s+", " ", page_soup.get_text(" ", strip=True))
            text_low = text.lower()
            title_low = page_title.lower()

            future_dates = 0
            for pat in (GERMAN_DATE_RE, NL_DASH_DATE_RE):
                for m in pat.finditer(text):
                    try:
                        d = date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
                        if today <= d <= today + timedelta(days=240):
                            future_dates += 1
                    except ValueError:
                        pass
            for m in ISO_DATE_RE.finditer(text):
                try:
                    d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                    if today <= d <= today + timedelta(days=240):
                        future_dates += 1
                except ValueError:
                    pass
            for m in GERMAN_NAMED_DATE_RE.finditer(text):
                mon = GERMAN_MONTHS.get(m.group(2).lower(), 0)
                if mon:
                    try:
                        yr = int(m.group(3))
                        d = date(yr, mon, int(m.group(1)))
                        if today <= d <= today + timedelta(days=240):
                            future_dates += 1
                    except ValueError:
                        pass

            recurring_hits = sum(1 for rh in _DISCOVER_RECURRING_HINTS if rh in text_low)
            season_hits = sum(1 for sh in _DISCOVER_SEASON_HINTS if sh in text_low or sh in title_low)
            plz_hits = (
                len(PLZ_CITY_RE.findall(text))
                + len(NL_PLZ_CITY_RE.findall(text))
                + len(re.findall(r"\b[1-9]\d{3}\s+[A-ZÄÖÜÀ-ÿ][a-zäöüßà-ÿ]{2,}", text))
            )
            has_market_words = any(w in text_low for w in _DISCOVER_MARKET_WORDS) or any(h in domain for h in ("floh", "troedel", "markt", "rommel", "vlooien", "kerst", "trhy", "burz", "jarmark"))

            strong_match = has_market_words and (
                future_dates >= 2
                or (future_dates >= 1 and plz_hits >= 1)
                or (recurring_hits >= 1 and (future_dates >= 1 or plz_hits >= 1))
                or (season_hits >= 2 and plz_hits >= 1)
            )
            if not strong_match:
                return None

            country_code = _infer_domain_country(domain, text_low, seed_country)
            return (
                domain,
                {
                    "domain": domain,
                    "country": country_code,
                    "url": url,
                    "page_title": page_title,
                    "future_dates_found": future_dates,
                    "recurring_hints_found": recurring_hits,
                    "season_hints_found": season_hits,
                    "plz_addresses_found": plz_hits,
                    "query": query_used,
                    "last_checked": today.isoformat(),
                    "status": "ready_to_add",
                },
            )
        except Exception:
            return None

    with ThreadPoolExecutor(max_workers=4) as cpool:
        cfuts = [cpool.submit(_probe_candidate, dom, u, q, sc) for dom, u, q, sc in to_check]
        for cfut in as_completed(cfuts):
            try:
                res = cfut.result()
                if not res:
                    continue
                domain, info = res
                prev = by_domain.get(domain, {})
                by_domain[domain] = {
                    **info,
                    "future_dates_found": max(info["future_dates_found"], prev.get("future_dates_found", 0)),
                    "recurring_hints_found": max(info["recurring_hints_found"], prev.get("recurring_hints_found", 0)),
                    "season_hints_found": max(info["season_hints_found"], prev.get("season_hints_found", 0)),
                    "plz_addresses_found": max(info["plz_addresses_found"], prev.get("plz_addresses_found", 0)),
                    "first_seen": prev.get("first_seen", today.isoformat()),
                }
                print(
                    f"[discover] Найден новый живой сайт ({info['country']}): {domain} "
                    f"(дат: {info['future_dates_found']}, регулярных: {info['recurring_hints_found']}, "
                    f"сезонных: {info['season_hints_found']}, адресов: {info['plz_addresses_found']})"
                )
            except Exception:
                pass

    sorted_candidates = sorted(
        by_domain.values(),
        key=lambda x: (
            x.get("future_dates_found", 0),
            x.get("recurring_hints_found", 0) + x.get("season_hints_found", 0),
            x.get("plz_addresses_found", 0),
        ),
        reverse=True,
    )[:50]

    result_payload = {
        "updated_at": datetime.now(TZ).strftime("%Y-%m-%d %H:%M %Z"),
        "note": "Новые сайты с ярмарками и барахолками (Европа), найденные автоматически",
        "candidates": sorted_candidates,
    }
    save_discovered_sources(result_payload)
    return result_payload


_GENERIC_EVENT_TITLES = {
    "vlooienmarkt", "rommelmarkt", "snuffelmarkt", "kerstmarkt", "weihnachtsmarkt",
    "weihnacht", "weihnachtsstadt", "christkindlmarkt", "christkindlesmarkt", "christkindelmarkt",
    "christkindl-markt", "adventsmarkt", "weihnachtszauber", "weihnachtstreff", "wintertreff",
    "flohmarkt", "trödelmarkt", "jaarmarkt", "braderie", "mega vlooienmarkt",
    "xxl vlooienmarkt", "binnenrommelmarkt", "wintermarkt", "winterliches", "winterwochen",
}
_DISTINCTIVE_STOPWORDS = {
    "markt", "flohmarkt", "trödelmarkt", "weihnachtsmarkt", "kerstmarkt", "rommelmarkt",
    "vlooienmarkt", "snuffelmarkt", "jaarmarkt", "wintermarkt", "winter", "winters",
    "winterliches", "weihnachten", "weihnacht", "weihnachtsstadt", "christkindlmarkt",
    "christkindlesmarkt", "christkindelmarkt", "adventsmarkt", "innenstadt", "city",
    "kerst", "grote", "kleine", "gezellige", "grosser", "großer", "centrum", "binnen",
    "overdekte", "overdekt", "super", "events", "event", "festival", "feest", "dagen",
    "weekend", "beurs", "marktplatz", "plein", "straat", "traditionelle", "traditioneller",
    # Pan-European / English / Nordic / Baltic generic market & holiday words
    "market", "markets", "christmas", "indoor", "outdoor", "sunday", "saturday", "friday",
    "weekly", "vintage", "secondhand", "farmers", "farmer", "craft", "crafts", "artisan",
    "makers", "local", "central", "covered", "street", "square", "harbour", "harbor",
    "historic", "traditional", "holiday", "village", "stalls", "produce", "general",
    "antique", "antiques", "giant", "famous", "largest", "oldest", "morning", "design",
    "julemarked", "julemarkeder", "julmarknad", "julmarknader", "joulutori", "joulumarkkinat",
    "joulukylä", "jólatorg", "jólaþorp", "loppemarked", "loppis", "helgloppis", "bruktmarked",
    "antikkmarked", "kirppis", "kirpputori", "torvemarked", "torvedag", "torghandel", "saluhall",
    "mathall", "mathöll", "kauppatori", "kauppahalli", "torgmarked", "bondens", "marked",
    "marknad", "markkinat", "indendørs", "stortorget", "torvet", "torget", "stora",
    "turgus", "turgelis", "tirgus", "tirdziņš", "tirdziņi", "kirbuturg", "kirbukas",
    "kalėdų", "kalėdinis", "ziemassvētku", "jõuluturg", "jõuluküla", "sendaikčių", "blusu",
    "krāmu", "amatnieku", "turuhoone", "avaturg", "taluturg", "miestelis", "aikštė", "aikštės", "aikštėje", "laukums", "laukuma", "laukumā",
    "tirdziņš", "tirdziņi", "tirdziņa", "mugė", "ūkininkų", "turgelis", "savaitgalio", "sekmadieninis",
    "різдвяний", "різдвяна", "різдвяне", "різдвяні", "зимовий", "зимова", "зимове", "ярмарок", "містечко",
    "ринок", "базар", "блошиний", "барахолка", "центральний", "фермерський", "критий", "міський",
    "вихідного", "суботній", "недільний", "антикваріат", "антикварний", "вінтаж", "крафт", "крафтовий",
    "маркет", "вернісаж", "площа", "площі", "майдан", "майдані", "старожитності", "продукти", "ряди",
    # BG / MK / RS / BA / ME / RU / MD / RO / GR / CZ / SK / PL / HR / SI / HU / ES / PT / IT / FR generic market words
    "пазар", "пазари", "пазара", "пазарът", "битак", "централен", "зелен", "градски", "общински",
    "фермерски", "кооперативен", "колхозен", "четвъртък", "коледен", "коледно", "градче", "панаир",
    "софия", "скопје", "скопски", "пијаца", "зелена", "градска", "бувљак", "вашар", "сајам",
    "рынок", "базар", "центральный", "зелёный", "зеленый", "фермерский", "ярмарка", "блошиный",
    "продуктовый", "продовольственный", "вещевой", "колхозный", "строительный", "крытый", "толкучка",
    "piața", "piata", "piață", "piată", "piaţa", "piaţă", "târgul", "targul", "centrală", "centrala",
    "agroalimentară", "agroalimentara", "crăciun", "craciun", "vechituri", "antichități", "antichitati",
    "talcioc", "săptămânal", "saptamanal", "hală", "hala",
    "αγορά", "αγορα", "λαϊκή", "λαική", "λαϊκη", "παζάρι", "δημοτική", "κεντρική",
    "χριστουγεννιάτικη", "χριστουγεννιάτικο", "παλαιοπωλείο", "αθηνών", "θεσσαλονίκης",
    "tržnica", "trznica", "tržnice", "trhovisko", "farmářské", "farmárske", "farmářský", "farmársky",
    "farmářská", "bleší", "blesi", "vánoční", "vianočné", "starožitností", "starožitnosti", "burza",
    "targowisko", "jarmark", "staroci", "bożonarodzeniowy", "bozonarodzeniowy", "pchli", "giełda",
    "pijaca", "sajam", "sejem", "bolšji", "bolsji", "tržnici", "vásár", "vasar", "vásárcsarnok",
    "bolhapiac", "termelői", "karácsonyi", "régiségvásár",
    "mercadillo", "mercado", "feria", "feira", "mercato", "mercatino", "marché", "marche",
    "brocante", "puces", "vide-grenier", "vide-greniers", "settimanale", "rionale", "mensual", "semanal",
}



def _is_generic_title_for_city(title: str, city: str) -> bool:
    t = re.sub(r"[^\w\s-]", "", (title or "").lower()).strip()
    t = re.sub(r"\b202\d\b", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    if t in _GENERIC_EVENT_TITLES:
        return True
    c = (city or "").lower().strip()
    if c:
        c_words = [w for w in re.findall(r"[^\W\d_]{4,}", c)]
        c_stems = set()
        for cw in c_words:
            c_stems.add(cw)
            if len(cw) >= 5:
                c_stems.add(cw[:5])
                c_stems.add(cw.rstrip("en") or cw[:4])
        t_no_c = re.sub(r"\b" + re.escape(c) + r"\b", "", t)
        rem_words = []
        for w in t_no_c.split():
            w_clean = w.strip("-–:,")
            if not w_clean or w_clean in ("der", "die", "das", "in", "am", "an", "im", "bij", "op", "van", "oud", "innenstadt", "city", "traditionelle", "traditioneller"):
                continue
            if any(len(st) >= 4 and w_clean.startswith(st) for st in c_stems):
                continue
            rem_words.append(w_clean)
        t_rem = " ".join(rem_words).strip()
        if not t_rem or t_rem in _GENERIC_EVENT_TITLES or len(t_rem) <= 3:
            return True
    return False


def _distinctive_tokens(title: str, city: str) -> set[str]:
    c_words = set(re.findall(r"[^\W\d_]{4,}", (city or "").lower()))
    c_stems = set()
    for cw in c_words:
        c_stems.add(cw)
        if len(cw) >= 5:
            c_stems.add(cw[:5])
            c_stems.add(cw.rstrip("en") or cw[:4])
    tokens = set(re.findall(r"[^\W_]{5,}", (title or "").lower()))
    out = set()
    for tok in tokens:
        if tok in _DISTINCTIVE_STOPWORDS or tok in c_words:
            continue
        if any(len(st) >= 4 and tok.startswith(st) for st in c_stems):
            continue
        out.add(tok)
    return out


def _venue_precision_score(ev: dict) -> int:
    venue = ev.get("venue") or ""
    st = extract_clean_street(venue, city=ev.get("city", ""))
    if st and re.search(r"\d", st):
        return 3
    if st or extract_landmark(venue):
        return 2
    if re.search(r"\b\d{4,5}\b", venue):
        return 1
    return 0


def _coord_quality_key(ev: dict) -> tuple:
    """Чем меньше кортеж — тем надёжнее координаты записи в группе."""
    country = (ev.get("country") or "DE").upper()
    city_low = (ev.get("city") or "").strip().lower()
    coord_dict = COUNTRY_CONFIG.get(country, COUNTRY_CONFIG["DE"])["city_coords"]
    center = coord_dict.get(city_low) or coord_dict.get(normalize_de_ascii(city_low))

    dist_tier = 1
    if center and ev.get("lat") is not None and ev.get("lng") is not None:
        d_km = haversine_km(float(ev["lat"]), float(ev["lng"]), center[0], center[1])
        if 0.45 <= d_km <= 18.0:
            dist_tier = 0
        elif d_km > 18.0:
            dist_tier = 2

    return (
        dist_tier,
        -_venue_precision_score(ev),
        0 if ev.get("source") == "openstreetmap.org" else 1,
        -len(ev.get("venue") or ""),
    )


def _city_dedup_key(ev: dict) -> str:
    """Нормализованный ключ города для склейки дублей («Heppenheim (Bergstraße)» == «Heppenheim»,
    «Mühlhausen/Thüringen» == «Mühlhausen», «Frankfurt» == «Frankfurt am Main»)."""
    country = (ev.get("country") or "DE").upper()
    city = (ev.get("city") or "").strip()
    low = city.lower()
    if country != "DE" or not low:
        return low
    venue = ev.get("venue") or ""
    m_plz = re.search(r"\b(\d{5})\b", venue)
    plz = m_plz.group(1) if m_plz else ""
    if low in ("frankfurt", "frankfurt am main", "frankfurt (oder)"):
        if "oder" in low or plz.startswith("15") or float(ev.get("lng", 8.6)) > 12.0:
            return "frankfurt (oder)"
        return "frankfurt am main"
    if low.startswith("halle"):
        if "saale" in low or plz.startswith("06") or float(ev.get("lng", 8.3)) > 10.5:
            return "halle (saale)"
        if "westf" in low or plz.startswith("33"):
            return "halle (westf.)"
    base = re.split(r"\s*[(/]|\s+(?:am|an\s+der|im|in\s+der|unter|ob\s+der|a\.?\s*d\.?)\s+", low, maxsplit=1)[0].strip(" ,.-")
    return base or low


def align_group_coordinates(events: list[dict]) -> list[dict]:
    """Приводит все события одной группы (country, city, title, venue) к единым каноническим координатам."""
    from collections import defaultdict

    groups: dict[tuple[str, str, str, str], list[dict]] = defaultdict(list)
    for ev in events:
        key = (
            (ev.get("country") or "DE").upper(),
            _city_dedup_key(ev),
            re.sub(r"\W+", "", (ev.get("title") or "").lower()),
            re.sub(r"\W+", "", (ev.get("venue") or "").lower()),
        )
        groups[key].append(ev)

    for grp in groups.values():
        if len(grp) < 2:
            continue
        best = min(grp, key=_coord_quality_key)
        canon_lat, canon_lng = best["lat"], best["lng"]
        for ev in grp:
            ev["lat"] = canon_lat
            ev["lng"] = canon_lng

    return events


def _merge_event_into(prev: dict, ev: dict) -> None:
    p_start = date.fromisoformat(prev["date"])
    p_end = date.fromisoformat(prev.get("endDate") or prev["date"])
    c_start = date.fromisoformat(ev["date"])
    c_end = date.fromisoformat(ev.get("endDate") or ev["date"])

    new_start = min(p_start, c_start)
    new_end = max(p_end, c_end)
    prev["date"] = new_start.isoformat()
    if new_end != new_start:
        prev["endDate"] = new_end.isoformat()
    if ev.get("free") and not prev.get("free"):
        prev["free"] = True
    if ev.get("weekly") and not prev.get("weekly"):
        prev["weekly"] = True
    if ev.get("org") and not prev.get("org"):
        prev["org"] = ev["org"]
    if ev.get("u"):
        best_u = _pick_better_event_url(prev.get("u", ""), ev["u"])
        if best_u != prev.get("u", ""):
            prev["u"] = best_u
            if ev.get("source"):
                prev["source"] = ev["source"]
    if prev.get("dk") in ("floh", "fair", "xmas") and ev.get("dk") not in (None, "floh", "fair", "xmas"):
        prev["dk"] = ev["dk"]

    # Выбираем более качественный заголовок (не обрезанный, не чисто общий, для NL приоритет не-немецкому)
    p_title = prev.get("title", "")
    c_title = ev.get("title", "")
    city = prev.get("city", "")
    p_gen = _is_generic_title_for_city(p_title, city)
    c_gen = _is_generic_title_for_city(c_title, city)
    p_de_in_nl = (prev.get("country") == "NL") and any(w in p_title.lower() for w in ("weihnacht", "winterliches", "winterwärme", "winterwochen"))
    c_de_in_nl = (ev.get("country") == "NL") and any(w in c_title.lower() for w in ("weihnacht", "winterliches", "winterwärme", "winterwochen"))
    if (p_de_in_nl and not c_de_in_nl) or (p_gen and not c_gen) or (not c_gen and not c_de_in_nl and len(c_title) > len(p_title) and len(c_title) <= 68):
        prev["title"] = c_title

    p_days = (p_end - p_start).days
    c_days = (c_end - c_start).days
    if not prev.get("time") and ev.get("time"):
        if not (p_days >= 7 and c_days <= 1):
            prev["time"] = ev["time"]
    elif c_days >= 7 and p_days <= 1:
        # Многодневная ярмарка не должна наследовать узкое время разового анонса
        prev["time"] = ev.get("time", "")

    prev_v = prev.get("venue", "")
    curr_v = ev.get("venue", "")
    prev_prec = _venue_precision_score(prev)
    curr_prec = _venue_precision_score(ev)
    if curr_prec > prev_prec or (
        curr_prec == prev_prec
        and (len(curr_v) > len(prev_v) or (re.search(r"\b\d{5}\b", curr_v) and not re.search(r"\b\d{5}\b", prev_v)))
    ):
        prev["venue"] = curr_v
    if _coord_quality_key(ev) < _coord_quality_key(prev):
        prev["lat"] = ev["lat"]
        prev["lng"] = ev["lng"]

    if ev.get("indoor") and not prev.get("indoor"):
        prev["indoor"] = True

    for field in ("title_ru", "title_ua", "title_de", "title_nl", "title_it", "title_sl", "title_hr", "title_hu", "title_sr", "title_ro", "title_bg", "title_el", "title_ar", "description_ru", "description_ua", "description_de", "description_nl", "description_it", "description_sl", "description_hr", "description_hu", "description_sr", "description_ro", "description_bg", "description_el", "description_ar"):
        if ev.get(field) and (not prev.get(field) or len(ev[field]) > len(prev[field])):
            prev[field] = ev[field]

    if ev.get("description") and len(ev["description"]) > len(prev.get("description", "")):
        prev["description"] = ev["description"]


def deduplicate_and_merge_events(events: list[dict]) -> list[dict]:
    if not events:
        return []

    # Проход 1: слияние по точному отпечатку локации/названия
    sorted_evs = sorted(
        events,
        key=lambda e: (
            e.get("country", "DE"),
            _city_dedup_key(e),
            e.get("category", ""),
            event_location_fingerprint(e),
            e.get("date", "9999-12-31"),
        ),
    )

    pass1: list[dict] = []
    for ev in sorted_evs:
        if not pass1:
            pass1.append(ev)
            continue

        prev = pass1[-1]
        same_city = (
            prev.get("country", "DE") == ev.get("country", "DE")
            and _city_dedup_key(prev) == _city_dedup_key(ev)
        )
        same_cat = prev.get("category", "") == ev.get("category", "")
        same_fp = event_location_fingerprint(prev) == event_location_fingerprint(ev)

        if same_city and same_cat and same_fp:
            try:
                p_start = date.fromisoformat(prev["date"])
                p_end = date.fromisoformat(prev.get("endDate") or prev["date"])
                c_start = date.fromisoformat(ev["date"])
                c_end = date.fromisoformat(ev.get("endDate") or ev["date"])
                if (c_start <= p_end + timedelta(days=1)) and (p_start <= c_end + timedelta(days=1)):
                    _merge_event_into(prev, ev)
                    continue
            except ValueError:
                pass

        pass1.append(ev)

    # Проход 2: слияние пересекающихся дублей в одном городе и категории (общий заголовок vs конкретный, или общие ключевые слова)
    pass2: list[dict] = []
    by_bucket: dict[tuple[str, str, str], list[dict]] = {}
    for ev in pass1:
        bkey = (ev.get("country", "DE"), _city_dedup_key(ev), ev.get("category", ""))
        bucket = by_bucket.setdefault(bkey, [])
        merged_here = False
        try:
            c_start = date.fromisoformat(ev["date"])
            c_end = date.fromisoformat(ev.get("endDate") or ev["date"])
        except ValueError:
            bucket.append(ev)
            pass2.append(ev)
            continue

        c_title = ev.get("title", "")
        c_gen = _is_generic_title_for_city(c_title, ev.get("city", ""))
        c_toks = _distinctive_tokens(c_title, ev.get("city", ""))

        for prev in bucket:
            try:
                p_start = date.fromisoformat(prev["date"])
                p_end = date.fromisoformat(prev.get("endDate") or prev["date"])
            except ValueError:
                continue

            overlaps = (c_start <= p_end) and (p_start <= c_end)
            if not overlaps:
                continue

            p_title = prev.get("title", "")
            p_gen = _is_generic_title_for_city(p_title, prev.get("city", ""))
            p_toks = _distinctive_tokens(p_title, prev.get("city", ""))

            same_source = (prev.get("source") or "") == (ev.get("source") or "")
            date_nested = c_start == p_start or (c_start >= p_start and c_end <= p_end) or (p_start >= c_start and p_end <= c_end)
            same_exact_dates = (c_start == p_start and c_end == p_end)

            p_st = extract_clean_street(f"{prev.get('venue', '')} {p_title}", city=prev.get("city", ""))
            c_st = extract_clean_street(f"{ev.get('venue', '')} {c_title}", city=ev.get("city", ""))
            same_exact_street = bool(
                p_st and c_st and re.search(r"\d", p_st)
                and re.sub(r"\W+", "", p_st.lower().replace("straße", "str").replace("strasse", "str"))
                == re.sub(r"\W+", "", c_st.lower().replace("straße", "str").replace("strasse", "str"))
            )

            p_lm = (
                re.sub(r"\W+", "", extract_landmark(f"{p_title} {prev.get('venue', '')}").lower())
                .replace("ruhruniversität", "ruhruni")
                .replace("ruhruniversitaet", "ruhruni")
            )
            c_lm = (
                re.sub(r"\W+", "", extract_landmark(f"{c_title} {ev.get('venue', '')}").lower())
                .replace("ruhruniversität", "ruhruni")
                .replace("ruhruniversitaet", "ruhruni")
            )
            same_landmark = bool(p_lm and c_lm and p_lm == c_lm)

            m_p_plz = re.search(r"\b(\d{5})\b", prev.get("venue") or "")
            m_c_plz = re.search(r"\b(\d{5})\b", ev.get("venue") or "")
            same_plz = bool(m_p_plz and m_c_plz and m_p_plz.group(1) == m_c_plz.group(1))

            should_merge = False
            if same_exact_dates and same_exact_street:
                should_merge = True
            elif same_exact_dates and same_landmark:
                should_merge = True
            elif not same_source and p_gen and c_gen and date_nested:
                should_merge = True
            elif not same_source and same_exact_dates and same_plz and (p_gen ^ c_gen) and prev.get("indoor") == ev.get("indoor"):
                should_merge = True
            elif not same_source and p_toks and c_toks and (p_toks & c_toks):
                should_merge = True
            elif (
                ev.get("country") == "NL"
                and same_exact_dates
                and (
                    (ev.get("category") == "christmas" and (ev.get("source") == "das-andere-holland.de" or prev.get("source") == "das-andere-holland.de"))
                    or (ev.get("category") == "flohmarkt" and p_gen and c_gen)
                )
            ):
                should_merge = True

            if should_merge:
                _merge_event_into(prev, ev)
                merged_here = True
                break

        if not merged_here:
            bucket.append(ev)
            pass2.append(ev)

    return pass2


_XMAS_CITY_ALIASES = {
    "freiburg": "Freiburg im Breisgau",
    "offenbach": "Offenbach am Main",
    "esslingen": "Esslingen am Neckar",
    "landau": "Landau in der Pfalz",
    "bernburg (saale)": "Bernburg",
    "lutherstadt wittenberg": "Wittenberg",
    "kurort oberwiesenthal": "Oberwiesenthal",
    "ostseebad sellin": "Sellin",
    "sellin auf rügen": "Sellin",
    "rotenburg an der fulda": "Rotenburg",
    "rotenburg a. d. fulda": "Rotenburg",
    "bensheim an der bergstraße": "Bensheim",
    "lauf a. d. pegnitz": "Lauf",
    "neumarkt i.d.opf": "Neumarkt",
    "pfaffenhofen a. d. ilm": "Pfaffenhofen",
    "königstein (sächsische schweiz)": "Königstein",
    "trebsen/mulde": "Trebsen",
    "bernkastel": "Bernkastel-Kues",
    "laufenburg (baden)": "Laufenburg",
    "rothenburg/o": "Rothenburg",
    "st. ingbert": "Sankt Ingbert",
    "bad münster": "Bad Kreuznach",
    "bad muenster": "Bad Kreuznach",
    "bad münster am stein": "Bad Kreuznach",
    "bad muenster am stein": "Bad Kreuznach",
    "bad münster am stein-ebernburg": "Bad Kreuznach",
    "liebenberg": "Löwenberger Land",
}

_XMAS_SPOT_STOPWORDS = {
    "weihnachtsmarkt", "weihnachtsmärkte", "weihnachts", "weihnachten", "weihnacht",
    "weihnachtsdorf", "weihnachtszauber", "weihnachtswelt", "weihnachtsstadt",
    "weihnachtszeit", "weihnachtstreff", "christkindlmarkt", "christkindlesmarkt",
    "christkindelmarkt", "christkindchenmarkt", "adventsmarkt", "advent", "advents",
    "adventszauber", "adventstreff", "wintermarkt", "winterdorf", "winterzauber",
    "winterwelt", "winterzeit", "wintertreff", "winter", "nikolausmarkt",
    "kerstmarkt", "kerstmarkten", "kerst", "kerststad",
    "markt", "marktplatz", "rathausplatz", "innenstadt", "altstadt", "zentrum",
    "centrum", "romantischer", "romantische",
    "kleiner", "kleine", "großer", "grosser",
    "gemütlicher", "gemütlichster", "gemütliche", "schöner", "festlicher",
    "rund", "über", "unter", "durch", "beim", "nach", "diese", "dieser",
    "platz", "straße", "strasse", "kirche", "deutschland", "nederland",
    "stadt", "original", "treffpunkt", "essen", "trinken",
    "jahre", "jahren", "weihnachtliches", "weihnachtlicher", "weihnachtliche",
    "traditionelle", "traditioneller", "traditionelles", "ältester", "älteste",
    "special", "crefelder", "leidse", "eislaufbahn", "eisbahn",
    "marché", "marche", "marchés", "marches", "noël", "noel", "village", "chalets", "féerie", "hiver", "alsace",
    "christmas", "market", "markets", "holiday", "historic", "square", "stalls", "crafts", "craft",
    "julemarked", "julmarknad", "joulutori", "joulumarkkinat", "joulukylä", "jólatorg", "jólaþorp",
    "kalėdų", "miestelis", "mugė", "aikštė", "aikštės", "aikštėje", "ziemassvētku", "tirdziņš", "laukums", "laukuma", "laukumā",
    "jõuluturg", "jõuluküla", "jõululinn", "plats", "platsi",
    "різдвяний", "різдвяна", "різдвяне", "ярмарок", "зимовий", "зимова", "зимове", "містечко", "площа", "площі", "майдан", "майдані",
    "коледен", "коледно", "градче", "пазар", "târgul", "crăciun", "craciun", "χριστουγεννιάτικη", "χριστουγεννιάτικο",
    "vánoční", "vianočné", "bożonarodzeniowy", "karácsonyi", "adventi", "božični", "božićni", "zimski", "praznični", "bazar",
}


def _canonical_xmas_city(ev: dict) -> str:
    city = (ev.get("city") or "").strip()
    country = (ev.get("country") or "DE").upper()
    if not city:
        return ""
    if country == "NL":
        if city.lower() in ("valkenburg aan de geul", "valkenburg"):
            return "Valkenburg"
        return city
    if country == "BE":
        return BE_CITY_CANONICAL.get(city.lower(), city)
    if country == "LU":
        return LU_CITY_CANONICAL.get(city.lower(), city)
    if country in ("FR", "AT", "CH", "CZ", "SK", "PL", "ES", "PT", "IT", "SI", "HR", "HU", "RS", "BA", "ME", "RO", "BG", "MD", "GR", "AL", "MK", "MT", "CY", "GB", "IE", "DK", "SE", "NO", "FI", "IS", "LT", "LV", "EE", "UA"):
        c_map = COUNTRY_CONFIG.get(country, {}).get("canonical_cities") or {}
        return c_map.get(city.lower(), city)

    if " - " in city:
        base = city.split(" - ", 1)[0].strip()
        if base.lower() in CITY_COORDS or normalize_de_ascii(base) in CITY_COORDS:
            city = base

    if "-" in city and city.lower() not in CITY_COORDS and normalize_de_ascii(city) not in CITY_COORDS:
        left = city.split("-", 1)[0].strip()
        if left.lower() in CITY_COORDS and left.lower() not in ("bad", "neu", "alt", "ober", "unter", "sankt", "st."):
            city = left

    m_par = re.match(r"^(.+?)\s*\(([^)]+)\)$", city)
    if m_par:
        base = m_par.group(1).strip()
        par = m_par.group(2).strip().lower()
        if par not in ("oder", "westf.", "saale") and (base.lower() in CITY_COORDS or normalize_de_ascii(base) in CITY_COORDS):
            city = base

    low = city.lower()
    venue = ev.get("venue") or ""
    plz_m = re.search(r"\b(\d{5})\b", venue)
    plz = plz_m.group(1) if plz_m else ""

    ev_u_low = (ev.get("u") or "").lower()
    if low == "frankfurt":
        if plz.startswith("15") or "frankfurt-oder" in ev_u_low or "/brandenburg/" in ev_u_low or float(ev.get("lng", 8.6)) > 12.0:
            return "Frankfurt (Oder)"
        return "Frankfurt am Main"
    if low == "halle" and (plz.startswith("06") or "halle-saale" in ev_u_low or "/sachsen-anhalt/" in ev_u_low or float(ev.get("lng", 8.0)) > 10.5):
        return "Halle (Saale)"
    if low == "waldshut" and plz.startswith("79761"):
        return "Waldshut-Tiengen"
    if low == "garmisch" and plz.startswith("82467"):
        return "Garmisch-Partenkirchen"
    if low == "bietigheim" and plz.startswith("74321"):
        return "Bietigheim-Bissingen"
    if low == "annaberg" and plz.startswith("09456"):
        return "Annaberg-Buchholz"
    if low == "dessau" and plz.startswith("068"):
        return "Dessau-Roßlau"
    if low == "burg" and "hohenzollern" in (ev.get("title") or "").lower():
        return "Burg Hohenzollern"
    if low == "merode":
        return "Langerwehe"
    if low == "mülheim" and (
        plz.startswith("454")
        or (51.35 <= float(ev.get("lat", 0)) <= 51.50 and 6.75 <= float(ev.get("lng", 0)) <= 7.00)
    ):
        return "Mülheim an der Ruhr"
    return _XMAS_CITY_ALIASES.get(low, city)


def _xmas_spot_tokens(ev: dict, city: str) -> set[str]:
    title_norm = re.sub(r"([a-zäöüß])([A-ZÄÖÜ])", r"\1 \2", ev.get("title", ""))
    text = f"{title_norm} {ev.get('venue', '')}".lower()
    city_stems = {w[:5] for w in re.findall(r"[^\W\d_]{4,}", (city or "").lower())}
    toks = set()
    for w in re.findall(r"[^\W\d_]{5,}", text):
        if w in _XMAS_SPOT_STOPWORDS:
            continue
        if any(w.startswith(st) for st in city_stems):
            continue
        toks.add(w[:6])
    for sw in re.findall(r"\b(?:zoo|burg|dom|alm)\b", text):
        if not any(sw == st or st.startswith(sw) for st in city_stems):
            toks.add(sw)
    return toks


def _clean_xmas_spot_name(ev: dict, city: str) -> str:
    t = (ev.get("title") or "").replace("*", "").strip()
    t = re.sub(r"\b202\d\b", "", t).strip(" ,.-–—·|:")
    t = re.sub(r"(?:\.{2,}|…)+", " ", t)
    t = re.sub(r"\s+", " ", t).strip(" ,.-–—·|:")
    if city:
        esc = re.escape(city)
        t2 = re.sub(
            rf"(?:\s+(?:in|zu|von|van|op|bij|te|de|du|des|à|en))?\s+{esc}(?:\s*,\s*(?:België|Belgique|Nederland))?$",
            "",
            t,
            flags=re.I,
        ).strip(" ,.-–—·|:")
        if len(t2) >= 8 and t2.lower() not in ("winters", "magisch", "winter", "kerst", "advent", "weihnacht"):
            t = t2
        if city.lower() == "brussel":
            t = re.sub(r"(?:\s+(?:à|de|en))?\s+Bruxelles$", "", t, flags=re.I).strip(" ,.-–—·|:")
    for _ in range(2):
        t_next = re.sub(
            r"\s+(?:van|in|zu|von|op|bij|te|de|du|des|à|en|am|an|im|auf|und|et|[A-Za-z])$",
            "",
            t,
            flags=re.I,
        ).strip(" ,.-–—·|:")
        if t_next == t:
            break
        t = t_next
    t = normalize_all_caps_title(t)
    venue = (ev.get("venue") or "").strip()
    place = ""
    if venue:
        v = venue
        if city:
            v = re.sub(rf"(?:,\s*)?(?:\b\d{{4,5}}(?:\s?[A-Z]{{2}})?\s+)?{re.escape(city)}\b", "", v, flags=re.I)
        v = re.sub(r"\b\d{4,5}(?:\s?[A-Z]{2})?\b", "", v)
        v = re.sub(r"^[\s,\-–—·]+|[\s,\-–—·]+$", "", v).strip()
        if len(v) >= 4:
            cand = v.split(",")[0].strip()
            if cand.lower() not in ("zentrum", "centrum", "innenstadt", "altstadt", "markt", "stadt", "kerststad"):
                p_words = [w for w in re.findall(r"[^\W\d_]{5,}", cand.lower())]
                if cand.lower() not in t.lower() and not any(w[:6] in t.lower() for w in p_words):
                    place = cand
    if place and len(t) + len(place) <= 68:
        return f"{t} ({place})"
    return t[:78]


_DE_STATE_SLUGS_SET = {
    "nordrhein-westfalen", "niedersachsen", "bayern", "baden-wuerttemberg",
    "hessen", "rheinland-pfalz", "schleswig-holstein", "sachsen",
    "thueringen", "brandenburg", "sachsen-anhalt", "mecklenburg-vorpommern",
    "saarland", "berlin", "hamburg", "bremen",
}
_GENERIC_LAST_SEGMENTS = {
    "veranstaltungen", "veranstaltungskalender", "eventkalender",
    "termine", "events", "aktuelles", "kalender", "agenda", "wiederkehrend",
    "brocantes-et-marches-aux-puces", "marches-de-noel",
}


def _is_generic_event_url(u: str) -> bool:
    if not u:
        return True
    parsed = urlparse("https://" + u.removeprefix("https://").removeprefix("http://"))
    path = parsed.path.strip("/")
    if not path:
        return True
    low = path.lower()
    parts = [p for p in low.split("/") if p]
    if low.endswith(".aspx"):
        return True
    if not parsed.query and parts[-1].removesuffix(".html") in _GENERIC_LAST_SEGMENTS:
        return True
    # Только обзорные страницы /deutschland/ и /deutschland/<land>/, но не карточки рынков
    if parts[0] == "deutschland" and (
        len(parts) == 1 or (len(parts) == 2 and parts[1] in _DE_STATE_SLUGS_SET)
    ):
        return True
    return False


def _url_specificity_rank(u: str) -> int:
    if not u or _is_bare_aggregator_url(u) or _is_generic_event_url(u):
        return 0
    host = urlparse("https://" + u.removeprefix("https://").removeprefix("http://")).netloc.lower().removeprefix("www.")
    if host in _BARE_AGGREGATOR_HOSTS and host != "christkindlmaerkte.com":
        return 1
    return 2


def _pick_better_event_url(u1: str, u2: str) -> str:
    if not u1:
        return u2 or ""
    if not u2:
        return u1
    return u2 if _url_specificity_rank(u2) > _url_specificity_rank(u1) else u1


def merge_city_christmas_markets(events: list[dict]) -> list[dict]:
    """Объединяет пересекающиеся рождественские ярмарки внутри одного города в сводную карточку
    с опорной точкой центра города и списком площадок (spots). Барахолки и обычные ярмарки не затрагивает."""
    from collections import Counter, defaultdict

    non_xmas = []
    by_city: dict[tuple[str, str], list[tuple[str, dict]]] = defaultdict(list)

    for ev in events:
        if ev.get("category") != "christmas":
            non_xmas.append(ev)
            continue
        country = (ev.get("country") or "DE").upper()
        canon_city = _canonical_xmas_city(ev)
        if not canon_city:
            non_xmas.append(ev)
            continue
        by_city[(country, canon_city.lower())].append((canon_city, ev))

    merged_xmas = []
    for (country, _), pairs in by_city.items():
        city_disp = Counter(cn for cn, _ in pairs).most_common(1)[0][0]
        evs = [e for _, e in pairs]
        evs.sort(key=lambda e: (e.get("date", "9999-12-31"), e.get("title", "")))

        clusters = []
        for ev in evs:
            try:
                s = date.fromisoformat(ev["date"])
                e_d = date.fromisoformat(ev.get("endDate") or ev["date"])
            except ValueError:
                merged_xmas.append(ev)
                continue

            placed = False
            for cl in clusters:
                if s <= cl["e"] + timedelta(days=5) and cl["s"] <= e_d + timedelta(days=5):
                    dist = haversine_km(
                        float(cl["evs"][0]["lat"]), float(cl["evs"][0]["lng"]),
                        float(ev["lat"]), float(ev["lng"]),
                    )
                    if dist <= 25.0:
                        cl["evs"].append(ev)
                        cl["s"] = min(cl["s"], s)
                        cl["e"] = max(cl["e"], e_d)
                        placed = True
                        break
            if not placed:
                clusters.append({"s": s, "e": e_d, "evs": [ev]})

        for cl in clusters:
            cl_evs = cl["evs"]
            if len(cl_evs) == 1:
                merged_xmas.append(cl_evs[0])
                continue

            cl_evs.sort(key=lambda x: (
                0 if _xmas_spot_tokens(x, city_disp) else 1,
                0 if x.get("source") == "christkindlmaerkte.com" else 1,
                -(date.fromisoformat(x.get("endDate") or x["date"]) - date.fromisoformat(x["date"])).days,
                -len(_xmas_spot_tokens(x, city_disp)),
                -len(x.get("title", "")),
            ))

            _specialty_spot_re = re.compile(
                r"(?:schloss|schloß|burgweihnacht|\bburg\s+|museum|eventcenter|\bzoo\b|scheune|halle|"
                r"werk\s*2|felsenkeller|hafen|mittelalter|kunstmarkt|"
                r"wunderland|maritim|feierabend|schlösschen|feinkost|petri|kloster|\bgut\s+|"
                r"waldweihnacht|winterwald|kirmes|phantasialand|autostadt|playmobil|mediapark|"
                r"flughafen|kulturbrauerei|ökolog|ökomarkt|fairer|cranger|steeler|benrath)",
                re.I,
            )

            spot_entries = []
            for ev in cl_evs:
                title_raw = (ev.get("title") or "").strip()
                if re.match(r"^(?:van\s+|vanaf$|op\s+(?:maandag|dinsdag|woensdag|donderdag|vrijdag|zaterdag|zondag)\b|bekijk\s+\d+)", title_raw, re.I) or CKM_BAD_TITLE_RE.fullmatch(title_raw):
                    continue
                toks = _xmas_spot_tokens(ev, city_disp)
                if not toks and spot_entries:
                    # Поглощаем общий городской рынок только в другой основной городской рынок,
                    # но НЕ в узкую локальную площадку (Eventcenter, Schloss, Museum, Wunderland и т.д.)
                    main_target = next(
                        (
                            se for se in spot_entries
                            if not se["toks"] or not _specialty_spot_re.search(se["n"])
                        ),
                        None,
                    )
                    if main_target is not None:
                        main_target["u"] = _pick_better_event_url(main_target["u"], ev.get("u", ""))
                        continue

                matched_entry = None
                for entry in spot_entries:
                    et = entry["toks"]
                    if toks and et:
                        inter = len(toks & et)
                        if inter >= 1 and (inter / min(len(toks), len(et)) >= 0.5):
                            matched_entry = entry
                            break
                    elif not toks and not et:
                        matched_entry = entry
                        break

                if matched_entry is not None:
                    matched_entry["u"] = _pick_better_event_url(matched_entry["u"], ev.get("u", ""))
                    continue

                clean_sp = _clean_xmas_spot_name(ev, city_disp)
                if (
                    len(clean_sp) < 4
                    or BAD_TITLE_RE.fullmatch(clean_sp)
                    or HARD_DROP_TITLE_RE.fullmatch(clean_sp)
                    or clean_sp.lower() in (city_disp.lower(), f"{city_disp.lower()}, belgië", f"{city_disp.lower()}, belgique")
                ):
                    continue
                spot_entries.append({
                    "n": clean_sp,
                    "u": ev.get("u", ""),
                    "toks": toks,
                    "ev": ev,
                })

            coord_dict = COUNTRY_CONFIG.get(country, COUNTRY_CONFIG["DE"])["city_coords"]
            center_coords = coord_dict.get(city_disp.lower()) or coord_dict.get(normalize_de_ascii(city_disp))
            avg_lat = sum(float(e["lat"]) for e in cl_evs) / len(cl_evs)
            avg_lng = sum(float(e["lng"]) for e in cl_evs) / len(cl_evs)
            if center_coords and haversine_km(center_coords[0], center_coords[1], avg_lat, avg_lng) <= 25.0:
                lat, lng = round(center_coords[0], 5), round(center_coords[1], 5)
            else:
                lat, lng = round(avg_lat, 5), round(avg_lng, 5)

            if len(spot_entries) <= 1:
                primary = dict(spot_entries[0]["ev"] if spot_entries else cl_evs[0])
                primary["city"] = city_disp
                primary["date"] = cl["s"].isoformat()
                if cl["e"] != cl["s"]:
                    primary["endDate"] = cl["e"].isoformat()
                else:
                    primary.pop("endDate", None)
                if any(e.get("free") for e in cl_evs):
                    primary["free"] = True
                if not primary.get("org"):
                    for e in cl_evs:
                        if e.get("org"):
                            primary["org"] = e["org"]
                            break
                for e in cl_evs:
                    prev_u = primary.get("u", "")
                    best_u = _pick_better_event_url(prev_u, e.get("u", ""))
                    if best_u != prev_u:
                        primary["u"] = best_u
                        if e.get("source"):
                            primary["source"] = e["source"]
                merged_xmas.append(primary)
                continue

            plz_list = []
            for e in cl_evs:
                m_p = re.search(r"\b(\d{5})\b", e.get("venue") or "")
                if m_p:
                    plz_list.append(m_p.group(1))
            main_plz = Counter(plz_list).most_common(1)[0][0] if plz_list else ""
            venue_city = f"{main_plz} {city_disp}".strip() if main_plz else city_disp

            best_u = ""
            best_source = cl_evs[0].get("source", "")
            for e in cl_evs:
                prev_u = best_u
                best_u = _pick_better_event_url(best_u, e.get("u", ""))
                if best_u != prev_u and e.get("source"):
                    best_source = e["source"]

            spots_payload = []
            for entry in spot_entries:
                sp_obj = {"n": entry["n"]}
                if entry["u"] and not _is_bare_aggregator_url(entry["u"]):
                    sp_obj["u"] = entry["u"]
                spots_payload.append(sp_obj)

            if country == "BE":
                city_title = f"Marchés de Noël {city_disp}" if city_disp in ("Liège", "Namur", "Charleroi", "Mons", "Durbuy", "Tournai") else f"Kerstmarkten {city_disp}"
            else:
                x_pref = COUNTRY_CONFIG.get(country, {}).get("xmas_city_prefix", "Weihnachtsmärkte")
                city_title = f"{x_pref} {city_disp}"
            cid_raw = f"xmas-city|{country}|{city_disp.lower()}|{cl['s'].year}|{cl['s'].month}"
            ev_id = "ev-" + hashlib.md5(cid_raw.encode("utf-8")).hexdigest()[:12]

            city_ev = {
                "id": ev_id,
                "country": country,
                "title": city_title,
                "category": "christmas",
                "city": city_disp,
                "venue": venue_city,
                "date": cl["s"].isoformat(),
                "time": "",
                "indoor": all(bool(e.get("indoor")) for e in cl_evs),
                "lat": lat,
                "lng": lng,
                "dk": "xmas_city",
                "source": best_source,
                "spots": spots_payload,
            }
            if cl["e"] != cl["s"]:
                city_ev["endDate"] = cl["e"].isoformat()
            if any(e.get("free") for e in cl_evs):
                city_ev["free"] = True
            if best_u:
                city_ev["u"] = best_u
            merged_xmas.append(city_ev)

    return non_xmas + merged_xmas



def load_geo_cache() -> dict:
    if os.path.exists(GEO_CACHE_FILE):
        try:
            with open(GEO_CACHE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except Exception:
            return {}
    return {}


def save_geo_cache(cache: dict) -> None:
    try:
        with open(GEO_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False, indent=2)
    except Exception as exc:
        print(f"[warn] Не удалось сохранить geo_cache: {exc}")


def tr_cache_key(source_lang: str, target_lang: str, text: str) -> str:
    return f"{source_lang}>{target_lang}|{text}"


def get_cached_tr(tr_store: dict, source_lang: str, target_lang: str, text: str) -> str:
    clean = (text or "").strip()
    if not clean:
        return ""
    if source_lang == target_lang:
        return clean
    val = tr_store.get(tr_cache_key(source_lang, target_lang, clean))
    if val:
        return val
    if source_lang == "ru":
        return tr_store.get(f"{target_lang}|{clean}", "")
    return ""


def translate_batch(texts: list[str], source_lang: str, target_lang: str, cache: dict) -> bool:
    tr_store = cache.setdefault("__tr__", {})
    unique_missing = []
    seen_local = set()
    for txt in texts:
        clean = (txt or "").strip()
        if not clean or clean in seen_local:
            continue
        seen_local.add(clean)
        if not get_cached_tr(tr_store, source_lang, target_lang, clean):
            unique_missing.append(clean)

    if not unique_missing:
        return False

    updated = False
    chunk = []
    chunk_len = 0
    chunks = []
    for item in unique_missing:
        if chunk and (len(chunk) >= 12 or chunk_len + len(item) > 1500):
            chunks.append(chunk)
            chunk = [item]
            chunk_len = len(item)
        else:
            chunk.append(item)
            chunk_len += len(item)
    if chunk:
        chunks.append(chunk)

    sep = "\n@@\n"
    for grp in chunks:
        joined = sep.join(grp)
        try:
            resp = requests.get(
                "https://translate.googleapis.com/translate_a/single",
                params={
                    "client": "gtx",
                    "sl": source_lang,
                    "tl": target_lang,
                    "dt": "t",
                    "q": joined,
                },
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=10,
            )
            if resp.status_code == 200:
                payload = resp.json()
                translated_full = "".join(
                    part[0] for part in payload[0] if part and part[0]
                )
                parts = [p.strip() for p in re.split(r"\s*@@\s*", translated_full)]
                if len(parts) == len(grp):
                    for orig_s, trans_s in zip(grp, parts):
                        if trans_s:
                            tr_store[tr_cache_key(source_lang, target_lang, orig_s)] = trans_s
                            updated = True
                else:
                    for orig_s in grp:
                        r1 = requests.get(
                            "https://translate.googleapis.com/translate_a/single",
                            params={"client": "gtx", "sl": source_lang, "tl": target_lang, "dt": "t", "q": orig_s},
                            headers={"User-Agent": "Mozilla/5.0"},
                            timeout=8,
                        )
                        if r1.status_code == 200:
                            t1 = "".join(p[0] for p in r1.json()[0] if p and p[0]).strip()
                            if t1:
                                tr_store[tr_cache_key(source_lang, target_lang, orig_s)] = t1
                                updated = True
                        time.sleep(0.15)
            time.sleep(0.25)
        except Exception as exc:
            print(f"[tr] Ошибка перевода ({source_lang}->{target_lang}): {exc}")
            break

    return updated


class Geocoder:
    def __init__(self, max_city_calls: int = 120, max_street_calls: int = 30):
        self.cache = load_geo_cache()
        self.city_calls = 0
        self.street_calls = 0
        self.max_city_calls = max_city_calls
        self.max_street_calls = max_street_calls
        self.dirty = False

    def _in_country_bounds(self, lat: float, lng: float, country: str) -> bool:
        cfg = COUNTRY_CONFIG.get((country or "DE").upper(), COUNTRY_CONFIG["DE"])
        lat_min, lat_max, lng_min, lng_max = cfg["bounds"]
        return lat_min <= lat <= lat_max and lng_min <= lng <= lng_max

    _UNIQUE_MAJOR_DE_CITIES = {
        "berlin", "hamburg", "münchen", "muenchen", "köln", "koeln", "frankfurt am main",
        "stuttgart", "düsseldorf", "leipzig", "dortmund", "essen", "bremen", "dresden",
        "hannover", "nürnberg", "duisburg", "bochum", "wuppertal", "bielefeld", "bonn",
        "mannheim", "karlsruhe", "wiesbaden", "augsburg", "aachen", "kiel", "lübeck",
        "rostock", "magdeburg", "erfurt", "chemnitz", "potsdam", "heidelberg", "regensburg",
        "würzburg", "kassel", "braunschweig", "göttingen", "saarbrücken", "trier", "koblenz",
    }

    def _coords_consistent_with_plz(self, coords: tuple[float, float], plz: str, country: str, city_hint: str = "") -> bool:
        if city_hint and normalize_de_ascii(city_hint.strip().lower()) in self._UNIQUE_MAJOR_DE_CITIES:
            return True
        if not plz or country != "DE" or len(plz) != 5 or not plz.isdigit():
            return True
        ref = NRW_PLZ3_COORDS.get(plz[:3]) or DE_PLZ2_COORDS.get(plz[:2])
        if not ref:
            return True
        return haversine_km(coords[0], coords[1], ref[0], ref[1]) <= 115.0

    def lookup(self, city: str, plz: str = "", venue: str = "", country: str = "DE", title: str = ""):
        country = (country or "DE").upper()
        country_name = COUNTRY_CONFIG.get(country, COUNTRY_CONFIG["DE"])["name"]
        cc_param = country.lower()

        city_clean = re.sub(r"\s+", " ", (city or "").strip())
        city_base = re.split(r"[,(/]| - ", city_clean)[0].strip()

        street_hint = extract_clean_street(f"{venue or ''} {city_clean}", city=city_clean)
        if street_hint and not any(ch.isdigit() for ch in street_hint):
            street_hint = ""

        if street_hint:
            street_key = f"st|{country}|{street_hint.lower()}|{plz}|{city_clean.lower()}"
            if street_key in self.cache:
                val = self.cache[street_key]
                if val and self._coords_consistent_with_plz(tuple(val), plz, country):
                    return tuple(val)
            elif self.street_calls < self.max_street_calls:
                query_st = f"{street_hint}, {plz} {city_clean}, {country_name}".strip()
                query_st = re.sub(r"\s+", " ", query_st)
                try:
                    self.street_calls += 1
                    time.sleep(1.05)
                    resp = http_get(
                        "https://nominatim.openstreetmap.org/search",
                        params={"format": "json", "limit": 1, "countrycodes": cc_param, "q": query_st},
                        headers={"User-Agent": "MarktRadar-Bot/1.7 (berloga-lab)"},
                        timeout=10,
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        if data:
                            lat = float(data[0]["lat"])
                            lng = float(data[0]["lon"])
                            if self._in_country_bounds(lat, lng, country) and self._coords_consistent_with_plz((lat, lng), plz, country):
                                coords_st = (round(lat, 5), round(lng, 5))
                                self.cache[street_key] = list(coords_st)
                                self.dirty = True
                                return coords_st
                    self.cache[street_key] = None
                    self.dirty = True
                except Exception as exc:
                    print(f"[geo] Ошибка геокодинга улицы '{query_st}': {exc}")

        coord_dict = COUNTRY_CONFIG.get(country, COUNTRY_CONFIG["DE"])["city_coords"]
        district_hint = find_district_in_text(f"{venue or ''} {title or ''}", city_clean, country=country)
        if district_hint:
            d_coords = coord_dict.get(district_hint.lower()) or coord_dict.get(normalize_de_ascii(district_hint))
            if d_coords and self._coords_consistent_with_plz(d_coords, plz, country):
                return d_coords

        candidates = [city_clean.lower(), normalize_de_ascii(city_clean)]
        if "-" in city_clean and country == "DE":
            right_p = city_clean.split("-", 1)[-1].strip().lower()
            left_p = city_clean.split("-", 1)[0].strip().lower()
            candidates.extend([right_p, normalize_de_ascii(right_p), left_p, normalize_de_ascii(left_p)])
        candidates.extend([city_base.lower(), normalize_de_ascii(city_base)])

        for candidate in candidates:
            if candidate in coord_dict:
                cand_coords = coord_dict[candidate]
                if self._coords_consistent_with_plz(cand_coords, plz, country, city_hint=candidate):
                    return cand_coords
        low_base = normalize_de_ascii(city_base)
        for known in sorted(coord_dict.keys(), key=len, reverse=True):
            if len(known) >= 4 and re.search(r"\b" + re.escape(known) + r"\b", low_base):
                cand_coords = coord_dict[known]
                if self._coords_consistent_with_plz(cand_coords, plz, country):
                    return cand_coords

        cache_key = f"{country}|{plz}|{city_base.lower()}" if plz else f"{country}|{city_base.lower()}"
        if cache_key in self.cache:
            val = self.cache[cache_key]
            if val and self._coords_consistent_with_plz(tuple(val), plz, country):
                return tuple(val)

        if self.city_calls < self.max_city_calls and (city_base or plz):
            query = f"{plz} {city_base}, {country_name}".strip()
            query = re.sub(r"\s+", " ", query)
            try:
                self.city_calls += 1
                time.sleep(1.05)
                resp = http_get(
                    "https://nominatim.openstreetmap.org/search",
                    params={"format": "json", "limit": 1, "countrycodes": cc_param, "q": query},
                    headers={"User-Agent": "MarktRadar-Bot/1.7 (berloga-lab)"},
                    timeout=10,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    if data:
                        lat = float(data[0]["lat"])
                        lng = float(data[0]["lon"])
                        if self._in_country_bounds(lat, lng, country) and self._coords_consistent_with_plz((lat, lng), plz, country):
                            self.cache[cache_key] = [round(lat, 5), round(lng, 5)]
                            self.dirty = True
                            return (round(lat, 5), round(lng, 5))
                self.cache[cache_key] = None
                self.dirty = True
            except Exception as exc:
                print(f"[geo] Ошибка геокодинга '{query}': {exc}")

        if country == "DE" and plz and len(plz) == 5:
            if plz[:3] in NRW_PLZ3_COORDS:
                return NRW_PLZ3_COORDS[plz[:3]]
            if plz[:2] in DE_PLZ2_COORDS:
                return DE_PLZ2_COORDS[plz[:2]]
        if country == "NL" and plz and len(plz) >= 4 and plz[:2] in NL_PLZ2_COORDS:
            return NL_PLZ2_COORDS[plz[:2]]
        if country == "BE" and plz:
            p_digits = re.sub(r"\D+", "", plz)
            if len(p_digits) == 4 and p_digits[:2] in BE_PLZ2_COORDS:
                return BE_PLZ2_COORDS[p_digits[:2]]
        if country == "LU" and plz:
            p_digits = re.sub(r"\D+", "", plz)
            if len(p_digits) == 4 and p_digits[0] in LU_PLZ1_COORDS:
                return LU_PLZ1_COORDS[p_digits[0]]
        cfg_plz = COUNTRY_CONFIG.get(country, {}).get("plz_coords")
        if cfg_plz and plz:
            p_digits = re.sub(r"\D+", "", plz)
            if len(p_digits) >= 2 and p_digits[:2] in cfg_plz:
                return cfg_plz[p_digits[:2]]

        return None



def detect_indoor(text: str) -> bool:
    low = text.lower()
    if "freigelände" in low and "überdacht" not in low and "halle" not in low:
        return False
    return any(k in low for k in INDOOR_KEYWORDS)


def is_spam(text: str, title: str = "") -> bool:
    low = (text or "").lower()
    if any(k in low for k in HARD_SPAM_KEYWORDS):
        return True
    if any(k in low for k in CONTEXT_SPAM_KEYWORDS):
        if title and EXPLICIT_MARKET_TITLE_RE.search(title):
            return False
        return True
    return False


def format_date_ru(d: date, end_d: date = None) -> tuple[str, str]:
    wd = d.weekday()
    if end_d and end_d > d:
        label = f"{d.day} {MONTHS_RU[d.month]} – {end_d.day} {MONTHS_RU[end_d.month]}"
    else:
        label = f"{d.day} {MONTHS_RU[d.month]} ({WEEKDAYS_RU[wd]})"

    if wd == 5:
        day_type = "sat"
    elif wd == 6:
        day_type = "sun"
    else:
        day_type = "weekday"
    return label, day_type


def parse_german_date(text: str):
    m = GERMAN_DATE_RE.search(text)
    if m:
        try:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            return None
    return None


def _resolve_ref_year(ref_year: int | None = None) -> tuple[int, date]:
    today_cur = datetime.now(TZ).date()
    return (today_cur.year if ref_year is None else ref_year), today_cur


def _infer_year_for_month(month: int, ref_year: int, today_cur: date) -> int:
    if ref_year == today_cur.year and today_cur.month >= 10 and month <= 4:
        return ref_year + 1
    return ref_year


def _infer_cross_year_pair(m1: int, m2: int, ref_year: int, today_cur: date) -> tuple[int, int]:
    if m1 >= 10 and m2 <= 3:
        if ref_year == today_cur.year and today_cur.month <= 3:
            return ref_year - 1, ref_year
        return ref_year, ref_year + 1
    if ref_year == today_cur.year and today_cur.month >= 10 and m1 <= 4 and m2 <= 4:
        return ref_year + 1, ref_year + 1
    return ref_year, ref_year


def parse_date_span(text: str, ref_year: int | None = None, max_span_days: int = 65) -> tuple[date | None, date | None]:
    ref_year, today_cur = _resolve_ref_year(ref_year)
    text = re.sub(r"\b1er\b", "1", text or "", flags=re.I)
    m_vandaag = NL_VANDAAG_UNTIL_RE.search(text)
    if m_vandaag:
        try:
            d2 = int(m_vandaag.group(1))
            mon2 = GERMAN_MONTHS.get(m_vandaag.group(2).lower(), 0)
            yr2_raw = m_vandaag.group(3)
            if mon2 and 1 <= d2 <= 31:
                today_d = datetime.now(TZ).date()
                if yr2_raw:
                    yr2 = int(yr2_raw)
                else:
                    yr2 = today_d.year + 1 if (today_d.month >= 10 and mon2 <= 3) else today_d.year
                e_vd = date(yr2, mon2, d2)
                if e_vd >= today_d and (e_vd - today_d).days <= max_span_days:
                    return today_d, e_vd
        except ValueError:
            pass

    m_cross_mon = NL_CROSS_MONTH_RANGE_RE.search(text or "")
    if m_cross_mon:
        try:
            d1 = int(m_cross_mon.group(1))
            m1 = GERMAN_MONTHS.get(m_cross_mon.group(2).lower(), 0)
            y1_raw = m_cross_mon.group(3)
            d2 = int(m_cross_mon.group(4))
            m2 = GERMAN_MONTHS.get(m_cross_mon.group(5).lower(), 0)
            y2_raw = m_cross_mon.group(6)
            if m1 and m2 and 1 <= d1 <= 31 and 1 <= d2 <= 31:
                if y1_raw and y2_raw:
                    y1, y2 = int(y1_raw), int(y2_raw)
                elif y2_raw:
                    y2 = int(y2_raw)
                    y1 = y2 - 1 if (m1 >= 10 and m2 <= 3) else y2
                elif y1_raw:
                    y1 = int(y1_raw)
                    y2 = y1 + 1 if (m1 >= 10 and m2 <= 3) else y1
                else:
                    y1, y2 = _infer_cross_year_pair(m1, m2, ref_year, today_cur)
                s_cm = date(y1, m1, d1)
                e_cm = date(y2, m2, d2)
                if e_cm >= s_cm and (e_cm - s_cm).days <= max_span_days:
                    return s_cm, e_cm
        except ValueError:
            pass

    m_same_mon = NL_SAME_MONTH_RANGE_RE.search(text or "")
    if m_same_mon:
        try:
            d1 = int(m_same_mon.group(1))
            d2 = int(m_same_mon.group(2))
            mon = GERMAN_MONTHS.get(m_same_mon.group(3).lower(), 0)
            yr_raw = m_same_mon.group(4)
            if mon and 1 <= d1 <= 31 and 1 <= d2 <= 31:
                if yr_raw:
                    yr = int(yr_raw) if len(yr_raw) == 4 else (2000 + int(yr_raw))
                else:
                    yr = _infer_year_for_month(mon, ref_year, today_cur)
                s_sm = date(yr, mon, d1)
                e_sm = date(yr, mon, d2)
                if e_sm >= s_sm and (e_sm - s_sm).days <= max_span_days:
                    return s_sm, e_sm
        except ValueError:
            pass

    m_dot_sm = DOT_SAME_MONTH_RANGE_RE.search(text or "")
    if m_dot_sm:
        try:
            s_dsm = date(int(m_dot_sm.group(4)), int(m_dot_sm.group(3)), int(m_dot_sm.group(1)))
            e_dsm = date(int(m_dot_sm.group(4)), int(m_dot_sm.group(3)), int(m_dot_sm.group(2)))
            if e_dsm >= s_dsm and (e_dsm - s_dsm).days <= max_span_days:
                return s_dsm, e_dsm
        except ValueError:
            pass

    m_full_range = FULL_DATE_RANGE_RE.search(text or "")
    if m_full_range:
        try:
            s_fr = date(int(m_full_range.group(3)), int(m_full_range.group(2)), int(m_full_range.group(1)))
            e_fr = date(int(m_full_range.group(6)), int(m_full_range.group(5)), int(m_full_range.group(4)))
            if e_fr >= s_fr and (e_fr - s_fr).days <= max_span_days:
                return s_fr, e_fr
        except ValueError:
            pass

    m_dash_range = NL_DASH_RANGE_RE.search(text or "")
    if m_dash_range:
        try:
            s_dr = date(int(m_dash_range.group(3)), int(m_dash_range.group(2)), int(m_dash_range.group(1)))
            e_dr = date(int(m_dash_range.group(6)), int(m_dash_range.group(5)), int(m_dash_range.group(4)))
            if e_dr >= s_dr and (e_dr - s_dr).days <= max_span_days:
                return s_dr, e_dr
        except ValueError:
            pass

    full_matches = GERMAN_DATE_RE.findall(text or "")
    parsed_full = []
    for d_tup in full_matches:
        try:
            parsed_full.append(date(int(d_tup[2]), int(d_tup[1]), int(d_tup[0])))
        except ValueError:
            pass

    if len(parsed_full) >= 2:
        start_d = min(parsed_full)
        end_d = max(parsed_full)
        if (end_d - start_d).days <= max_span_days:
            return start_d, end_d
        return start_d, start_d

    m_range = DATE_RANGE_SHORT_RE.search(text or "")
    if m_range:
        try:
            d1, m1 = int(m_range.group(1)), int(m_range.group(2))
            d2, m2 = int(m_range.group(3)), int(m_range.group(4))
            if m_range.group(5):
                y2 = int(m_range.group(5))
                y1 = y2 - 1 if (m1 >= 10 and m2 <= 3) else y2
            else:
                y1, y2 = _infer_cross_year_pair(m1, m2, ref_year, today_cur)
            start_d = date(y1, m1, d1)
            end_d = date(y2, m2, d2)
            if end_d >= start_d and (end_d - start_d).days <= max_span_days:
                return start_d, end_d
        except ValueError:
            pass

    if len(parsed_full) == 1:
        return parsed_full[0], parsed_full[0]

    dash_matches = NL_DASH_DATE_RE.findall(text or "")
    parsed_dash = []
    for d_tup in dash_matches:
        try:
            parsed_dash.append(date(int(d_tup[2]), int(d_tup[1]), int(d_tup[0])))
        except ValueError:
            pass
    if len(parsed_dash) >= 2:
        start_d = min(parsed_dash)
        end_d = max(parsed_dash)
        if (end_d - start_d).days <= max_span_days:
            return start_d, end_d
        return start_d, start_d
    if len(parsed_dash) == 1:
        return parsed_dash[0], parsed_dash[0]

    named_full = GERMAN_NAMED_DATE_RE.findall(text or "")
    if len(named_full) >= 2:
        parsed_nf = []
        for m_tup in named_full:
            mon = GERMAN_MONTHS.get(m_tup[1].lower())
            if mon:
                try:
                    parsed_nf.append(date(int(m_tup[2]), mon, int(m_tup[0])))
                except ValueError:
                    pass
        if len(parsed_nf) >= 2:
            s_nf, e_nf = min(parsed_nf), max(parsed_nf)
            if (e_nf - s_nf).days <= max_span_days:
                return s_nf, e_nf
            return s_nf, s_nf

    named_noyear = GERMAN_NAMED_NO_YEAR_RE.findall(text or "")
    if len(named_noyear) >= 2 and not named_full:
        dm_pairs = []
        for m_tup in named_noyear:
            mon = GERMAN_MONTHS.get(m_tup[1].lower())
            if mon:
                dm_pairs.append((int(m_tup[0]), mon))
        if len(dm_pairs) >= 2:
            if len(dm_pairs) == 2 and dm_pairs[0][1] >= 10 and dm_pairs[1][1] <= 3:
                years = _infer_cross_year_pair(dm_pairs[0][1], dm_pairs[1][1], ref_year, today_cur)
            else:
                years = tuple(_infer_year_for_month(mon, ref_year, today_cur) for _, mon in dm_pairs)
            parsed_ny = []
            for (day_num, mon), yr in zip(dm_pairs, years):
                try:
                    parsed_ny.append(date(yr, mon, day_num))
                except ValueError:
                    pass
            if len(parsed_ny) >= 2:
                s_ny, e_ny = min(parsed_ny), max(parsed_ny)
                if (e_ny - s_ny).days <= max_span_days:
                    return s_ny, e_ny

    d_named = parse_any_german_date(text or "", ref_year=ref_year)
    if d_named:
        return d_named, d_named

    slash_matches = NL_SLASH_DATE_RE.findall(text or "")
    parsed_sl = []
    for d_tup in slash_matches:
        try:
            parsed_sl.append(date(int(d_tup[2]), int(d_tup[1]), int(d_tup[0])))
        except ValueError:
            pass
    if len(parsed_sl) >= 2:
        s_sl, e_sl = min(parsed_sl), max(parsed_sl)
        return (s_sl, e_sl) if (e_sl - s_sl).days <= max_span_days else (s_sl, s_sl)
    if len(parsed_sl) == 1:
        return parsed_sl[0], parsed_sl[0]

    iso_matches = ISO_DATE_RE.findall(text or "")
    parsed_iso = []
    for d_tup in iso_matches:
        try:
            parsed_iso.append(date(int(d_tup[0]), int(d_tup[1]), int(d_tup[2])))
        except ValueError:
            pass
    if len(parsed_iso) >= 2:
        s_is, e_is = min(parsed_iso), max(parsed_iso)
        return (s_is, e_is) if (e_is - s_is).days <= max_span_days else (s_is, s_is)
    if len(parsed_iso) == 1:
        return parsed_iso[0], parsed_iso[0]

    hu_dot_matches = HU_DOT_DATE_RE.findall(text or "")
    parsed_hu = []
    for d_tup in hu_dot_matches:
        try:
            parsed_hu.append(date(int(d_tup[0]), int(d_tup[1]), int(d_tup[2])))
        except ValueError:
            pass
    if len(parsed_hu) >= 2:
        s_hu, e_hu = min(parsed_hu), max(parsed_hu)
        return (s_hu, e_hu) if (e_hu - s_hu).days <= max_span_days else (s_hu, s_hu)
    if len(parsed_hu) == 1:
        return parsed_hu[0], parsed_hu[0]

    m_sd = NL_SHORT_DASH_DATE_RE.search(text or "")
    if m_sd:
        try:
            d_num, m_num = int(m_sd.group(1)), int(m_sd.group(2))
            if 1 <= d_num <= 31 and 1 <= m_num <= 12:
                yr = _infer_year_for_month(m_num, ref_year, today_cur)
                return date(yr, m_num, d_num), date(yr, m_num, d_num)
        except ValueError:
            pass

    return None, None


def parse_any_german_date(text: str, ref_year: int | None = None):
    ref_year, today_cur = _resolve_ref_year(ref_year)
    text = re.sub(r"\b1er\b", "1", text or "", flags=re.I)
    d = parse_german_date(text)
    if d:
        return d
    m = GERMAN_NAMED_DATE_RE.search(text)
    if m:
        month = GERMAN_MONTHS.get(m.group(2).lower())
        if month:
            try:
                return date(int(m.group(3)), month, int(m.group(1)))
            except ValueError:
                return None
    m2 = GERMAN_NAMED_NO_YEAR_RE.search(text)
    if m2:
        month = GERMAN_MONTHS.get(m2.group(2).lower())
        day_num = int(m2.group(1))
        if month:
            yr = _infer_year_for_month(month, ref_year, today_cur)
            try:
                return date(yr, month, day_num)
            except ValueError:
                return None
    return None


def parse_time(text: str, default_time: str = "") -> str:
    """Возвращает интервал "HH:MM – HH:MM", "HH:MM+" (только начало) или "" (время неизвестно).
    default_time оставлен для совместимости и намеренно игнорируется: придуманное время
    выглядит в карточке как факт, поэтому клиент показывает «время уточняйте»."""
    for m in TIME_RE.finditer(text or ""):
        t1 = m.group(1).replace(".", ":")
        t2 = m.group(2).replace(".", ":")
        try:
            h1, m1 = map(int, t1.split(":"))
            h2, m2 = map(int, t2.split(":"))
            if 5 <= h1 <= 23 and 0 <= m1 <= 59 and 6 <= h2 <= 23 and 0 <= m2 <= 59 and (h2 > h1 or (h2 == h1 and m2 > m1)):
                return f"{h1:02d}:{m1:02d} – {h2:02d}:{m2:02d}"
        except ValueError:
            pass
    m_uhr = TIME_UHR_RE.search(text or "")
    if m_uhr:
        h1, min1 = int(m_uhr.group(1)), m_uhr.group(2) or "00"
        h2, min2 = int(m_uhr.group(3)), m_uhr.group(4) or "00"
        if 5 <= h1 <= 23 and 6 <= h2 <= 23 and (h2 > h1 or (h2 == h1 and int(min2) > int(min1))):
            return f"{h1:02d}:{min1} – {h2:02d}:{min2}"
    for pat_t in (TIME_SHORT_UHR_RE, BEGINN_ENDE_TIME_RE):
        m_t = pat_t.search(text or "")
        if m_t:
            h1, min1 = int(m_t.group(1)), m_t.group(2) or "00"
            h2, min2 = int(m_t.group(3)), m_t.group(4) or "00"
            if 5 <= h1 <= 23 and 6 <= h2 <= 23 and (h2 > h1 or (h2 == h1 and int(min2) > int(min1))):
                return f"{h1:02d}:{min1} – {h2:02d}:{min2}"
    m_single = SINGLE_TIME_UHR_RE.search(text or "")
    if m_single:
        if m_single.group(1):
            h1, m1 = int(m_single.group(1)), int(m_single.group(2))
            if 5 <= h1 <= 23 and 0 <= m1 <= 59:
                return f"{h1:02d}:{m1:02d}+"
        if m_single.group(3):
            h1 = int(m_single.group(3))
            if 5 <= h1 <= 23:
                return f"{h1:02d}:00+"
    for ln in (text or "").splitlines():
        m_bare = BARE_TIME_LINE_RE.match(ln)
        if m_bare:
            h1, min1 = int(m_bare.group(1)), m_bare.group(2)
            if 5 <= h1 <= 23 and 0 <= int(min1) <= 59:
                if m_bare.group(3):
                    h2, min2 = int(m_bare.group(3)), m_bare.group(4)
                    if 6 <= h2 <= 23 and (h2 > h1 or (h2 == h1 and int(min2) > int(min1))):
                        return f"{h1:02d}:{min1} – {h2:02d}:{min2}"
                return f"{h1:02d}:{min1}+"
    return ""


def ru_city_to_de(ru_name: str) -> str:
    clean = re.sub(r"\s+", " ", (ru_name or "").strip(" ·•:-"))
    low = clean.lower()
    if low in RU_TO_DE_CITY:
        return RU_TO_DE_CITY[low]
    return clean


def make_event_id(city: str, ev_date: str, title: str, country: str = "DE") -> str:
    clean_t = re.sub(r"\W+", "", title.lower())[:30]
    raw = f"{country.upper()}|{city.lower().strip()}|{ev_date}|{clean_t}"
    return "ev-" + hashlib.md5(raw.encode("utf-8")).hexdigest()[:12]



NL_BOILERPLATE_TAIL_RE = re.compile(
    r"\s*(?:\(Gemeente\b|\bLigt\s+aan\b|\bGelegen\s+aan\b|\bBurgermeester\b|\bBurgemeester\b|\bMeer\s+informatie\b).*$",
    re.I,
)

NL_JUNK_TITLE_RE = re.compile(
    r"^(?:waar\??|opmerking|datum\s+en\s+locatie|aankomende\s+markten|"
    r"tickets?|lees\s+verder|toon\s+info|bekijk\s+evenement|favorite_border|uitgelicht|"
    r"mehr\s+erfahren|privacy\s+en\s+cookies|bereikbaarheidspagina|"
    r"vanaf|van\s+(?:zaterdag|zondag|vrijdag|maandag|dinsdag|woensdag|donderdag)\b.*|"
    r"op\s+(?:zaterdag|zondag|vrijdag|maandag|dinsdag|woensdag|donderdag)\b.*|"
    r"alle\s+evenementen\b.*|evenement\s+in\s+.*|tentoonstelling\b.*|de\s+\d+\s+leukste\b.*|overzicht\s+van\s+uitjes\b.*|"
    r"festivals\s+in\s+(?:januari|februari|maart|april|mei|juni|juli|augustus|september|oktober|november|december)\b.*|"
    r"verrassend\s+er\s+op\s+uit\b.*|"
    r"(?:kerstmarkten|markten|rommelmarkten|vlooienmarkten)(?:\s*(?:en|&)\s*(?:kerstfairs|fairs))?\s+in\s+"
    r"(?:utrecht|groningen|flevoland|noord-holland|zuid-holland|gelderland|overijssel|limburg|noord-brabant|drenthe|friesland|zeeland|nederland)\b.*|"
    r"lijkt\s+deze\s+rommelmarkt\b.*|naast\s+de\s+bekende\b.*|"
    r"meer\s+rommelmarkten\b.*|meld\s+je\s+rommelmarkt\b.*|"
    r"rommelmarkten|vlooienmarkten|kerstmarkten|"
    r"parkeer\w*\b.*|park\s*&\s*train|alleen\s+maandag\b.*|"
    r"arriva\s+tickets\b.*|bereikbaarheid\b.*|boek\s+je\s+verblijf\b.*|"
    r"cultuur[\u00ad\-]?programma|kribkes[\u00ad\-]?wandelingen|"
    r"een\s+magische\s+kerst\b.*|"
    r"het\s+cultureel\s+programma\b.*|je\s+reist\s+in\b.*|"
    r"tickets\s+zijn\s+boekbaar\b.*|grotbiken\b.*|ongelofelijk\s+zand|"
    r"route\s+d['’]amuse|winterglow|ijskunstenaars|ijsbanen\s+en\s+schaatsbanen|"
    r"(?:\d+\s+)?persoon\s+kijkt\b.*|\d+\s+personen\s+kijken\b.*|"
    r"op\s+een\s+rij|plaats\s+dan\s+hier\b.*|gratis\s+uitjes\b.*|zin\s+om\s+een\s+markt\b.*|"
    r"kerststallenroutes\b.*|heel\s+veel\s+aanbod\b.*|mode\s+bewonderen\b.*|markeer\s+zondag\b.*|"
    r"borgen\s+in\s+groningen\b.*|vreeswijk\s*-\s*nieuwegein|\(?achter\s+hotel\b.*|"
    r"modelspoorclub\s+de|.*\bhoudt\s+op\s+\d+.*|"
    r"bekijk\s+de\b.*|gratis\s+parkeren|de\s+oude|ontdek\s+de\s+mooiste\b.*|zeker\s+een\s+bezoekje\s+waard|"
    r"(?:drenthe|overijssel|gelderland|limburg|utrecht|groningen|friesland|flevoland|zeeland|noord-holland|zuid-holland|noord-brabant)|"
    r"[a-z0-9\-]+\.(?:nl|de|com|eu))$",
    re.I,
)

NL_SENTENCE_TITLE_RE = re.compile(
    r"^(?:in\s+het\s+|in\s+de\s+aanloop\s+|op\s+de\s+|beleef\s+de\s+|maar\s+liefst\s+|van\s+catwalk\s+|"
    r"de\s+kerstmarkten\s+in\s+|de\s+nostalgische\s+.*brengt\s+|kom\s+gezellig\s+|"
    r"ontdek\s+|geniet\s+van\s+|rondom\s+de\s+|drie\s+hallen\s+gevuld\s+)",
    re.I,
)

NL_NON_TITLE_CANDIDATE_RE = re.compile(
    r"^(?:kraam\s*€.*|€\s*\d.*|org\.?\s*buro\b.*|don\s+events|.*\b\d{4}\s?[A-Z]{2}\b.*)$",
    re.I,
)


def is_bad_nl_title(title: str) -> bool:
    t = (title or "").replace("\u00ad", "")
    t = re.sub(r"^[\W_]+|[\W_]+$", "", re.sub(r"\s+", " ", t)).strip()
    if len(t) < 4:
        return True
    if HARD_DROP_TITLE_RE.fullmatch(t) or NL_JUNK_TITLE_RE.fullmatch(t) or BAD_TITLE_RE.fullmatch(t):
        return True
    if re.fullmatch(r"\(?\d{1,2}e\s+[eé]dition\)?", t, re.I):
        return True
    if NL_SENTENCE_TITLE_RE.search(t):
        return True
    if t.lower() in NL_CITY_COORDS:
        return True
    if re.match(r"^(?:van\s+|bekijk\s+\d+)", t, re.I):
        return True
    if "?" in t or (len(t) > 72 and (". " in t or "!" in t or " vindt " in t.lower() or re.search(r"\b(?:is\s+één|is\s+een|zijn\s+er|vindt\s+plaats|m²|m2|gevuld\s+met|kramen\s+vol|verandert\s+de|paradijs\s+voor)\b", t, re.I))):
        return True
    if re.search(
        r"\b(?:parkeerticket|parkeer\s+je\s+auto|arriva|boek\s+je\s+verblijf|"
        r"meld\s+je\s+rommelmarkt|meer\s+rommelmarkten|privacy\s+en\s+cookies|"
        r"lijkt\s+deze\s+rommelmarkt|alle\s+evenementen|overzicht\s+van\s+uitjes|"
        r"leukste\s+(?:musea|attracties|theaters))\b",
        t,
        re.I,
    ):
        return True
    return False


def clean_nl_city(raw_city: str) -> str:
    c = re.sub(r"\s*\([^)]*\)", "", raw_city or "").strip(" ,.-|/:;")
    c = re.split(r"\b(?:Locatie|Binnen|Buiten|Meer|Nederland|Rommelmarkt|Vlooienmarkt)\b", c, flags=re.I)[0].strip(" ,.-|/:;")
    known = find_known_nl_city_in_text(c)
    res = known or c[:35]
    low = res.lower()
    if low in NL_CANONICAL_CITY_CASE:
        return NL_CANONICAL_CITY_CASE[low]
    if res.isupper() or res.islower():
        res = " ".join(w.capitalize() if w not in ("aan", "den", "de", "op", "in", "en", "van", "het") else w for w in res.lower().split())
        if res:
            res = res[0].upper() + res[1:]
    return res


def clean_nl_title(raw_title: str, city: str) -> str:
    """Очищает заголовок нидерландской карточки от мягких переносов, приклеенных дат, описаний местности и служебных хвостов."""
    t = html.unescape(raw_title or "").replace("\u00ad", "")
    t = re.sub(r"\s+", " ", t).strip(" *|/:;-·")
    if re.fullmatch(r"meer\s+(?:informatie|info)|bekijk(?:\s+(?:meer|evenement))?|toon\s+info|details|info", t, flags=re.I):
        return ""
    t = NL_BOILERPLATE_TAIL_RE.sub("", t).strip(" ,.-|")
    t = re.sub(r"^(?:maandag|dinsdag|woensdag|donderdag|vrijdag|zaterdag|zondag)\s+(?=\d{1,2}\b)", "", t, flags=re.I).strip(" ,.-|")
    t = NL_CROSS_MONTH_RANGE_RE.split(t)[0].strip(" ,.-|")
    t = NL_SAME_MONTH_RANGE_RE.split(t)[0].strip(" ,.-|")
    t = GERMAN_NAMED_DATE_RE.split(t)[0].strip(" ,.-|")
    t = GERMAN_NAMED_NO_YEAR_RE.split(t)[0].strip(" ,.-|")
    t = NL_DASH_DATE_RE.split(t)[0].strip(" ,.-|")
    t = GERMAN_DATE_RE.split(t)[0].strip(" ,.-|")
    t = re.sub(r",?\s*Nederland\b.*$", "", t, flags=re.I).strip(" ,.-|")
    t = re.sub(r"\s+(?:vanaf|t/m|op\s+(?:zaterdag|zondag|vrijdag|maandag|dinsdag|woensdag|donderdag))$", "", t, flags=re.I).strip(" ,.-|")
    t = re.sub(r"\s+Nieuw$", "", t).strip(" ,.-|")
    t = re.sub(r"^Uitgelicht\s+", "", t, flags=re.I).strip(" ,.-|")
    if city:
        esc_c = re.escape(city)
        t = re.sub(rf"\b({esc_c})\s+\1\b", r"\1", t, flags=re.I)
        if re.search(r"\b(?:in|van|bij|op|te|naar|voor|aan|met|oud)$", t, re.I) and not re.search(rf"\b{esc_c}\b", t, re.I):
            t = f"{t} {city}"
        elif t.lower() in ("kerstmarkt", "weihnachtsmarkt", "rommelmarkt", "vlooienmarkt", "snuffelmarkt", "winterliches", "winterwochen", "magisch"):
            t = f"{t} {city}"
    if re.fullmatch(r"Tolkamer\s*\(Lobith\)", t, flags=re.I):
        return "Rommelmarkt Tolkamer (Lobith)"
    t = re.sub(r"^(?:MARCH[EÉ]\s+DE\s+NO[EË]L|SALON,\s*MARCHE|CONCERT\s+DE\s+NO[EË]L|BOURSE/FOIRE\s+AUX\s+LIVRES|ANIMATION,\s*FETE,\.?\.?|SPORT/\s*MARCHE,\s*RANDONNEE)\s+", "", t).strip(" ,.-|")
    t = re.sub(r"\s+\d+\s+exposants?\b.*$", "", t, flags=re.I).strip(" ,.-|")
    t = re.sub(r"\s+(?:Gratuit\s+)?Aujourd['’]hui\b.*$", "", t, flags=re.I).strip(" ,.-|")
    t = re.sub(r"\s+Du\s+(?:lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche)\b.*$", "", t, flags=re.I).strip(" ,.-|")
    t = re.sub(r"\s+Tous\s+les\s+(?:lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche).*$", "", t, flags=re.I).strip(" ,.-|")
    t = re.sub(r"\s+(?:Gratuit|Enfants(?:\s+\d+\+)?)(?:\s+(?:Samedi|Dimanche|Vendredi|Jeudi|Mercredi|Mardi|Lundi))?$", "", t, flags=re.I).strip(" ,.-|")
    t = re.sub(r"\s+Du$", "", t).strip(" ,.-|")
    return t[:110]



_LINK_SKIP_RE = re.compile(r"^(?:mailto:|tel:|javascript:|#)|impressum|datenschutz|kontakt|login|privacyverklaring|cdn-cgi/l/email-protection|twitter\.com/share|facebook\.com|instagram\.com|google\.[a-z]+/maps|goo\.gl|\.pdf$", re.I)


def event_link(block, base_url: str) -> str:
    """Ссылка на страницу события внутри блока (или сам блок, если это <a>). Берём только однозначную ссылку:
    если в блоке несколько разных адресов — предпочитаем один адрес с того же сайта, иначе возвращаем ""
    (лучше вообще без ссылки, чем со ссылкой на чужое событие)."""
    base_clean = (base_url or "").split("#")[0].rstrip("/")
    base_host = urlparse(base_url).netloc.replace("www.", "")
    anchors = ([block] if getattr(block, "name", None) == "a" and block.get("href") else []) + list(block.find_all("a", href=True))
    found = []
    for a in anchors:
        raw = (a.get("href") or "").strip()
        if not raw or _LINK_SKIP_RE.search(raw):
            continue
        full = urljoin(base_url, raw).split("#")[0]
        if not full.startswith("http"):
            continue
        if full.rstrip("/") == base_clean:
            continue
        if full not in found:
            found.append(full)
    if len(found) == 1:
        return found[0]
    same = [u for u in found if urlparse(u).netloc.replace("www.", "") == base_host]
    return same[0] if len(same) == 1 else ""


def jsonld_event_url(node: dict, base_url: str) -> str:
    raw = node.get("url")
    if isinstance(raw, str) and raw.strip():
        full = urljoin(base_url, raw.strip()).split("#")[0]
        if full.startswith("http") and not _LINK_SKIP_RE.search(full):
            return full
    return (base_url or "").split("#")[0]



def _extract_jsonld_event_nodes(data) -> list[dict]:
    """Извлекает узлы Event из JSON-LD (включая @graph и ItemList -> itemListElement)."""
    out = []
    if isinstance(data, list):
        for x in data:
            out.extend(_extract_jsonld_event_nodes(x))
    elif isinstance(data, dict):
        if "@graph" in data and isinstance(data["@graph"], list):
            out.extend(_extract_jsonld_event_nodes(data["@graph"]))
        ev_type = str(data.get("@type", ""))
        if "Event" in ev_type:
            out.append(data)
        if "ItemList" in ev_type and isinstance(data.get("itemListElement"), list):
            for el in data["itemListElement"]:
                if isinstance(el, dict):
                    item = el.get("item") if isinstance(el.get("item"), dict) else el
                    out.extend(_extract_jsonld_event_nodes(item))
    return out


def _is_relevant_municipal_title(raw_title: str) -> bool:
    t = (raw_title or "").strip()
    if len(t) < 4 or BAD_TITLE_RE.fullmatch(t) or BAD_MUNICIPAL_TITLE_RE.fullmatch(t):
        return False
    low = t.lower()
    return bool(EXPLICIT_MARKET_TITLE_RE.search(t) or any(w in low for w in MUNICIPAL_RELEVANT_WORDS))



def _ical_unescape(val: str) -> str:
    return (
        (val or "")
        .replace("\\n", " ")
        .replace("\\N", " ")
        .replace("\\,", ",")
        .replace("\\;", ";")
        .replace("\\\\", "\\")
        .strip()
    )


def _parse_ical_dt(raw_val: str) -> tuple[date | None, str]:
    val = (raw_val or "").strip()
    m_dt = re.match(r"^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})", val)
    if m_dt:
        try:
            d = date(int(m_dt.group(1)), int(m_dt.group(2)), int(m_dt.group(3)))
            return d, f"{int(m_dt.group(4)):02d}:{int(m_dt.group(5)):02d}"
        except ValueError:
            return None, ""
    m_d = re.match(r"^(\d{4})(\d{2})(\d{2})$", val)
    if m_d:
        try:
            return date(int(m_d.group(1)), int(m_d.group(2)), int(m_d.group(3))), ""
        except ValueError:
            return None, ""
    return None, ""


def parse_ical_events(ics_text: str, city: str, plz: str, source_domain: str, page_url: str = "", country: str = "DE") -> list[dict]:
    """Парсит стандартный календарь iCal (.ics) с городских и региональных сайтов."""
    if not ics_text or "BEGIN:VEVENT" not in ics_text:
        return []
    unfolded = re.sub(r"\r?\n[ \t]", "", ics_text)
    results = []
    seen_local = set()

    for block in unfolded.split("BEGIN:VEVENT")[1:]:
        body = block.split("END:VEVENT", 1)[0]
        props = {}
        for ln in body.splitlines():
            if ":" not in ln:
                continue
            k_part, v_part = ln.split(":", 1)
            k_name = k_part.split(";", 1)[0].strip().upper()
            if k_name not in props:
                props[k_name] = v_part.strip()

        raw_title = _ical_unescape(props.get("SUMMARY", ""))
        desc = _ical_unescape(props.get("DESCRIPTION", ""))
        loc = _ical_unescape(props.get("LOCATION", ""))
        ev_url = _ical_unescape(props.get("URL", ""))
        combined = f"{raw_title} {desc} {loc}"

        if not raw_title or not _is_relevant_municipal_title(raw_title) or is_spam(combined, title=raw_title):
            continue

        start_d, t_start = _parse_ical_dt(props.get("DTSTART", ""))
        end_d, t_end = _parse_ical_dt(props.get("DTEND", ""))
        if not start_d:
            continue
        if end_d and not t_start and not t_end and end_d > start_d:
            end_d = end_d - timedelta(days=1)
        if not end_d or end_d < start_d:
            end_d = start_d

        time_str = ""
        if t_start and t_end and t_end > t_start:
            time_str = f"{t_start} – {t_end}"
        elif t_start:
            time_str = f"{t_start}+"
        else:
            time_str = parse_time(desc)

        cat = classify_category(combined, "fair", title=raw_title)
        title = sanitize_title(raw_title, city, default_prefix="Stadtfest")
        street_hint = extract_clean_street(f"{loc} {desc}", city=city)
        venue = build_clean_venue(f"{loc} {desc}", plz, city, street_hint, title=title)

        local_key = (start_d.isoformat(), re.sub(r"\W+", "", title.lower())[:28])
        if local_key in seen_local:
            continue
        seen_local.add(local_key)

        results.append({
            "title": title,
            "city": city,
            "country": country,
            "plz": plz,
            "venue": venue,
            "date": start_d,
            "end_date": end_d,
            "time": time_str,
            "indoor": detect_indoor(combined),
            "category": cat,
            "description": "",
            "source": source_domain,
            "url": ev_url if ev_url.startswith("http") else (page_url or f"https://{source_domain}/"),
            "raw_text": combined[:400],
        })

    return results



_OSM_DOW_MAP = {"mo": 0, "tu": 1, "we": 2, "th": 3, "fr": 4, "sa": 5, "su": 6}


def parse_osm_opening_hours(oh: str, collapse_daily: bool = False) -> list[tuple[int, str]]:
    """Разбирает стандартное расписание OSM opening_hours (напр. 'Tu,Fr 07:00-13:00; Sa 08:00-14:00')
    в список кортежей (weekday_0mon, 'HH:MM – HH:MM').
    При collapse_daily=True (для CZ/SK, где городские рынки работают 5–6 дней в неделю)
    сворачивает длинное расписание до главного рыночного дня (суббота, иначе пятница/первый день)."""
    if not oh:
        return []
    oh_clean = oh.strip()
    if oh_clean.lower() in ("24/7", "unknown", "closed", "off"):
        return []
    out: dict[int, str] = {}
    raw_rules = re.split(r";|(?<=\d:\d\d)\s*,\s*(?=(?:Mo|Tu|We|Th|Fr|Sa|Su)\b)", oh_clean, flags=re.I)
    for rule in raw_rules:
        rule = re.sub(r'"[^"]*"', "", rule).strip()
        rule = re.sub(
            r"^(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)(?:\s*-\s*(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec))?\s+",
            "",
            rule,
            flags=re.I,
        ).strip()
        if not rule or re.search(r"\b(?:off|closed|ph\s+off)\b", rule, re.I):
            continue
        m_rule = re.match(
            r"^((?:Mo|Tu|We|Th|Fr|Sa|Su)(?:\s*[-,]\s*(?:Mo|Tu|We|Th|Fr|Sa|Su))*)(?:\s*:\s*|\s+)(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})",
            rule,
            re.I,
        )
        if m_rule:
            days_part, t1, t2 = m_rule.group(1), m_rule.group(2), m_rule.group(3)
            try:
                h1, m1 = map(int, t1.split(":"))
                h2, m2 = map(int, t2.split(":"))
                if not (4 <= h1 <= 22 and 6 <= h2 <= 23 and (h2 > h1 or (h2 == h1 and m2 > m1))):
                    continue
                time_fmt = f"{h1:02d}:{m1:02d} – {h2:02d}:{m2:02d}"
            except ValueError:
                continue
        else:
            m_open = re.match(
                r"^((?:Mo|Tu|We|Th|Fr|Sa|Su)(?:\s*[-,]\s*(?:Mo|Tu|We|Th|Fr|Sa|Su))*)(?:\s+(\d{1,2}:\d{2})\+?)?$",
                rule,
                re.I,
            )
            if not m_open:
                continue
            days_part = m_open.group(1)
            t_start_only = m_open.group(2)
            time_fmt = ""
            if t_start_only:
                try:
                    h1, m1 = map(int, t_start_only.split(":"))
                    if 4 <= h1 <= 22 and 0 <= m1 <= 59:
                        time_fmt = f"{h1:02d}:{m1:02d}+"
                except ValueError:
                    pass

        for chunk in days_part.split(","):
            chunk = chunk.strip().lower()
            if "-" in chunk:
                p = [x.strip() for x in chunk.split("-", 1)]
                if p[0] in _OSM_DOW_MAP and p[1] in _OSM_DOW_MAP:
                    d1, d2 = _OSM_DOW_MAP[p[0]], _OSM_DOW_MAP[p[1]]
                    if d1 <= d2:
                        for dw in range(d1, d2 + 1):
                            out[dw] = time_fmt
            elif chunk in _OSM_DOW_MAP:
                out[_OSM_DOW_MAP[chunk]] = time_fmt

    if not out:
        if collapse_daily:
            m_bare_oh = re.match(r"^(?:(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)(?:-(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec))?\s+)?(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})$", oh_clean, re.I)
            if m_bare_oh:
                try:
                    h1, m1 = map(int, m_bare_oh.group(1).split(":"))
                    h2, m2 = map(int, m_bare_oh.group(2).split(":"))
                    if 4 <= h1 <= 22 and 6 <= h2 <= 23 and (h2 > h1 or (h2 == h1 and m2 > m1)):
                        return [(5, f"{h1:02d}:{m1:02d} – {h2:02d}:{m2:02d}")]
                except ValueError:
                    pass
        return []
    if len(out) > 4:
        if not collapse_daily:
            return []
        for pref_dw in (5, 4, 3, 2, 1, 0, 6):
            if pref_dw in out:
                return [(pref_dw, out[pref_dw])]
        return []
    return sorted(out.items())


_IT_OSM_LOWER = {
    "di", "del", "della", "dello", "dei", "degli", "delle",
    "da", "in", "sul", "sulla", "a", "al", "con", "e",
}


def _format_it_osm_city_name(name: str) -> str:
    if not name:
        return ""

    def _cap(p: str, is_first: bool) -> str:
        low = p.lower()
        if "'" in p or "’" in p:
            sep = "’" if "’" in p else "'"
            a, b = p.split(sep, 1)
            return (a.capitalize() if is_first else a.lower()) + "'" + (_cap(b, True) if b else "")
        if not is_first and low in _IT_OSM_LOWER:
            return low
        return low[0].upper() + low[1:] if low else low

    out = []
    for idx, w in enumerate(re.sub(r"\s+", " ", name.strip()).split()):
        if "-" in w:
            out.append("-".join(_cap(p, idx == 0 and j == 0) for j, p in enumerate(w.split("-"))))
        else:
            out.append(_cap(w, idx == 0))
    return " ".join(out)


def _nearest_city_for_coords(lat: float, lng: float, country: str) -> str:
    coord_dict = COUNTRY_CONFIG.get(country, COUNTRY_CONFIG["DE"])["city_coords"]
    best_name = ""
    # Страна уже проверена по полигону/границам (_detect_osm_country + cc_bounds),
    # поэтому не отбрасываем безымянные OSM-рынки в сельской местности или на севере из-за жёсткого лимита км.
    best_dist = float("inf")
    for cname, (clat, clng) in coord_dict.items():
        d = haversine_km(lat, lng, clat, clng)
        if d < best_dist:
            best_dist = d
            best_name = cname
    if not best_name:
        return ""
    if country == "NL":
        return NL_CANONICAL_CITY_CASE.get(best_name, best_name.title())
    if country in ("DE", "AT", "CH", "FR"):
        canon_map = COUNTRY_CONFIG.get(country, {}).get("canonical_cities") or {}
        return canon_map.get(best_name, _format_de_city_name(best_name))
    if country == "IT":
        canon_map = COUNTRY_CONFIG.get(country, {}).get("canonical_cities") or {}
        return canon_map.get(best_name, _format_it_osm_city_name(best_name))
    canon_map = COUNTRY_CONFIG.get(country, {}).get("canonical_cities") or {}
    return canon_map.get(best_name, best_name.title())


OSM_REGIONS: list[tuple[str, str, str]] = [
    ("DE_NRW", "DE", "50.30,5.86,52.53,9.46"),
    ("DE_BERLIN", "DE", "51.90,12.40,53.15,14.55"),
    ("DE_HAMBURG", "DE", "53.20,9.40,53.95,10.80"),
    ("DE_MUNICH", "DE", "47.75,10.85,48.55,12.25"),
    ("DE_RHINEMAIN", "DE", "49.70,7.80,50.45,9.15"),
    ("NL", "NL", "50.75,3.35,53.55,7.22"),
    ("BE", "BE", "49.49,2.54,51.51,6.41"),
    ("LU", "LU", "49.44,5.73,50.19,6.53"),
]


def fetch_overpass_weekly_markets(
    today: date,
    days_ahead: int = 28,
    target_countries: set[str] | None = None,
) -> tuple[list[dict], dict]:
    """Собирает регулярные еженедельные рынки (amenity=marketplace + opening_hours) из OpenStreetMap Overpass API
    через POST, с таймаутом 45 сек, ретраями и недельным кэшированием в osm_markets_cache.json."""
    stat = {"ok_urls": 0, "total_urls": 0, "raw_found": 0}
    regions = [
        (rk, cc, bbox) for rk, cc, bbox in OSM_REGIONS
        if target_countries is None or cc in target_countries
    ]
    if not regions:
        return [], stat
    endpoints = (
        ("https://maps.mail.ru/osm/tools/overpass/api/interpreter", 3),
        ("https://overpass-api.de/api/interpreter", 2),
        ("https://overpass.private.coffee/api/interpreter", 1),
    )

    prev_regions: dict[str, list] = {}
    prev_region_dates: dict[str, str] = {}
    prev_global_date = ""
    if os.path.exists(OSM_MARKETS_CACHE_FILE):
        try:
            with open(OSM_MARKETS_CACHE_FILE, "r", encoding="utf-8") as f:
                c_data = json.load(f)
            if c_data.get("schema") == 3 and isinstance(c_data.get("regions"), dict):
                prev_global_date = str(c_data.get("fetched_date", ""))[:10]
                prev_regions = c_data.get("regions") or {}
                raw_rd = c_data.get("region_dates")
                if isinstance(raw_rd, dict):
                    prev_region_dates = {str(k): str(v)[:10] for k, v in raw_rd.items() if v}
        except Exception:
            prev_regions = {}
            prev_region_dates = {}

    def _is_region_fresh(rk: str) -> bool:
        if rk not in prev_regions:
            return False
        els = prev_regions.get(rk)
        is_tiny_island = any(tag in rk for tag in ("AZORES", "MADEIRA"))
        if not els and not is_tiny_island:
            return False
        d_str = prev_region_dates.get(rk) or prev_global_date
        if not d_str:
            return False
        try:
            return (today - date.fromisoformat(d_str)).days < 7
        except ValueError:
            return False

    regions_data: dict[str, list] = {}
    merged_regions: dict[str, list] = {
        k: v for k, v in prev_regions.items()
        if v or (isinstance(v, list) and any(tag in k for tag in ("AZORES", "MADEIRA")))
    }
    merged_dates: dict[str, str] = {
        k: (prev_region_dates.get(k) or prev_global_date)
        for k in merged_regions
        if (prev_region_dates.get(k) or prev_global_date)
    }

    cached_ok_rks: list[str] = []
    to_fetch: list[tuple[str, str, str]] = []
    for rk, cc, bbox in regions:
        stat["total_urls"] += 1
        if _is_region_fresh(rk):
            regions_data[rk] = prev_regions[rk]
            stat["ok_urls"] += 1
            cached_ok_rks.append(rk)
        else:
            to_fetch.append((rk, cc, bbox))

    if cached_ok_rks and not to_fetch:
        print(f"[ok]   osm_overpass: использован свежий кэш для всех {len(cached_ok_rks)} регионов")
    elif cached_ok_rks and to_fetch:
        missing_str = ", ".join(rk for rk, _, _ in to_fetch)
        print(f"[ok]   osm_overpass: из кэша взято {len(cached_ok_rks)}/{len(regions)} регионов, догружаем: {missing_str}")

    cache_dirty = False
    for rk, cc, bbox in to_fetch:
        if rk.endswith("_V2"):
            query = (
                f"[out:json][timeout:45];"
                f'(node["amenity"="marketplace"]["name"]({bbox});'
                f'way["amenity"="marketplace"]["name"]({bbox});'
                f'node["amenity"="flea_market"]({bbox});'
                f'way["amenity"="flea_market"]({bbox}););'
                f"out center tags;"
            )
        else:
            query = (
                f"[out:json][timeout:45];"
                f'(node["amenity"="marketplace"]["opening_hours"]({bbox});'
                f'way["amenity"="marketplace"]["opening_hours"]({bbox}););'
                f"out center tags;"
            )
        is_tiny_island = any(tag in rk for tag in ("AZORES", "MADEIRA"))
        fetched_ok = False
        for ep, max_att in endpoints:
            for attempt in range(max_att):
                try:
                    resp = http_post(
                        ep,
                        data={"data": query},
                        headers={
                            "User-Agent": "MarktRadar-Bot/1.9 (berloga-lab)",
                            "Accept": "application/json",
                        },
                        timeout=48,
                    )
                    if resp.status_code == 200:
                        js = resp.json()
                        els = js.get("elements", []) if isinstance(js, dict) else []
                        valid_empty = is_tiny_island and isinstance(js, dict) and "elements" in js and bool(js.get("version"))
                        if els or valid_empty:
                            regions_data[rk] = els
                            merged_regions[rk] = els
                            merged_dates[rk] = today.isoformat()
                            stat["ok_urls"] += 1
                            fetched_ok = True
                            cache_dirty = True
                            print(f"[ok]   osm_overpass ({rk} @ {urlparse(ep).netloc}) -> получено {len(els)} рынков")
                            break
                        print(f"[skip] osm_overpass ({rk} @ {urlparse(ep).netloc}) -> пустой список (0 рынков)")
                        break
                    if resp.status_code in (429, 502, 503, 504) and attempt + 1 < max_att:
                        print(f"[retry] osm_overpass ({rk} @ {urlparse(ep).netloc}) -> HTTP {resp.status_code}")
                        time.sleep(4.0)
                        continue
                    print(f"[skip] osm_overpass ({rk} @ {urlparse(ep).netloc}) -> HTTP {resp.status_code}")
                    break
                except Exception as exc:
                    if attempt + 1 < max_att:
                        print(f"[retry] osm_overpass ({rk} @ {urlparse(ep).netloc}) -> {exc}")
                        time.sleep(4.0)
                        continue
                    print(f"[err]  osm_overpass ({rk} @ {urlparse(ep).netloc}) -> {exc}")
            if fetched_ok:
                break
            time.sleep(0.8)
        if not fetched_ok:
            if prev_regions.get(rk):
                regions_data[rk] = prev_regions[rk]
                print(f"[keep] osm_overpass ({rk}) -> сохранён прошлый кэш ({len(prev_regions[rk])} рынков), повторим на следующем запуске")
            else:
                regions_data[rk] = []
        time.sleep(1.2)

    if cache_dirty and merged_regions:
        try:
            with open(OSM_MARKETS_CACHE_FILE, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "schema": 3,
                        "fetched_date": today.isoformat(),
                        "region_dates": merged_dates,
                        "regions": merged_regions,
                    },
                    f,
                    ensure_ascii=False,
                )
        except Exception as exc:
            print(f"[warn] Не удалось сохранить {OSM_MARKETS_CACHE_FILE}: {exc}")

    results = []
    seen_osm = set()
    default_titles = {cc: cfg["default_osm_title"] for cc, cfg in COUNTRY_CONFIG.items()}

    for region_key, elements in regions_data.items():
        region_cc = region_key.split("_", 1)[0]
        for el in elements or []:
            tags = el.get("tags") or {}
            lat = el.get("lat") or (el.get("center") or {}).get("lat")
            lng = el.get("lon") or (el.get("center") or {}).get("lon")
            if lat is None or lng is None:
                continue
            lat, lng = float(lat), float(lng)

            cc = _detect_osm_country(lat, lng, tags, region_cc)
            if cc not in COUNTRY_CONFIG:
                continue
            cc_bounds = COUNTRY_CONFIG[cc]["bounds"]
            if not (cc_bounds[0] <= lat <= cc_bounds[1] and cc_bounds[2] <= lng <= cc_bounds[3]):
                continue

            raw_oh = tags.get("opening_hours", "")
            schedule_strict = parse_osm_opening_hours(raw_oh, collapse_daily=False)
            is_collapsed_daily = False
            if schedule_strict:
                schedule = schedule_strict
            elif cc in ("CZ", "SK", "PL", "ES", "PT", "IT", "SI", "HR", "HU", "RS", "BA", "ME", "RO", "BG", "MD", "GR", "AL", "MK", "MT", "CY", "GB", "IE", "DK", "SE", "NO", "FI", "IS", "LT", "LV", "EE", "UA"):
                schedule = parse_osm_opening_hours(raw_oh, collapse_daily=True)
                is_collapsed_daily = bool(schedule)
                if not schedule and cc in ("RO", "BG", "MD", "GR", "AL", "MK", "MT", "CY", "IE", "GB", "DK", "SE", "NO", "FI", "IS", "LT", "LV", "EE", "UA"):
                    raw_n_tmp = str(tags.get("name") or "").lower()
                    raw_hint_tmp = f"{raw_n_tmp} {raw_oh.lower()}"
                    inferred_dows = []
                    for _wd_pat, _wd_idx in (
                        (r"\b(?:mondays?|mandag|måndag|maanantai|δευτ[έε]ρα)\b", 0),
                        (r"\b(?:tuesdays?|tirsdag|tisdag|tiistai|τρ[ίι]τη)\b", 1),
                        (r"\b(?:wednesdays?|onsdag|keskiviikko|τετ[άα]ρτη)\b", 2),
                        (r"\b(?:thursdays?|torsdag|torstai|π[έε]μπτη)\b", 3),
                        (r"\b(?:fridays?|fredag|perjantai|παρασκευ[ήη])\b", 4),
                        (r"\b(?:saturdays?|lørdag|lördag|lauantai|σ[άα]ββατο)\b", 5),
                        (r"\b(?:sundays?|søndag|söndag|sunnuntai|κυριακ[ήη])\b", 6),
                    ):
                        if re.search(_wd_pat, raw_hint_tmp, re.I):
                            inferred_dows.append(_wd_idx)
                    if not inferred_dows and raw_oh.strip() and cc in ("GB", "IE"):
                        # Извлекаем дни из нестандартных UK/IE opening_hours (напр. "Sa[1] 09:00-14:00", "Su[2,4] 10:00-15:00")
                        for _m_q in re.finditer(r"\b(Mo|Tu|We|Th|Fr|Sa|Su)\[", raw_oh, re.I):
                            _dw_q = _OSM_DOW_MAP.get(_m_q.group(1).lower())
                            if _dw_q is not None and _dw_q not in inferred_dows:
                                inferred_dows.append(_dw_q)
                    if inferred_dows:
                        schedule = [(dw, "") for dw in inferred_dows[:2]]
                        is_collapsed_daily = True
                    elif not raw_oh.strip():
                        # В RO/BG/MD/GR/AL/MK/MT/CY/GB/IE часть рынков в OSM размечена amenity=marketplace + name без opening_hours
                        is_flea_tmp = any(k in raw_n_tmp for k in ("talcioc", "oser", "vechituri", "antichit", "битак", "антиквар", "толкучк", "παλαιοπωλ", "μπιτ", "bit bazaar", "бувљак", "flea", "monti", "vjetërsir", "përdorur", "car boot", "carboot", "boot sale", "antiques", "vintage", "barras", "loppe", "loppis", "brukt", "kirppis", "kirpputori", "kolaport", "sendaik", "blusturg", "blusu", "krāmu", "latgal", "kirbuturg", "kirbukas", "vanakraam", "барахолк", "блошин", "антиквар", "старокін", "куренів"))
                        schedule = [(6 if is_flea_tmp else 5, "")]
                        is_collapsed_daily = True
            else:
                schedule = []
            if not schedule:
                continue

            raw_name_chk = str(tags.get("name") or "").strip()
            web_chk = str(tags.get("website") or tags.get("contact:website") or "").strip()
            osm_chk_blob = f"{raw_name_chk} {web_chk} {tags.get('addr:city', '')}"
            # Отсекаем ошибочно размеченные в OSM магазины/копицентры/ТЦ (напр. Faxcopy, Drogerie DM, OC Kvartet) и венгерский Эстергом
            if re.search(
                r"\b(?:faxcopy|drogeri[ae]|dm|obchodn[íi]\s+d[ůu]m|oc\s+\w+|shopping|supermarket|"
                r"lidl|kaufland|tesco|billa|albert|penny|biedronka|dino|żabka|zabka|carrefour|auchan|lewiatan|netto|vinamo|spar|cba|coop|pr[íi]ma|"
                r"mercadona|eroski|consum|alcampo|hipercor|corte\s+ingl[eé]s|pingo\s+doce|continente|minipre[cç]o|intermarch[eé]|bonpreu|caprabo|conad|esselunga|eurospin|despar|tigros|iperal|bennet|crai|md\s+discount|konzum|plodine|tommy|studenac|mercator|tu[šs]|interspar|hofer|maxi|idea|roda|univerexport|bingo|voli|lakovi[ćc]|aroma|mega\s+image|profi|cora|selgros|fantastico|фантастико|t-market|т-маркет|linella|nr1|sheriff|шериф|fidesco|dedeman|hornbach|leroy\s+merlin|brico|jysk|pepco|kik|tedi|dm\b|rossmann|mall|plaza|hypermarket|supermarket|супермаркет|хипермаркет|търговски\s+център|торговый\s+центр|sklavenitis|σκλαβενιτ|vassilopoulos|βασιλοπουλ|masoutis|μασουτ|my\s+market|kritikos|galaxias|alphamega|papantoniou|athienitis|kam\s+market|stokomak|vero|tinex|reptil|big\s+market|welbee|greens\s+supermarket|pavi|pama|sainsbury|asda|morrisons|waitrose|iceland|aldi|marks\s*&\s*spencer|supervalu|dunnes|centra|londis|costcutter|poundland|home\s+bargains|argos|primark|superdrug|wickes|screwfix|halfords|currys|tk\s+maxx|rema\s*1000|kiwi\b|meny\b|coop\s+(?:extra|mega|obs|prix|marked)|bunnpris|ica\s+(?:maxi|kvantum|supermarket|nära)|willys|hemköp|city\s+gross|føtex|bilka|fakta|superbrugsen|kvickly|k-market|k-supermarket|k-citymarket|s-market|prisma|alepa|tokmanni|bónus|krónan|hagkaup|maxima|rimi|selver|iki|norfa|barbora|top!|grossi|meie\s+toidukaubad|aibe|aibė|elvi|mego|citro|атб|сільпо|сильпо|фора|новус|novus|варус|varus|епіцентр|эпицентр|розетка|таврія|таврия|копійка|рукавичка|близенько|фуршет|велка|велика\s+кишеня|велмарт|еко-?маркет|аврора)\b",
                osm_chk_blob,
                re.I,
            ):
                continue
            if tags.get("shop") and not re.search(
                r"(?:trh|tržnic|trznic|trhovisk|tržišt|markt|market|march[eé]|burz|jarmok|jarmark|farmář|farmár|targ|bazar|rynek|giełd|gield|hala\s+targowa|mercad|mercat|rastro|feira|abastos|pra[cç]a|rionale|contadin|pulci|fiera|antiquar|settimanal|pazar|placa|pijac|buvljak|bol[šs]j|sejem|sajam|antikv|piac|v[áa]s[áa]r|csarnok|zsibog|пијац|тржниц|бувљак|пазар|вашар|va[šs]ar|tepa|pia[țţt]|t[âîa]rg|hal[aăe]|talcioc|oser|obor|iarmaroc|битак|тържищ|борса|пазар|хали|рынок|ринок|базар|пяц|ярмарк|толкучк|αγορ[άα]|λα[ϊι]κ|laiki|agora|παζ[άα]ρ|παλαιοπωλ|πανηγ|βαρβ|καπ[άα]ν|μοδι[άα]ν|pazari?|tregu|suq|monti|чаршиј|бувљак|car\s*boot|boot\s*sale|antiqu|vintage|craft|artisan|fair|hall|arcade|exchange|flea|shambles|barras|loppe|loppis|brukt|kirppis|kirpputori|tori\b|kauppahall|saluhall|mathall|mathöll|torvehall|marked|marknad|markkinat|kolaport|torg|turg|tirg|tirdziņ|mugė|laat|kirbu|sendaik|blusu|krāmu|latgal)",
                raw_name_chk,
                re.I,
            ):
                continue
            if is_collapsed_daily and raw_name_chk and not re.search(
                r"(?:trh|tržnic|trznic|trhovisk|tržišt|market|burz|jarmok|jarmark|farmář|farmár|bleší|blší|bazar|bazár|targ|rynek|giełd|gield|pchli|mercad|mercat|rastro|feira|abastos|pra[cç]a|rionale|contadin|pulci|fiera|antiquar|settimanal|pazar|placa|pijac|buvljak|bol[šs]j|sejem|sajam|antikv|piac|v[áa]s[áa]r|csarnok|zsibog|пијац|тржниц|бувљак|пазар|вашар|va[šs]ar|tepa|pia[țţt]|t[âîa]rg|hal[aăe]|talcioc|oser|obor|iarmaroc|битак|тържищ|борса|пазар|хали|рынок|ринок|базар|пяц|ярмарк|толкучк|αγορ[άα]|λα[ϊι]κ|laiki|agora|παζ[άα]ρ|παλαιοπωλ|πανηγ|βαρβ|καπ[άα]ν|μοδι[άα]ν|pazari?|tregu|suq|monti|чаршиј|бувљак|car\s*boot|boot\s*sale|antiqu|vintage|craft|artisan|fair|hall|arcade|exchange|flea|shambles|barras|loppe|loppis|brukt|kirppis|kirpputori|tori\b|kauppahall|saluhall|mathall|mathöll|torvehall|marked|marknad|markkinat|kolaport|torg|turg|tirg|tirdziņ|mugė|laat|kirbu|sendaik|blusu|krāmu|latgal)",
                raw_name_chk,
                re.I,
            ):
                continue

            raw_city = str(tags.get("addr:city") or tags.get("addr:town") or tags.get("addr:village") or tags.get("addr:municipality") or tags.get("addr:place") or tags.get("addr:hamlet") or tags.get("addr:suburb") or tags.get("is_in:city") or tags.get("is_in:town") or "").strip()
            if cc == "DE":
                city = clean_city_name(raw_city) if raw_city else _nearest_city_for_coords(lat, lng, cc)
            elif cc == "NL":
                city = clean_nl_city(raw_city) if raw_city else _nearest_city_for_coords(lat, lng, cc)
            elif cc == "BE":
                city = clean_be_city(raw_city) if raw_city else _nearest_city_for_coords(lat, lng, cc)
            elif cc == "LU":
                city = clean_lu_city(raw_city) if raw_city else _nearest_city_for_coords(lat, lng, cc)
            elif cc in ("AT", "CH", "FR"):
                if raw_city:
                    c_map = COUNTRY_CONFIG.get(cc, {}).get("canonical_cities") or {}
                    c_tmp = re.sub(r"\s+\d{1,2}$", "", raw_city).strip(" ,.-|/:;")
                    c_tmp = re.sub(r"\s+(?:cedex|arrondissement).*$", "", c_tmp, flags=re.I).strip(" ,.-|/:;")
                    city = c_map.get(c_tmp.lower(), _format_de_city_name(c_tmp[:38]))
                else:
                    city = _nearest_city_for_coords(lat, lng, cc)
            elif cc == "IT":
                if raw_city:
                    c_map = COUNTRY_CONFIG.get(cc, {}).get("canonical_cities") or {}
                    c_tmp = re.sub(r"\s+\d{1,2}$", "", raw_city).strip(" ,.-|/:;")
                    city = c_map.get(c_tmp.lower(), _format_it_osm_city_name(c_tmp[:38]))
                else:
                    city = _nearest_city_for_coords(lat, lng, cc)
            else:
                if raw_city:
                    c_map = COUNTRY_CONFIG.get(cc, {}).get("canonical_cities") or {}
                    c_tmp = re.sub(r"\s+\d{1,2}$", "", raw_city).strip(" ,.-|/:;")
                    city = c_map.get(c_tmp.lower(), _format_de_city_name(c_tmp[:38]) if c_tmp.isupper() and len(c_tmp) > 2 else c_tmp[:38])
                else:
                    city = _nearest_city_for_coords(lat, lng, cc)
            if not city:
                continue

            raw_name = str(tags.get("name") or "").strip()
            if not raw_name or raw_name.lower() == city.lower():
                title = f"{default_titles[cc]} {city}"
            else:
                title = sanitize_title(raw_name, city, default_prefix=default_titles[cc])

            plz = str(tags.get("addr:postcode", "")).strip()
            street = str(tags.get("addr:street", "")).strip()
            hnum = str(tags.get("addr:housenumber", "")).strip()
            suburb = str(tags.get("addr:suburb") or tags.get("addr:quarter") or tags.get("addr:neighbourhood") or "").strip()
            st_full = f"{street} {hnum}".strip() if street else (suburb if suburb.lower() != city.lower() else "")
            venue_parts = [p for p in [st_full, f"{plz} {city}".strip()] if p]
            venue = ", ".join(dict.fromkeys(venue_parts))[:120]

            website = str(tags.get("website") or tags.get("contact:website") or "").strip()
            osm_type = "way" if el.get("type") == "way" else "node"
            ev_url = website if website.startswith("http") else f"https://www.openstreetmap.org/{osm_type}/{el.get('id', '')}"

            osm_uid = f"{osm_type}/{el.get('id', '')}"
            if osm_uid in seen_osm:
                continue
            seen_osm.add(osm_uid)

            cat = "flohmarkt" if any(k in title.lower() for k in ("flohmarkt", "trödel", "rommelmarkt", "vlooienmarkt", "brocante", "puces", "floumaart", "pchli", "staroci", "antyk", "rastro", "rastrillo", "encants", "ladra", "velharias", "vandoma", "antig", "pulci", "usato", "antiquar", "rigattier", "modernariat", "collezionism", "buvljak", "bolšj", "bolsj", "starin", "antikv", "hrelić", "bolha", "régiség", "regiseg", "zsibog", "használt", "ecseri", "бувљак", "najlon", "најлон", "arizona", "auto-pijaca", "talcioc", "oser", "vechituri", "antichit", "битак", "антиквар", "толкучк", "παλαιοπωλ", "μπιτ", "bit bazaar", "vjetërsir", "përdorur", "flea", "monti", "car boot", "carboot", "boot sale", "antiques", "vintage", "rag market", "barras", "loppe", "loppis", "brukt", "kirppis", "kirpputori", "kolaport", "sendaik", "blusturg", "blusu", "krāmu", "latgal", "kirbuturg", "kirbukas", "vanakraam", "барахолк", "блошин", "антиквар", "старокін", "куренів")) or tags.get("amenity") == "flea_market" else "farmers"
            for dow, time_fmt in schedule:
                for offset in range(days_ahead):
                    d_cand = today + timedelta(days=offset)
                    if (d_cand.month, d_cand.day) in ((12, 25), (1, 1)):
                        continue
                    if cc in ("GB", "IE", "DK", "SE", "NO", "FI", "IS", "LT", "LV", "EE") and (d_cand.month, d_cand.day) == (12, 26):
                        continue
                    if d_cand.weekday() == dow:
                        results.append({
                            "title": title,
                            "city": city,
                            "country": cc,
                            "plz": plz,
                            "venue": venue,
                            "date": d_cand,
                            "end_date": d_cand,
                            "time": time_fmt,
                            "indoor": str(tags.get("indoor", "")).lower() == "yes",
                            "category": cat,
                            "weekly": (cat == "farmers"),
                            "preset_coords": (round(lat, 5), round(lng, 5)),
                            "description": "",
                            "source": "openstreetmap.org",
                            "url": ev_url,
                            "raw_text": f"{title} {tags.get('opening_hours', '')}",
                        })

    stat["raw_found"] = len(results)
    return results, stat



def load_existing_events() -> list[dict]:
    if not os.path.exists(OUTPUT_FILE):
        return []
    try:
        with open(OUTPUT_FILE, "r", encoding="utf-8") as f:
            return json.load(f).get("events", [])
    except Exception:
        return []


def apply_small_jitter(lat: float, lng: float, seed_str: str, index_at_spot: int) -> tuple[float, float]:
    if index_at_spot == 0:
        return round(lat, 5), round(lng, 5)
    h = int(hashlib.md5(seed_str.encode("utf-8")).hexdigest()[:8], 16)
    angle = (index_at_spot * 2.39996) + (h % 100) * 0.01
    radius = 0.0028 * (1 + (index_at_spot // 6) * 0.6)
    return round(lat + radius * math.cos(angle), 5), round(lng + radius * 1.4 * math.sin(angle), 5)





def register_country(
    code: str,
    config: dict,
    polygon: list[tuple[float, float]] | None = None,
    osm_regions: list[tuple[str, str, str]] | None = None,
) -> None:
    """Регистрирует новую страну в едином реестре COUNTRY_CONFIG, полигонах и OSM_REGIONS."""
    cc = code.upper()
    COUNTRY_CONFIG[cc] = config
    if polygon:
        _COUNTRY_POLYGONS[cc] = polygon
    if osm_regions:
        existing_keys = {rk for rk, _, _ in OSM_REGIONS}
        for reg in osm_regions:
            if reg[0] not in existing_keys:
                OSM_REGIONS.append(reg)


def load_existing_sharded_events(data_dir: str = DATA_DIR) -> list[dict]:
    """Загружает события из шардов data/<cc>.json; при их отсутствии откатывается на events.json."""
    manifest_path = os.path.join(data_dir, "manifest.json")
    if os.path.exists(manifest_path):
        try:
            with open(manifest_path, "r", encoding="utf-8") as f:
                manifest = json.load(f)
            all_ev = []
            for cc_meta in (manifest.get("countries") or {}).values():
                rel_file = cc_meta.get("file", "")
                if rel_file and os.path.exists(rel_file):
                    with open(rel_file, "r", encoding="utf-8") as cf:
                        cdata = json.load(cf)
                    all_ev.extend(cdata.get("events", []))
            if all_ev:
                return all_ev
        except Exception as exc:
            print(f"[warn] Не удалось прочитать шарды из {data_dir}: {exc}")
    return load_existing_events()


def write_sharded_data(
    final_events: list[dict],
    updated_at: str,
    source_stats: dict,
    discovered_count: int = 0,
    data_dir: str = DATA_DIR,
    write_legacy_events_json: bool = False,
) -> dict:
    """Сохраняет события в шарды по странам (data/<cc>.json + data/manifest.json)
    и при необходимости дублирует в events.json для обратной совместимости."""
    os.makedirs(data_dir, exist_ok=True)
    by_cc: dict[str, list[dict]] = {}
    for ev in final_events:
        cc = (ev.get("country") or "DE").upper()
        by_cc.setdefault(cc, []).append(ev)

    countries_meta: dict[str, dict] = {}
    for cc in sorted(by_cc.keys()):
        evs = by_cc[cc]
        evs.sort(key=lambda e: (e.get("date", "9999-12-31"), e.get("city", "")))
        rel_path = f"{data_dir}/{cc.lower()}.json"
        cfg = COUNTRY_CONFIG.get(cc, {})
        bounds = cfg.get("bounds")
        if not bounds and evs:
            lats = [float(e["lat"]) for e in evs if e.get("lat") is not None]
            lngs = [float(e["lng"]) for e in evs if e.get("lng") is not None]
            bounds = (round(min(lats), 2), round(max(lats), 2), round(min(lngs), 2), round(max(lngs), 2)) if lats else (47.0, 55.0, 5.0, 15.0)
        shard_payload = {
            "country": cc,
            "updated_at": updated_at,
            "count": len(evs),
            "events": evs,
        }
        with open(rel_path, "w", encoding="utf-8") as sf:
            json.dump(shard_payload, sf, ensure_ascii=False, separators=(",", ":"))
        countries_meta[cc] = {
            "name": cfg.get("name", cc),
            "file": rel_path,
            "count": len(evs),
            "bounds": list(bounds),
            "size_kb": round(os.path.getsize(rel_path) / 1024, 1),
        }

    region_names = [countries_meta[cc]["name"] for cc in countries_meta]
    region_str = ", ".join(region_names[:-1]) + f" & {region_names[-1]}" if len(region_names) > 1 else (region_names[0] if region_names else "Europe")

    manifest_payload = {
        "version": 1,
        "updated_at": updated_at,
        "region": region_str,
        "total": len(final_events),
        "source_health": source_stats,
        "discovered_candidates_count": discovered_count,
        "countries": countries_meta,
    }
    manifest_path = os.path.join(data_dir, "manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as mf:
        json.dump(manifest_payload, mf, ensure_ascii=False, separators=(",", ":"))

    if write_legacy_events_json and os.environ.get("MARKTRADAR_WRITE_LEGACY_JSON") == "1":
        legacy_payload = {
            "updated_at": updated_at,
            "region": region_str,
            "source_health": source_stats,
            "discovered_candidates_count": discovered_count,
            "events": final_events,
        }
        with open(OUTPUT_FILE, "w", encoding="utf-8") as lf:
            json.dump(legacy_payload, lf, ensure_ascii=False, separators=(",", ":"))

    return manifest_payload


def split_existing_events_json(events_path: str = OUTPUT_FILE, data_dir: str = DATA_DIR) -> dict:
    """Мгновенно раскладывает существующий events.json в data/<cc>.json + data/manifest.json без сетевых запросов."""
    with open(events_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return write_sharded_data(
        final_events=data.get("events", []),
        updated_at=data.get("updated_at", datetime.now(TZ).strftime("%Y-%m-%d %H:%M %Z")),
        source_stats=data.get("source_health") or {},
        discovered_count=data.get("discovered_candidates_count", 0),
        data_dir=data_dir,
        write_legacy_events_json=False,
    )
# core.py ready
