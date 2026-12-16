# Руководство разработчика

Структура и форматы — в [ARCHITECTURE.md](../ARCHITECTURE.md). Окружение: Python 3.13 (поддерживаются 3.10–3.13), `python -m pip install -r requirements-dev.txt`.

## Точки входа

| Что | Где |
|---|---|
| GUI | `python -m cartalyze` → `cartalyze.gui.app.main` (`--selftest`, `--screenshots DIR`, `--demo`, путь к `.czproj`) |
| CLI | `run_cli.py` → `cartalyze.cli.main` (в сборке `cartalyze-cli.exe`) |
| Анализ пары | `cartalyze.analysis.run_analysis(ref, mov, AnalysisParams, src, dst, validation, reference_geo, cancel=, progress=, memory_limit=, reference_valid=, moving_valid=, saved_matrix=)`; `robust_gcp_inliers`, `change_heatmap`, `estimate_memory_bytes` |
| Проект | `cartalyze.project.Project` (`load`, `save`, `add_layer`, `set_group`, `store_result`, `load_result`, `extra`); `migrate_data`, `MIGRATIONS`, `PROJECT_VERSION = 3` |
| Операции над проектом | `cartalyze.project_ops` (`UndoStack` с `apply`/`add_layer`/`remove_layer`/`set_params`/`set_epochs`, `save_with_backup`, `autosave`, `load_recovered`, `find_recoverable`, `recover`, `discard_recoverable`, `export_archive`, `import_archive`, `find_relink_candidates`, `relink_checked`) |
| Задания | `cartalyze.contracts.AnalysisJob`, `JobRunner`; реестр — `cartalyze.jobs.JobRegistry.instance()`; пакеты — `cartalyze.batch.Batch`, `run_pair_batch` |
| События | `cartalyze.events.publish(topic, **payload)`, `get_bus().subscribe(topic, fn)` / `unsubscribe(token)` |
| Настройки | `cartalyze.settings` (`get`, `set`, `memory_limit_bytes`, `tiled_default`, `engine_default`, `default_crs`, `data_paths`, `use_store` для тестов) |
| GIS | `cartalyze.geo.reproject_raster`, `georef_from_gcps`; `cartalyze.io_raster.read_world_file`, `write_world_file` |
| Временной анализ | `cartalyze.forecast.forecast_series`, `save_forecast`, `list_forecasts`; `cartalyze.reconstruction.reconstruct`, `save_layer` |
| Исследования | `cartalyze.research.run_experiment`, `save_result`, `list_results`, `export_report_html` |
| AI | `cartalyze.ai.providers.create_provider(default_profile('offline'))`, `cartalyze.ai.tools.ToolRegistry`, `cartalyze.ai.agent.AgentSession` (`ask`, `stream_turn`, `ask_structured`), `save_history`/`load_history` |
| Главное окно | `cartalyze.gui.main_window.MainWindow`; элементы оболочки — `cartalyze.gui.shell`, `cartalyze.gui.mapheader` |

## Примеры

```python
from cartalyze.change2 import robust_change
res = robust_change(reference_rgb, registered_rgb, valid_mask, threshold=20.0, radius=1, min_area=9)

from cartalyze.tiled import tiled_difference
out = tiled_difference(ref_memmap, mov_memmap, valid_memmap, method='robust',
                       budget_bytes=256 * 2**20, out_path='changes.npy')

from cartalyze.contracts import AnalysisJob, JobRunner
runner = JobRunner(max_parallel=2)
job = AnalysisJob(type='compare', params={'method': 'robust'})
runner.submit(job, lambda job, cancel, progress: ...)   # JobFunc(job, cancel, progress)
runner.wait(job.id)

from cartalyze.analysis import AnalysisParams, run_analysis
params = AnalysisParams(registration='manual', transform_model='homography', manual_robust=True,
                        robust_threshold=3.0, method='robust', tiled='auto', use_nodata=True,
                        roi=[0, 0, 512, 512])
res = run_analysis(ref_rgb, mov_rgb, params, src_pts, dst_pts, memory_limit=4 * 2**30,
                   reference_valid=ref.valid_mask(), moving_valid=mov.valid_mask())
res.gcp_inliers, res.used_tiled, res.difference           # маска RANSAC, блочный режим, модуль различия

from cartalyze import events
token = events.get_bus().subscribe('project.changed', lambda topic, **kw: print(topic, kw.get('reason')))

from cartalyze.reconstruction import reconstruct
recon = reconstruct(project, 1980, min_confidence=0.2)    # {'mode', 'features', 'confidence', 'basis', ...}
```

## Как расширять

- **Метод сравнения:** функция-маска; имя — в `analysis.METHODS` и `METHOD_NOTES`; подпись — в `gui/panels.METHOD_TITLES`; при поддержке блочного режима — в `tiled.TILED_METHODS` с тестом совпадения бит-в-бит с монолитной версией; тесты и строка в `tools/bench_change.py`.
- **Инструмент AI Center:** `Tool(name, description, parameters, func, access, result_type)` в `ai/tools.build_tools`; `access` — `read`, `compute` или `modify` (`modify` требует подтверждения пользователя); функция возвращает только реальные данные сервиса; пути — только через `safe_path`. Добавьте имя в `REQUIRED_TOOLS` и тест.
- **AI-провайдер:** подкласс `Provider` (или `OpenAICompatibleProvider`), запись в `PRESETS`, перевод формата ответа в OpenAI-форму (`role`, `content`, `tool_calls`), сценарий в `tests/http_fake.py`. Ключ — только через `resolve_key`/`keystore`.
- **Векторный формат:** `load_*`/запись в `io_adapters`, расширение в `VECTOR_FORMATS`; атомарная запись, предупреждения о потере свойств, без автоматического назначения CRS.
- **Источник тайлов:** `tiles.TileSource` с атрибуцией и лицензией; кэш — только при `allowed_cache=True`.
- **Длительная работа:** `CancelToken.check()` между этапами; в GUI — `TaskThread` (`gui/workers.py`), не блокируйте GUI-поток. Задание, которое должно быть видно пользователю, регистрируйте в `JobRegistry.instance().start(name, kind)` (задания `JobRunner` регистрируются автоматически).
- **Поле проекта:** аддитивные данные студий — ключ в `project.extra` (опишите его в [DATA_FORMATS.md](DATA_FORMATS.md#13-раздел-extra)); изменение структуры основного словаря — новая функция миграции в `project.MIGRATIONS`, увеличение `PROJECT_VERSION` и тест открытия файла прежней версии.
- **Параметр анализа:** поле `AnalysisParams` со значением по умолчанию, проверка в `validate()`; `from_dict` игнорирует неизвестные ключи и подставляет значения по умолчанию, поэтому старые проекты читаются без изменений.
- **События:** изменения состояния публикуйте через `events.publish(topic, …)` в блоке `try` (сбой шины не должен ломать операцию); подписчики GUI переносят обработку в GUI-поток.
- **Настройка:** ключ и значение по умолчанию — в `settings.DEFAULTS`, типизированный помощник — в `settings`; ключи API в настройках не хранятся.

## Правила

- Ядро не импортирует Qt и `cartalyze.ai`.
- Исходные файлы пользователя только читаются; запись — во временный файл + `os.replace`.
- Синтетические данные помечаются (`synthetic: true`, «синт.» в именах слоёв, `data_kind` в manifest).
- Пороги диагностики и параметры методов фиксируются до измерений, не подбираются по итоговым данным.
- Стиль: PEP 8, type hints, `pathlib`, `ruff check .` (правила в `ruff.toml`).
- GUI-тесты без дисплея: `QT_QPA_PLATFORM=offscreen`. Тесты пакетов работ rc.2 названы `tests/test_wp_<пакет>_*.py` (A1 — анализ/GIS, A2 — проект/события/исследования/AI-ядро, B2 — панели/студии, C — диалоги/AI Center); см. [TEST_PROGRAM.md](TEST_PROGRAM.md).
- Алгоритм, формула или формат меняются вместе с документацией: [ALGORITHMS.md](ALGORITHMS.md), [MATHEMATICS.md](MATHEMATICS.md), [DATA_FORMATS.md](DATA_FORMATS.md).

## Инструменты (`tools/`)

| Скрипт | Назначение |
|---|---|
| `bench_change.py` | сравнение методов на синтетических сценариях (CT-05/CT-13) |
| `bench_tiled.py` | блочный режим против монолитного (CT-19/CT-24) |
| `measure_performance.py` | замеры импорта, показа, сравнения, экспорта (RC.4) |
| `verify_mistral.py` | живая проверка Mistral с ключом пользователя (RC.4) |
| `make_icon.py` | генерация значка приложения |

Снимки интерфейса: `Cartalyze.exe --screenshots DIR` (или `python -m cartalyze.gui.app --screenshots DIR`) — реальный рендер окна (`QWidget.grab`) на синтетическом демо-проекте после реальных операций (анализ `robust`, распознавание, трекинг, статистика, запросы AI Center в режиме Offline): стартовый экран и 11 страниц, темы dark/light, 1366×768 и 1920×1080. Список снимков — `DIR/screenshots.json`, их число — `DIR/done.txt`.
