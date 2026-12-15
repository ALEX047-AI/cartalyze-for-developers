# Тестирование

Запуск: `python -m unittest discover -s tests -t .` (GUI-тесты — `QT_QPA_PLATFORM=offscreen`). Итог (Linux, Python 3.13): см. `results/tests_1.0.0-rc.4.txt`. Три теста QGIS запускаются отдельно в окружении QGIS: `python3.12 -m unittest tests.test_qgis` (Ubuntu 24.04, `apt install python3-qgis python3-gdal`). До работ (P4.6): 50 тестов, 47 пройдено, 3 пропущено.

## Испытания CT-01 – CT-20 (формулировки v1.4 не менялись)

Все автоматические проверки — на синтетических данных и демонстрационных картах; реальные исторические карты не использовались.

| ID | Статус | Где |
|---|---|---|
| CT-01 импорт GeoJSON | VERIFIED | `test_geo_io.test_ct01…` |
| CT-02 невалидная геометрия | VERIFIED | `test_ct02…` |
| CT-03 преобразование CRS | VERIFIED | `test_ct03…` (формула Web Mercator, обратное преобразование) |
| CT-04 ошибка регистрации в пикселях и метрах | VERIFIED (синтетика) | `test_analysis.test_ct04…` |
| CT-05 изменения против эталона | VERIFIED (синтетика) | `test_ct05_ct06…` |
| CT-06 Precision/Recall | PARTIAL | метрики масок различий проверены; обнаружение объектов не реализовано |
| CT-07 неверная команда LLM | VERIFIED (mock) | `test_assistant…ct07` |
| CT-08 нет AI-сервиса | VERIFIED | `test_ct08…`, GUI без ключа |
| CT-09 повторяемость | VERIFIED | `test_ct09…` (SHA-256 маски) |
| CT-10 нагрузка | VERIFIED | время и память — [BENCHMARKS.md](BENCHMARKS.md) |
| CT-11 GCP, независимые точки | VERIFIED (синтетика) | `test_ct04…`, `test_project.ct18…` |
| CT-12 ORB/SIFT при масштабе 0,8 | VERIFIED (синтетика) | `test_ct12…` |
| CT-13 ложные срабатывания | PARTIAL | измерены для тона/шума; реальные условные обозначения не проверены |
| CT-14 здания/дороги | NOT_IMPLEMENTED | |
| CT-15 правка AI-разметки | NOT_IMPLEMENTED | |
| CT-16 неподдерживаемая операция | VERIFIED (mock) | `test_assistant` |
| CT-17 отмена | VERIFIED | `test_ct17…` и GUI-тест; файлы не изменяются |
| CT-18 повторный анализ | VERIFIED | `test_project.test_ct18…` |
| CT-19 крупный растр | PARTIAL | до 48 Мпикс измерены; блочного чтения нет |
| CT-20 прогнозирование | NOT_IMPLEMENTED | |

## Не проверено
Windows (GUI, `.bat`, сборка); QGIS/GDAL; реальный function calling Mistral (BLOCKED: 402); ручная визуальная проверка интерфейса на 1366×768 и 1920×1080 (в тестах только offscreen-отрисовка); реальные исторические карты.
