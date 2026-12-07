
## P4.0 — экспериментальный GDAL backend в окружении QGIS

Ручная affine-регистрация: GDAL GCPsToGeoTransform и Warp, без NativeEngine/OpenCV. Общая разностная маска NumPy. PyQGIS проверяется при загрузке окружения, но вычисления выполняет GDAL, не алгоритмы PyQGIS. Только RGB uint8 и пиксельные координаты; CRS, NoData, автоматическая регистрация QGIS и полноценный benchmark не реализованы.

Запуск в Python окружении QGIS с установленными зависимостями проекта: `python -m cartalyze.cli --demo --engine qgis --output results_qgis`. Проверка: `python -m unittest discover -s tests -v`. Отсутствие QGIS приводит к пропуску трех интеграционных тестов, а не к успешной проверке. GUI и GDAL backend в текущей среде не проверены.
