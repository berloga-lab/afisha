# MarktRadar

> Это не просто поиск праздничных ярмарок. MarktRadar — универсальный радар рынков, барахолок и мероприятий.

**Сайт:** [berloga-lab.github.io/afisha](https://berloga-lab.github.io/afisha/)

Веб-приложение (PWA) с автоматическим сбором и проверкой базы барахолок, антикварных бурз, фермерских, ремесленных, сезонных и рождественских рынков в Европе. Работает полностью на статическом хостинге **GitHub Pages** с автоматическим обновлением через **GitHub Actions**.

---

## Покрытые страны

Данные хранятся раздельно по странам (шарды `data/<cc>.json`) и подгружаются в браузер только для нужного региона:

| Код | Страна | Модуль сборщика | Шард данных |
| :--- | :--- | :--- | :--- |
| 🇩🇪 `DE` | Германия | `scrapers/countries/de.py` + `de_data.py` | `data/de.json` |
| 🇳🇱 `NL` | Нидерланды | `scrapers/countries/benelux.py` + `benelux_data.py` | `data/nl.json` |
| 🇧🇪 `BE` | Бельгия | `scrapers/countries/benelux.py` + `benelux_data.py` | `data/be.json` |
| 🇱🇺 `LU` | Люксембург | `scrapers/countries/benelux.py` + `benelux_data.py` | `data/lu.json` |
| 🇨🇿 `CZ` | Чехия | `scrapers/countries/cz_sk.py` + `cz_sk_data.py` | `data/cz.json` |
| 🇸🇰 `SK` | Словакия | `scrapers/countries/cz_sk.py` + `cz_sk_data.py` | `data/sk.json` |

---

## Возможности приложения (`index.html`)

* **8 языков интерфейса:** 🇷🇺 RU, 🇺🇦 UA, 🇩🇪 DE, 🇳🇱 NL, 🇫🇷 FR, 🇨🇿 CS, 🇸🇰 SK, 🇬🇧 EN (включая автоопределение языка браузера, склонения и локализованные описания событий).
* **6 категорий + избранное:** Барахолки (`flohmarkt`), Детские (`kids`), Фермерские (`farmers`), Ремесленники (`craft`), Рождество (`christmas`), Ярмарки (`fair`), вкладка **«Поедем»** (сохраняется в `localStorage`) и добавление своих событий (**«+ Своё»**).
* **Поиск и география:** поиск по городу, индексу (PLZ / PSČ) или GPS, гибкий радиус (от 5 до 150 км или без лимита), фильтр по стране, периоду, дням недели и крытым площадкам.
* **Карта и маршруты:** интерактивная карта на Leaflet с кластеризацией маркеров (`MarkerCluster`) и построением маршрута в Google Maps в один клик.
* **Адаптивное оформление по странам:** при выборе страны в фильтре фон плавно переключается на тёмный градиент в цветах флага выбранной страны (`DE`, `NL`, `BE`, `LU`, `CZ`, `SK`) с карточками в стиле матового стекла.
* **Умная группировка:** рождественские ярмарки внутри одного города собираются в единую карточку со списком площадок, а повторяющиеся даты одной барахолки компактно объединяются.
* **PWA и приватность:** поддерживается установка на главный экран смартфона (`manifest.json`), аналитика посещений через GoatCounter без сторонних cookie.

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
│   ├── de.json / nl.json / be.json / lu.json / cz.json / sk.json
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
3. Прогоняет `python check_events.py data /tmp/prev_events.json` — проверяет целостность шардов, границы стран, кодировку, дубли ID, даты, мусорные заголовки и резкие падения базы (>30%).
4. Коммитит обновлённые `data/`, `events.json` и файлы кэша обратно в `main`.

---

## Как подключить новую страну

1. Создайте файлы `scrapers/countries/<region>.py` и `scrapers/countries/<region>_data.py` с координатами городов, префиксами индексов, полигоном границ, OSM-регионом и функцией `collect_<cc>(today, max_date, source_stats)`.
2. Вызовите `register_country("<CC>", config, polygon=..., osm_regions=...)` при импорте модуля — страна автоматически попадёт в `COUNTRY_CONFIG`, геокодер, OSM-сборщик и экспорт шардов.
3. Зарегистрируйте сборщик в `scrapers/countries/__init__.py` внутри `get_collectors()`.
4. При необходимости добавьте названия месяцев и рыночную лексику в `scrapers/core.py`, а календарные домены — в `SHARED_URL_ALLOW_PREFIXES` в `check_events.py`.
5. В `index.html` добавьте страну в `countrySelect`, `I18N`, `COUNTRY_FLAGS`, `COUNTRY_NAMES`, `themeColors`, CSS-фон `body[data-country="<CC>"]::before` и крупные города в `CITY_DIRECTORY`.
