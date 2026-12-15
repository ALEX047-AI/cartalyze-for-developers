# Сторонние компоненты (THIRD_PARTY_NOTICES)

Cartalyze использует перечисленные пакеты. Сведения о лицензиях взяты из метаданных пакетов, установленных при сборке; полный текст лицензий входит в сами пакеты (каталоги `*.dist-info/licenses`) и в сборку PyInstaller. Лицензия самого Cartalyze не определена: её выбирает владелец репозитория (файл LICENSE отсутствует).

| Пакет | Версия | Лицензия (по метаданным) |
|---|---|---|
| PySide6_Essentials | 6.12.1 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only |
| shiboken6 | 6.12.1 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only |
| opencv-python-headless | 5.1.0.95 | Apache 2.0 |
| numpy | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| Pillow | 13.0.0 | MIT-CMU |
| pyproj | 3.8.0 | MIT |
| shapely | 2.2.0 | BSD-3-Clause |
| tifffile | 2026.12.12 | BSD-3-Clause |
| keyring (2.0, хранилище ключей AI) | 25.7.0 | MIT |
| jaraco.classes / jaraco.functools / jaraco.context (зависимости keyring) | 3.4.0 / 4.6.0 / 6.1.2 | MIT |
| more-itertools (зависимость keyring) | 11.2.1 | MIT |
| pywin32-ctypes (зависимость keyring, Windows) | 0.2.3 | BSD-3-Clause |

Дополнительно в режиме QGIS (не входит в переносимую сборку): QGIS (GPL-2.0-or-later), GDAL (MIT/X) — устанавливаются отдельно пользователем.

Qt/PySide6 распространяются на условиях LGPL-3.0 / GPL / коммерческой лицензии; сборка PyInstaller использует динамически подключаемые библиотеки Qt. Проверка соответствия условий LGPL для распространяемого двоичного файла — задача владельца перед публикацией.

Иконки и логотип нарисованы для проекта (`cartalyze/gui/icons.py`), сторонние наборы не использовались.
