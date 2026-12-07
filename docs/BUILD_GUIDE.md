# Сборка

`build_windows.bat` / `./build_linux.sh`: тесты → PyInstaller (onedir, `cartalyze.spec`) → `--selftest` собранного приложения → ZIP → SHA-256 (`dist/`). Windows-сборку необходимо выполнять на Windows; Linux-сборка не доказывает совместимость с Windows.

GitHub Actions (`.github/workflows/ci.yml`): `ruff`, тесты, нативная сборка Windows и Linux, артефакты ZIP и SHA-256; релизы автоматически не создаются.

Размеры (Linux, PyInstaller 6.22, Python 3.13): распакованная папка 337 МБ (в пределах ориентира 350), ZIP 191 МБ (ориентир 150 превышен). Основной вклад — PySide6/Qt (103 МБ, из них ICU 31 МБ), OpenCV (64 МБ) и его библиотеки FFmpeg (63 МБ), OpenBLAS NumPy (23 МБ), PROJ (21 МБ). Исключены переводы Qt, Qt6Pdf, встраиваемые платформы Qt, тема GTK3 и её библиотеки, неиспользуемые форматы изображений, тестовые модули NumPy; включён strip. Остальное (FFmpeg в OpenCV, ICU, OpenBLAS) нужно для импорта библиотек и не удалялось. В Linux нужен `libxcb-cursor0`. Размер на Windows не измерен. 3D добавляет код без новых зависимостей (< 1 МБ).
