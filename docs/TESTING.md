# Тестирование

## Запуск

```text
python -m unittest discover -s tests -t .                 все тесты
set QT_QPA_PLATFORM=offscreen                              GUI без дисплея (Linux: export ...)
python -m unittest tests.test_change2 tests.test_tiled -v  отдельные модули
ruff check .
```

Итоги прогона 2.1.0-rc.2: 634 теста — Windows OK (4 пропуска, PyQGIS в одном процессе), Linux/Docker Ubuntu 24.04 OK (7 пропусков); подробности, время и среда — в `Reports/TEST_REPORT.md` комплекта поставки. Прогон 2.1.0-rc.1 — 633 теста, 2.0.0-rc.3 — 596. Исторические итоги RC — `results/tests_*.txt`. Полный и приёмочный прогоны 2.0.0-rc.2 не выполнялись.

Уровни испытаний, назначение всех модулей, соответствие CT-01…CT-35 и E2E-01…E2E-10 и команды — в [TEST_PROGRAM.md](TEST_PROGRAM.md).

## Принципы

- Все автоматические проверки — на **синтетических** данных с известным эталоном и фиксированными seed; реальные исторические карты не использовались.
- Внешняя сеть в тестах не используется. AI-провайдеры (OpenAI-совместимые, Ollama, Anthropic, Gemini) и сетевые карты проверяются локальным HTTP-сервером (`tests/http_fake.py`, только 127.0.0.1): сценарий задаётся первым сегментом пути, сервер записывает полученные запросы (путь, заголовки, тело) для проверки. Это проверка протокола, **не живого сервиса**.
- Тесты, которым нужна недоступная среда, пропускаются с причиной (`skipUnless`): сверка Native/QGIS (`test_qgis_runner.test_subprocess_qgis_matches_native`) без QGIS не выполняется, а отчёт CT-35 получает статус `BLOCKED`, но не подменяется Native.

## Тестовые модули 2.0

| Модуль | Что проверяется |
|---|---|
| `test_project_ops` | перенос в каталог с кириллицей, восстановление после сбоя, Undo/Redo, `.bak`, архив `.czpkg` (traversal, ссылки, хеши), relink |
| `test_io_adapters` | CSV/KML/SHP/GPKG/GeoJSON, CRS, каталог источников, GeoTIFF с CRS и NoData (CT-01, CT-02, CT-03, CT-21) |
| `test_vector_ops` | фильтры, выбор, пересечение, буфер в метрах, измерения |
| `test_registration2` | affine/homography, fit/holdout RMSE, диагностика (CT-04, CT-11, CT-12) |
| `test_change2` | метод `robust` на синтетических эталонах (CT-05, CT-13) |
| `test_tiled` | совпадение блочного и монолитного результата, отмена удаляет незавершённые файлы (CT-24) |
| `test_semantics` | эвристическое выделение объектов, метрики (CT-06/CT-14) |
| `test_editing` | правки отдельно от предсказания, Undo/Redo, сохранение (CT-15/CT-25) |
| `test_tracking` | три эпохи с известными событиями (CT-23) |
| `test_statistics` | ROI по валидной области, DBSCAN, k-means, экспорт |
| `test_forecast` | хронологическое разделение, сравнение с naive, отказ (CT-20) |
| `test_batch` | изоляция сбоев, отмена, повтор, лимиты |
| `test_tiles` | математика тайлов, правила источников, кэш, офлайн |
| `test_manifest` | заморозка manifest, replay, допуски (CT-09, CT-18, CT-32, E2E-09) |
| `test_qgis_runner` | обнаружение QGIS не бросает исключений; при отсутствии — `BLOCKED`, не Native (CT-35) |
| `test_ai_providers` | протоколы провайдеров, ошибки 401/402/403/429/5xx, редиректы, ключи (CT-26) |
| `test_ai_tools` | схемы, уровни доступа, отказ без выполнения (CT-07, CT-16, CT-27) |
| `test_ai_agent` | агентный цикл с реальным GIS-инструментом через локальный mock (E2E-03, CT-08) |
| `test_gui2` | новые рабочие пространства на демо-проекте, Undo/Redo, AI Center Offline (offscreen; CT-08, CT-28) |
| `test_launchers`, `test_scenario` | точки входа, CLI, сквозной сценарий |

Модули RC.4 (`test_core`, `test_analysis`, `test_project`, `test_geo_io`, `test_gui`, `test_assistant`, `test_qgis` и др.) сохранены.

**Добавлено в 2.0.0-rc.2** (подробно — [TEST_PROGRAM.md](TEST_PROGRAM.md#новые-модули-rc2)):

| Модуль | Что проверяется |
|---|---|
| `test_wp_a1_analysis` | homography, RANSAC по ручным точкам, NoData, ROI, блочный режим из анализа, сохранённая матрица, модуль различия, тепловая карта, отмена между этапами |
| `test_wp_a1_export_geo` | экспорт `difference`/`heatmap`, перепроецирование, `georef_from_gcps`, world-файлы |
| `test_wp_a2_events_jobs` | шина событий и реестр заданий |
| `test_wp_a2_project` | формат 3, миграции, расширенный Undo, восстановление после сбоя |
| `test_wp_a2_reconstruction`, `test_wp_a2_research`, `test_wp_a2_agent` | реконструкция; сохранение исследований и HTML-отчёт; история, поток и структурные ответы AI |
| `test_cli` | все подкоманды CLI и коды выхода |
| `test_wp_b2_core`, `test_wp_b2_gui` | измерения, слияние/разделение, области изменений, пресеты 3D; панели и студии (offscreen) |
| `test_wp_c_dialogs`, `test_wp_c_ai_center` | настройки, диалоги нового проекта/импорта/истории/экспорта; AI Center (поток, профили, keyring) |

## Испытания CT-01 – CT-20

| ID | Статус | Где |
|---|---|---|
| CT-01 импорт GeoJSON и других векторов | VERIFIED | `test_geo_io`, `test_io_adapters` |
| CT-02 невалидная геометрия | VERIFIED | `test_geo_io`, `test_io_adapters` |
| CT-03 преобразование CRS | VERIFIED | `test_geo_io`, `test_io_adapters` |
| CT-04 ошибка регистрации в пикселях и метрах | VERIFIED (синтетика) | `test_analysis`, `test_registration2` |
| CT-05 изменения против эталона | VERIFIED (синтетика) | `test_analysis`, `test_change2`, [BENCHMARKS](BENCHMARKS.md) |
| CT-06 Precision/Recall | VERIFIED (синтетика): маски различий и объектный протокол | `test_analysis`, `test_objects_symbology`, `test_semantics` |
| CT-07 неверная команда LLM | VERIFIED (mock) | `test_assistant`, `test_ai_tools` |
| CT-08 нет AI-сервиса | VERIFIED | `test_ai_agent`, `test_gui2` (Offline) |
| CT-09 повторяемость | VERIFIED | `test_analysis` (фиксированный seed), `test_manifest` (SHA-256 масок, replay) |
| CT-10 нагрузка | VERIFIED | время и память — [BENCHMARKS](BENCHMARKS.md) |
| CT-11 GCP, независимые точки | VERIFIED (синтетика) | `test_registration2`, `test_project` |
| CT-12 ORB/SIFT | VERIFIED (синтетика) | `test_registration2`, `test_analysis` |
| CT-13 ложные срабатывания | PARTIAL | метод `robust` снимает перестановку каналов, шум и линейную яркость на синтетике; смена символики остаётся различием |
| CT-14 здания/дороги | PARTIAL | эвристика по цвету, метрики на синтетике; обученной модели нет |
| CT-15 правка AI-разметки | VERIFIED (синтетика) | `test_editing` |
| CT-16 неподдерживаемая операция | VERIFIED (mock) | `test_assistant`, `test_ai_tools` |
| CT-17 отмена | VERIFIED | `test_analysis`, `test_tiled`, `test_batch`; файлы не изменяются |
| CT-18 повторный анализ | VERIFIED | `test_project`, `test_manifest` |
| CT-19 крупный растр | VERIFIED (синтетика, до 64 Мпикс в бенчмарке) | `test_tiled`, `tools/bench_tiled.py` |
| CT-20 прогнозирование | VERIFIED как экспериментальный режим | `test_forecast` |

Дополнительно в 2.0: CT-21 (GeoTIFF/NoData), CT-23 (трекинг), CT-24 (блочный режим), CT-25 (журнал правок), CT-26 (протоколы провайдеров), CT-27 (полномочия инструментов), CT-28 (GUI AI Center), CT-32 (manifest), CT-35 (сверка Native/QGIS — **BLOCKED**, QGIS отсутствует).

## Не проверено

- Linux: тесты и сборка 2.0 (нет среды). В RC.4 проверялись на Ubuntu 24.04.
- QGIS/GDAL: проверен с QGIS 4.4.0 из conda-forge (`CARTALYZE_QGIS_ENV`); OSGeo4W и `qgis-tests.yml` не запускались.
- Живые облачные AI-провайдеры (нет ключей); в RC.4 вызов Mistral блокировался HTTP 402.
- Реальные серверы тайлов XYZ/WMS/WMTS.
- GitHub Actions — не запускались.
- MSI и подпись кода — отсутствуют.
- Ручная визуальная проверка всех экранов; снимки реального окна можно получить `Cartalyze.exe --screenshots DIR`. Снимки оболочки Concept D (rc.2) ещё не пересняты.
- Реальные исторические карты.
- Численная точность homography на зашумлённых точках (тесты проверяют точные данные).
