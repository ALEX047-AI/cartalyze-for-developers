# Поддерживаемые платформы

| Платформа | Статус |
|---|---|
| Windows 10/11 x64 (приоритет 1) | IMPLEMENTED_NOT_VERIFIED: скрипты `.bat` и CI-сборка подготовлены, на Windows не запускались |
| Ubuntu 22.04/24.04 (приоритет 2) | VERIFIED на Ubuntu 24.04: тесты, сборка PyInstaller, самопроверка (offscreen) |
| QGIS/GDAL backend | VERIFIED на Ubuntu 24.04 с QGIS 3.34.4 / GDAL 3.8.4 (3 теста + парный бенчмарк); Windows/OSGeo4W не проверялся |

Стабильная версия 1.0.0 присваивается только после проверки на Windows; до тех пор — `1.0.0-rc.4`.
