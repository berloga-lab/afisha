MarktRadar (berloga-lab/afisha) — паспорт проекта

Состояние на 16 декабря 2026 г. Репозиторий: github.com/berloga-lab/afisha · сайт: berloga-lab.github.io/afisha · автообновление: GitHub Actions Update Afisha NRW · центр по умолчанию: Senden (PLZ 48308) · языки: RU, UA, DE, NL.

1. Назначение

Лёгкое мобильное веб-приложение (PWA) для поиска блошиных рынков, антикварных базаров, городских праздников и рождественских ярмарок. Охват: 94 зоны PLZ2 Германии и 12 провинций Нидерландов.

Файл	Роль
index.html	SPA-клиент (Tailwind CDN, Leaflet, MarkerCluster, i18n, фильтры, избранное в LocalStorage)
scraper.py	ETL: requests + BeautifulSoup, антиспам, геокодинг, нормализация, дедупликация, экспорт
check_events.py	Автоматическая приёмка events.json (см. п. 5), запускается после scraper.py
events.json	Итоговая БД: 5 670 событий (DE 5 044, NL 626), ~1,85 МБ, компактный JSON
geo_cache.json	Кэш геокоординат (Nominatim) и топонимов
discovered_sources.json	Кандидаты в новые источники
manifest.json	PWA-манифест (без агрессивного Service Worker)

2. Формат events.json

Верхний уровень: updated_at, region, source_health, discovered_candidates_count, events.

Событие: id, country (DE|NL), title, category (flohmarkt|christmas|fair), city, venue, date, endDate?, time, indoor, lat, lng, dk, source, u?, org?, free?.

• dk — код шаблона описания (floh, xmas, fair, antik, women, model, kids, design, night, vinyl, books, xmas_music, carnival); текст строится на клиенте.
• time — "HH:MM – HH:MM", "HH:MM+" (известно только начало) или "" (время неизвестно). Клиент выводит «время уточняйте» / «с 08:00» / «ab 08:00» / «vanaf 08:00» по языку. Придуманных значений по умолчанию больше нет.
• u — ссылка на страницу события без схемы (www.marktcom.de/veranstaltung/…), клиент добавляет https://. Заполняется для marktcom.de, meine-flohmarkt-termine.de, krencky24.de; ссылка берётся только если в блоке она однозначна (event_link()), иначе поля нет.
• source_health — по каждой группе источников: ok_urls, total_urls, raw_found.

3. Источники

Германия: krencky24.de (94 PLZ), marktcom.de (94 PLZ2 + добор секторов вокруг Зендена + weihnachtsmaerkte), meine-flohmarkt-termine.de (94 PLZ2 + weihnachtsmarkt), braunsmaerkte.de, christkindlmaerkte.com (16 земель), муниципальные календари 18 городов Мюнстерланда (JS-рендеринг, отдача минимальна: 51 URL → 11 записей).

Нидерланды: uitzinnig.nl (12 провинций), rommelmarkten.nl, vlooienmarktenkalender.nl, donevents.nl, animo-vlooienmarkten.nl, snuffelmarkt.nl, mikado-markten.nl, org-buro-vitalis.nl, bb-evenementen.nl, kerstmarkten.net, kerststadvalkenburg.nl, das-andere-holland.de, kraam-huren.nl и zwartemarkten.nl (фильтр nl_market_strict), MANUAL_NL_EVENTS.

Факт по NL на 16.12.2026: 626 событий, 582 из них в радиусе 150 км от Amsterdam (проблема «2 события» от 15.12 решена). Севернее 52,9° с.ш. только 43 события (Groningen — 4).

4. Ключевые технические решения

Модуль	Решение
HTTP	Автоопределение UTF-8 в http_get() при отсутствии charset
Города	CITY_STOP_RE + CITY_STEM_RE (основы Floh/Trödel/Schwarzm/Veranstalt…: прежний \b не ловил «Flohmarkt») + collapse_city_tail() для marktcom/mft/krencky/brauns (хвосты «am Main», «an der Saale», «(Bergstraße)» сохраняются)
Время	parse_time() возвращает интервал, HH:MM+ или пустую строку; default_time игнорируется
Антиспам	HARD_SPAM_KEYWORDS + CONTEXT_SPAM_KEYWORDS с пропуском по EXPLICIT_MARKET_TITLE_RE
Схема	Компактный JSON, описания по кодам dk
Геокодер	Раздельные CITY_COORDS (DE) и NL_CITY_COORDS; контроль дистанции по PLZ до 115 км; лимиты Nominatim 180 city / 30 street
Дедупликация	2 прохода: по фингерпринту, затем кросс-источники через _distinctive_tokens()

5. Приёмка (автоматизирована: python check_events.py events.json [prev_events.json])

Критические (код возврата 1): <3 000 событий; mojibake; дубли id; координаты вне страны; endDate < date; больше 5 грязных названий городов; русское «с» в time; падение источника >30% относительно предыдущего файла.
Предупреждения: прошедшие события; одно и то же время у >30% событий.
Ручная выборка остаётся: Bremen (раздельные Bremer Weihnachtsmarkt и Schlachte-Zauber), Aurich (дистанция ~0 км), фильтр «Сегодня» на 4 языках.

6. Клиент (index.html)

Табы «Все / Барахолки / Рождество / Ярмарки / Поедем»; центр по CITY_DIRECTORY + запасной поиск Nominatim (city/town/village); радиус 5–150 км, ROAD_FACTOR = 1.3; фильтры страны, дат, дней недели, крытых; список/карта, пагинация по 60, маршруты Google Maps, Web Share. Время карточки: formatEventTime() (ключи i18n timeUnknown, timeFrom). Интерфейс (16.12.2026): «Поедем» вынесена из прокручиваемых вкладок и всегда видна (⭐ + счётчик), у вкладок справа затухание; ползунок радиуса перенесён в панель «Фильтры», в свёрнутом виде под кнопкой — строка активных фильтров; все активные фильтры оранжевые; даты диапазона короткие («16–19 дек», «16.–19.12.»); иконка даты — встроенный SVG; общие шаблоны описаний (floh/xmas/fair) не показываются; «Источник» — ссылка на событие, если есть u; ползунок перерисовывает список через requestAnimationFrame.

7. Известные проблемы

• Нет порога деградации источников в самом workflow: подключить check_events.py с предыдущим events.json.
• marktcom: открывается 220 из 322 URL, mft — 204 из 304, NL — 36 из 47.
• В «Рождество» попадают выставки и садовые центры (New Voices IV, Intratuin, Tuincentrum Daniels, Amsterdam Light Festival) — добавить в HARD_SPAM_KEYWORDS или переклассифицировать.
• 259 из 395 нидерландских барахолок приходят из каталогов аренды стендов (kraam-huren.nl, zwartemarkten.nl) — выборочно проверить качество.
• Муниципальные календари практически не дают данных.
• Ссылки u пока только у трёх немецких источников (нидерландские и christkindlmaerkte.com — без ссылки); привязка не проверялась на живых страницах — после первого прогона открыть несколько карточек и сверить. check_events.py предупреждает, если одна ссылка стоит у более чем 3 событий.

8. Бэклог

1. Северные провинции NL (Groningen, Friesland).
2. Весенняя ревизия категории «Ярмарки» (Kirmes, Frühlingsmarkt) в 2027 г.
3. GoatCounter: раскомментировать скрипт в index.html и подставить код сайта.
4. Подключить check_events.py шагом в workflow.
5. Не добавлять headless-браузеры (Playwright/Puppeteer) — архитектура остаётся на requests.

9. Передача контекста

Для новой сессии достаточно этого паспорта плюс актуальные scraper.py, index.html, events.json.
