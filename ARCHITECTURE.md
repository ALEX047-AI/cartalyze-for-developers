# Архитектура

Слои (зависимости направлены вниз):

| Слой | Модули |
|---|---|
| Интерфейс | `gui/` (окно, панели, просмотр карты, 3D-виджет, диалоги, рабочие потоки) |
| Помощник | `assistant/` (клиент Mistral, агент, реестр инструментов, схемы, хранилище ключа) |
| Проекты | `project` |
| Анализ | `analysis` (цикл), `registration`, `automatic`, `comparison`, `refinement`, `interpolation`, `adaptive`, `metrics` |
| Движки | `engines` (Native, QGIS), `qgis_backend` |
| GIS и данные | `geo`, `io_raster`, `io_vector`, `export` |
| Исследования | `experiments`, `stress_experiment`, `*_experiment`, `benchmark`, `demo` |
| Просмотр 3D | `preview3d` (без Qt) |

Принципы: вычисления не зависят от Qt; длительные задачи выполняются в `TaskThread` с `CancelToken`; QGIS не подменяется Native (недоступность сообщается); исходные файлы только читаются; React и веб-сервер не используются.
