# MarktRadar

> Это не просто поиск праздничных ярмарок. MarktRadar — универсальный радар рынков, барахолок и мероприятий.

**Сайт:** [berloga-lab.github.io/afisha](https://berloga-lab.github.io/afisha/)

Веб-приложение (PWA) с автоматическим сбором, очисткой и валидацией базы барахолок, антикварных бурз, фермерских, ремесленных, сезонных и рождественских рынков в Европе (~11 000+ событий). Работает полностью на статическом хостинге **GitHub Pages** с автоматическим обновлением через **GitHub Actions**.

---

## Покрытые страны и основные источники

Данные хранятся раздельно по странам (шарды `data/<cc>.json` + индекс `data/manifest.json`) и подгружаются в браузер только для нужного региона:

| Код | Страна | Модуль сборщика | Шард данных | Ключевые источники |
| :--- | :--- | :--- | :--- | :--- |
| 🇩🇪 `DE` | Германия | `scrapers/countries/de.py` + `de_data.py` | `data/de.json` | `meine-flohmarkt-termine.de`, `krencky24.de`, `marktcom.de`, `christkindlmaerkte.com`, `braunsmaerkte.de`, городские афиши, OpenStreetMap |
| 🇳🇱 `NL` | Нидерланды | `scrapers/countries/benelux.py` + `benelux_data.py` | `data/nl.json` | `rommelmarkten.nl`, `vlooienmarktenkalender.nl`, `kerstmarkten.net`, `uitzinnig.nl`, `kraam-huren.nl`, `najaarsmarkten.nl`, `das-andere-holland.de`, OpenStreetMap |
| 🇧🇪 `BE` | Бельгия | `scrapers/countries/benelux.py` + `benelux_data.py` | `data/be.json` | `rommelmarkten.be`, `quefaire.be`, `kerstmarkten.net`, городские рождественские порталы, OpenStreetMap |
| 🇱🇺 `LU` | Люксембург | `scrapers/countries/benelux.py` + `benelux_data.py` | `data/lu.json` | `vdl.lu`, `esch.lu`, `differdange.lu`, OpenStreetMap |
| 🇨🇿 `CZ` | Чехия | `scrapers/countries/cz_sk.py` + `cz_sk_data.py` | `data/cz.json` | `ceskotvori.cz`, `antikport.cz` (на 3 месяца вперёд), `mapafarem.cz` (все 14 краёв), `hobbyvystaviste.cz`, `stankar.cz`, `kudyznudy.cz`, `burzavhradci.cz`, `zberatelom.sk`, `blesitrhy.cz`, `antiktrhy.cz`, `farmarsketrziste.cz`, OpenStreetMap |
| 🇸🇰 `SK` | Словакия | `scrapers/countries/cz_sk.py` + `cz_sk_data.py` | `data/sk.json` | `trhovka.sk`, `antikmedia.sk`, `zberatelom.sk`, `burzoblsak.sk`, `citylife.sk`, `staratrznica.sk`, `gopresov.sk`, `folklorfest.sk`, OpenStreetMap |

---

## Возможности приложения (`index.html`)

* **8 языков интерфейса:** 🇷🇺 RU, 🇺🇦 UA, 🇩🇪 DE, 🇳🇱 NL, 🇫🇷 FR, 🇨🇿 CS, 🇸🇰 SK, 🇬🇧 EN (автоопределение языка браузера, склонения и локализованные описания событий).
* **6 категорий + избранное:** Барахолки (`flohmarkt`), Детские (`kids`), Фермерские (`farmers`), Ремесленники (`craft`), Рождество (`christmas`), Ярмарки (`fair`), вкладка **«Поедем»** (хранится в `localStorage`) и кнопка добавления своих событий (**«+ Своё»**).
* **Поиск и география:** поиск по городу, почтовому индексу (PLZ / PSČ) или GPS, гибкий радиус (от 5 до 150 км или «Без лимита» с авторасширением при выборе удалённой страны), фильтры по стране, периоду, произвольному диапазону дат, дням недели и крытым площадкам.
* **Карта, синхронные счётчики и маршруты:** интерактивная карта на Leaflet с кластеризацией маркеров (`MarkerCluster`), единым подсчётом карточек на кнопках **«Показать»**, **«Список»** и **«На карте»** (без наложения дублей-пинов), выводом дополнительных дат прямо в попапе маркера и построением маршрута в Google Maps в один клик.
* **Адаптивное оформление по странам:** при выборе страны в фильтре фон плавно переключается на тёмный градиент в цветах флага выбранной страны (`DE`, `NL`, `BE`, `LU`, `CZ`, `SK`) с карточками в стиле матового стекла.
* **Умная группировка:** рождественские ярмарки внутри одного города собираются в единую карточку со списком площадок (`spots`), а повторяющиеся даты одного рынка компактно объединяются в строку «Ещё даты».
* **PWA и приватность:** поддерживается установка на главный экран смартфона (`manifest.json`), лёгкая аналитика посещений через GoatCounter без сторонних cookie.

---

## Обработка данных и защита от мусора

* **Полигональная фильтрация границ:** точки из OpenStreetMap Overpass проверяются по полигонам стран (`NL`, `BE`, `LU`, `CZ`, `SK`), чтобы в выдачу не попадали приграничные города из неподключённых соседних стран.
* **Поддержка локальных форматов дат:** ядро `scrapers/core.py` распознаёт немецкие, нидерландские, французские, чешские и словацкие форматы, включая даты с пробелами после точек (`20. 11. 2027`, `28. 11. – 31. 12. 2026`).
* **Фильтрация нерелевантного контента:** на общих городских афишах (`gopresov.sk`, `citylife.sk`, `folklorfest.sk` и др.) отсекаются концерты, кино, театр, выставки и баннеры, оставляя только реальные рынки, ярмарки и бурзы.
* **Автопоиск новых площадок:** после сбора скрапер анализирует внешние ссылки со стартовых страниц всех 6 стран (`DE/NL/BE/LU/CZ/SK`) и сохраняет живые кандидаты с будущими датами в `discovered_sources.json`.

---

## Архитектура репозитория

```text
afisha/
├── index.html                      # Фронтенд (SPA / PWA, карта, фильтры, i18n)
├── manifest.json                   # PWA-манифест приложения (иконки и имя)
├── scraper.py                      # Точка входа сборщика (CLI и общий пайплайн)
├── check_events.py                 # Автоматическая валидация шардов data/ и events.json
├── scrapers/
│   ├── __init__.py                 # Инициализация пакета scrapers
│   ├── core.py                     # Ядро: HTTP, даты, классификатор, геокодер, OSM Overpass, дедупликация, экспорт шардов
│   └── countries/
│       ├── __init__.py             # Реестр подключённых стран (get_collectors)
│       ├── de.py / de_data.py      # Германия
│       ├── benelux.py / benelux_data.py  # Нидерланды, Бельгия, Люксембург
│       └── cz_sk.py / cz_sk_data.py      # Чехия и Словакия
├── data/
│   ├── manifest.json               # Индекс всех шардов, счётчики и координатные рамки стран
│   └── de.json / nl.json / be.json / lu.json / cz.json / sk.json
├── events.json                     # Резервный объединённый файл для обратной совместимости
├── geo_cache.json                  # Кэш геокодинга и переводов
├── osm_markets_cache.json          # Недельный кэш регулярных рынков OpenStreetMap
├── discovered_sources.json         # Автоматически найденные кандидаты новых площадок
└── .github/workflows/update.yml    # GitHub Actions: сбор, валидация и коммит
```

---

## Запуск скрапера и проверки

Установка зависимостей (Python 3.11+):

```bash
pip install requests beautifulsoup4
```

Основные команды:

```bash
# Полный сбор всех подключённых стран -> data/*.json + data/manifest.json + events.json
python scraper.py

# Частичный сбор выбранных стран (остальные шарды в data/ сохраняются)
python scraper.py --countries cz,sk

# Разложить существующий events.json по шардам data/ без сетевых запросов
python scraper.py --split-only

# Автоматическая приёмка базы (код возврата 1 блокирует коммит в Actions)
python check_events.py data /tmp/prev_events.json
```

### Автообновление (GitHub Actions)

Workflow `.github/workflows/update.yml` запускается автоматически **по понедельникам, средам и субботам в 06:00 UTC** (`0 6 * * 1,3,6`), а также вручную через **Actions → Update MarktRadar → Run workflow**:

1. Делает резервную копию прошлого `events.json` для контроля просадок.
2. Запускает `python scraper.py` (собирает все страны, обновляет OSM-рынки, раскладывает шарды в `data/`).
3. Прогоняет `python check_events.py` — проверяет целостность шардов, границы стран, кодировку, дубли ID, даты, мусорные заголовки и резкие падения базы (>30%).
4. Коммитит обновлённые данные и файлы кэша обратно в `main`.

---

## Как подключить новую страну

1. Создайте файлы `scrapers/countries/<region>.py` и `scrapers/countries/<region>_data.py` с координатами городов, префиксами индексов, полигоном границ, OSM-регионом и функцией `collect_<cc>(today, max_date, source_stats)`.
2. Вызовите `register_country("<CC>", config, polygon=..., osm_regions=...)` при импорте модуля — страна автоматически попадёт в `COUNTRY_CONFIG`, геокодер, OSM-сборщик и экспорт шардов.
3. Зарегистрируйте сборщик в `scrapers/countries/__init__.py` внутри `get_collectors()`.
4. При необходимости добавьте названия месяцев, рыночную лексику и стартовые домены в `scrapers/core.py`, а календарные домены — в `SHARED_URL_ALLOW_PREFIXES` в `check_events.py`.
5. В `index.html` добавьте страну в `countrySelect`, `I18N`, `COUNTRY_FLAGS`, `COUNTRY_NAMES`, `themeColors`, CSS-фон `body[data-country="<CC>"]::before` и крупные города в `CITY_DIRECTORY`.
