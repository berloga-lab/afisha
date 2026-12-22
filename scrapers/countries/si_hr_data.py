"""Справочники, координаты, полигоны, праздники, OSM-регионы и источники для Словении (SI) и Хорватии (HR)."""

# Контур Словении (SI): включает побережье (Koper, Izola, Piran, Portorož) и обходит итальянские Trieste/Muggia/Gorizia
SI_POLYGON: list[tuple[float, float]] = [
    (46.87, 16.12), (46.78, 16.38), (46.50, 16.61), (46.46, 16.38),
    (46.32, 16.25), (46.15, 15.72), (45.88, 15.70), (45.80, 15.32),
    (45.55, 15.32), (45.42, 15.18), (45.48, 14.70), (45.45, 14.20),
    (45.46, 13.62), (45.49, 13.56), (45.54, 13.54), (45.58, 13.71),
    (45.58, 13.83), (45.65, 13.85), (45.76, 13.83), (45.88, 13.66),
    (45.94, 13.635), (45.98, 13.62), (46.12, 13.48), (46.30, 13.38),
    (46.52, 13.71), (46.48, 14.35), (46.63, 14.85), (46.66, 15.55),
    (46.72, 15.95),
]

# Облегчённый контур Хорватии (HR): Истрия, Кварнер, Далмация, Загреб, Славония
HR_POLYGON: list[tuple[float, float]] = [
    (46.55, 16.37), (46.32, 16.85), (46.02, 17.35), (45.92, 18.88),
    (45.50, 19.05), (45.20, 19.44), (44.85, 19.00), (45.10, 18.00),
    (45.18, 16.85), (45.00, 16.30), (45.25, 15.80), (44.88, 15.75),
    (44.30, 16.18), (43.80, 16.65), (43.45, 17.20), (43.05, 17.65),
    (42.75, 18.05), (42.40, 18.52), (42.38, 18.10), (42.65, 17.50),
    (42.90, 16.60), (43.10, 16.10), (43.45, 15.85), (43.85, 15.25),
    (44.35, 14.70), (44.50, 14.30), (44.75, 13.85), (45.10, 13.55),
    (45.48, 13.48), (45.45, 14.20), (45.48, 14.70), (45.42, 15.18),
    (45.55, 15.32), (45.80, 15.32), (45.88, 15.70), (46.15, 15.72),
    (46.32, 16.25),
]

# Регионы Overpass для еженедельных рынков Словении и Хорватии
SI_OSM_REGIONS: list[tuple[str, str, str]] = [
    ("SI", "SI", "45.42,13.37,46.88,16.61"),
]

HR_OSM_REGIONS: list[tuple[str, str, str]] = [
    ("HR_NORTH", "HR", "44.75,13.45,46.56,19.45"),  # Истрия, Кварнер, Загреб, Север, Славония
    ("HR_SOUTH", "HR", "42.38,14.50,44.75,18.55"),  # Далмация: Задар, Шибеник, Примоштен, Сплит, Дубровник
]

# Государственные праздники (ISO), в которые регулярные рынки и барахолки обычно закрыты
SI_HR_HOLIDAYS: dict[str, set[str]] = {
    "SI": {
        "2026-12-25", "2026-12-26",
        "2027-01-01", "2027-01-02", "2027-02-08", "2027-03-28", "2027-03-29",
        "2027-04-27", "2027-05-01", "2027-05-02", "2027-06-25", "2027-08-15",
        "2027-10-31", "2027-11-01", "2027-12-25", "2027-12-26",
    },
    "HR": {
        "2026-12-25", "2026-12-26",
        "2027-01-01", "2027-01-06", "2027-03-28", "2027-03-29",
        "2027-05-01", "2027-05-27", "2027-05-30", "2027-06-22",
        "2027-08-05", "2027-08-15", "2027-11-01", "2027-11-18",
        "2027-12-25", "2027-12-26",
    },
}

SI_CITY_COORDS: dict[str, tuple[float, float]] = {
    "ljubljana": (46.0569, 14.5058),
    "maribor": (46.5547, 15.6459),
    "celje": (46.2397, 15.2677),
    "kranj": (46.2389, 14.3556),
    "koper": (45.5481, 13.7302),
    "velenje": (46.3592, 15.1103),
    "novo mesto": (45.8040, 15.1689),
    "ptuj": (46.4200, 15.8702),
    "trbovlje": (46.1550, 15.0533),
    "kamnik": (46.2259, 14.6121),
    "jesenice": (46.4306, 14.0669),
    "nova gorica": (45.9560, 13.6484),
    "domžale": (46.1377, 14.5937),
    "domzale": (46.1377, 14.5937),
    "škofja loka": (46.1655, 14.3063),
    "skofja loka": (46.1655, 14.3063),
    "murska sobota": (46.6625, 16.1664),
    "izola": (45.5369, 13.6619),
    "piran": (45.5283, 13.5683),
    "portorož": (45.5143, 13.5921),
    "portoroz": (45.5143, 13.5921),
    "bled": (46.3683, 14.1146),
    "radovljica": (46.3444, 14.1744),
    "postojna": (45.7744, 14.2153),
    "slovenj gradec": (46.5103, 15.0806),
    "brežice": (45.9033, 15.5911),
    "brezice": (45.9033, 15.5911),
    "krško": (45.9592, 15.4917),
    "krsko": (45.9592, 15.4917),
    "vrhnika": (45.9635, 14.2948),
    "grosuplje": (45.9556, 14.6589),
    "sežana": (45.7092, 13.8733),
    "sezana": (45.7092, 13.8733),
}

SI_CITY_CANONICAL: dict[str, str] = {
    "ljubljana": "Ljubljana",
    "maribor": "Maribor",
    "celje": "Celje",
    "kranj": "Kranj",
    "koper": "Koper",
    "novo mesto": "Novo mesto",
    "nova gorica": "Nova Gorica",
    "domzale": "Domžale",
    "skofja loka": "Škofja Loka",
    "portoroz": "Portorož",
    "brezice": "Brežice",
    "krsko": "Krško",
    "sezana": "Sežana",
    "murska sobota": "Murska Sobota",
    "slovenj gradec": "Slovenj Gradec",
}

SI_PLZ2_COORDS: dict[str, tuple[float, float]] = {
    "10": (46.06, 14.51), "12": (46.15, 14.60), "13": (45.80, 14.50), "14": (46.15, 15.05),
    "20": (46.55, 15.65), "22": (46.42, 15.87), "23": (46.51, 15.08),
    "30": (46.24, 15.27), "32": (46.25, 15.40), "33": (46.36, 15.11),
    "40": (46.24, 14.36), "42": (46.35, 14.15),
    "50": (45.96, 13.65), "52": (46.00, 13.80),
    "60": (45.55, 13.73), "62": (45.70, 14.00), "63": (45.53, 13.60),
    "80": (45.80, 15.17), "82": (45.93, 15.55), "83": (45.65, 15.20),
    "90": (46.66, 16.17), "92": (46.60, 16.25),
}

HR_CITY_COORDS: dict[str, tuple[float, float]] = {
    # Центр, Север и Славония
    "zagreb": (45.8150, 15.9819),
    "velika gorica": (45.7142, 16.0752),
    "samobor": (45.8012, 15.7105),
    "zaprešić": (45.8572, 15.8050),
    "zapresic": (45.8572, 15.8050),
    "karlovac": (45.4929, 15.5553),
    "sisak": (45.4658, 16.3725),
    "varaždin": (46.3057, 16.3366),
    "varazdin": (46.3057, 16.3366),
    "čakovec": (46.3844, 16.4339),
    "cakovec": (46.3844, 16.4339),
    "koprivnica": (46.1628, 16.8275),
    "bjelovar": (45.8986, 16.8489),
    "krapina": (46.1608, 15.8789),
    "osijek": (45.5550, 18.6955),
    "slavonski brod": (45.1603, 18.0156),
    "vinkovci": (45.2883, 18.8047),
    "vukovar": (45.3511, 19.0022),
    "đakovo": (45.3083, 18.4106),
    "dakovo": (45.3083, 18.4106),
    "požega": (45.3403, 17.6853),
    "pozega": (45.3403, 17.6853),
    "virovitica": (45.8319, 17.3839),
    # Истрия и Кварнер
    "pula": (44.8666, 13.8496),
    "rovinj": (45.0812, 13.6387),
    "poreč": (45.2272, 13.5947),
    "porec": (45.2272, 13.5947),
    "umag": (45.4314, 13.5239),
    "novigrad": (45.3167, 13.5600),
    "labin": (45.0950, 14.1228),
    "pazin": (45.2403, 13.9367),
    "medulin": (44.8211, 13.9353),
    "rijeka": (45.3271, 14.4422),
    "opatija": (45.3376, 14.3052),
    "crikvenica": (45.1772, 14.6928),
    "senj": (44.9894, 14.9058),
    "krk": (45.0261, 14.5756),
    "cres": (44.9600, 14.4083),
    "mali lošinj": (44.5306, 14.4686),
    "rab": (44.7569, 14.7600),
    # Далмация
    "zadar": (44.1194, 15.2314),
    "nin": (44.2414, 15.1783),
    "biograd na moru": (43.9389, 15.4453),
    "benkovac": (44.0344, 15.6128),
    "pag": (44.4450, 15.0575),
    "šibenik": (43.7350, 15.8952),
    "sibenik": (43.7350, 15.8952),
    "vodice": (43.7608, 15.7828),
    "primošten": (43.5861, 15.9231),
    "primosten": (43.5861, 15.9231),
    "rogoznica": (43.5256, 15.9694),
    "trogir": (43.5164, 16.2502),
    "kaštela": (43.5536, 16.3489),
    "solin": (43.5439, 16.4931),
    "split": (43.5081, 16.4402),
    "omiš": (43.4447, 16.6886),
    "omis": (43.4447, 16.6886),
    "sinj": (43.7036, 16.6394),
    "makarska": (43.2969, 17.0178),
    "supetar": (43.3844, 16.5553),
    "hvar": (43.1729, 16.4411),
    "korčula": (42.9614, 17.1358),
    "korcula": (42.9614, 17.1358),
    "dubrovnik": (42.6507, 18.0944),
    "cavtat": (42.5811, 18.2181),
}

HR_CITY_CANONICAL: dict[str, str] = {
    "zagreb": "Zagreb",
    "split": "Split",
    "rijeka": "Rijeka",
    "osijek": "Osijek",
    "zadar": "Zadar",
    "pula": "Pula",
    "dubrovnik": "Dubrovnik",
    "varazdin": "Varaždin",
    "cakovec": "Čakovec",
    "sibenik": "Šibenik",
    "primosten": "Primošten",
    "porec": "Poreč",
    "zapresic": "Zaprešić",
    "dakovo": "Đakovo",
    "pozega": "Požega",
    "omis": "Omiš",
    "korcula": "Korčula",
    "velika gorica": "Velika Gorica",
    "slavonski brod": "Slavonski Brod",
    "biograd na moru": "Biograd na Moru",
    "mali lošinj": "Mali Lošinj",
}

HR_PLZ2_COORDS: dict[str, tuple[float, float]] = {
    "10": (45.82, 15.98), "20": (42.65, 18.09), "21": (43.51, 16.44),
    "22": (43.74, 15.90), "23": (44.12, 15.23), "31": (45.55, 18.70),
    "32": (45.29, 18.80), "33": (45.83, 17.38), "34": (45.34, 17.69),
    "35": (45.16, 18.02), "40": (46.38, 16.43), "42": (46.31, 16.34),
    "43": (45.90, 16.85), "44": (45.47, 16.37), "47": (45.49, 15.56),
    "48": (46.16, 16.83), "49": (46.16, 15.88), "51": (45.33, 14.44),
    "52": (44.87, 13.85), "53": (44.55, 15.37),
}

# Проверенные сезонные ярмарки Словении и Хорватии (рождественские ярмарки 2026/2027)
# (cc, city, title, venue, cat, indoor, time, start_iso, end_iso, source, url)
MANUAL_SI_HR_EVENTS: list[tuple] = [
    # Словения (SI)
    ("SI", "Ljubljana", "Praznični sejem v Ljubljani", "Prešernov trg, Breg & Kongresni trg, Ljubljana", "christmas", False, "10:00 – 22:00", "2026-11-27", "2027-01-03", "visitljubljana.com", "https://www.visitljubljana.com/"),
    ("SI", "Maribor", "Čarobni december v Mariboru", "Glavni trg & Trg Leona Štuklja, Maribor", "christmas", False, "10:00 – 21:00", "2026-11-27", "2026-12-31", "visitmaribor.si", "https://www.visitmaribor.si/"),
    ("SI", "Bled", "Zimska pravljica na Bledu", "Jezerska promenada, Bled", "christmas", False, "11:00 – 21:00", "2026-11-28", "2027-01-03", "bled.si", "https://www.bled.si/"),
    ("SI", "Celje", "Pravljično Celje — Božični sejem", "Glavni trg, Celje", "christmas", False, "10:00 – 20:00", "2026-11-28", "2026-12-31", "visitcelje.eu", "https://www.visitcelje.eu/"),
    ("SI", "Koper", "Fantazima v Kopru", "Titov trg & Carpacciov trg, Koper", "christmas", False, "11:00 – 21:00", "2026-12-05", "2027-01-03", "visitkoper.si", "https://www.visitkoper.si/"),
    # Хорватия (HR)
    ("HR", "Zagreb", "Advent u Zagrebu", "Trg bana Jelačića, Zrinjevac & Trg kralja Tomislava, Zagreb", "christmas", False, "10:00 – 23:00", "2026-11-28", "2027-01-07", "adventzagreb.hr", "https://www.adventzagreb.hr/"),
    ("HR", "Split", "Advent u Splitu", "Riva, Prokurative & Đardin, Split", "christmas", False, "10:00 – 23:00", "2026-11-28", "2027-01-06", "visitsplit.com", "https://visitsplit.com/"),
    ("HR", "Rijeka", "Rijeka Advent", "Korzo & Trsatska gradina, Rijeka", "christmas", False, "10:00 – 22:00", "2026-11-28", "2027-01-07", "visitrijeka.hr", "https://visitrijeka.hr/"),
    ("HR", "Zadar", "Advent u Zadru", "Trg Petra Zoranića & Trg pet bunara, Zadar", "christmas", False, "10:00 – 23:00", "2026-11-28", "2027-01-02", "zadar.travel", "https://zadar.travel/"),
    ("HR", "Varaždin", "Advent u Varaždinu", "Trg kralja Tomislava (Korzo) & Kapucinski trg, Varaždin", "christmas", False, "10:00 – 22:00", "2026-11-27", "2027-01-06", "adventuvarazdinu.com", "https://www.adventuvarazdinu.com/"),
    ("HR", "Osijek", "Advent u Osijeku", "Tvrđa — Trg Svetog Trojstva, Osijek", "christmas", False, "16:00 – 22:00", "2026-11-28", "2026-12-31", "tzosijek.hr", "https://www.tzosijek.hr/"),
    ("HR", "Dubrovnik", "Dubrovački zimski festival", "Stradun & Gundulićeva poljana, Dubrovnik", "christmas", False, "10:00 – 23:00", "2026-11-28", "2027-01-03", "dubrovackizimskifestival.com", "https://www.dubrovackizimskifestival.com/"),
    ("HR", "Opatija", "Najljepši Advent uz more — Opatija", "Park Angiolina & Slatina, Opatija", "christmas", False, "10:00 – 22:00", "2026-11-28", "2027-01-06", "visitopatija.com", "https://www.visitopatija.com/"),
    ("HR", "Šibenik", "Adventura Šibenik", "Perivoj Roberta Visianija, Šibenik", "christmas", False, "10:00 – 23:00", "2026-12-04", "2027-01-02", "adventura.sibenik.hr", "https://adventura.sibenik.hr/"),
    ("HR", "Pula", "Advent u Puli", "Giardini, Forum & Park grada Graza, Pula", "christmas", False, "10:00 – 22:00", "2026-11-28", "2027-01-10", "adventupuli.hr", "https://www.adventupuli.hr/"),
]

# Культовые еженедельные барахолки и городские рынки Словении и Хорватии (на 28 дней вперёд, без госпраздников)
# (cc, city, title, venue, cat, dow_0mon, time, indoor, source, url)
SI_HR_WEEKLY_EVENTS: list[tuple] = [
    # Словения (SI)
    ("SI", "Ljubljana", "Bolšji sejem Ljubljana (Sejem starin)", "Cankarjevo nabrežje, Ljubljana", "flohmarkt", 6, "08:00 – 14:00", False, "visitljubljana.com", "https://www.visitljubljana.com/"),
    ("SI", "Ljubljana", "Osrednja ljubljanska tržnica", "Vodnikov trg & Pogačarjev trg, Ljubljana", "farmers", 5, "", False, "visitljubljana.com", "https://www.visitljubljana.com/"),
    ("SI", "Ljubljana", "Ekološka tržnica Ljubljana", "Pogačarjev trg, Ljubljana", "farmers", 5, "", False, "visitljubljana.com", "https://www.visitljubljana.com/"),
    ("SI", "Maribor", "Bolšji sejem Maribor (Tezno)", "Tržaška cesta (Tezno), Maribor", "flohmarkt", 6, "", False, "visitmaribor.si", "https://www.visitmaribor.si/"),
    ("SI", "Maribor", "Osrednja mariborska tržnica", "Vodnikov trg, Maribor", "farmers", 5, "", False, "visitmaribor.si", "https://www.visitmaribor.si/"),
    ("SI", "Celje", "Mestna tržnica Celje", "Linhartova ulica, Celje", "farmers", 5, "", False, "visitcelje.eu", "https://www.visitcelje.eu/"),
    ("SI", "Koper", "Mestna tržnica Koper", "Pristaniška ulica, Koper", "farmers", 5, "", False, "visitkoper.si", "https://www.visitkoper.si/"),
    ("SI", "Kranj", "Mestna tržnica Kranj", "Glavni trg, Kranj", "farmers", 5, "", False, "visitkranj.com", "https://www.visitkranj.com/"),
    ("SI", "Ptuj", "Mestna tržnica Ptuj", "Slomškova ulica, Ptuj", "farmers", 5, "", False, "visitptuj.eu", "https://visitptuj.eu/"),
    ("SI", "Novo mesto", "Kmečka tržnica Novo mesto", "Glavni trg, Novo mesto", "farmers", 5, "", False, "visitnovomesto.si", "https://www.visitnovomesto.si/"),
    ("SI", "Nova Gorica", "Tržnica Nova Gorica", "Ulica Tolminskih puntarjev, Nova Gorica", "farmers", 5, "", False, "vipavskadolina.si", ""),
    # Хорватия (HR)
    ("HR", "Zagreb", "Sajam Hrelić (Jakuševec)", "Sajmišna cesta, Jakuševec, Zagreb", "flohmarkt", 2, "07:00 – 15:00", False, "sajam-jakusevec.hr", "https://www.sajam-jakusevec.hr/"),
    ("HR", "Zagreb", "Sajam Hrelić (Jakuševec)", "Sajmišna cesta, Jakuševec, Zagreb", "flohmarkt", 6, "07:00 – 15:00", False, "sajam-jakusevec.hr", "https://www.sajam-jakusevec.hr/"),
    ("HR", "Zagreb", "Sajam antikviteta — Britanski trg (Britanac)", "Britanski trg, Zagreb", "flohmarkt", 6, "08:00 – 14:00", False, "infozagreb.hr", "https://www.infozagreb.hr/"),
    ("HR", "Zagreb", "Tržnica Dolac", "Dolac 9, Zagreb", "farmers", 5, "", False, "trznice-zg.hr", "https://www.trznice-zg.hr/"),
    ("HR", "Zagreb", "Trešnjevački plac", "Trešnjevački trg, Zagreb", "farmers", 5, "", False, "trznice-zg.hr", "https://www.trznice-zg.hr/"),
    ("HR", "Split", "Stari Pazar (Glavna tržnica Split)", "Stari pazar, Split", "farmers", 5, "", False, "visitsplit.com", "https://visitsplit.com/"),
    ("HR", "Split", "Sajam automobila i buvljak Split (TTTS)", "TTTS Stobreč, Split", "flohmarkt", 6, "", False, "visitsplit.com", ""),
    ("HR", "Rijeka", "Glavna tržnica Rijeka (Placa)", "Ulica Vatroslava Lisinskog, Rijeka", "farmers", 5, "", False, "visitrijeka.hr", "https://visitrijeka.hr/"),
    ("HR", "Rijeka", "Buvljak Preluk", "Preluk, Rijeka", "flohmarkt", 6, "", False, "visitrijeka.hr", ""),
    ("HR", "Osijek", "Autopija Osijek (Buvljak)", "Ulica sv. Leopolda Bogdana Mandića, Osijek", "flohmarkt", 6, "", False, "tzosijek.hr", ""),
    ("HR", "Osijek", "Glavna tržnica Osijek", "Gajev trg, Osijek", "farmers", 5, "", False, "tzosijek.hr", "https://www.tzosijek.hr/"),
    ("HR", "Zadar", "Gradska tržnica Zadar (Pijaca)", "Ulica Pod bedemom, Zadar", "farmers", 5, "", False, "zadar.travel", "https://zadar.travel/"),
    ("HR", "Pula", "Gradska tržnica Pula", "Narodni trg, Pula", "farmers", 5, "", False, "pulainfo.hr", "https://www.pulainfo.hr/"),
    ("HR", "Rovinj", "Tržnica Rovinj", "Trg Valdibora, Rovinj", "farmers", 5, "", False, "rovinj-tourism.com", "https://www.rovinj-tourism.com/"),
    ("HR", "Poreč", "Gradska tržnica Poreč", "Ulica Nikole Tesle, Poreč", "farmers", 5, "", False, "myporec.com", "https://www.myporec.com/"),
    ("HR", "Šibenik", "Gradska tržnica Šibenik", "Stube Petra Kačića Miošića, Šibenik", "farmers", 5, "", False, "sibenik-tourism.hr", "https://www.sibenik-tourism.hr/"),
    ("HR", "Trogir", "Gradska tržnica Trogir", "Ulica bana Josipa Jelačića, Trogir", "farmers", 5, "", False, "visittrogir.hr", "https://www.visittrogir.hr/"),
    ("HR", "Makarska", "Gradska tržnica Makarska", "Trg fra Andrije Kačića Miošića, Makarska", "farmers", 5, "", False, "makarska-info.hr", "https://www.makarska-info.hr/"),
    ("HR", "Dubrovnik", "Tržnica Gundulićeva poljana", "Gundulićeva poljana, Dubrovnik", "farmers", 5, "", False, "tzdubrovnik.hr", "https://tzdubrovnik.hr/"),
    ("HR", "Dubrovnik", "Tržnica Gruž", "Obala Stjepana Radića, Dubrovnik", "farmers", 5, "", False, "tzdubrovnik.hr", "https://tzdubrovnik.hr/"),
    ("HR", "Varaždin", "Gradska tržnica Varaždin (Plac)", "Augusta Šenoe 12, Varaždin", "farmers", 5, "", False, "tourism-varazdin.hr", "https://www.tourism-varazdin.hr/"),
    ("HR", "Karlovac", "Gradska tržnica Karlovac", "Trg Josipa Broza, Karlovac", "farmers", 5, "", False, "visitkarlovac.hr", "https://visitkarlovac.hr/"),
    ("HR", "Samobor", "Samoborski plac", "Ulica svete Ane, Samobor", "farmers", 5, "", False, "samobor.hr", "https://www.samobor.hr/"),
]

# Живые веб-источники Словении и Хорватии: (cc, default_cat, url)
SI_HR_SOURCES: list[tuple[str, str, str]] = [
    ("SI", "flohmarkt", "https://manjjevec.si/koledar_dogodkov/"),
    ("HR", "fair", "https://www.agroklub.com/raspored-sajmova/"),
]

# Дополнительные еженедельные рынки Словении и Хорватии
SI_HR_WEEKLY_EVENTS.extend([
    ("SI", "Celje", "Bolšji sejem Celje", "Središče mesta, Celje", "flohmarkt", 5, "", False, "slovenia.info", "https://www.slovenia.info/sl/zgodbe/obiscite-bolsje-sejme-v-sloveniji"),
    ("SI", "Velenje", "Mestna tržnica Velenje", "Ploščad Centra Nova, Velenje", "farmers", 5, "", False, "velenje.si", ""),
    ("SI", "Kamnik", "Tržnica Kamnik", "Glavni trg, Kamnik", "farmers", 5, "", False, "visitkamnik.com", ""),
    ("SI", "Škofja Loka", "Tržnica Škofja Loka", "Mestni trg, Škofja Loka", "farmers", 5, "", False, "visitskofjaloka.si", ""),
    ("SI", "Murska Sobota", "Mestna tržnica Murska Sobota", "Trg zmage, Murska Sobota", "farmers", 5, "", False, "visitpomurje.eu", ""),
    ("HR", "Velika Gorica", "Gradska tržnica Velika Gorica", "Trg kralja Tomislava, Velika Gorica", "farmers", 5, "", False, "tzvg.hr", ""),
    ("HR", "Čakovec", "Gradska tržnica Čakovec", "Valenta Morandinija, Čakovec", "farmers", 5, "", False, "visitcakovec.com", ""),
    ("HR", "Koprivnica", "Gradska tržnica Koprivnica", "Trg mladosti, Koprivnica", "farmers", 5, "", False, "koprivnicatourism.com", ""),
    ("HR", "Bjelovar", "Gradska tržnica Bjelovar", "Šetalište dr. Ivše Lebovića, Bjelovar", "farmers", 5, "", False, "bjelovar.hr", ""),
    ("HR", "Sisak", "Gradska tržnica Sisak (Kontroba)", "Ivana Kukuljevića Sakcinskog, Sisak", "farmers", 5, "", False, "sisakturist.com", ""),
    ("HR", "Slavonski Brod", "Gradska tržnica Slavonski Brod", "Ulica Andrije Štampara, Slavonski Brod", "farmers", 5, "", False, "tzgsb.hr", ""),
    ("HR", "Vinkovci", "Gradska tržnica Vinkovci", "Reljkovićeva ulica, Vinkovci", "farmers", 5, "", False, "visitvinkovci.com", ""),
    ("HR", "Đakovo", "Gradska tržnica Đakovo", "Ulica kralja Tomislava, Đakovo", "farmers", 5, "", False, "tzdjakovo.eu", ""),
    ("HR", "Umag", "Gradska tržnica Umag", "Ulica 1. svibnja, Umag", "farmers", 5, "", False, "coloursofistria.com", ""),
    ("HR", "Labin", "Gradska tržnica Labin", "Zelenice, Labin", "farmers", 5, "", False, "rabac-labin.com", ""),
    ("HR", "Krk", "Tržnica Krk", "Trg bana Josipa Jelačića, Krk", "farmers", 5, "", False, "tz-krk.hr", ""),
    ("HR", "Vodice", "Gradska tržnica Vodice", "Obala Vladimira Nazora, Vodice", "farmers", 5, "", False, "vodice.hr", ""),
    ("HR", "Omiš", "Gradska tržnica Omiš", "Fošal, Omiš", "farmers", 5, "", False, "visitomis.hr", ""),
])

# Ежемесячные антикварные ярмарки и блошиные рынки Словении и Хорватии (на 60 дней вперёд)
# (cc, city, title, venue, cat, week_rule, dow_0mon, time, indoor, source, url)
SI_HR_MONTHLY_EVENTS: list[tuple] = [
    ("SI", "Radovljica", "Sejem starin v Radovljici", "Linhartov trg, Radovljica", "flohmarkt", 1, 6, "", False, "slovenia.info", "https://www.slovenia.info/sl/zgodbe/obiscite-bolsje-sejme-v-sloveniji"),
    ("SI", "Piran", "Sejem starin, domače obrti in darov narave Piran", "Tartinijev trg, Piran", "flohmarkt", -1, 5, "", False, "slovenia.info", "https://www.slovenia.info/sl/zgodbe/obiscite-bolsje-sejme-v-sloveniji"),
    ("SI", "Kranj", "Bolšji sejem Kranj", "Staro mestno jedro, Kranj", "flohmarkt", 2, 5, "", False, "slovenia.info", "https://www.slovenia.info/sl/zgodbe/obiscite-bolsje-sejme-v-sloveniji"),
    ("SI", "Izola", "Sejem starin in domače obrti Izola", "Trg Lonka & Park Pietro Coppo, Izola", "flohmarkt", 2, 5, "", False, "slovenia.info", "https://www.slovenia.info/sl/zgodbe/obiscite-bolsje-sejme-v-sloveniji"),
    ("SI", "Nova Gorica", "Goriški bolšji sejem", "Nova Gorica", "flohmarkt", 2, 5, "", False, "manjjevec.si", "https://manjjevec.si/koledar_dogodkov/"),
    ("HR", "Osijek", "Sajam antikviteta Osijek", "Tvrđa — Trg Svetog Trojstva, Osijek", "flohmarkt", 1, 5, "09:00 – 14:00", False, "tzosijek.hr", "https://www.tzosijek.hr/"),
]

# Ежемесячные ярмарки по фиксированному числу месяца (на 60 дней вперёд)
# (cc, city, title, venue, cat, day_of_month, time, indoor, source, url)
SI_HR_FIXED_DAY_EVENTS: list[tuple] = [
    ("HR", "Benkovac", "Benkovački sajam", "Sajmište Benkovac, Benkovac", "fair", 10, "07:00 – 15:00", False, "benkovac.hr", "https://benkovac.hr/o-benkovcu/sajam.html"),
]
