# Руководство разработчика

Структура и форматы — в [ARCHITECTURE.md](../ARCHITECTURE.md). Окружение: Python 3.13 (поддерживаются 3.10–3.13), `python -m pip install -r requirements-dev.txt`.

## Точки входа

| Что | Где |
|---|---|
| GUI | `python -m cartalyze` → `cartalyze.gui.app.main` (`--selftest`, `--screenshots DIR`, `--demo`, путь к `.czproj`) |
| CLI | `run_cli.py` → `cartalyze.cli.main` (в сборке `cartalyze-cli.exe`) |
| Анализ пары | `cartalyze.analysis.run_analysis(ref, mov, AnalysisParams, src, dst, validation, reference_geo, cancel=, progress=)` |
| Проект | `cartalyze.project.Project` (`load`, `save`, `add_layer`, `store_result`, `extra`) |
| Операции над проектом | `cartalyze.project_ops` (`UndoStack`, `save_with_backup`, `autosave`, `load_recovered`, `export_archive`, `import_archive`, `find_relink_candidates`, `relink_checked`) |
| Задания | `cartalyze.contracts.AnalysisJob`, `JobRunner`; пакеты — `cartalyze.batch.Batch`, `run_pair_batch` |
| AI | `cartalyze.ai.providers.create_provider(default_profile('offline'))`, `cartalyze.ai.tools.ToolRegistry`, `cartalyze.ai.agent.AgentSession` |
| Главное окно | `cartalyze.gui.main_window.MainWindow` |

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
```

## Как расширять

- **Метод сравнения:** функция-маска; имя — в `analysis.METHODS` и `METHOD_NOTES`; подпись — в `gui/panels.METHOD_TITLES`; при поддержке блочного режима — в `tiled.TILED_METHODS` с тестом совпадения бит-в-бит с монолитной версией; тесты и строка в `tools/bench_change.py`.
- **Инструмент AI Center:** `Tool(name, description, parameters, func, access, result_type)` в `ai/tools.build_tools`; `access` — `read`, `compute` или `modify` (`modify` требует подтверждения пользователя); функция возвращает только реальные данные сервиса; пути — только через `safe_path`. Добавьте имя в `REQUIRED_TOOLS` и тест.
- **AI-провайдер:** подкласс `Provider` (или `OpenAICompatibleProvider`), запись в `PRESETS`, перевод формата ответа в OpenAI-форму (`role`, `content`, `tool_calls`), сценарий в `tests/http_fake.py`. Ключ — только через `resolve_key`/`keystore`.
- **Векторный формат:** `load_*`/запись в `io_adapters`, расширение в `VECTOR_FORMATS`; атомарная запись, предупреждения о потере свойств, без автоматического назначения CRS.
- **Источник тайлов:** `tiles.TileSource` с атрибуцией и лицензией; кэш — только при `allowed_cache=True`.
- **Длительная работа:** `CancelToken.check()` между этапами; в GUI — `TaskThread` (`gui/workers.py`), не блокируйте GUI-поток.

## Правила

- Ядро не импортирует Qt и `cartalyze.ai`.
- Исходные файлы пользователя только читаются; запись — во временный файл + `os.replace`.
- Синтетические данные помечаются (`synthetic: true`, «синт.» в именах слоёв, `data_kind` в manifest).
- Пороги диагностики и параметры методов фиксируются до измерений, не подбираются по итоговым данным.
- Стиль: PEP 8, type hints, `pathlib`, `ruff check .` (правила в `ruff.toml`).
- GUI-тесты без дисплея: `QT_QPA_PLATFORM=offscreen`.

## Инструменты (`tools/`)

| Скрипт | Назначение |
|---|---|
| `bench_change.py` | сравнение методов на синтетических сценариях (CT-05/CT-13) |
| `bench_tiled.py` | блочный режим против монолитного (CT-19/CT-24) |
| `measure_performance.py` | замеры импорта, показа, сравнения, экспорта (RC.4) |
| `verify_mistral.py` | живая проверка Mistral с ключом пользователя (RC.4) |
| `make_icon.py` | генерация значка приложения |

Снимки интерфейса: `Cartalyze.exe --screenshots DIR` (или `python -m cartalyze.gui.app --screenshots DIR`) — реальный рендер окна (`QWidget.grab`) на синтетическом демо-проекте после реальных операций (анализ `robust`, распознавание, трекинг, статистика, запросы AI Center в режиме Offline): стартовый экран и 11 страниц, темы dark/light, 1366×768 и 1920×1080. Список снимков — `DIR/screenshots.json`, их число — `DIR/done.txt`.
