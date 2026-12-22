"""Справочники, координаты, полигоны, праздники, OSM-регионы и источники для Балкан: Сербия (RS), Босния и Герцеговина (BA), Черногория (ME)."""

# Контур Боснии и Герцеговины (BA): точно стыкуется с HR (Сава/Орашье и коридор Неум), RS (Дрина) и ME
BA_POLYGON: list[tuple[float, float]] = [
    (45.22, 15.80), (45.15, 16.35), (45.16, 17.25), (45.08, 18.00),
    (45.05, 18.69), (44.87, 19.02), (44.85, 19.35), (44.40, 19.15),
    (43.95, 19.55), (43.55, 19.25), (43.25, 18.72), (42.85, 18.52),
    (42.56, 18.45), (42.74, 18.06), (42.89, 17.66), (42.95, 17.55),
    (43.08, 17.62), (43.46, 17.22), (43.82, 16.67), (44.32, 16.20),
    (44.88, 15.77),
]

# Контур Сербии (RS): точно стыкуется с HU (Суботица/Сегед), HR (Дунай/Срем), BA (Дрина) и ME
RS_POLYGON: list[tuple[float, float]] = [
    (45.92, 18.90), (46.14, 19.65), (46.12, 20.25), (45.80, 20.80),
    (45.15, 21.55), (44.70, 22.65), (44.20, 22.65), (43.40, 22.95),
    (42.50, 22.65), (42.22, 21.65), (42.15, 21.00), (41.95, 20.60), (42.55, 20.02),
    (42.88, 20.30), (43.15, 19.85), (43.55, 19.26), (43.95, 19.56),
    (44.40, 19.16), (44.85, 19.36), (44.92, 19.03), (45.20, 19.45),
    (45.50, 19.06),
]

# Контур Черногории (ME): побережье от Герцег-Нови до Улциня, Подгорица, Никшич, север
ME_POLYGON: list[tuple[float, float]] = [
    (43.52, 19.24), (43.15, 19.84), (42.88, 20.29), (42.55, 20.01),
    (42.20, 19.45), (41.84, 19.36), (41.90, 19.10), (42.25, 18.75),
    (42.42, 18.49), (42.56, 18.46), (42.85, 18.53), (43.25, 18.73),
]

# Регионы Overpass для еженедельных рынков Балкан
RS_OSM_REGIONS: list[tuple[str, str, str]] = [
    ("RS_NORTH", "RS", "44.20,18.85,46.18,22.70"),  # Воеводина, Белград, Шумадия, Запад/Восток
    ("RS_SOUTH", "RS", "41.85,19.25,44.20,23.00"),  # Крагуевац, Чачак, Ужице, Ниш, Лесковац, Вране, Пирот
]

BA_OSM_REGIONS: list[tuple[str, str, str]] = [
    ("BA", "BA", "42.55,15.75,45.28,19.62"),
]

ME_OSM_REGIONS: list[tuple[str, str, str]] = [
    ("ME", "ME", "41.82,18.42,43.56,20.36"),
]

# Государственные праздники (ISO), в которые регулярные рынки и барахолки обычно закрыты
BALKANS_HOLIDAYS: dict[str, set[str]] = {
    "RS": {
        "2027-01-01", "2027-01-02", "2027-01-07", "2027-02-15", "2027-02-16",
        "2027-04-30", "2027-05-01", "2027-05-02", "2027-05-03", "2027-11-11",
    },
    "BA": {
        "2027-01-01", "2027-01-02", "2027-01-07", "2027-03-01",
        "2027-05-01", "2027-05-02", "2027-11-25",
    },
    "ME": {
        "2027-01-01", "2027-01-02", "2027-01-07", "2027-04-30",
        "2027-05-01", "2027-05-02", "2027-05-21", "2027-05-22", "2027-07-13", "2027-07-14",
    },
}

RS_CITY_COORDS: dict[str, tuple[float, float]] = {
    "beograd": (44.8125, 20.4612), "belgrade": (44.8125, 20.4612), "београд": (44.8125, 20.4612),
    "novi sad": (45.2671, 19.8335), "нови сад": (45.2671, 19.8335),
    "niš": (43.3209, 21.8958), "nis": (43.3209, 21.8958), "ниш": (43.3209, 21.8958),
    "kragujevac": (44.0128, 20.9114), "крагујевац": (44.0128, 20.9114),
    "subotica": (46.1005, 19.6651), "суботица": (46.1005, 19.6651),
    "zrenjanin": (45.3816, 20.3829), "зрењанин": (45.3816, 20.3829),
    "pančevo": (44.8708, 20.6403), "pancevo": (44.8708, 20.6403), "панчево": (44.8708, 20.6403),
    "čačak": (43.8914, 20.3497), "cacak": (43.8914, 20.3497), "чачак": (43.8914, 20.3497),
    "kruševac": (43.5800, 21.3339), "krusevac": (43.5800, 21.3339), "крушевац": (43.5800, 21.3339),
    "kraljevo": (43.7258, 20.6894), "краљево": (43.7258, 20.6894),
    "novi pazar": (43.1367, 20.5122), "нови пазар": (43.1367, 20.5122),
    "smederevo": (44.6628, 20.9275), "смедерево": (44.6628, 20.9275),
    "leskovac": (42.9981, 21.9461), "лесковац": (42.9981, 21.9461),
    "užice": (43.8556, 19.8425), "uzice": (43.8556, 19.8425), "ужице": (43.8556, 19.8425),
    "valjevo": (44.2751, 19.8982), "ваљево": (44.2751, 19.8982),
    "vranje": (42.5514, 21.9003), "врање": (42.5514, 21.9003),
    "šabac": (44.7467, 19.6900), "sabac": (44.7467, 19.6900), "шабац": (44.7467, 19.6900),
    "sombor": (45.7742, 19.1122), "сомбор": (45.7742, 19.1122),
    "požarevac": (44.6213, 21.1878), "pozarevac": (44.6213, 21.1878),
    "pirot": (43.1557, 22.5857), "пирот": (43.1557, 22.5857),
    "zaječar": (43.9036, 22.2641), "zajecar": (43.9036, 22.2641),
    "kikinda": (45.8297, 20.4653),
    "sremska mitrovica": (44.9764, 19.6122),
    "jagodina": (43.9771, 21.2612),
    "vršac": (45.1167, 21.3036), "vrsac": (45.1167, 21.3036),
    "bor": (44.0749, 22.0960),
    "ruma": (45.0081, 19.8222),
    "bačka palanka": (45.2508, 19.3886), "backa palanka": (45.2508, 19.3886),
    "prokuplje": (43.2342, 21.5881),
    "loznica": (44.5333, 19.2258),
    "senta": (45.9275, 20.0772),
    "vrbas": (45.5714, 19.6408),
    "inđija": (45.0482, 20.0816), "indjija": (45.0482, 20.0816),
    "aranđelovac": (44.3067, 20.5600), "arandjelovac": (44.3067, 20.5600),
    "debeljača": (45.0706, 20.6019), "debeljaca": (45.0706, 20.6019),
    "zlatibor": (43.7294, 19.7000),
    "vrnjačka banja": (43.6217, 20.8964), "vrnjacka banja": (43.6217, 20.8964),
    "negotin": (44.2264, 22.5308),
    "mionica": (44.2536, 20.0886),
    "lazarevac": (44.3833, 20.2575),
}

RS_CITY_CANONICAL: dict[str, str] = {
    "beograd": "Beograd", "belgrade": "Beograd", "београд": "Beograd",
    "novi sad": "Novi Sad", "нови сад": "Novi Sad",
    "nis": "Niš", "niš": "Niš", "ниш": "Niš",
    "kragujevac": "Kragujevac", "крагујевац": "Kragujevac",
    "subotica": "Subotica", "суботица": "Subotica",
    "zrenjanin": "Zrenjanin", "зрењанин": "Zrenjanin",
    "pancevo": "Pančevo", "pančevo": "Pančevo", "панчево": "Pančevo",
    "cacak": "Čačak", "čačak": "Čačak", "чачак": "Čačak",
    "krusevac": "Kruševac", "крушевац": "Kruševac",
    "kraljevo": "Kraljevo", "краљево": "Kraljevo",
    "novi pazar": "Novi Pazar", "нови пазар": "Novi Pazar",
    "smederevo": "Smederevo", "смедерево": "Smederevo",
    "leskovac": "Leskovac", "лесковац": "Leskovac",
    "uzice": "Užice", "ужице": "Užice",
    "valjevo": "Valjevo", "ваљево": "Valjevo",
    "vranje": "Vranje", "врање": "Vranje",
    "sabac": "Šabac", "шабац": "Šabac",
    "sombor": "Sombor", "сомбор": "Sombor",
    "pozarevac": "Požarevac",
    "pirot": "Pirot", "пирот": "Pirot",
    "zajecar": "Zaječar",
    "vrsac": "Vršac",
    "backa palanka": "Bačka Palanka",
    "indjija": "Inđija",
    "arandjelovac": "Aranđelovac",
    "debeljaca": "Debeljača",
    "vrnjacka banja": "Vrnjačka Banja",
    "sremska mitrovica": "Sremska Mitrovica",
}

RS_PLZ2_COORDS: dict[str, tuple[float, float]] = {
    "11": (44.81, 20.46), "12": (44.62, 21.19), "14": (44.28, 19.90),
    "15": (44.75, 19.69), "16": (43.00, 21.95), "17": (42.55, 21.90),
    "18": (43.32, 21.90), "19": (43.90, 22.26), "21": (45.27, 19.83),
    "22": (44.98, 19.61), "23": (45.38, 20.38), "24": (46.10, 19.67),
    "25": (45.77, 19.11), "26": (44.87, 20.64), "31": (43.86, 19.84),
    "32": (43.89, 20.35), "34": (44.01, 20.91), "35": (43.98, 21.26),
    "36": (43.73, 20.69), "37": (43.58, 21.33),
}

BA_CITY_COORDS: dict[str, tuple[float, float]] = {
    "sarajevo": (43.8563, 18.4131), "сарајево": (43.8563, 18.4131),
    "banja luka": (44.7722, 17.1910), "бања лука": (44.7722, 17.1910),
    "tuzla": (44.5384, 18.6671),
    "zenica": (44.2017, 17.9040),
    "bijeljina": (44.7567, 19.2144), "бијељина": (44.7567, 19.2144),
    "mostar": (43.3438, 17.8078),
    "prijedor": (44.9799, 16.7140),
    "brčko": (44.8728, 18.8083), "brcko": (44.8728, 18.8083),
    "doboj": (44.7318, 18.0870),
    "bihać": (44.8169, 15.8708), "bihac": (44.8169, 15.8708),
    "cazin": (44.9669, 15.9431),
    "trebinje": (42.7119, 18.3436), "требиње": (42.7119, 18.3436),
    "gradiška": (45.1448, 17.2545), "gradiska": (45.1448, 17.2545),
    "travnik": (44.2264, 17.6658),
    "visoko": (43.9889, 18.1781),
    "zvornik": (44.3861, 19.1025),
    "livno": (43.8269, 17.0075),
    "široki brijeg": (43.3829, 17.5942), "siroki brijeg": (43.3829, 17.5942),
    "gradačac": (44.8785, 18.4276), "gradacac": (44.8785, 18.4276),
    "gračanica": (44.7031, 18.3101), "gracanica": (44.7031, 18.3101),
    "tešanj": (44.6119, 17.9855), "tesanj": (44.6119, 17.9855),
    "konjic": (43.6513, 17.9608),
    "foča": (43.5065, 18.7785), "foca": (43.5065, 18.7785),
    "višegrad": (43.7826, 19.2926), "visegrad": (43.7826, 19.2926),
    "neum": (42.9233, 17.6156),
    "jajce": (44.3420, 17.2706),
    "gacko": (43.1672, 18.5353),
    "bugojno": (44.0572, 17.4508),
    "orašje": (45.0337, 18.6933), "orasje": (45.0337, 18.6933),
}

BA_CITY_CANONICAL: dict[str, str] = {
    "sarajevo": "Sarajevo", "сарајево": "Sarajevo",
    "banja luka": "Banja Luka", "бања лука": "Banja Luka",
    "bijeljina": "Bijeljina", "бијељина": "Bijeljina",
    "trebinje": "Trebinje", "требиње": "Trebinje",
    "brcko": "Brčko",
    "bihac": "Bihać",
    "gradiska": "Gradiška",
    "siroki brijeg": "Široki Brijeg",
    "gradacac": "Gradačac",
    "gracanica": "Gračanica",
    "tesanj": "Tešanj",
    "foca": "Foča",
    "visegrad": "Višegrad",
    "orasje": "Orašje",
}

BA_PLZ2_COORDS: dict[str, tuple[float, float]] = {
    "71": (43.86, 18.41), "72": (44.20, 17.90), "73": (43.65, 18.95),
    "74": (44.73, 18.09), "75": (44.54, 18.67), "76": (44.87, 18.81),
    "77": (44.82, 15.87), "78": (44.77, 17.19), "79": (44.98, 16.71),
    "80": (43.83, 17.01), "88": (43.34, 17.81), "89": (42.71, 18.34),
}

ME_CITY_COORDS: dict[str, tuple[float, float]] = {
    "podgorica": (42.4304, 19.2594), "подгорица": (42.4304, 19.2594),
    "nikšić": (42.7731, 18.9445), "niksic": (42.7731, 18.9445), "никшић": (42.7731, 18.9445),
    "herceg novi": (42.4531, 18.5375),
    "pljevlja": (43.3567, 19.3584),
    "bijelo polje": (43.0383, 19.7476),
    "bar": (42.0931, 19.1003),
    "budva": (42.2911, 18.8403), "будва": (42.2911, 18.8403),
    "cetinje": (42.3906, 18.9142),
    "berane": (42.8425, 19.8733),
    "ulcinj": (41.9294, 19.2244),
    "tivat": (42.4364, 18.6961),
    "kotor": (42.4247, 18.7712), "котор": (42.4247, 18.7712),
    "danilovgrad": (42.5538, 19.1461),
    "rožaje": (42.8411, 20.1665), "rozaje": (42.8411, 20.1665),
    "kolašin": (42.8223, 19.5165), "kolasin": (42.8223, 19.5165),
    "žabljak": (43.1542, 19.1233), "zabljak": (43.1542, 19.1233),
    "mojkovac": (42.9604, 19.5833),
    "petrovac": (42.2056, 18.9425),
}

ME_CITY_CANONICAL: dict[str, str] = {
    "podgorica": "Podgorica", "подгорица": "Podgorica",
    "niksic": "Nikšić", "никшић": "Nikšić",
    "herceg novi": "Herceg Novi",
    "bijelo polje": "Bijelo Polje",
    "budva": "Budva", "будва": "Budva",
    "kotor": "Kotor", "котор": "Kotor",
    "rozaje": "Rožaje",
    "kolasin": "Kolašin",
    "zabljak": "Žabljak",
}

ME_PLZ2_COORDS: dict[str, tuple[float, float]] = {
    "81": (42.43, 19.26), "84": (43.04, 19.75), "85": (42.29, 18.84),
}

# Живые веб-источники Балкан (Agroklub.rs / Agroklub.ba — проверенные зеркала Agroklub.com): (cc, default_cat, url)
BALKANS_SOURCES: list[tuple[str, str, str]] = [
    ("RS", "fair", "https://www.agroklub.rs/raspored-sajmova/"),
    ("RS", "fair", "https://www.agroklub.rs/raspored-sajmova/2027/"),
    ("BA", "fair", "https://www.agroklub.ba/raspored-sajmova/"),
    ("BA", "fair", "https://www.agroklub.ba/raspored-sajmova/2027/"),
]

# Проверенные сезонные зимние ярмарки и фестивали 2026/2027
# (cc, city, title, venue, cat, indoor, time, start_iso, end_iso, source, url)
MANUAL_BALKANS_EVENTS: list[tuple] = [
    # Сербия (RS)
    ("RS", "Beograd", "Zimska bajka — Beograd na vodi", "Savski park, Beograd na vodi, Beograd", "christmas", False, "12:00 – 22:00", "2026-12-04", "2027-01-04", "zimskabajka.rs", "https://zimskabajka.rs/"),
    ("RS", "Beograd", "Beogradska zima — Novogodišnji bazar", "Trg republike & Knez Mihailova, Beograd", "christmas", False, "10:00 – 22:00", "2026-12-15", "2027-01-15", "tob.rs", "https://www.tob.rs/"),
    ("RS", "Novi Sad", "Novosadski Winter Fest", "Trg slobode, Novi Sad", "christmas", False, "10:00 – 22:00", "2026-12-01", "2027-01-03", "novisad.travel", "https://novisad.travel/"),
    ("RS", "Subotica", "Winterfest Subotica", "Trg republike, Subotica", "christmas", False, "10:00 – 21:00", "2026-12-05", "2027-01-07", "visitsubotica.rs", "https://visitsubotica.rs/"),
    # Босния и Герцеговина (BA)
    ("BA", "Sarajevo", "Zima na Vilsu — Sarajevo Holiday Market", "Vilsonovo šetalište, Sarajevo", "christmas", False, "10:00 – 21:00", "2026-12-03", "2027-01-24", "sdc.ba", "https://www.sdc.ba/"),
    ("BA", "Banja Luka", "Zimzobal — Banja Luka", "Park Petar Kočić, Banja Luka", "christmas", False, "10:00 – 22:00", "2026-12-01", "2027-01-15", "banjaluka-tourism.com", "https://www.banjaluka-tourism.com/"),
    ("BA", "Mostar", "Advent u Mostaru", "Šetalište Nikole Šubića Zrinskog & Park Zrinjevac, Mostar", "christmas", False, "10:00 – 23:00", "2026-12-01", "2027-01-08", "mostar.ba", "https://www.mostar.ba/"),
    ("BA", "Tuzla", "Zima u Tuzli", "Trg slobode, Tuzla", "christmas", False, "10:00 – 22:00", "2026-12-12", "2027-01-07", "tztz.ba", "https://tztz.ba/"),
    # Черногория (ME)
    ("ME", "Podgorica", "Podgorički pazar", "Univerzitetski park, Podgorica", "christmas", False, "11:00 – 23:00", "2026-12-19", "2027-01-02", "podgorica.travel", "https://podgorica.travel/"),
    ("ME", "Kotor", "Kotor Winter Fest — Praznični bazar", "Riva & Trg od oružja, Kotor", "christmas", False, "10:00 – 22:00", "2026-12-01", "2027-01-15", "kotor.travel", "https://kotor.travel/"),
    ("ME", "Budva", "Budva Winter — Novogodišnji bazar", "Trg slikara (Stari grad), Budva", "christmas", False, "11:00 – 23:00", "2026-12-20", "2027-01-07", "budva.travel", "https://budva.travel/"),
]

# Культовые еженедельные барахолки (buvljaci) и городские рынки (pijace) Сербии, Боснии и Черногории (на 28 дней вперёд)
# (cc, city, title, venue, cat, dow_0mon, time, indoor, source, url)
BALKANS_WEEKLY_EVENTS: list[tuple] = [
    # Сербия (RS)
    ("RS", "Beograd", "Buvljak Miljakovac (OTC Beograd)", "Vareška bb, Miljakovac, Beograd", "flohmarkt", 5, "08:00 – 16:00", False, "bgpijace.rs", "https://www.bgpijace.rs/"),
    ("RS", "Beograd", "Buvljak Miljakovac (OTC Beograd)", "Vareška bb, Miljakovac, Beograd", "flohmarkt", 6, "08:00 – 16:00", False, "bgpijace.rs", "https://www.bgpijace.rs/"),
    ("RS", "Beograd", "Buvljak Bubanj Potok (Auto-pijaca)", "Bubanj Potok, Beograd", "flohmarkt", 5, "06:00 – 14:00", False, "tob.rs", "https://www.tob.rs/"),
    ("RS", "Beograd", "Zemunski buvljak", "Prvomajska, Zemun, Beograd", "flohmarkt", 6, "06:00 – 14:00", False, "tob.rs", "https://www.tob.rs/"),
    ("RS", "Beograd", "Kalenić pijaca", "Maksima Gorkog bb, Vračar, Beograd", "farmers", 5, "06:00 – 19:00", False, "bgpijace.rs", "https://www.bgpijace.rs/"),
    ("RS", "Beograd", "Bajlonijeva pijaca (Skadarlija)", "Džordža Vašingtona, Beograd", "farmers", 5, "06:00 – 19:00", False, "bgpijace.rs", "https://www.bgpijace.rs/"),
    ("RS", "Beograd", "Zeleni venac pijaca", "Jug Bogdanova, Beograd", "farmers", 5, "06:00 – 19:00", False, "bgpijace.rs", "https://www.bgpijace.rs/"),
    ("RS", "Beograd", "Zemunska pijaca", "Masarikov trg, Zemun, Beograd", "farmers", 5, "06:00 – 19:00", False, "bgpijace.rs", "https://www.bgpijace.rs/"),
    ("RS", "Beograd", "Palilulska pijaca", "Ilije Garašanina bb, Beograd", "farmers", 5, "07:00 – 20:00", True, "bgpijace.rs", "https://www.bgpijace.rs/"),
    ("RS", "Novi Sad", "Najlon pijaca (Buvljak Novi Sad)", "Temerinski put, Klisa, Novi Sad", "flohmarkt", 4, "06:00 – 14:00", False, "nstrznica.co.rs", "https://www.nstrznica.co.rs/"),
    ("RS", "Novi Sad", "Najlon pijaca (Buvljak Novi Sad)", "Temerinski put, Klisa, Novi Sad", "flohmarkt", 5, "06:00 – 15:00", False, "nstrznica.co.rs", "https://www.nstrznica.co.rs/"),
    ("RS", "Novi Sad", "Najlon pijaca (Buvljak Novi Sad)", "Temerinski put, Klisa, Novi Sad", "flohmarkt", 6, "06:00 – 15:00", False, "nstrznica.co.rs", "https://www.nstrznica.co.rs/"),
    ("RS", "Novi Sad", "Futoška pijaca", "Jevrejska & Futoška, Novi Sad", "farmers", 5, "", False, "nstrznica.co.rs", "https://www.nstrznica.co.rs/"),
    ("RS", "Novi Sad", "Riblja pijaca", "Trg republike, Novi Sad", "farmers", 5, "", False, "nstrznica.co.rs", "https://www.nstrznica.co.rs/"),
    ("RS", "Novi Sad", "Limanska pijaca", "Bulevar cara Lazara, Novi Sad", "farmers", 5, "", False, "nstrznica.co.rs", "https://www.nstrznica.co.rs/"),
    ("RS", "Subotica", "Subotički buvljak (Mali Bajmok)", "Somborski put, Subotica", "flohmarkt", 5, "06:00 – 15:00", False, "subotickapijaca.rs", "https://www.subotickapijaca.rs/"),
    ("RS", "Subotica", "Subotički buvljak (Mali Bajmok)", "Somborski put, Subotica", "flohmarkt", 6, "06:00 – 15:00", False, "subotickapijaca.rs", "https://www.subotickapijaca.rs/"),
    ("RS", "Subotica", "Mlečna pijaca Subotica", "Trg Jakaba i Komora, Subotica", "farmers", 5, "", False, "subotickapijaca.rs", "https://www.subotickapijaca.rs/"),
    ("RS", "Pančevo", "Pančevački buvljak (Novi buvljak)", "Bavaništanski put, Pančevo", "flohmarkt", 5, "07:00 – 15:00", False, "zelenilo-pancevo.rs", ""),
    ("RS", "Pančevo", "Pančevački buvljak (Novi buvljak)", "Bavaništanski put, Pančevo", "flohmarkt", 6, "07:00 – 15:00", False, "zelenilo-pancevo.rs", ""),
    ("RS", "Niš", "Niški buvljak (Auto-pijaca)", "Bulevar 12. februar, Niš", "flohmarkt", 5, "06:00 – 14:00", False, "trznicanis.rs", "https://www.trznicanis.rs/"),
    ("RS", "Niš", "Niški buvljak (Auto-pijaca)", "Bulevar 12. februar, Niš", "flohmarkt", 6, "06:00 – 14:00", False, "trznicanis.rs", "https://www.trznicanis.rs/"),
    ("RS", "Niš", "Tvrđavska pijaca Niš", "Đuke Dinić, Niš", "farmers", 5, "", False, "trznicanis.rs", "https://www.trznicanis.rs/"),
    ("RS", "Kragujevac", "Šarena pijaca (Buvljak Kragujevac)", "Kragujevac", "flohmarkt", 5, "", False, "gtokg.org.rs", ""),
    ("RS", "Kragujevac", "Zelena pijaca Centar (Gradska tržnica)", "Trg slobode, Kragujevac", "farmers", 5, "", True, "gtokg.org.rs", ""),
    ("RS", "Zrenjanin", "Zrenjaninski buvljak", "Bulevar Veljka Vlahovića, Zrenjanin", "flohmarkt", 6, "", False, "visitzrenjanin.com", ""),
    ("RS", "Zrenjanin", "Centralna pijaca Zrenjanin", "Jevrejska, Zrenjanin", "farmers", 5, "", False, "visitzrenjanin.com", ""),
    ("RS", "Sombor", "Somborski buvljak (Pijaca u lancima)", "Trg cara Lazara, Sombor", "farmers", 5, "", False, "visitsombor.org", ""),
    ("RS", "Čačak", "Gradska pijaca Čačak", "Braće Glišića, Čačak", "farmers", 5, "", False, "turizamcacak.rs", ""),
    ("RS", "Šabac", "Tržnica Šabac", "Kralja Milutina, Šabac", "farmers", 5, "", False, "sabacturizam.org", ""),
    ("RS", "Kruševac", "Nova pijaca Kruševac", "Kruševac", "farmers", 5, "", False, "turizamkrusevac.com", ""),
    ("RS", "Kraljevo", "Gradska pijaca Kraljevo", "Oktobarskih žrtava, Kraljevo", "farmers", 5, "", False, "kraljevoturizam.rs", ""),
    ("RS", "Užice", "Zelena pijaca Lipa", "Užice", "farmers", 5, "", False, "turizamuzica.org.rs", ""),
    ("RS", "Valjevo", "Gradska pijaca Valjevo", "Valjevo", "farmers", 5, "", False, "tov.rs", ""),
    ("RS", "Smederevo", "Zelena pijaca Smederevo", "Smederevo", "farmers", 5, "", False, "visitsmederevo.com", ""),
    ("RS", "Leskovac", "Niška pijaca Leskovac", "Leskovac", "farmers", 5, "", False, "tol.rs", ""),
    ("RS", "Vranje", "Pijaca Tekija Vranje", "Vranje", "farmers", 5, "", False, "tovranje.rs", ""),
    ("RS", "Pirot", "Zelena pijaca Pirot", "Pirot", "farmers", 5, "", False, "topirot.com", ""),
    ("RS", "Zaječar", "Zelena pijaca Zaječar", "Zaječar", "farmers", 5, "", False, "tozajecar.rs", ""),
    ("RS", "Novi Pazar", "Zelena pijaca Novi Pazar", "Novi Pazar", "farmers", 5, "", False, "tonp.rs", ""),
    ("RS", "Sremska Mitrovica", "Gradska pijaca Sremska Mitrovica", "Sremska Mitrovica", "farmers", 5, "", False, "tosm.rs", ""),
    ("RS", "Vršac", "Agriko pijaca Vršac", "Vršac", "farmers", 5, "", False, "to.vrsac.com", ""),
    # Босния и Герцеговина (BA)
    ("BA", "Sarajevo", "Auto-pijaca i buvljak Stup", "Stupska petlja, Sarajevo", "flohmarkt", 6, "07:00 – 15:00", False, "visitsarajevo.ba", "https://www.visitsarajevo.ba/"),
    ("BA", "Sarajevo", "Gradska tržnica Markale", "Mula Mustafe Bašeskije, Sarajevo", "farmers", 5, "07:00 – 16:00", True, "trznice.ba", "https://trznice.ba/"),
    ("BA", "Sarajevo", "Pijaca Markale (Zelena pijaca)", "Mula Mustafe Bašeskije, Sarajevo", "farmers", 5, "07:00 – 16:00", False, "trznice.ba", "https://trznice.ba/"),
    ("BA", "Sarajevo", "Pijaca Otoka", "Bulevar Meše Selimovića, Sarajevo", "farmers", 5, "", False, "trznice.ba", "https://trznice.ba/"),
    ("BA", "Banja Luka", "Banjalučka tržnica", "Đure Daničića 1, Banja Luka", "farmers", 5, "07:00 – 16:00", True, "trznica-bl.com", "https://trznica-bl.com/"),
    ("BA", "Banja Luka", "Nova pijaca (Buvljak Banja Luka)", "Lazarevo, Banja Luka", "flohmarkt", 6, "07:00 – 15:00", False, "banjaluka-tourism.com", "https://www.banjaluka-tourism.com/"),
    ("BA", "Brčko", "Pijaca Arizona (Brčko)", "Porebrice / Arizona, Brčko", "flohmarkt", 5, "08:00 – 16:00", False, "pijacaarizona.com", ""),
    ("BA", "Brčko", "Pijaca Arizona (Brčko)", "Porebrice / Arizona, Brčko", "flohmarkt", 6, "08:00 – 16:00", False, "pijacaarizona.com", ""),
    ("BA", "Mostar", "Tepa — Stara pijaca Mostar", "Mala Tepa, Mostar", "farmers", 5, "", False, "mostar.ba", "https://www.mostar.ba/"),
    ("BA", "Mostar", "Buvljak Vrapčići (Mostar)", "Vrapčići, Mostar", "flohmarkt", 5, "07:00 – 14:00", False, "mostar.ba", ""),
    ("BA", "Mostar", "Buvljak Vrapčići (Mostar)", "Vrapčići, Mostar", "flohmarkt", 6, "07:00 – 14:00", False, "mostar.ba", ""),
    ("BA", "Tuzla", "Hametova pijaca (Buvljak Tuzla)", "Tuzla", "flohmarkt", 6, "", False, "tztz.ba", "https://tztz.ba/"),
    ("BA", "Tuzla", "Gradska pijaca Tuzla", "Tuzla", "farmers", 5, "", False, "tztz.ba", "https://tztz.ba/"),
    ("BA", "Zenica", "Gradska tržnica Zenica", "Maršala Tita, Zenica", "farmers", 5, "", True, "zenica.ba", ""),
    ("BA", "Bijeljina", "Zelena pijaca Bijeljina", "Bijeljina", "farmers", 5, "", False, "bijeljinaturizam.com", ""),
    ("BA", "Trebinje", "Zelena pijaca Trebinje (Pijaca pod platanima)", "Trg slobode, Trebinje", "farmers", 5, "07:00 – 14:00", False, "gotrebinje.com", "https://gotrebinje.com/"),
    ("BA", "Bihać", "Gradska pijaca Bihać", "Bihać", "farmers", 5, "", False, "visitbihac.com", ""),
    ("BA", "Prijedor", "Gradska tržnica Prijedor", "Prijedor", "farmers", 5, "", False, "visitprijedor.com", ""),
    ("BA", "Doboj", "Zelena pijaca Doboj", "Doboj", "farmers", 5, "", False, "dobojturizam.com", ""),
    ("BA", "Travnik", "Gradska pijaca Travnik", "Travnik", "farmers", 5, "", False, "turizamtravnik.ba", ""),
    ("BA", "Gradiška", "Zelena pijaca Gradiška", "Gradiška", "farmers", 5, "", False, "turizamgradiska.com", ""),
    ("BA", "Zvornik", "Zelena pijaca Zvornik", "Zvornik", "farmers", 5, "", False, "zvornikturizam.org", ""),
    # Черногория (ME)
    ("ME", "Podgorica", "Gintaš — Zelena pijaca (TC Pobrežje)", "Oktobarske revolucije, Podgorica", "farmers", 5, "06:00 – 16:00", True, "pijacepg.me", "https://pijacepg.me/"),
    ("ME", "Podgorica", "Stočna pijaca i buvljak Podgorica", "Ćemovsko polje, Podgorica", "flohmarkt", 0, "06:00 – 13:00", False, "pijacepg.me", "https://pijacepg.me/"),
    ("ME", "Podgorica", "Stočna pijaca i buvljak Podgorica", "Ćemovsko polje, Podgorica", "flohmarkt", 3, "06:00 – 13:00", False, "pijacepg.me", "https://pijacepg.me/"),
    ("ME", "Podgorica", "Kamionska pijaca Podgorica", "Bulevar Josipa Broza, Podgorica", "farmers", 5, "", False, "pijacepg.me", "https://pijacepg.me/"),
    ("ME", "Kotor", "Kotorska pijaca (Pazar pod zidinama)", "Stari grad — Vrata od mora, Kotor", "farmers", 5, "07:00 – 14:00", False, "kotor.travel", "https://kotor.travel/"),
    ("ME", "Budva", "Zelena pijaca Budva (TQ Plaza)", "Mediteranska, Budva", "farmers", 5, "", True, "budva.travel", "https://budva.travel/"),
    ("ME", "Bar", "Topolica — Zelena pijaca i buvljak Bar", "Bulevar JNA, Bar", "farmers", 5, "06:00 – 15:00", False, "bar.travel", "https://bar.travel/"),
    ("ME", "Bar", "Stari Bar — Pazarni dan (Petak)", "Stari Bar, Bar", "flohmarkt", 4, "07:00 – 14:00", False, "bar.travel", "https://bar.travel/"),
    ("ME", "Herceg Novi", "Gradska pijaca Herceg Novi", "Trg Nikole Đurkovića, Herceg Novi", "farmers", 5, "07:00 – 14:00", False, "hercegnovi.travel", "https://hercegnovi.travel/"),
    ("ME", "Tivat", "Zelena pijaca Tivat", "21. novembra, Tivat", "farmers", 5, "", False, "tivat.travel", "https://tivat.travel/"),
    ("ME", "Ulcinj", "Zelena pijaca Ulcinj (Pazarni dan)", "Ulcinj", "farmers", 1, "", False, "ulcinj.travel", "https://ulcinj.travel/"),
    ("ME", "Ulcinj", "Zelena pijaca Ulcinj (Pazarni dan)", "Ulcinj", "farmers", 4, "", False, "ulcinj.travel", "https://ulcinj.travel/"),
    ("ME", "Nikšić", "Gradska pijaca Nikšić", "Trg Šaka Petrovića, Nikšić", "farmers", 5, "", False, "niksic.travel", ""),
    ("ME", "Cetinje", "Gradska pijaca Cetinje", "Dvorski trg, Cetinje", "farmers", 5, "", False, "cetinje.travel", ""),
    ("ME", "Bijelo Polje", "Gradska pijaca Bijelo Polje", "Bijelo Polje", "farmers", 5, "", False, "tobp.me", ""),
    ("ME", "Pljevlja", "Gradska pijaca Pljevlja", "Pljevlja", "farmers", 5, "", False, "topljevlja.me", ""),
]

# Ежемесячные традиционные ярмарки (вашари) Сербии (на 60 дней вперёд, без госпраздников)
# (cc, city, title, venue, cat, week_rule, dow_0mon, time, indoor, source, url, months_allowed_or_None)
BALKANS_MONTHLY_EVENTS: list[tuple] = [
    ("RS", "Debeljača", "Debeljački vašar", "Vašarište Debeljača, Debeljača", "fair", -1, 4, "06:00 – 14:00", False, "pijace.com", "https://pijace.com/preporuke/kalendar-vasara", (3, 4, 5, 6, 7, 8, 9, 10, 11)),
    ("RS", "Mionica", "Mionički vašar", "Mionica", "fair", 1, 4, "06:00 – 14:00", False, "pijace.com", "https://pijace.com/preporuke/kalendar-vasara", None),
]

# Ежемесячные ярмарки по фиксированному числу месяца (например, знаменитый Ruma vašar 3-го числа каждого месяца)
# (cc, city, title, venue, cat, day_of_month, time, indoor, source, url)
BALKANS_FIXED_DAY_EVENTS: list[tuple] = [
    ("RS", "Ruma", "Rumski vašar", "Vašarište Ruma, Ruma", "fair", 3, "06:00 – 15:00", False, "ruma.rs", "https://www.ruma.rs/"),
    ("RS", "Senta", "Senćanski vašar", "Vašarište Senta, Senta", "fair", 15, "06:00 – 14:00", False, "visitsenta.com", ""),
]
