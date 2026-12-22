# Программа испытаний Cartalyze 2.0

Документ описывает уровни испытаний, тестовые модули, соответствие испытаний CT-01…CT-35 и E2E-01…E2E-10 тестам и командам запуска. Принципы тестирования и список непроверенного — [TESTING.md](TESTING.md); ограничения — [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md).

**Статусы.** Статусы в таблицах ниже — по итогам прогона **2.0.0-rc.1**; строки, изменившиеся в **2.0.0-rc.3** (CT-30, CT-31, CT-35, E2E-07, E2E-08), обновлены. Полная актуальная матрица — `Reports/REQUIREMENTS_MATRIX.md` комплекта поставки rc.3 (596 тестов OK на Windows и в Linux; CT — 35 VERIFIED). Данные приёмочных испытаний — **синтетические** (детерминированные seed), если не указано иное; реальные карты — полевые испытания (псевдо-истина).

## 1. Уровни испытаний

| Уровень | Что проверяет | Где | Запуск |
|---|---|---|---|
| Модульные | функции ядра на синтетических примерах с известным ответом | `tests/test_*.py` (ядро) | `python -m unittest discover -s tests -t .` |
| Интеграционные | цепочки ядра: проект → анализ → сохранение результата → экспорт; CLI; AI-агент с реальным инструментом через локальный HTTP | `test_pipeline`, `test_project*`, `test_cli`, `test_ai_agent`, `test_wp_a2_*` | то же |
| GUI (offscreen) | окна, панели, студии, диалоги на демо-проекте без дисплея | `test_gui`, `test_gui2`, `test_wp_b2_gui`, `test_wp_c_*` | `QT_QPA_PLATFORM=offscreen` |
| Сквозной сценарий | 14 шагов пользователя с путями на кириллице и с пробелами | `test_scenario` | то же |
| Приёмочные измерения | метрики CT с порогами, зафиксированными до прогона | `Tests/acceptance/acceptance_metrics.py` комплекта поставки (вне репозитория) → `metrics.md`, `metrics.json` | см. § 5 |
| Бенчмарки | качество методов сравнения, блочный режим против монолитного | `tools/bench_change.py`, `tools/bench_tiled.py` | см. § 5 |
| Самопроверка сборки | ядро, CRS, экспорт (включая карту различий и теплокарту), демо, архив, AI-инструмент офлайн, окно | `cartalyze/selftest.py` | `cartalyze-cli selftest`, `Cartalyze.exe --selftest` |
| Сборка и установка | PyInstaller, Setup.exe, установка/удаление | `build_windows.bat`, `packaging/windows/*` | [BUILD_GUIDE.md](BUILD_GUIDE.md) |

Тесты, которым нужна недоступная среда (QGIS), пропускаются с причиной (`skipUnless`) и не подменяются Native.

## 2. Тестовые модули

Статический подсчёт методов `test_*` в `tests/` на момент обновления — около 485 (rc.1 — 356 выполненных тестов).

| Группа | Модули |
|---|---|
| Ядро анализа и регистрации | `test_analysis`, `test_registration2`, `test_automatic`, `test_refinement`, `test_interpolation`, `test_adaptive`, `test_change2`, `test_tiled`, `test_stress`, `test_experiments`, `test_benchmark`, `test_wp_a1_analysis` (rc.2) |
| GIS и данные | `test_geo_io`, `test_io_adapters`, `test_vector_ops`, `test_tiles`, `test_export`, `test_wp_a1_export_geo` (rc.2) |
| Проекты и задания | `test_project`, `test_project_ops`, `test_epochs`, `test_batch`, `test_manifest`, `test_core`, `test_appcore`, `test_stability`, `test_pipeline`, `test_p2`, `test_wp_a2_project` (rc.2), `test_wp_a2_events_jobs` (rc.2) |
| Объекты, эпохи, статистика | `test_objects`, `test_objects_symbology`, `test_semantics`, `test_editing`, `test_tracking`, `test_statistics`, `test_forecast`, `test_wp_a2_reconstruction` (rc.2), `test_wp_b2_core` (rc.2) |
| Исследования | `test_research`, `test_wp_a2_research` (rc.2) |
| AI | `test_ai_providers`, `test_ai_tools`, `test_ai_agent`, `test_assistant`, `test_profiles`, `test_wp_a2_agent` (rc.2), `test_wp_c_ai_center` (rc.2) |
| QGIS | `test_qgis`, `test_qgis_runner` |
| Интерфейс | `test_gui`, `test_gui2`, `test_preview3d`, `test_wp_b2_gui` (rc.2), `test_wp_c_dialogs` (rc.2) |
| Точки входа и сценарий | `test_launchers`, `test_cli` (rc.2), `test_scenario` |

### Новые модули rc.2

| Модуль | Что проверяется |
|---|---|
| `test_wp_a1_analysis` | обратная совместимость `AnalysisParams`; homography (ручная и автоматическая); RANSAC по ручным точкам; NoData для всех методов; ROI ограничивает изменения и статистику; блочный режим из анализа (`on` = монолит, `auto` при превышении лимита, неподдерживаемый метод, отмена); сохранённая матрица; карта различий у всех методов; тепловая карта; монотонный прогресс и отмена между этапами |
| `test_wp_a1_export_geo` | экспорт `difference`/`heatmap` со шкалой, серое вне области, обнаружение повреждения; перепроецирование UTM ↔ WGS 84, `nearest` сохраняет классы и типы; `georef_from_gcps`; world-файлы (расширения, круговая запись/чтение) |
| `test_wp_a2_events_jobs` | шина событий: подписка, изоляция исключений подписчиков, потокобезопасность; реестр заданий: жизненный цикл, отмена, ошибки, регистрация заданий `JobRunner` |
| `test_wp_a2_project` | группы слоёв; миграции 1→3 и 2→3 с записью в `extra.migrations`; отказ для более новой версии; события слоёв; новые поля результатов и чтение старых; расширенный Undo (добавление/удаление слоя, параметры, эпохи; неудачная операция не записывается); восстановление после сбоя (`find_recoverable`, `recover`) |
| `test_wp_a2_reconstruction` | эпохи из демо-проекта; наблюдение, интерполяция, разделение и исчезновение, экстраполяция с низким доверием, `min_confidence`, сохранение слоем (не как эпоха) |
| `test_wp_a2_research` | сохранение результатов в проект и чтение; самодостаточный HTML-отчёт; экранирование; результат manifest |
| `test_wp_a2_agent` | история без секретов, лимиты; потоковый ответ (Mock, Offline, SSE через локальный HTTP); структурные ответы и проверка схемы |
| `test_cli` | полный список подкоманд; `demo`, `info`, `engines`, `selftest`, `analyze` (+ неверный экспорт), `batch`, `manifest-create` → `replay`, `research --report`, `reproject` (или код 4), отображение ошибки импорта в код 4 |
| `test_wp_b2_core` | форматирование чисел и площадей; геодезические измерения (проекционная и географическая CRS, пиксели); слияние/разделение объектов; полигоны областей изменений и их классы; эталонные маски и сводка точности; пресеты камеры 3D и сведения о DEM |
| `test_wp_b2_gui` | группы и свойства слоёв; панель регистрации (режимы, параметры, метрики, сохранённое преобразование, предпросмотр выбросов); параметры сравнения, ROI, меню экспорта; панель «Изменения» (статусы, выбор, миниатюры); журнал измерений; честная точность; карточки статистики; прогноз и реконструкция в студии эпох; параметры и HTML-отчёт исследований; 3D: пресеты, DEM, снимок |
| `test_wp_c_dialogs` | `cartalyze.settings` (значения по умолчанию, приведение типов); 7 разделов настроек; проверка CRS; честный список CV-методов и экспорт диагностики; новый проект; импорт (таблица, проверки, применение); история (фильтр, сравнение запусков); экспорт (элементы, план файлов, фон, обрезка по области с привязкой, перепроецирование, отчёт исследований) |
| `test_wp_b1_shell` | оболочка окна Concept D (offscreen): рабочие пространства и «Вычислить», контекстные инструменты, сочетания клавиш, сворачивание панелей, заголовки карт (масштаб, синхронизация), мерцание и шторка, модуль различия/плотность с легендой и контурами, векторы на карте, измерения, обмен эпох, задачи `JobRegistry` и отмена, регистрация анализа как задания, форматы экспорта из ядра, предложение восстановления, стартовый экран с поиском |
| `test_wp_c_ai_center` | таблица инструментов и история в Offline; Mock с потоком и пометкой; поток не блокирует интерфейс; именованные профили без ключей; сохранение ключа только через `keystore` |

## 3. Испытания CT-01…CT-35

«Доказательство rc.1» — путь относительно каталога поставки `Delivery\Cartalyze-2.0.0`.

| CT | Требование | Тесты / измерение | Статус rc.1 | Доказательство rc.1 | Добавлено в rc.2 |
|---|---|---|---|---|---|
| CT-01 | Импорт корректного GeoJSON | `test_io_adapters`, `test_geo_io` | VERIFIED | Tests/full/unittest_run3_final.log | — |
| CT-02 | Невалидная геометрия | `test_io_adapters`, `test_vector_ops` | VERIFIED | Tests/full/unittest_run3_final.log | — |
| CT-03 | Преобразование CRS | `test_io_adapters`; selftest 4326→3857 | VERIFIED | Tests/full/…; Tests/exe/cli.log | `test_wp_a1_export_geo` (перепроецирование растра) |
| CT-04 | Регистрация по GCP | acceptance CT-04 | VERIFIED | Tests/acceptance/metrics.md | `test_wp_a1_analysis` (homography, RANSAC) |
| CT-05 | Поиск изменений vs эталон | change_bench; `test_change2` | VERIFIED | Tests/benchmarks/change_bench | `test_wp_a1_analysis` (NoData, ROI) |
| CT-06 | Обнаружение объектов: P/R | acceptance CT-06/14 | VERIFIED (эвристика) | Tests/acceptance/metrics.md | `test_wp_b2_core` (эталонные маски, сводка) |
| CT-07 | Неверная LLM-команда отклонена | `test_ai_tools`, `test_assistant` | VERIFIED | Tests/full/… | — |
| CT-08 | Нет AI-сервиса — ручные функции работают | `test_gui2`, `test_ai_agent` | VERIFIED | Tests/full/… | `test_wp_c_ai_center` |
| CT-09 | Повторяемость | acceptance CT-09/18 | VERIFIED | Tests/acceptance/metrics.md | — |
| CT-10 | Нагрузка: время, RAM | acceptance CT-10/19 | VERIFIED | Tests/acceptance/metrics.md | `test_wp_a1_analysis` (автопереход в блочный режим) |
| CT-11 | GCP, независимые точки, параметры сохранены | acceptance CT-04/11 | VERIFIED (синтетика) | Tests/acceptance/metrics.md | `test_wp_b2_gui` (сохранённое преобразование) |
| CT-12 | SIFT/ORB при разном масштабе | acceptance CT-12 | VERIFIED (синтетика) | Tests/acceptance/metrics.md | `test_wp_a1_analysis.test_automatic_homography` |
| CT-13 | Разные условные знаки: ложные изменения отдельно | change_bench (symbology); `test_objects_symbology` | VERIFIED (синтетика) | Tests/benchmarks/change_bench | — |
| CT-14 | Здания/дороги: P/R/F1 | acceptance CT-06/14 | VERIFIED (синтетика) | Tests/acceptance/metrics.md | — |
| CT-15 | Правка AI-разметки отдельно от предсказания | acceptance CT-15/25; `test_editing` | VERIFIED | Tests/acceptance/metrics.md | `test_wp_b2_core` (слияние/разделение) |
| CT-16 | LLM: неподдерживаемая операция | `test_ai_tools`, `test_ai_agent` | VERIFIED | Tests/full/… | — |
| CT-17 | Отмена; UI не блокируется; входы не изменены | acceptance CT-17; `test_change2` | VERIFIED | Tests/acceptance/metrics.md | `test_wp_a1_analysis` (отмена между этапами, блочная отмена); `test_wp_a2_events_jobs` |
| CT-18 | Повторный анализ с фиксированными параметрами | acceptance CT-09/18; replay | VERIFIED | Tests/research_manifest | `test_cli` (`manifest-create` → `replay`) |
| CT-19 | Крупный растр: время и RAM | acceptance CT-10/19; tiled_bench | VERIFIED | Tests/acceptance; Tests/benchmarks/tiled_bench | `test_wp_a1_analysis` (блочный режим из анализа) |
| CT-20 | Прогноз: разделение по времени | acceptance CT-20 | VERIFIED (синтетика) | Tests/acceptance/metrics.md | `test_wp_b2_gui` (сохранённые прогнозы) |
| CT-21 | GeoTIFF с CRS и NoData | `test_io_adapters` | VERIFIED | Tests/full/… | `test_wp_a1_analysis` (NoData в сравнении); world-файлы |
| CT-22 | Перенос проекта, восстановление ссылок | `test_project_ops` | VERIFIED | Tests/full/… | `test_wp_a2_project` (миграции, восстановление) |
| CT-23 | Три и более эпохи | `test_gui2`, `test_epochs`; доп. метрика acceptance CT-23 | VERIFIED (осн.); доп. метрика FAIL (5/6) | Tests/full/…; Tests/acceptance/metrics.md | `test_wp_a2_reconstruction` |
| CT-24 | Блочная обработка vs монолит | tiled_bench; `test_tiled` | VERIFIED | Tests/benchmarks/tiled_bench | `test_wp_a1_analysis.test_tiled_on_equals_monolithic` |
| CT-25 | Правка предсказания: undo/redo, экспорт | `test_editing`, `test_gui2`, acceptance CT-25 | VERIFIED | Tests/acceptance/metrics.md | `test_wp_b2_gui` (merge/split + undo) |
| CT-26 | AI streaming через тестовый HTTP | `test_ai_providers` + `tests/http_fake.py` | VERIFIED | Tests/full/… | `test_wp_a2_agent` (поток в агенте), `test_wp_c_ai_center` |
| CT-27 | Запрет неподдерживаемого инструмента и выхода за каталог | `test_ai_tools` | VERIFIED | Tests/full/… | — |
| CT-28 | GIS-маршруты без сети и ключа | `test_gui2`, selftest | VERIFIED | Tests/exe/cli.log | — |
| CT-29 | Реальный запуск Windows EXE и demo | `--selftest`, `--screenshots`, `cartalyze-cli demo/info/analyze` | VERIFIED | Tests/exe/ | — |
| CT-30 | Установка и удаление без повреждения проектов | Setup.exe /Q, Inno Setup, MSI в профиль пользователя: установка, обновление (в т. ч. MSI rc.2 → rc.3, Inno при запущенной программе), удаление | VERIFIED (rc.3) | Tests/install/ | `test_session_end` (закрытие программы установщиком) |
| CT-31 | Две темы и два разрешения | `--screenshots`; матрица масштабов `ui_audit --matrix` | VERIFIED (rc.3) | Screenshots/; Tests/ui_scaling/ | 100/125/150/200 %, 0 дефектов |
| CT-32 | Воспроизводимый эксперимент | `test_manifest`; research_manifest | VERIFIED | Tests/research_manifest | `test_wp_a2_research` (HTML-отчёт), `test_cli` |
| CT-33 | Документация соответствует сборке | ручная сверка | VERIFIED (rc.1) | Documentation/ | документация rc.2 обновлена; сверка со сборкой rc.2 не выполнялась |
| CT-34 | Восстановление исходников из bundle | clone → тесты → сборка → selftest | VERIFIED | Tests/restore/ | — |
| CT-35 | Native/QGIS на одинаковых входах | `test_qgis_runner` (межпроцессно), `test_qgis` в интерпретаторе QGIS | VERIFIED (rc.3, QGIS 4.4.0 conda-forge) | Tests/qgis/ | — |

Итог rc.1: VERIFIED — 33, PARTIAL — 1 (CT-30), BLOCKED — 1 (CT-35), FAILED — 0; дополнительная метрика точности событий CT-23 — FAIL (см. KNOWN_LIMITATIONS).

Итог rc.3: VERIFIED — 35, FAILED — 0; дополнительная метрика CT-23 на эталоне демо — 5/6 (FAIL, порог не менялся), независимая проверка трекинга — 841/841.

## 4. Сквозные испытания E2E

| E2E | Маршрут | Тест / действие | Статус rc.1 | Добавлено в rc.2 |
|---|---|---|---|---|
| E2E-01 | проект → импорт → регистрация → изменения → экспорт → повторное открытие | `test_scenario.UserScenarioTests.test_full_user_scenario_cyrillic_paths`; CLI analyze+export из EXE | VERIFIED | `test_wp_c_dialogs` (диалоги импорта и экспорта) |
| E2E-02 | три эпохи → трекинг → правка → график | `test_gui2` | VERIFIED | `test_wp_b2_gui` (прогноз, реконструкция) |
| E2E-03 | реальный инструмент AI через локальный HTTP | `test_ai_agent` | VERIFIED | `test_wp_a2_agent` |
| E2E-04 | без сети и ключа | `test_gui2`, Offline AI, selftest | VERIFIED | — |
| E2E-05 | отмена и восстановление после сбоя | CT-17; `test_project_ops` | VERIFIED | `test_wp_a2_project` (`find_recoverable`/`recover`) |
| E2E-06 | повреждённый архив и лимит RAM | `test_project_ops`, `test_batch`, `test_tiled` | VERIFIED | `test_wp_a1_analysis` (лимит памяти → блочный режим) |
| E2E-07 | установка → demo → удаление с сохранением проекта | как CT-30 | VERIFIED (rc.3) | — |
| E2E-08 | обе темы и DPI | матрица 100/125/150/200 % × 2 темы; Linux — строгий `test_ui_scaling` | VERIFIED (rc.3) | — |
| E2E-09 | воспроизведение исследования из manifest | `cartalyze-cli replay` из EXE | VERIFIED | `test_cli` |
| E2E-10 | восстановление source/bundle и сборка | клон из bundle → тесты → PyInstaller → selftest | VERIFIED | — |

## 5. Команды

```text
python -m unittest discover -s tests -t .                       все тесты
set QT_QPA_PLATFORM=offscreen                                    GUI без дисплея (Linux: export QT_QPA_PLATFORM=offscreen)
python -m unittest tests.test_wp_a1_analysis -v                  отдельный модуль
ruff check .                                                     стиль (ruff.toml)

python tools/bench_change.py --out DIR                           методы сравнения (CT-05/CT-13)
python tools/bench_tiled.py --out DIR                            блочный режим (CT-19/CT-24)
python tools/measure_performance.py                              замеры RC.4

cartalyze-cli selftest [--no-gui]                                самопроверка
cartalyze-cli demo --output DIR                                  демо-проект для ручных проверок
cartalyze-cli manifest-create --output M.json --synthetic rotation
                                                                 (синтетические входы; data_kind = synthetic выставляется сам)
cartalyze-cli replay --manifest M.json                           0 — в допусках, 3 — нет
cartalyze-cli research --experiment stress --repeats 1 --report report.html
Cartalyze.exe --screenshots DIR                                  снимки окна (CT-31)
```

Приёмочный скрипт `acceptance_metrics.py` поставляется в комплекте (`Delivery\Cartalyze-2.0.0\Tests\acceptance\`) и в репозиторий не входит; его пороги зафиксированы в словаре `CONFIG` до запуска.
