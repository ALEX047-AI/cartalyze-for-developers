# Windows: запуск и сборка

Статус: в 2.0.0-rc.1 сборка, самопроверка и запуск `Cartalyze.exe` проверены на Windows 11 (CT-29; см. `Reports/BUILD_REPORT.md` комплекта поставки и [TEST_PROGRAM.md](TEST_PROGRAM.md)); workflow GitHub Actions не запускались; сборка rc.2 не выполнялась. Подробнее о сборке и установщике — [BUILD_GUIDE.md](BUILD_GUIDE.md), [INSTALLATION.md](INSTALLATION.md). Текст ниже сохранён с серии 1.0.0.

## Из исходников
1. Установите Python 3.10–3.13 x64 с python.org (с «py launcher»).
2. Распакуйте исходники в любую папку (пробелы и кириллица допустимы).
3. Двойной щелчок `install_windows.bat` (создаёт `.venv`, ставит зависимости).
4. `start_windows.bat` — запуск. Проверка тестов: `.venv\Scripts\python -m unittest discover -s tests -t .`.

## Сборка portable
`build_windows.bat`: тесты → PyInstaller → самопроверка `Cartalyze.exe --selftest` (протокол `selftest.log`) → `dist\Cartalyze-windows-x64.zip` и `.sha256`. Распакуйте ZIP и запустите `Cartalyze\Cartalyze.exe`.

## GitHub Actions
`.github/workflows/ci.yml` (job `build`, `windows-2022`) выполняет те же шаги и публикует артефакт ZIP + SHA-256. Запуск: вкладка Actions → CI → Run workflow.

## Что проверить на Windows перед стабильной 1.0.0
Запуск `Cartalyze.exe`, импорт GeoTIFF/GeoJSON, анализ демонстрационной пары, экспорт, масштабирование экрана 100–150%, 1366×768 и 1920×1080, пути с кириллицей, ввод ключа Mistral (хранилище `keyring`).
