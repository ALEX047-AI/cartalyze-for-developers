# Cartalyze

Cartalyze — настольное приложение для совмещения разновременных карт, выявления и измерения изменений местности. Текущая версия — **2.1.0-rc.2** (релиз-кандидат, ветка `release/cartalyze-2.1.0`; изменения — [CHANGELOG.md](CHANGELOG.md)).

Разработка выполняется командой: Александр Сухарев, Егор Заводчиков, Даниил Кулаков.

## Два режима

**Простой режим** (по умолчанию) — пять шагов: «Карты → Совмещение → Сравнение → Изменения → Отчёт». Мастер «Сравнить две карты», подсказки обычными словами, способ совмещения и метод сравнения программа предлагает сама, чувствительность — шкала 1–5, итог — доля и площадь изменений, список крупнейших областей, качество совмещения словами, отчёт HTML или PDF.

**Режим эксперта** (Ctrl+Shift+E) — полный интерфейс Concept D: рабочие пространства Данные, Регистрация, Сравнение, Изменения, Статистика, 3D, Исследования, Объекты, Эпохи, Пакет, AI Center. Оба режима работают с одним проектом.

## Возможности

- **Проекты** `.czproj`: слои, роли, даты, эпохи, опорные точки, ROI, заметки, история анализов, правки разметки; Undo/Redo, резервная копия, автосохранение, восстановление после сбоя, архив `.czpkg` с SHA-256. Исходные карты не изменяются.
- **Данные**: PNG, JPEG, TIFF/GeoTIFF (EPSG, NoData), world-файлы; векторы GeoJSON, Shapefile, GeoPackage, KML, CSV; перепроецирование; сетевые карты XYZ/WMS/WMTS.
- **Совмещение**: опорные точки (affine/homography, RANSAC), автоматически ORB/SIFT с проверкой правдоподобия модели, **по координатам** обеих карт (2.1), сохранённая матрица; RMSE подгонки и независимого контроля.
- **Привязка скана по опорным точкам** (2.1): невязки, ошибка «без одной точки», новый GeoTIFF; окно и `cartalyze-cli georeference`.
- **Сравнение**: методы `baseline`, `refined`, `matched`, `adaptive`, `robust`; блочный режим для крупных листов; карта различий и тепловая карта плотности.
- **Оценка точности по эталону** (2.1): маска или вектор; матрица ошибок, OA с интервалом Уилсона, κ Коэна, P/R/F1/IoU, оценка по блокам; CSV/JSON; `cartalyze-cli analyze --accuracy`.
- **Объекты**: конвейер `cv-pipeline` (сегментация, 32 признака, случайный лес на NumPy, обучен на синтетике), редактор разметки; **дообучение по правкам пользователя** (2.1). Это классическое машинное обучение, не нейросеть; качество на реальных листах — [docs/CV_METHODS.md](docs/CV_METHODS.md).
- **Изменения и измерения**: области со статусами проверки; расстояния, площади, азимуты геодезически при привязке.
- **Эпохи, статистика, пакетная обработка, исследования** (manifest с хешами, `replay`), **отчёты** HTML/PDF (2.1).
- **AI Center** (необязательно): облачные и локальные провайдеры, режимы Offline и Mock; без ключа пользователя облачные запросы не выполняются.
- **CLI** `cartalyze-cli`: `selftest`, `demo`, `analyze`, `batch`, `replay`, `run`, `info`, `engines`, `manifest-create`, `research`, `reproject`, `georeference`.

**Важно.** Красные области — различия изображений, а не подтверждённые изменения местности. Распознавание объектов на реальных картах пока слабое (средний IoU ≈ 0,35 на независимых окнах листов USGS 1950). Ограничения — [docs/KNOWN_LIMITATIONS.md](docs/KNOWN_LIMITATIONS.md).

## Быстрый старт

```text
Windows (исходники):  install_windows.bat  ->  start_windows.bat
Ubuntu (исходники):   ./install_linux.sh   ->  ./start_linux.sh
Вручную:              python -m pip install -r requirements-gui.txt
                      python -m cartalyze
Готовая сборка:       Cartalyze.exe (GUI), cartalyze-cli.exe (консоль)
```

```bat
cartalyze-cli demo --output C:\Temp\CartalyzeDemo
cartalyze-cli analyze --project C:\Temp\CartalyzeDemo\Cartalyze_Demo.czproj --method robust --export C:\Temp\changes.geojson
cartalyze-cli analyze --project C:\Temp\CartalyzeDemo\Cartalyze_Demo.czproj --export C:\Temp\heat.png --format heatmap
```

Проверка: `python -m unittest discover -s tests -t .` (программа испытаний — [docs/TEST_PROGRAM.md](docs/TEST_PROGRAM.md)). Сборка: `build_windows.bat` / `./build_linux.sh` (см. [docs/BUILD_GUIDE.md](docs/BUILD_GUIDE.md)).

AI Center: ключ задаётся переменной окружения (`MISTRAL_API_KEY` для Mistral, `CARTALYZE_API_KEY_<ПРОВАЙДЕР>` для остальных), в системном хранилище `keyring` или на время сеанса. Подробно — [docs/AI_ASSISTANT.md](docs/AI_ASSISTANT.md).

## Статус проверки

| Что | Статус |
|---|---|
| Ядро, проекты, импорт/экспорт, методы сравнения, трекинг, статистика, простой режим, инструменты 2.1 | автотесты на Windows и в Linux — итоги 2.1.0-rc.2 в `Reports/TEST_REPORT.md` комплекта поставки; приёмка CT 2.0 — 35 VERIFIED |
| Реальные исторические карты | полевые испытания на USGS, сканах, Sentinel-2, DEM, OSM; точность — по псевдо-истине (размеченных экспертом пар нет) |
| Сборка Windows (PyInstaller onedir, portable ZIP, Setup.exe, Inno Setup, MSI) | установка, обновление и удаление проверены; подписи кода нет |
| Linux (tar.gz) | тесты, сборка и самопроверка — в контейнере Ubuntu 24.04; рабочий стол Linux не проверялся |
| QGIS/GDAL | сверка Native/QGIS выполнена с QGIS 4.4.0 (conda-forge) |
| Живые облачные AI-провайдеры | **не проверялись** (нет ключей); протоколы проверены локальными эмуляторами |
| GitHub Actions | workflow подготовлены, **не запускались** |

## Документация

[Установка](docs/INSTALLATION.md) · [Руководство пользователя](docs/USER_GUIDE.md) · [Архитектура](ARCHITECTURE.md) · [Разработка](docs/DEVELOPER_GUIDE.md) · [Алгоритмы](docs/ALGORITHMS.md) · [Математика](docs/MATHEMATICS.md) · [Форматы данных](docs/DATA_FORMATS.md) · [Сборка](docs/BUILD_GUIDE.md) · [Тестирование](docs/TESTING.md) · [Программа испытаний](docs/TEST_PROGRAM.md) · [Платформы](docs/SUPPORTED_PLATFORMS.md) · [AI Center](docs/AI_ASSISTANT.md) · [Исследования](docs/RESEARCH.md) · [Бенчмарки](docs/BENCHMARKS.md) · [Диагностика](docs/DIAGNOSTICS.md) · [Неполадки](docs/TROUBLESHOOTING.md) · [Известные ограничения](docs/KNOWN_LIMITATIONS.md) · [Windows](docs/WINDOWS.md) · [Безопасность](SECURITY.md) · [Журнал изменений](CHANGELOG.md) · [Дорожная карта](ROADMAP.md)

## Использование ИИ

В разработке использовался ИИ-ассистент; архитектурные решения и приёмку выполняет команда. AI Center внутри приложения обращается к внешнему сервису только при выбранном облачном провайдере, наличии ключа пользователя и сети; координаты, пути и геометрия уходят наружу только после явного согласия.

## Лицензия

Файл лицензии в предоставленных исходниках отсутствует. Лицензию определяет владелец репозитория до публикации.
