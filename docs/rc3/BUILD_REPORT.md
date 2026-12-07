# BUILD_REPORT — rc.3

**Linux x64 (проверено).** `pyinstaller cartalyze.spec` (PyInstaller 6.22.3, Python 3.13, PySide6-Essentials 6.12.1). Каталог `Cartalyze/` — 337 МиБ, `Cartalyze-linux-x64.zip` — 191 МиБ (200 761 804 байт), 411 записей. Изменения по сравнению с rc.2: в сборку возвращён QtSvg (иконки), добавлены `docs/USER_GUIDE.md` и `THIRD_PARTY_NOTICES.md`; размер прежний. Исключены WebEngine, QtPdf, qml/quick, переводы Qt, платформы Qt кроме xcb/offscreen, тестовые модули NumPy; QGIS не включён.
Проверки: `Cartalyze --selftest` — OK (анализ, CRS, экспорт PNG/GeoTIFF/GeoJSON/HTML с проверкой чтения, окно, SVG-иконки, руководство); запуск под Xvfb 1366×768 — стартовый экран отрисован.
Цели по размеру (350 МБ каталог / 150 МБ ZIP): каталог в норме, ZIP выше цели.

**Windows x64 — НЕ СОБРАНО.** Нет среды Windows. Подготовлены: `install_windows.bat`, `build_windows.bat` (ожидает оконный exe через `start /wait`, читает `selftest.log`), `start_windows.bat`, `cartalyze.spec` (strip только не на Windows), `.github/workflows/ci.yml` (тесты и сборка на `windows-latest`). Артефакт `Cartalyze-windows-x64.zip` в комплект **не включён**. Подробности: `docs/WINDOWS.md`.

Воспроизведение: `./install_linux.sh && ./build_linux.sh`.
