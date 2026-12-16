# Форматы данных Cartalyze 2.0

Документ описывает файлы, которые Cartalyze читает и пишет. Источник истины — код (`cartalyze/project.py`, `project_ops.py`, `manifest.py`, `export.py`, `io_raster.py`, `io_adapters.py`, `io_vector.py`); при расхождении документа и кода верен код. Все JSON-файлы пишутся в UTF-8 без `NaN`/`Infinity` (`allow_nan=False`), запись — во временный файл и `os.replace`.

## 1. Проект `.czproj` (формат 3)

JSON-объект. Предел размера файла — 64 МиБ (`MAX_PROJECT_BYTES`). Пути слоёв хранятся относительно каталога проекта.

| Ключ | Тип | Содержимое |
|---|---|---|
| `format` | строка | всегда `"cartalyze-project"` |
| `version` | число | `3` (`PROJECT_VERSION`) |
| `app_version` | строка | версия Cartalyze, сохранившая файл |
| `name`, `created`, `modified` | строки | имя проекта; время ISO 8601 (локальное, без зоны) |
| `layers[]` | массив | слои (см. ниже) |
| `registration` | объект | `source`, `target` — основные пары точек; `validation_source`, `validation_target` — независимые контрольные точки (пиксели совмещаемой карты / эталона) |
| `params` | объект | параметры анализа `AnalysisParams` (см. ниже) |
| `runs[]` | массив | история запусков: `id`, `created`, `params`, `statistics` (без `diagnostics`), `reference_layer`, `moving_layer`, `directory` |
| `annotations[]` | массив | `{id, kind: "roi" \| "note", rect: [x, y, w, h], text}` в пикселях эталона (для заметки `w = h = 0`) |
| `rois` | массив | унаследованное поле RC; сохраняется без изменений, ROI в 2.0 хранятся в `annotations` с `kind = "roi"` |
| `epochs` | объект | `{a: id слоя \| null, b: id слоя \| null}` — выбранная пара эпох |
| `extra` | объект | расширения (см. § 1.3); неизвестные ключи сохраняются как есть |

**Слой** (`layers[]`): `id`, `name`, `kind` (`raster` \| `vector`), `role` (`reference`, `moving`, `truth`, `dem`, `other`), `path` (относительный), `visible`, `opacity`, `sha256`, `size` (байт), `info` (сведения о файле: размеры, CRS, NoData и т. п.), `date` (`ГГГГ`, `ГГГГ-ММ` или `ГГГГ-ММ-ДД`; пусто — не указана), `group` (группа в панели слоёв; пусто — без группы; **новое в формате 3**, до 80 символов).

**`params`** (`AnalysisParams.to_dict`): `registration` (`manual`, `orb`, `sift`, `saved`), `method` (`baseline`, `refined`, `matched`, `adaptive`, `robust`), `threshold` (0–255), `engine` (`native`, `qgis`), `seed`, `max_features`, `ratio`, `reprojection_threshold`, `min_area`, `radius`, `photometric` (`none`, `robust`, `histogram`) и поля 2.0: `transform_model` (`affine` \| `homography`), `manual_robust` (RANSAC по ручным точкам), `robust_threshold` (порог отбраковки, пикс.), `tiled` (`auto` \| `off` \| `on`), `use_nodata`, `roi` (`[x0, y0, x1, y1]` в пикселях эталона или `null`). При чтении неизвестные ключи игнорируются, отсутствующие получают значения по умолчанию (`AnalysisParams.from_dict`), поэтому параметры проектов RC.4 и 2.0.0-rc.1 читаются без ошибок (`tests/test_wp_a1_analysis.py::test_defaults_and_backward_compatible_from_dict`).

### 1.1. Миграции

Файл более новой версии, чем `PROJECT_VERSION`, не открывается («Проект создан более новой версией Cartalyze»). Старые версии приводятся к текущей явными шагами (`project.MIGRATIONS`):

| Шаг | Изменения |
|---|---|
| 1 → 2 | добавлены `date` слоёв (пусто), `epochs = {a: null, b: null}`, `extra = {}` |
| 2 → 3 | добавлено поле `group` слоёв (пусто) |

Шаги аддитивны и не удаляют данных. Применённые шаги запоминаются (`Project.applied_migrations`) и при следующем сохранении дописываются в `extra.migrations` записями `{from, to, changes, time, app_version}`; до сохранения исходный файл не меняется. Проверка: `tests/test_wp_a2_project.py` (`test_v1_file_migrated_and_recorded_on_save`, `test_v2_file_and_newer_version`).

### 1.2. Сопутствующие файлы проекта

| Файл | Содержимое |
|---|---|
| `*.czproj.bak` | предыдущая версия проекта (создаётся `project_ops.save_with_backup`) |
| `*.czproj.autosave` | снимок проекта с полем `autosave` (`time`, `original`); удаляется после явного сохранения. Для несохранённого проекта — `untitled*.czproj.autosave` в каталоге автосохранений данных приложения |
| `<проект>_results/<id запуска>/result.npz` | массивы результата: `registered`, `overlap`, `changes`, `matrix` и (с 2.0.0-rc.2) `difference` — модуль различия uint8 |
| `<проект>_results/<id запуска>/meta.json` | `metadata` (параметры, матрица, SHA-256 маски, контекст проекта), `statistics`, `warnings`, `fit_rmse_px`, `validation_rmse_px`, `regions` и поля 2.0.0-rc.2: `gcp_inliers`, `used_tiled`, `transform_model`, `roi`. В результатах, сохранённых раньше, этих полей нет — при загрузке берутся значения по умолчанию (`test_old_result_without_new_fields`) |

### 1.3. Раздел `extra`

| Ключ | Кто пишет | Содержимое |
|---|---|---|
| `migrations` | `project.Project.save` | журнал применённых миграций формата (§ 1.1) |
| `demo` | `demo_project` | `{synthetic: true, seed, events, pixel_m, license}` — признак синтетического демо-проекта |
| `epochs` | `demo_project`, диалог импорта | список эпох `{id, layer_id, date, source}` |
| `crs`, `description` | диалог «Новый проект» | CRS проекта, заданная при создании; описание |
| `saved_transform` | панель регистрации | `{matrix: [9 чисел, 3×3 построчно], model: "affine" \| "homography", created, fit_rmse_px}` — используется режимом регистрации `saved` |
| `change_review` | панель «Изменения» | `{ключ области: статус}`, ключ — bbox области `"x,y,w,h"`, статус — `confirmed`, `rejected`, `fix` |
| `objects_editor` | студия «Объекты» | состояние редактора разметки: `layer_id`, `source`, `predictions` (неизменяемое предсказание), `edits` (журнал правок), `redo`, `raster_layer` |
| `tracking` | студия «Эпохи» | `{result, dynamics}` — результат трекинга и таблица динамики |
| `research` | `research.save_result` | до 50 последних результатов экспериментов: `id` (`rs-…`), `saved`, `experiment`, `title`, `algorithm`, `methodology`, `seeds`, `repeats`, `parameters`, `columns`, `rows` (≤ 2000, при усечении — `rows_truncated`), `summary`, `meta`, `synthetic`, `data_note`, `input_hashes`, `cartalyze_version` |
| `forecasts` | `forecast.save_forecast` | до 50 последних прогнозов: `id` (`fc-…`), `saved`, `label`, `metric`, `mode`, `model`, `forecast: [{t, value, low, high}]`, `interval: {method: "±1.96·σ ошибок holdout", calibrated: false, note}`, `models`, `split`, `step_years`, `warnings`. Прогноз без интервала не сохраняется |
| `ai_history` | `ai.agent.save_history` | `{saved, messages, provider, limit}` — история диалога AI Center: до 200 сообщений, каждое до 8000 символов, роли `system`/`user`/`assistant`/`tool`, секреты (ключи API, токены, пароли) заменены на `[секрет скрыт]` |

## 2. Переносимый архив `.czpkg`

ZIP: проект с копиями данных (consolidate), каталог `<проект>_results/`, `archive_manifest.json` (`format = "cartalyze-archive"`, `version = 1`, `project`, `files: {путь: sha256}`). Перед распаковкой проверяются: ≤ 20 000 файлов, ≤ 4 ГиБ суммарно, нет символических ссылок, абсолютных путей, имён с `:` и выхода за каталог назначения; каталог назначения должен быть пуст. После распаковки сверяются SHA-256 всех файлов (`tests/test_project_ops.py`).

## 3. Manifest эксперимента и результаты прогонов

| Файл | Содержимое |
|---|---|
| `manifest.json` | `format = "cartalyze-experiment"`, `version = 1`, `id` (`exp-…`), `name`, `created`, входы с SHA-256 (reference, moving, truth, domain), seed, repeats, методы, параметры, точки регистрации, допуски, сведения о среде, `data_kind` (`synthetic` \| `real`), `frozen_sha256` |
| `runs/<id>/results.json`, `results.csv`, `report.md` | метрики каждого метода и повтора; маски методов |
| `runs/<id>/replay_check.json` | только для `replay`: совпадение хешей масок, разницы метрик, `ok` |
| `batch_summary.json` | сводка пакета: состояние, прогресс и ошибка каждого элемента |

Создание manifest из командной строки — `cartalyze-cli manifest-create` (см. [TEST_PROGRAM.md](TEST_PROGRAM.md#5-команды)); подробности — [RESEARCH.md](RESEARCH.md).

## 4. Экспорт результата анализа (`export.EXPORT_FORMATS`)

Каждый файл после записи читается повторно и сверяется (`check.verified = true`), иначе — `ExportError`.

| Формат | Расширение | Содержимое | Проверка чтения |
|---|---|---|---|
| `png` | `.png` | наложение маски различий на эталон | пиксели совпадают точно |
| `jpeg` | `.jpg` | то же, JPEG | размер |
| `geotiff` | `.tif` | маска различий 0/255 с привязкой эталона | данные и привязка совпадают |
| `geojson` | `.geojson` | полигоны областей различий (нужна геопривязка) | число объектов |
| `csv` | `.csv` | области: `id, pixels, bbox_x, bbox_y, bbox_w, bbox_h, centroid_x, centroid_y, area_m2` | число строк |
| `json` | `.json` | метаданные запуска, статистика, предупреждения, области | `changes_sha256` |
| `html` | `.html` | отчёт с наложением и метаданными | наличие `changes_sha256` |
| `difference` | `.png` | **новое в rc.2**: модуль различия (палитра inferno, шкала 0–255), серым — вне области сравнения; под изображением цветовая шкала | пиксели и iTXt-метаданные |
| `heatmap` | `.png` | **новое в rc.2**: плотность различий (палитра turbo поверх полутонового эталона, шкала 0…максимум плотности, σ = 15 пикс.); серым — вне области сравнения | пиксели и iTXt-метаданные |

PNG форматов `difference`/`heatmap` содержат текстовый блок iTXt `cartalyze` (JSON): `kind`, `vmin`, `vmax`, `title`, `method` или `sigma_px`, `changes_sha256`, `image_height`, `image_width`. Изображение находится в левом верхнем углу холста, шкала — под ним. Определение плотности — [MATHEMATICS.md](MATHEMATICS.md#карта-различий-и-тепловая-карта).

CLI: `cartalyze-cli analyze --project P --export out.png --format heatmap`; без `--format` формат определяется по расширению (`.png .jpg .tif .geojson .csv .json .html`), `difference`/`heatmap` задаются только явно.

**Метаданные пакетного экспорта** (диалог «Экспорт», флажок метаданных): `<префикс>_metadata.json` — `format = "cartalyze-export-metadata"`, `version = 1`, `created`, `cartalyze_version`, `environment`, `project {name, file, crs}`, `area`, `output_crs`, `inputs[]` (имя, роль, тип, дата, SHA-256, файл), `items`, `errors`, `note`.

## 5. Растры

| Формат | Чтение | Запись |
|---|---|---|
| PNG, JPEG | Pillow; палитровые, RGBA, CMYK и др. приводятся к RGB/L; 16/32-битные сохраняют глубину. Привязка — из world-файла (§ 5.1) | `save_png`, `save_jpeg` |
| TIFF / GeoTIFF | tifffile; EPSG, геопривязка, NoData | `save_geotiff` (EPSG и NoData) |

Предел импорта — 120 Мпикс (`MAX_PIXELS_DEFAULT`); минимальный размер 2×2. Маска валидных пикселей — `RasterData.valid_mask()` (False для пикселей, равных NoData во всех каналах).

### 5.1. World-файлы (новое в rc.2)

- Имена: `.pgw` (PNG), `.jgw` (JPEG), `.tfw` (TIFF); для прочих расширений — первая и последняя буква расширения + `w`.
- Содержимое — 6 чисел по одному в строке: `A, D, B, E, C, F`, где `C, F` — координаты **центра** верхнего левого пикселя; внутри Cartalyze хранится угловая аффинная привязка (`GeoRef.transform`), пересчёт `c = C − 0,5·A − 0,5·B`, `f = F − 0,5·D − 0,5·E`.
- CRS берётся из соседнего `.prj` (WKT); если его нет или он не распознан, привязка без CRS (метры и м² не вычисляются).
- `load_raster` автоматически читает world-файл рядом с **PNG и JPEG** (8-битных); для TIFF используется привязка GeoTIFF, world-файл `.tfw` автоматически не читается. Повреждённый world-файл игнорируется с пометкой в `notes`.
- `io_raster.write_world_file(путь_изображения, georef)` пишет world-файл, проверяет его обратным чтением и (если задана CRS) пишет `.prj` в ESRI WKT. В 2.0.0-rc.2 это функция API ядра; из окна и CLI она не вызывается.

Проверка: `tests/test_wp_a1_export_geo.py::test_extensions_and_round_trip`.

### 5.2. Перепроецирование (новое в rc.2)

`geo.reproject_raster(array, georef, dst_crs, resolution=None, interpolation='bilinear'|'nearest', nodata=None)` — растр в северной ориентации в целевой CRS; используется диалогом экспорта (выбор CRS вывода; маски — `nearest`) и командой `cartalyze-cli reproject`. Предел результата — 200 Мпикс. Подробнее — [ALGORITHMS.md](ALGORITHMS.md#16-перепроецирование-растра).

## 6. Векторы

Собственные кодеки без GDAL (`io_adapters.VECTOR_FORMATS`):

| Формат | Расширения | Чтение | Запись | Особенности |
|---|---|---|---|---|
| GeoJSON | `.geojson`, `.json` | да | да | не-WGS 84 CRS пишется устаревшим членом `crs` (с предупреждением); неизвестная CRS — служебная пометка |
| CSV | `.csv` | да | да | столбцы `x/y`, `lon/lat`, `longitude/latitude`, `easting/northing`, `долгота/широта` или `wkt`/`geometry`; десятичная запятая |
| KML | `.kml` | да | да | CRS — WGS 84 (при записи координаты перепроецируются в EPSG:4326); атрибуты хранятся как текст |
| Shapefile | `.shp` (+`.shx`, `.dbf`, `.prj`, `.cpg`) | да | да | Point/MultiPoint/PolyLine/Polygon; DBF C/N/F/L/D; имена полей сокращаются до 10 байт, текст — до 254 байт, `id` объектов не хранится (всё с предупреждениями) |
| GeoPackage | `.gpkg` | да (`mode=ro`) | да | без CRS — «Undefined cartesian SRS» (srs_id = −1); исходные `id` заменяются автоматическими `fid` |

Неизвестная CRS не назначается автоматически. Запись атомарная и возвращает предупреждения о потере свойств формата. Импорт не-GeoJSON векторов в проект создаёт GeoJSON-копию; исходник не меняется.

**Реконструкция** (`reconstruction.save_layer`) — GeoJSON `FeatureCollection` с атрибутом `confidence` у каждого объекта и корневым членом `cartalyze_reconstruction` (`year`, `mode`, `method`, `basis`, `warnings`, `synthetic`). Добавленный в проект слой реконструкции попадает в группу «Реконструкции» и не используется как эпоха.

## 7. Настройки и диагностика

Настройки окна хранятся в `QSettings('Cartalyze', 'Cartalyze')` (на Windows — реестр HKCU). Ключи и значения по умолчанию — `cartalyze/settings.py` (`DEFAULTS`): `theme`, `language`, `ui_scale`, `default_crs`, `coord_format`, `engine_default`, `memory_limit_gib` (4,0; допустимо 0,25–64), `tiled_default` (`auto`), `paths/projects`; профили AI Center — `ai/profiles`, согласие — `ai/<провайдер>/consent`. Ключи API в настройках не хранятся. Файл диагностики — [DIAGNOSTICS.md](DIAGNOSTICS.md).
