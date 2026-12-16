# MASTER_TASKS — WBS Cartalyze 2.0.0 (OPE-005 HORIZON v6 + OPE-005-A + OPE-005-D)

Уровни: **подсистема → компонент/функциональное требование → инженерная задача → интеграция → испытание → критерий приёмки → доказательство**.
Статусы: VERIFIED (реализовано, интегрировано, есть автотест/измерение) · IMPLEMENTED_NOT_VERIFIED · PARTIAL · NOT_IMPLEMENTED · BLOCKED · IN_PROGRESS.
Состояние на выпуск 2.0.0-rc.2 (16.12.2026). Пакеты работ итерации 1–2: A1 (ядро анализа/GIS), A2 (проект/события/исследования/ИИ-ядро), B1 (оболочка Concept D), B2 (панели/студии), C (диалоги/AI Center).
Исходный аудит (16.12 01:00): 2 независимых аудита — интеграционный (код) и UI против Concept D; их выводы разнесены по задачам ниже.
Колонка «Интеграция»: Я — ядро/модель проекта, UI — интерфейс, CLI — командная строка, S — сохранение в проекте/экспорт.

## 1. Application Core
| ID | Требование | Инженерная задача | Интеграция | Испытание | Критерий приёмки | Статус | Доказательство |
|---|---|---|---|---|---|---|---|
| CORE-01 | Модульность | Пакеты core/gis/gui/ai, протокол GeoEngine | Я | test_engines | движки взаимозаменяемы | VERIFIED | cartalyze/engines.py |
| CORE-02 | Состояние приложения | Project как единый источник состояния, QSettings для UI | Я, UI | test_project* | состояние сохраняется/восстанавливается | VERIFIED | project.py |
| CORE-03 | Единая система событий | EventBus (pub/sub, потокобезопасный), темы project/layer/run/job/ai | Я, UI | test_wp_a2_events | подписчики получают события, исключения изолированы | VERIFIED | cartalyze/events.py |
| CORE-04 | Менеджер фоновых задач | JobRegistry: все задачи (анализ, объекты, трекинг, исследования, пакет, ИИ) | Я, UI (Задачи) | test_wp_a2_jobs, test_wp_b1 | вкладка «Задачи» показывает все виды задач | VERIFIED | cartalyze/jobs.py |
| CORE-05 | Отмена длительных вычислений | CancelToken во всех этапах; отмена robust между этапами | Я, UI | test_change2.test_cancel_*, CT-17 | отмена ≤ 2 с | VERIFIED | Tests/acceptance (0.416 с) |
| CORE-06 | Обработка исключений | Глобальный обработчик, журнал, сообщение пользователю | Я, UI | test_stability | нет аварийного завершения | VERIFIED | appcore.py |
| CORE-07 | Диагностика | Журнал с ротацией, selftest GUI/CLI, экспорт диагностики | UI, CLI | selftest | selftest exit 0 | VERIFIED | Tests/exe/cli.log |
| CORE-08 | Автосохранение | Таймер автосохранения, атомарная запись, .bak | Я | test_project_ops | автосохранение не портит проект | VERIFIED | project_ops.py |
| CORE-09 | Восстановление после аварий | find_recoverable + диалог при запуске; режим auto предпочитает более новое автосохранение | Я, UI | test_wp_a2_recovery, test_wp_b1 | после «аварии» данные восстанавливаются | VERIFIED | — |
| CORE-10 | Настройки | cartalyze.settings; 7 разделов; настройки реально применяются (движок, лимит памяти) | UI, Я | test_wp_c_settings | изменённая настройка влияет на анализ | VERIFIED | — |
| CORE-11 | История действий | Диалог истории (запуски + стек отмены), Ctrl+H | UI | test_wp_c_history | история доступна и фильтруется | VERIFIED | — |
| CORE-12 | Undo/redo | Расширение на параметры, эпохи, удаление добавленного слоя, правки объектов | Я, UI | test_wp_a2_undo, test_editing | отмена возвращает исходное состояние | VERIFIED | — |
| CORE-13 | Миграция проектов | Явный шаг миграции с записью в extra['migrations'] | Я | test_wp_a2_migration | проект v1 открывается, миграция записана | VERIFIED | — |
| CORE-14 | API подсистем | contracts.py, run_analysis, ToolRegistry | Я | test_contracts | — | VERIFIED | DEVELOPER_GUIDE.md |
| CORE-15 | CLI и автоматизация | selftest/demo/info/analyze/batch/replay + manifest-create/research/reproject; тесты CLI | CLI | test_cli | коды выхода 0/1/2/4 | VERIFIED | — |

## 2. Project Management
| ID | Требование | Инженерная задача | Интеграция | Испытание | Критерий | Статус | Доказательство |
|---|---|---|---|---|---|---|---|
| PM-01 | Создание проекта | Диалог «Новый проект» (имя, папка, CRS, описание) | UI | test_wp_c_dialogs | проект создан с CRS | VERIFIED | — |
| PM-02 | Импорт данных | Диалог импорта: несколько файлов, тип, эпоха/год, роль, CRS, проверки | UI | test_wp_c_dialogs | файлы добавлены как слои/эпохи | VERIFIED | — |
| PM-03 | Архив проекта .czpkg | Хеши, защита от path traversal, relink | Я, UI | test_project_ops | архив восстанавливается | VERIFIED | E2E-06 |
| PM-04 | Недавние проекты | Таблица с поиском на стартовом экране, предпросмотр | UI | test_wp_b1 | открытие из списка | VERIFIED | — |
| PM-05 | Группы слоёв | Layer.group + дерево групп | Я, UI | test_wp_a2, test_wp_b2 | группы сохраняются | VERIFIED | — |

## 3. Native GIS Engine
| ID | Требование | Задача | Интеграция | Испытание | Критерий | Статус | Доказательство |
|---|---|---|---|---|---|---|---|
| GIS-01 | CRS и проекции | pyproj, EPSG, статус CRS | Я, UI | test_geo | — | VERIFIED | geo.py |
| GIS-02 | Перепроецирование растров | reproject_raster (pyproj + cv2.remap), NoData за пределами | Я, CLI, UI(экспорт) | test_wp_a1_geo | ошибка round-trip < 1 пикс | VERIFIED | — |
| GIS-03 | Геометрия, расстояния, площади | геодезические расстояния/площади (pyproj.Geod), пиксели без CRS | Я, UI | test_wp_b2_measure | совпадение с эталоном < 0.1 % | VERIFIED | — |
| GIS-04 | NoData | маски valid в анализе | Я | test_wp_a1 | в NoData изменений нет | VERIFIED | — |
| GIS-05 | Крупные растры | блочная обработка из анализа при превышении лимита | Я, UI | test_wp_a1, tiled_bench | блочный = монолитный бит-в-бит | VERIFIED | Tests/benchmarks/tiled_bench |
| GIS-06 | Кэширование | кэш результатов и тайлов | Я | test_tiles | — | VERIFIED | tiles.py |
| GIS-07 | Контроль точности | RMSE fit/holdout, контрольные точки | Я, UI | CT-11 | holdout RMSE отображается | VERIFIED | Tests/acceptance |
| GIS-08 | Пространственные запросы | SpatialIndex, выбор объектов | Я, UI | test_vector_ops, test_wp_b1_shell | — | VERIFIED (инструмент «Выбор» на карте) | vector_ops.py, gui/main_window.py |

## 4. QGIS Integration
| ID | Требование | Задача | Интеграция | Испытание | Критерий | Статус | Доказательство |
|---|---|---|---|---|---|---|---|
| QG-01 | Обнаружение QGIS | поиск qgis_process/PyQGIS | Я, UI | test_qgis* | честный статус | VERIFIED | qgis_runner.py |
| QG-02 | Исполнение через QGIS | QgisEngine (ручная регистрация) | Я | qgis-tests.yml | — | BLOCKED (QGIS не установлен) | CT-35 |
| QG-03 | Сверка Native/QGIS | compare_native_qgis | Я, Research | — | Δ в допуске | BLOCKED | — |

## 5. Raster Engine / 6. Vector Engine
| ID | Требование | Задача | Интеграция | Испытание | Критерий | Статус | Доказательство |
|---|---|---|---|---|---|---|---|
| RAS-01 | Чтение/запись PNG/JPEG/TIFF/GeoTIFF | io_raster, tifffile | Я | test_io* | чтение после записи | VERIFIED | export.py |
| RAS-02 | World-файлы | write_world_file | Я, UI(экспорт) | test_wp_a1_geo | файл читается | VERIFIED | — |
| VEC-01 | GeoJSON/SHP/GPKG/KML/CSV | io_adapters | Я, UI | test_io_adapters | round-trip | VERIFIED | io_adapters.py |
| VEC-02 | Экспорт векторов в SHP/GPKG/KML из UI | ExportDialog | UI | test_wp_c_export | файл записан и читается | VERIFIED | — |
| VEC-03 | Отрисовка векторных слоёв на карте | MapView compositing | UI | test_wp_b1 | слои видны в порядке | VERIFIED | — |

## 7. Georeferencing / 8. Map Registration
| ID | Требование | Задача | Интеграция | Испытание | Критерий | Статус | Доказательство |
|---|---|---|---|---|---|---|---|
| REG-01 | Ручная регистрация по ГКТ | таблица, редактор соответствий | Я, UI | test_registration | — | VERIFIED | panels.py |
| REG-02 | Автоматическая (ORB/SIFT) | automatic.py | Я, UI | CT-12 | — | VERIFIED | Tests/acceptance |
| REG-03 | Проективная модель | registration2 в run_analysis, выбор в UI | Я, UI, S | test_wp_a1, test_wp_b2 | гомография восстанавливает перспективу | VERIFIED | — |
| REG-04 | RANSAC для ручных ГКТ | manual_robust, флаги выбросов | Я, UI | test_wp_a1 | выброс отбракован | VERIFIED | — |
| REG-05 | Метрики и остатки | карточка метрик, столбики остатков, векторы остатков на карте | UI | test_wp_b2, test_wp_b1 | видны по каждой точке | VERIFIED (метрики и столбики — test_wp_b2_gui; векторы остатков на карте — визуально, снимок registration) | — |
| REG-06 | Сохранение/повтор преобразования | registration='saved', extra['saved_transform'] | Я, UI, S | test_wp_a1, test_wp_b2 | повтор даёт ту же матрицу | VERIFIED | — |
| REG-07 | Геопривязка по ГКТ (pixel→world) | georef_from_gcps + world-файл | Я | test_wp_a1_geo | RMSE в единицах карты | VERIFIED | — |
| REG-08 | Уточнение преобразования (ECC) | — | — | — | — | NOT_IMPLEMENTED (план итерации 4) | — |

## 9. Map Comparison / 10. Change Detection
| ID | Требование | Задача | Интеграция | Испытание | Критерий | Статус | Доказательство |
|---|---|---|---|---|---|---|---|
| CMP-01 | Одиночный/параллельный/наложение/шторка | MapView режимы | UI | test_gui | — | VERIFIED | Screenshots |
| CMP-02 | Blink | таймер чередования | UI | test_wp_b1 | кадры чередуются | VERIFIED | — |
| CMP-03 | Карта различий и теплокарта | result.difference, change_heatmap, экспорт | Я, UI, S | test_wp_a1 | PNG читается, шкала | VERIFIED | — |
| CMP-04 | Контуры изменений на карте | отрисовка полигонов | UI | test_wp_b1 | — | VERIFIED | — |
| CMP-05 | Нормализация яркости/контраста/цвета | photometric | Я, UI | CT-09 | — | VERIFIED | Tests/acceptance |
| CMP-06 | Сравнение по ОИ | params.roi | Я, UI | test_wp_a1 | статистика по ОИ | VERIFIED | — |
| CMP-07 | Методы baseline/refined/robust/… | change_bench 5 методов | Я | CT-05/13 | F1 по сценариям | VERIFIED | Tests/benchmarks/change_bench |
| CMP-08 | Проверка изменений (подтвердить/отклонить) | ChangesPanel + extra['change_review'] | UI, S | test_wp_b2 | статус сохраняется | VERIFIED | — |

## 11. Computer Vision / 12. Semantic Analysis
| ID | Требование | Задача | Интеграция | Испытание | Критерий | Статус | Доказательство |
|---|---|---|---|---|---|---|---|
| CV-01 | Обнаружение и сегментация | цветовая эвристика (не нейросеть), 4 класса | Я, UI | CT-14 | метрики на синтетике | VERIFIED (эвристика) | semantics.py |
| CV-02 | Правка, смена класса | editing.py, undo | UI | test_editing | — | VERIFIED | studios.py |
| CV-03 | Объединение/разделение объектов | merge/split | Я, UI | test_wp_b2 | undo работает | VERIFIED | — |
| CV-04 | Показ природы метода и измеренной точности | evaluate_detection в UI | UI | test_wp_b2 | цифры совпадают с отчётом | VERIFIED | — |
| CV-05 | Обученная модель (здания/дороги) | — | — | — | — | NOT_IMPLEMENTED (нет обучающих данных с лицензией; честно отмечено) | KNOWN_LIMITATIONS |

## 13. Object Tracking / 14. Temporal Analysis / 15. Historical Reconstruction / 16. Prediction Engine
| ID | Требование | Задача | Интеграция | Испытание | Критерий | Статус | Доказательство |
|---|---|---|---|---|---|---|---|
| TMP-01 | Эпохи и шкала | project.epochs, полоса эпох под картой | Я, UI | test_wp_b1 | A/B определяют анализ | VERIFIED | — |
| TMP-02 | Трекинг и события | tracking.py | Я, UI | CT-23 | 5/6 событий (R1 — area_changed) | PARTIAL | Tests/acceptance |
| TMP-03 | Статистика развития, графики | studios | UI | test_gui2 | — | VERIFIED | Screenshots |
| TMP-04 | Историческая реконструкция | reconstruction.reconstruct(year) + слой | Я, UI, S | test_wp_a2 | доверие убывает к краям | VERIFIED | — |
| TMP-05 | Прогноз + неопределённость | forecast + сохранение + таблица | Я, UI, S | test_wp_a2 | интервал сохраняется | VERIFIED | — |

## 17. 3D Visualization
| ID | Требование | Задача | Интеграция | Испытание | Критерий | Статус | Доказательство |
|---|---|---|---|---|---|---|---|
| 3D-01 | Рельеф по DEM, драпировка, результат | preview3d | UI | test_preview3d | — | VERIFIED | Screenshots |
| 3D-02 | Плоский режим без DEM | явная надпись | UI | test_wp_b2 | надпись видна | VERIFIED | — |
| 3D-03 | Камера: пресеты, снимок | Перспектива/Сверху/Низкий, PNG | UI | test_wp_b2 | PNG записан | VERIFIED | — |

## 18. Research Studio / 31. Research Dataset
| ID | Требование | Задача | Интеграция | Испытание | Критерий | Статус | Доказательство |
|---|---|---|---|---|---|---|---|
| RS-01 | Эксперименты и параметры | редактирование параметров в UI | UI | test_wp_b2 | — | VERIFIED | — |
| RS-02 | Сохранение результатов | extra['research'] | Я, S | test_wp_a2 | результаты переживают перезапуск | VERIFIED | — |
| RS-03 | Научный отчёт HTML | export_report_html | Я, UI, CLI | test_wp_a2 | автономный HTML с графиками | VERIFIED | — |
| RS-04 | Воспроизводимость | manifest + replay | CLI | CT-32 | replay совпадает | VERIFIED | Tests/research_manifest |
| DS-01 | Синтетический набор с эталоном | demo_project, change_bench | Я | CT-05 | — | VERIFIED | Demo/ |
| DS-02 | Реальные карты с подтверждённым происхождением | поиск открытых материалов | — | — | — | BLOCKED (нет реальных карт во входах; сеть для загрузки не используется без разрешения) | KNOWN_LIMITATIONS |

## 19. AI Center / 20. AI Provider Integration / 21. AI Tool System
| ID | Требование | Задача | Интеграция | Испытание | Критерий | Статус | Доказательство |
|---|---|---|---|---|---|---|---|
| AI-01 | Провайдеры Mistral/Groq/OpenRouter/Ollama/OpenAI-compatible/Custom | providers.py | Я, UI | test_ai_providers | протокол на локальном сервере | VERIFIED (протокол) | tests/http_fake.py |
| AI-02 | Профили, выбор модели | именованные профили | UI | test_wp_c_ai | профиль сохраняется без ключа | VERIFIED | — |
| AI-03 | Хранение ключей | keyring из AI Center | UI | test_wp_c_ai | ключ не в проекте/логе | VERIFIED | — |
| AI-04 | Потоковые ответы в UI | stream_turn + рабочий поток | Я, UI | test_wp_a2_ai, test_wp_c_ai | части приходят по мере генерации | VERIFIED | — |
| AI-05 | История взаимодействий | extra['ai_history'] | Я, S | test_wp_a2_ai | история после перезапуска | VERIFIED | — |
| AI-06 | Структурированные ответы | ask_structured + схема | Я | test_wp_a2_ai | несоответствие схеме — ошибка | VERIFIED | — |
| AI-07 | Инструменты Cartalyze (13), агент, безопасность | ToolRegistry, подтверждения | Я, UI | test_ai_tools, E2E-03 | неизвестная команда отклонена | VERIFIED | — |
| AI-08 | Живая проверка облачных провайдеров | — | — | — | — | BLOCKED (нет ключей, платные вызовы запрещены) | — |

## 22. Batch Processing / 23. Network Maps / 24. Export System / 25. Extension System
| ID | Требование | Задача | Интеграция | Испытание | Критерий | Статус | Доказательство |
|---|---|---|---|---|---|---|---|
| BAT-01 | Пакетная обработка с лимитом памяти | batch.py, студия «Пакет» | Я, UI, CLI | test_batch | — | VERIFIED | — |
| NET-01 | XYZ/WMS/WMTS, кэш, ограничения | tiles.py | Я, UI | test_tiles | — | VERIFIED (на локальном сервере) | — |
| EXP-01 | Экспорт 7 форматов с проверкой чтения | export.py | Я, UI, CLI | test_export | — | VERIFIED | — |
| EXP-02 | Единый диалог экспорта (результаты, область, CRS, метаданные) | ExportDialog | UI | test_wp_c_export | файлы и sidecar записаны | VERIFIED | — |
| EXT-01 | Расширения: движки (GeoEngine), провайдеры ИИ, инструменты | реестры | Я | test_engines, test_ai_tools | — | VERIFIED (точки расширения в коде; загрузка сторонних плагинов не реализована) | ARCHITECTURE.md |

## 26. Concept D GUI
| ID | Требование | Задача | Интеграция | Испытание | Критерий | Статус | Доказательство |
|---|---|---|---|---|---|---|---|
| UI-01 | Шапка: проект, состояние сохранения, 7 рабочих пространств, «Вычислить» | gui/shell.py | UI | test_wp_b1 | все страницы доступны | VERIFIED | — |
| UI-02 | Контекстная правая панель | переключение по пространству | UI | test_wp_b1 | — | VERIFIED | — |
| UI-03 | Заголовки карт, масштаб, синхронизация | gui/mapheader.py | UI | test_wp_b1 | — | VERIFIED | — |
| UI-04 | Стартовый экран (3 колонки) | — | UI | test_wp_b1 | — | VERIFIED | — |
| UI-05 | Сворачиваемые панели, F2/F3/F4 | — | UI | test_wp_b1 | — | VERIFIED | — |
| UI-06 | Легенда 2D | — | UI | test_wp_b1 | — | VERIFIED | — |
| UI-07 | Измерения (расстояние/площадь/азимут) | MeasurePanel + отрисовка | UI, S | test_wp_b2, test_wp_b1 | аннотация сохранена | VERIFIED | — |
| UI-08 | Темы, 1366×768/1920×1080 | снимки | UI | screens | читаемо в обеих темах | VERIFIED (снимки EXE rc.2: 2 темы × 2 разрешения × 21 состояние; масштабы 100/150/200 % не проверялись) | Screenshots |
| UI-09 | Нет фиктивных элементов | аудит кнопок | UI | ревизия | 0 мёртвых кнопок | IMPLEMENTED_NOT_VERIFIED (мёртвые элементы из аудита 16.12 устранены; повторный полный аудит не проводился) | аудит UI 16.12; коммиты e68b125, 76f383e |

## 27. Performance / 28. Security / 32. Testing Infrastructure
| ID | Требование | Задача | Испытание | Критерий | Статус | Доказательство |
|---|---|---|---|---|---|---|
| PERF-01 | Время/память анализа 4000² | acceptance_metrics | CT-10/19 | ≤ 60 с, ≤ 4 ГиБ | VERIFIED | PERFORMANCE_REPORT |
| PERF-02 | Блочный режим 5000²/8000² | tiled_bench | CT-24 | пик ≤ 1 ГиБ | VERIFIED | — |
| SEC-01 | Секреты, ключи, согласие на передачу | keystore, redaction | test_ai_* | — | VERIFIED | SECURITY_REPORT |
| SEC-02 | Архивы, URL, инструменты ИИ | ограничения | test_project_ops, test_tiles | — | VERIFIED | — |
| SEC-03 | Аудит уязвимостей зависимостей | pip-audit | security.yml | — | NOT_IMPLEMENTED локально (нужна сеть к базе) | — |
| TEST-01 | Автотесты ≥ 350, полный прогон | unittest | — | 0 FAIL | VERIFIED (rc.1: 356) | Tests/full |
| TEST-02 | Приёмочные измерения CT | acceptance_metrics.py | — | — | VERIFIED | Tests/acceptance |

## 29. Windows Distribution / 30. Linux Distribution / 33–35. Documentation, Presentation, Release Engineering
| ID | Требование | Задача | Испытание | Критерий | Статус | Доказательство |
|---|---|---|---|---|---|---|
| WIN-01 | EXE (GUI + CLI), portable ZIP | PyInstaller onedir | selftest, cli.log | exit 0 | VERIFIED (rc.1) | Tests/exe |
| WIN-02 | Setup.exe | IExpress | install_test | установка/удаление | PARTIAL (двойной щелчок не подтверждён) | Tests/install |
| WIN-03 | MSI | — | — | — | BLOCKED (нет WiX) | — |
| LNX-01 | Linux tar.gz/ZIP | build_linux.sh, workflow | — | — | BLOCKED (нет среды) | Linux/README_LINUX.md |
| DOC-01 | 4 документа DOCX+PDF + 16 MD | md2docx, Word | рендер | — | VERIFIED (rc.1); обновление под rc.2 — план | Documentation/ |
| PRES-01 | Презентация 15–25 слайдов, реальные снимки | build_deck | рендер | — | VERIFIED (rc.1); обновление под rc.2 — план | Presentation/ |
| REL-01 | Bundle, patch, SHA256SUMS, START_HERE, push | git, скрипты | restore | восстановимо | VERIFIED (rc.1) | Git/, GIT_AUDIT |

## Итерации OPE-005-D
| Итерация | Содержание | Статус |
|---|---|---|
| 1 Functional Completeness | пакеты A1, A2, B2, C | выполнено (коммиты a4c9eb9, ba5e720, f2164a5, 29fcd54) |
| 2 Full System Integration | B1 + интеграция API, сквозные сценарии E2E | выполнено (e68b125, 76f383e); полный прогон 506 тестов OK |
| 3 Real-World GIS Validation | реальные карты | BLOCKED (нет данных) — проверка на синтетике с реалистичными искажениями |
| 4 Performance Optimization | повтор CT-10/19/24 после изменений; ускорение GUI-тестов (стиль применяется только при изменении) | выполнено: приёмка rc.2 = rc.1, полный прогон 1055 → 349 с |
| 5 Security and Reliability | маскирование секретов в истории ИИ, восстановление после сбоя, миграции | выполнено (тесты test_wp_a2_*) |
| 6 Professional UX and Design | оболочка Concept D, доводка вёрстки, снимки | выполнено; ручная проверка масштабов 100–200 % — нет |
| 7 Research and Scientific Validation | научный отчёт HTML, параметры экспериментов | выполнено на синтетике |
| 8 Distribution and Release Quality | сборка rc.2, установка, восстановление | выполнено (см. Reports/2.0.0-rc.2) |
| 9 Final Requirements Audit | REQUIREMENTS_MATRIX, START_HERE | выполнено (Reports/2.0.0-rc.2) |

## OPE-005-E — Real-World Validation & Product Hardening (СТОП по распоряжению владельца 16.12.2026 22:15 МСК)
| ID | Задача | Статус | Доказательство |
|---|---|---|---|
| E-INS-01 | Причина сбоя Setup.exe, исправление, сценарий в профиле | VERIFIED (на сборке rc.2) | 1693091; Tests/install_rc3/user_profile_test_fix.log |
| E-INS-02 | Inno Setup | VERIFIED (на сборке rc.2) | 5fb8ade; Tests/install_rc3/inno_profile_test_rc2build.log |
| E-INS-03 | MSI (WiX) | PARTIAL (обновление rc.2→rc.3 не проверено; сборка rc.3 не выполнялась) | d7dbf91 |
| E-AI-01 | AI Center: все провайдеры на локальных эмуляторах | VERIFIED | 9632be9; Tests/ai/AI_VERIFICATION.md |
| E-PERF-01 | Регрессия CT-17 (отмена) | IMPLEMENTED_NOT_VERIFIED (повтор приёмки не выполнен) | f7436d2; Tests/perf/cancel_gaps_after.txt |
| E-PERF-02 | Профиль запуска, памяти, отзывчивости | NOT_STARTED (скрипт Tests/perf/perf_profile.py написан, не запускался) | — |
| E-CV-01 | Конвейер CV, независимая оценка | VERIFIED (реальные карты IoU 0.35–0.44) | 0fc4dfb; Tests/cv/CV_EVAL.md |
| E-DATA-01 | Research Dataset 1.0 | VERIFIED (49 файлов, проверка SHA-256) | ff47c5b; Workspace/Research_Dataset_1.0 |
| E-DATA-02 | Полевые испытания на реальных картах | VERIFIED (13 испытаний, 16 дефектов) | Tests/realworld/REALWORLD_REPORT.md |
| E-DATA-03 | Исправление дефектов полевых испытаний | IMPLEMENTED (13 из 16: 1–9, 12–15; тесты модулей OK; полный прогон после исправлений не выполнен). 10, 11, 16 — в KNOWN_LIMITATIONS | 7157f72, 112f09b, 28b57e9, b6cbc41, 71f49ac, 09fc5e8, 95ea879 |
| E-UI-01 | Обрезка подписей 125 %, масштабы 100–200 %, аудит Concept D | VERIFIED (0 дефектов, строгий режим) | 2741953, 2fe66b5; Tests/ui_scaling |
| E-GIS-01 | QGIS 4.4 (conda-forge) и CT-35 | VERIFIED (3 преобразования в допусках) | 242be5f; Tests/qgis/test_qgis_runner.log |
| E-CT23-01 | Независимая проверка CT-23 | VERIFIED (дефект найден и исправлен, 841/841; демо R1 — 5/6 без изменений) | 63be335; Tests/ct23_independent |
| E-LNX-01 | Linux-сборка в Docker Ubuntu 24.04 | PARTIAL (1-й прогон: 562 теста, 8 сбоев проверки путей AI — исправлено 95ea879; повторный прогон прерван СТОПом) | Tests/linux/ubuntu_24.04 (1-й прогон перезаписан) |
| E-REL-01 | rc.3: версия и CHANGELOG | IMPLEMENTED (версия 2.0.0-rc.3 в коде; тег не ставился) | 7033a70 |
| E-REL-02 | rc.3: полный прогон, приёмка CT/E2E, сборка EXE/установщиков, документы DOCX/PDF, презентация, поставка, тег | NOT_STARTED | полный прогон до исправлений полевых дефектов: 571 OK, Tests/full/unittest_rc3.log |
