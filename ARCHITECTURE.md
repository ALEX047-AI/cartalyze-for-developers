# Архитектура Cartalyze 2.0

## Принципы

- Вычислительное ядро не зависит от Qt и от AI: GUI, CLI и AI Center вызывают одни и те же функции.
- Длительные операции выполняются вне GUI-потока (`TaskThread` в GUI, `AnalysisJob`/`JobRunner` в ядре) с `CancelToken.check()` между этапами; все фоновые задания видны в едином реестре `JobRegistry`.
- Компоненты узнают об изменениях через шину событий (`cartalyze.events`), а не через прямые вызовы окна.
- Исходные файлы только читаются; запись — во временный файл и `os.replace`.
- QGIS не подменяется Native: недоступность движка сообщается явно.
- Нет веб-сервера и React; сеть используется только по явному действию пользователя (сетевые карты, облачный AI-провайдер).

## Поток данных

```text
 GUI (gui/*)          CLI (cli.py)          AI Center (ai/agent.py -> ai/tools.py)
     \                    |                       /
      +-------------------+----------------------+
                          v
              Project Manager (project.py, project_ops.py)  --- события ---> events.py
                          v
       AnalysisJob / JobRunner / JobRegistry (contracts.py, jobs.py, batch.py)
                          v
   +-------------+---------------+----------------+--------------------+
   | GIS и данные| Регистрация   | Сравнение      | Объекты и эпохи    |
   | geo,        | registration, | analysis,      | semantics,         |
   | io_raster,  | registration2,| change2,       | editing,           |
   | io_vector,  | automatic     | tiled,         | tracking,          |
   | io_adapters,|               | refinement,    | statistics,        |
   | vector_ops, |               | interpolation, | forecast,          |
   | tiles       |               | adaptive       | reconstruction,    |
   |             |               |                | objects            |
   +-------------+---------------+----------------+--------------------+
                          v
        Результаты: история запусков проекта, export.py, manifest.py, research.py
                          v
                     UI / отчёт / CLI JSON
```

```mermaid
flowchart LR
  UI[GUI / CLI] --> PM[Project Manager]
  AI[AI Center] -->|ToolRegistry| PM
  PM --> JOB[AnalysisJob]
  JOB --> REG[JobRegistry]
  JOB --> BE[Native / QGIS backend]
  BE --> RS[Results Storage]
  RS --> UI
  RS -->|result_id| AI
  PM -. events .-> BUS[EventBus]
  REG -. job.updated .-> BUS
  BUS -. подписка .-> UI
```

## Слои и модули

| Слой | Модули |
|---|---|
| Интерфейс | `gui/main_window` (меню, автосохранение, архив, восстановление), `gui/panels` (слои с группами, регистрация, параметры сравнения, исследования), `gui/changes_panel` (области изменений и статусы проверки), `gui/measure_panel` (измерения), `gui/bottom`, `gui/viewer`, `gui/preview3d_widget`, `gui/studios` (Объекты, Эпохи, Статистика, Пакет, каталог источников, сетевая карта), `gui/ai_center`, `gui/dialogs` (настройки из 7 разделов, о программе, диагностика), `gui/dialogs2` (новый проект, импорт, история анализов, экспорт), `gui/screens` (снимки окна), `gui/theme`, `gui/icons`, `gui/workers` |
| Настройки | `settings` (единая точка чтения/записи `QSettings('Cartalyze', 'Cartalyze')`; без Qt — хранилище в памяти; ключи API не хранит) |
| AI Center | `ai/providers` (протоколы провайдеров), `ai/tools` (реестр 13 инструментов), `ai/agent` (`AgentSession`: агентный цикл, поток, структурные ответы, история без секретов); унаследованный помощник RC.4 — `assistant/` (в т. ч. `keystore`) |
| CLI | `cli` (`cartalyze-cli`), `selftest` |
| Проекты | `project` (формат 3, миграции, группы слоёв, поле `extra`, события слоёв), `project_ops` (Undo/Redo по полным записям слоёв, `.bak`, автосохранение, восстановление `find_recoverable`/`recover`, `.czpkg`, relink) |
| События и задания | `events` (`EventBus`, `publish`, `get_bus`), `jobs` (`JobRegistry`, `JobHandle`), `contracts` (`Source`, `MapLayer`, `Epoch`, `ROI`, `GCP`, `Transform`, `JobResult`, `Annotation`, `Experiment`, `ProviderProfile`, `AnalysisJob`, `JobRunner`), `tasks` (`CancelToken`), `batch` |
| Анализ | `analysis` (цикл, `METHODS`, модели affine/homography, RANSAC по ручным точкам, NoData, ROI, автоматический блочный режим, модуль различия, `change_heatmap`), `registration`, `registration2`, `automatic`, `comparison`, `refinement`, `interpolation`, `adaptive`, `photometric`, `change2` (`robust`), `tiled`, `metrics`, `objects` |
| Объекты и эпохи | `semantics` (эвристика по цвету), `editing` (в т. ч. слияние/разделение), `tracking`, `statistics` (в т. ч. геодезические измерения и форматирование), `forecast` (с сохранением в проект), `reconstruction` (историческая реконструкция) |
| Движки | `engines` (Native, QGIS), `qgis_backend`, `qgis_runner` (отдельный процесс QGIS) |
| GIS и данные | `geo` (CRS, `reproject_raster`, `georef_from_gcps`), `io_raster` (в т. ч. world-файлы), `io_vector`, `io_adapters`, `vector_ops`, `tiles`, `export` (в т. ч. `difference`/`heatmap`) |
| Исследования | `research` (эксперименты, `save_result`, `export_report_html`), `experiments`, `stress_experiment`, `*_experiment`, `benchmark`, `manifest`, `demo`, `demo_project` |
| Просмотр 3D | `preview3d` (без Qt; пресеты камеры, сведения о DEM) |
| Служебное | `appcore` (журнал с ротацией, перехват исключений), `result_metadata` |

### Оболочка окна (Concept D)

| Модуль | Содержимое |
|---|---|
| `gui/shell.py` | `HeaderBar` (уровень 1: проект, 7 рабочих пространств + «Ещё», «Вычислить», кнопки истории, экспорта, помощника, настроек и «Меню»), `ToolRow` (уровень 2: инструменты пространства, режимы вида, переключатели панелей), `SidePanel` и `Rail` (боковые панели со страницами и их свёрнутое состояние), `EpochStrip`/`EpochTrack` (полоса эпох), `StartScreen` (стартовый экран), `LayerInfoPanel`, `Scene3DPanel`, `ResearchSidePanel` |
| `gui/mapheader.py` | `MapHeader` — заголовок карты: метка A/B, год, название, CRS, «Синхронно», масштаб, «Весь экстент»; `scale_denominator`/`format_scale` (1:N при 96 dpi) |
| `gui/viewer.py` | `MapView`: растры, векторные слои, легенда, шторка с перетаскиванием, контуры, измерения |
| `gui/bottom.py` | `BottomPanel` («Журнал»): вкладки «Сообщения», «Задачи» (`TasksTab` — задания `JobRegistry` с отменой), «Результаты», «Области различий», «Временная шкала» |
| `gui/main_window.py` | `MainWindow`: сборка оболочки, команды и сочетания клавиш (`_shortcuts`, `_menus`, `_toolbar`), рабочие пространства (`WORKSPACES`, `MORE_WORKSPACES`), режимы вида и показа результата (`RESULT_MODES`), применение настроек (`_engine_default`, `_memory_limit`, `_apply_tiled_default`), `check_recovery` |
| `gui/app.py` | запуск: масштаб интерфейса (`settings.apply_ui_scale_env`) до создания `QApplication`; `--demo`, открытие `.czproj` из аргументов, иначе `MainWindow.check_recovery()` |

Строки меню нет: команды 1.x собраны в выпадающем «Меню» заголовка (`MainWindow.main_menu`). Ядро и панели от оболочки не зависят. Проверка — `tests/test_wp_b1_shell.py`.

## События

Шина `cartalyze.events.EventBus` (синглтон `get_bus()`, функция `publish(topic, **payload)`):

| Тема | Кто публикует | Полезная нагрузка |
|---|---|---|
| `project.changed` | `Project` (сохранение, слои), `project_ops` (undo), `research.save_result`, `forecast.save_forecast` | `project`, `reason` (`saved`, `layer.added`, `undo`, `research.saved`, `forecast.saved`, …) |
| `layer.added`, `layer.removed` | `Project.add_layer`/`remove_layer`, `project_ops` (undo/redo) | `project`, `layer_id` |
| `job.updated` | `JobRegistry` | `job` (словарь состояния) |
| `ai.message` | `ai.agent` | `role = "assistant"`, `text`, `streamed` |
| `run.finished` | `Project.store_result` (вслед за ней — `project.changed` с `reason = "run.finished"`) | `project`, `run_id` |

Подписка/отписка/публикация защищены блокировкой; подписчики вызываются синхронно в потоке публикатора вне блокировки; исключение подписчика журналируется и не доходит до публикатора. GUI-подписчики сами переносят обработку в GUI-поток. Сбой шины не влияет на операции проекта.

## Жизненный цикл задания

```text
queued --start--> running --ok-------> succeeded
   |                 |----исключение--> failed
   +----cancel-------+----cancel------> cancelled
```

`AnalysisJob` хранит состояние, прогресс, сообщение и ошибку; переходы проверяются (из терминального состояния выйти нельзя). `JobRunner` ограничивает параллелизм семафором (по умолчанию 2), поддерживает `wait`, `cancel`, `result` и регистрирует каждое задание в `JobRegistry` (сбой реестра не мешает заданию). `JobRegistry.instance()` хранит активные и до 200 завершённых заданий и публикует `job.updated` при каждом изменении. `batch.Batch` добавляет бюджет памяти одновременно выполняемых элементов и повтор упавших/отменённых.

## Анализ пары карт

```text
validate -> оценка памяти -> [auto/on: блочный режим] -> нормализация яркости
  -> регистрация (manual: affine/homography [+RANSAC] | orb/sift [+homography] | saved)
  -> домен = перекрытие ∩ валидные данные (NoData) ∩ ROI
  -> метод сравнения (монолитно или полосами) -> маска ∩ домен, модуль различия
  -> статистика, области, предупреждения, метаданные (SHA-256 маски)
```

Лимит памяти передаётся вызывающей стороной (`run_analysis(memory_limit=…)`, по умолчанию 4 ГиБ). Формулы — [docs/MATHEMATICS.md](docs/MATHEMATICS.md), алгоритмы — [docs/ALGORITHMS.md](docs/ALGORITHMS.md).

## Форматы файлов

Полное описание — [docs/DATA_FORMATS.md](docs/DATA_FORMATS.md).

| Файл | Содержимое |
|---|---|
| `*.czproj` | JSON: `format = "cartalyze-project"`, `version = 3`, `app_version`, `name`, `created`, `modified`, `layers[]` (id, name, kind, role, относительный `path`, visible, opacity, `sha256`, size, info, date, group), `registration`, `params`, `runs[]`, `annotations`, `rois`, `epochs`, `extra` (`migrations`, `saved_transform`, `change_review`, `research`, `forecasts`, `ai_history`, `objects_editor`, `tracking`, `demo`, …). Предел 64 МиБ. Версии 1 и 2 мигрируют при загрузке (`project.MIGRATIONS`) |
| `*.czproj.bak` | предыдущая версия файла проекта (создаётся `save_with_backup`) |
| `*.czproj.autosave` | снимок проекта с полем `autosave` (`time`, `original`); удаляется после явного сохранения. Для несохранённого проекта — `untitled*.czproj.autosave` в каталоге автосохранений данных приложения |
| `<проект>_results/<id>/` | `result.npz` (`registered`, `overlap`, `changes`, `matrix`, `difference`), `meta.json` |
| `*.czpkg` | ZIP: проект с копиями данных (consolidate), `<проект>_results/`, `archive_manifest.json` (`format = "cartalyze-archive"`, `version = 1`, `project`, `files: {путь: sha256}`) |
| manifest эксперимента (JSON) | `format = "cartalyze-experiment"`, `version = 1`, входы с SHA-256, seed, repeats, методы, точки, допуски, среда, `frozen_sha256`; запуски — в `runs/<id>/` (`results.json`, `results.csv`, `report.md`, маски, `replay_check.json`) |
| `batch_summary.json` | сводка пакета: состояние, прогресс и ошибка каждого элемента |

## Безопасность импорта архива

Перед распаковкой `.czpkg` проверяются: число файлов (≤ 20 000), суммарный размер (≤ 4 ГиБ), отсутствие символических ссылок, абсолютных путей, имён с `:` и выхода за каталог назначения; каталог назначения должен быть пуст. После распаковки сверяются SHA-256 всех файлов по `archive_manifest.json`.

## AI Center

```text
запрос -> модель предлагает tool_call -> проверка JSON-схемы -> проверка уровня доступа
       -> подтверждение (modify) -> AnalysisJob -> result_id -> объяснение со ссылкой на result_id
```

Модель не вычисляет числа: все значения берутся из результатов инструментов. История диалога сохраняется в `extra.ai_history` после удаления секретов. Подробно — [docs/AI_ASSISTANT.md](docs/AI_ASSISTANT.md).

## QGIS

Python QGIS обычно несовместим с Python приложения, поэтому `qgis_runner` запускает вычисление отдельным процессом интерпретатора QGIS; входы и выходы передаются через NPZ/JSON во временном каталоге. Поиск: `QGIS_PREFIX_PATH`, `C:\OSGeo4W*`, `C:\Program Files\QGIS*` (`python-qgis*.bat`), `qgis_process` в PATH; в Linux — `qgis_process` и системный `python3`. QGIS-движок поддерживает только ручную affine-регистрацию; homography, автоматическая регистрация, сохранённое преобразование и блочный режим — только Native.

## История

- rc.4: `appcore`, `photometric`, `objects`, `gui/bottom`, токены Concept D; формат проекта 2 (даты слоёв, эпохи). Рабочие пространства — страницы `QTabWidget` с собственной панелью навигации; режимы вида не пересоздают проект.
- 2.0.0-rc.1: `contracts`, `project_ops`, `io_adapters`, `vector_ops`, `registration2`, `change2`, `tiled`, `semantics`, `editing`, `tracking`, `statistics`, `forecast`, `batch`, `tiles`, `manifest`, `qgis_runner`, `demo_project`, `ai/`, `gui/studios`, `gui/ai_center`, `gui/screens`; формат проекта 2 сохранён.
- 2.0.0-rc.2 (в работе): `events`, `jobs`, `settings`, `reconstruction`, `gui/dialogs2`, `gui/changes_panel`, `gui/measure_panel`; формат проекта 3 с явными миграциями; homography, RANSAC по GCP, NoData, ROI и блочный режим в `analysis`; перепроецирование и world-файлы; оболочка Concept D (`gui/shell`, `gui/mapheader`; заголовок с рабочими пространствами вместо строки меню и навигации `QTabWidget`).
