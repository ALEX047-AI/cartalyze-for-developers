# Архитектура Cartalyze 2.0

## Принципы

- Вычислительное ядро не зависит от Qt и от AI: GUI, CLI и AI Center вызывают одни и те же функции.
- Длительные операции выполняются вне GUI-потока (`TaskThread` в GUI, `AnalysisJob`/`JobRunner` в ядре) с `CancelToken.check()` между этапами.
- Исходные файлы только читаются; запись — во временный файл и `os.replace`.
- QGIS не подменяется Native: недоступность движка сообщается явно.
- Нет веб-сервера и React; сеть используется только по явному действию пользователя (сетевые карты, облачный AI-провайдер).

## Поток данных

```text
 GUI (gui/*)          CLI (cli.py)          AI Center (ai/agent.py -> ai/tools.py)
     \                    |                       /
      +-------------------+----------------------+
                          v
              Project Manager (project.py, project_ops.py)
                          v
              AnalysisJob / JobRunner (contracts.py, batch.py)
                          v
   +-------------+---------------+----------------+------------------+
   | GIS и данные| Регистрация   | Сравнение      | Объекты и эпохи  |
   | geo,        | registration, | analysis,      | semantics,       |
   | io_raster,  | registration2,| change2,       | editing,         |
   | io_vector,  | automatic     | tiled,         | tracking,        |
   | io_adapters,|               | refinement,    | statistics,      |
   | vector_ops, |               | interpolation, | forecast,        |
   | tiles       |               | adaptive       | objects          |
   +-------------+---------------+----------------+------------------+
                          v
        Результаты: история запусков проекта, export.py, manifest.py
                          v
                     UI / отчёт / CLI JSON
```

```mermaid
flowchart LR
  UI[GUI / CLI] --> PM[Project Manager]
  AI[AI Center] -->|ToolRegistry| PM
  PM --> JOB[AnalysisJob]
  JOB --> BE[Native / QGIS backend]
  BE --> RS[Results Storage]
  RS --> UI
  RS -->|result_id| AI
```

## Слои и модули

| Слой | Модули |
|---|---|
| Интерфейс | `gui/main_window` (меню, автосохранение, архив, восстановление), `gui/panels`, `gui/bottom`, `gui/viewer`, `gui/preview3d_widget`, `gui/studios` (Объекты, Эпохи, Статистика, Пакет, каталог источников, сетевая карта), `gui/ai_center`, `gui/dialogs` (настройки, о программе), `gui/screens` (снимки окна), `gui/theme`, `gui/icons`, `gui/workers` |
| AI Center | `ai/providers` (протоколы провайдеров), `ai/tools` (реестр 13 инструментов), `ai/agent` (`AgentSession`); унаследованный помощник RC.4 — `assistant/` (в т. ч. `keystore`) |
| CLI | `cli` (`cartalyze-cli`), `selftest` |
| Проекты | `project` (формат 2, поле `extra`), `project_ops` (Undo/Redo, `.bak`, автосохранение, восстановление, `.czpkg`, relink) |
| Контракты и задания | `contracts` (`Source`, `MapLayer`, `Epoch`, `ROI`, `GCP`, `Transform`, `JobResult`, `Annotation`, `Experiment`, `ProviderProfile`, `AnalysisJob`, `JobRunner`), `tasks` (`CancelToken`), `batch` |
| Анализ | `analysis` (цикл, `METHODS`), `registration`, `registration2`, `automatic`, `comparison`, `refinement`, `interpolation`, `adaptive`, `photometric`, `change2` (`robust`), `tiled`, `metrics`, `objects` |
| Объекты и эпохи | `semantics` (эвристика по цвету), `editing`, `tracking`, `statistics`, `forecast` |
| Движки | `engines` (Native, QGIS), `qgis_backend`, `qgis_runner` (отдельный процесс QGIS) |
| GIS и данные | `geo`, `io_raster`, `io_vector`, `io_adapters`, `vector_ops`, `tiles`, `export` |
| Исследования | `research`, `experiments`, `stress_experiment`, `*_experiment`, `benchmark`, `manifest`, `demo`, `demo_project` |
| Просмотр 3D | `preview3d` (без Qt) |
| Служебное | `appcore` (журнал с ротацией, перехват исключений), `result_metadata` |

## Жизненный цикл задания

```text
queued --start--> running --ok-------> succeeded
   |                 |----исключение--> failed
   +----cancel-------+----cancel------> cancelled
```

`AnalysisJob` хранит состояние, прогресс, сообщение и ошибку; переходы проверяются (из терминального состояния выйти нельзя). `JobRunner` ограничивает параллелизм семафором (по умолчанию 2), поддерживает `wait`, `cancel`, `result`. `batch.Batch` добавляет бюджет памяти одновременно выполняемых элементов и повтор упавших/отменённых.

## Форматы файлов

| Файл | Содержимое |
|---|---|
| `*.czproj` | JSON: `format = "cartalyze-project"`, `version = 2`, `app_version`, `name`, `created`, `modified`, `layers[]` (id, name, kind, role, относительный `path`, visible, opacity, `sha256`, size, info, date), `registration`, `params`, `runs[]`, `annotations`, `rois`, `epochs`, `extra` (произвольный словарь, например сведения демо-проекта). Предел 64 МиБ. Версия 1 читается без потерь |
| `*.czproj.bak` | предыдущая версия файла проекта (создаётся `save_with_backup`) |
| `*.czproj.autosave` | снимок проекта с полем `autosave` (`time`, `original`); удаляется после явного сохранения. Для несохранённого проекта — `untitled.czproj.autosave` в каталоге данных приложения |
| `<проект>_results/` | сохранённые результаты анализов |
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

Модель не вычисляет числа: все значения берутся из результатов инструментов. Подробно — [docs/AI_ASSISTANT.md](docs/AI_ASSISTANT.md).

## QGIS

Python QGIS обычно несовместим с Python приложения, поэтому `qgis_runner` запускает вычисление отдельным процессом интерпретатора QGIS; входы и выходы передаются через NPZ/JSON во временном каталоге. Поиск: `QGIS_PREFIX_PATH`, `C:\OSGeo4W*`, `C:\Program Files\QGIS*` (`python-qgis*.bat`), `qgis_process` в PATH; в Linux — `qgis_process` и системный `python3`.

## История

- rc.4: `appcore`, `photometric`, `objects`, `gui/bottom`, токены Concept D; формат проекта 2 (даты слоёв, эпохи). Рабочие пространства — страницы `QTabWidget` с собственной панелью навигации; режимы вида не пересоздают проект.
- 2.0.0-rc.1: модули, перечисленные выше как новые (`contracts`, `project_ops`, `io_adapters`, `vector_ops`, `registration2`, `change2`, `tiled`, `semantics`, `editing`, `tracking`, `statistics`, `forecast`, `batch`, `tiles`, `manifest`, `qgis_runner`, `demo_project`, `ai/`, `gui/studios`, `gui/ai_center`, `gui/screens`), формат проекта сохранён.
