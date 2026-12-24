# Сборка Cartalyze 2.0

## Схема

```text
тесты -> PyInstaller (cartalyze.spec, onedir) -> dist/Cartalyze/
             |                                    Cartalyze(.exe)       GUI, без консоли
             |                                    cartalyze-cli(.exe)   консоль
             v
  самопроверка: Cartalyze --selftest (selftest.log) и cartalyze-cli selftest
             v
  Windows: ZIP + .sha256 (build_windows.bat) или portable ZIP + Setup.exe + SHA256SUMS.txt (CI)
  Linux:   ZIP + tar.gz + .sha256 (build_linux.sh)
```

Сборку для Windows необходимо выполнять на Windows; Linux-сборка не доказывает совместимость с Windows и наоборот. Размеры артефактов и протокол — в `Reports/BUILD_REPORT.md` комплекта поставки.

## `cartalyze.spec`

- Один `Analysis` для `run_cartalyze.py` и `run_cli.py`, два `EXE` (`Cartalyze` с `console=False`, `cartalyze-cli` с `console=True`) и общий `COLLECT` — библиотеки не дублируются.
- В сборку входят `docs/USER_GUIDE.md`, `docs/AI_ASSISTANT.md`, `THIRD_PARTY_NOTICES.md`; скрытые импорты `cartalyze.cli`, `cartalyze.batch`, `cartalyze.manifest`, `keyring.backends.Windows`.
- Исключены неиспользуемые модули Qt (WebEngine, QML/Quick, 3D, Multimedia, Pdf, Charts, Sql, Test, Network, OpenGL и др.), `tkinter`, `matplotlib`, `scipy`, `pandas`, `pytest`.
- Удалены из сборки: переводы Qt, Qt6Pdf, видео-кодеки OpenCV (`opencv_videoio_ffmpeg`), программный OpenGL Qt (`opengl32sw`; 3D рисуется QPainter), встраиваемые платформы Qt и тема GTK3 с библиотеками, неиспользуемые плагины изображений, тестовые модули NumPy.
- `strip` — только не на Windows; UPX не используется. Значок — `packaging/cartalyze.ico`, если есть.

## Windows

### Локально

```bat
install_windows.bat
build_windows.bat
```

`build_windows.bat`: тесты → PyInstaller → `start /wait Cartalyze.exe --selftest` (оконный exe пишет `selftest.log`) → `cartalyze-cli.exe selftest` → `dist\Cartalyze-windows-x64.zip` и `.sha256`.

### Установщик Setup.exe (IExpress)

```powershell
powershell -ExecutionPolicy Bypass -File packaging\windows\build_setup.ps1 `
  -Zip dist\Cartalyze-2.1.0-rc.2-windows-x64-portable.zip -Version 2.1.0-rc.2 -Out dist\Cartalyze-2.1.0-rc.2-Setup.exe
```

`build_setup.ps1` собирает самораспаковывающийся `Setup.exe` встроенным в Windows IExpress: внутрь кладутся portable ZIP, `install.ps1`, `uninstall.ps1`, `install.cmd`, `VERSION.txt`. После распаковки запускается `install.cmd` → `install.ps1` (установка для текущего пользователя, см. [INSTALLATION.md](INSTALLATION.md)); тихий режим — `-Quiet`.

| Файл | Назначение |
|---|---|
| `packaging/windows/install.ps1` | распаковка в `%LOCALAPPDATA%\Programs\Cartalyze\app`, ярлыки, запись HKCU «Программы и компоненты», `install.log`; параметры `-InstallDir`, `-Zip`, `-NoShortcuts`, `-NoRegistry`, `-Quiet` |
| `packaging/windows/uninstall.ps1` | удаляет `app`, ярлыки, запись реестра; **проекты и данные пользователя сохраняет**; каталог установки удаляется, только если в нём не осталось посторонних файлов |
| `packaging/windows/install.cmd` | обёртка для запуска `install.ps1` из IExpress |
| `packaging/windows/build_setup.ps1` | сборка `Setup.exe` |

### Inno Setup и MSI

Нужны Inno Setup 6 (`ISCC.exe`) и WiX Toolset 3.14 (`heat.exe`, `candle.exe`, `light.exe`); установка в систему не
обязательна — достаточно распакованных копий.

```powershell
ISCC.exe /DAppVersion=2.1.0-rc.2 /DSourceDir=dist\Cartalyze /DOutputDir=dist packaging\windows\cartalyze.iss
python packaging\windows\build_msi.py --wix C:\tools\wix314 --source dist\Cartalyze --version 2.1.0-rc.2 --out dist
```

`cartalyze.iss` — установка для текущего пользователя, обновление поверх IExpress (запись IExpress удаляется),
закрытие запущенной программы через Restart Manager. `build_msi.py` собирает пакет для текущего пользователя из каталога
PyInstaller (heat), версия MSI — `2.0.0.<номер кандидата>`; `MajorUpgrade` с `AllowSameVersionUpgrades` заменяет предыдущий
кандидат (Windows Installer сравнивает только три первых поля версии; предупреждение ICE61 ожидаемо).

**Не реализовано:** подпись кода (сертификата нет). Без подписи SmartScreen может предупреждать при запуске.

## Linux

```bash
./install_linux.sh
./build_linux.sh
```

Тесты (offscreen) → PyInstaller → `Cartalyze --selftest` → `Cartalyze-linux-x64.zip` + `.sha256` → `cartalyze-cli selftest` → `Cartalyze-<версия>-linux-x64.tar.gz` + `.sha256` (tar сохраняет права на исполнение). Нужен `libxcb-cursor0`. Проверка в чистом контейнере (Docker):

```bash
bash packaging/linux/docker_build.sh <каталог_результатов> ubuntu:24.04
```

Скрипт берёт закоммиченный HEAD (`git archive`), ставит зависимости, выполняет `install_linux.sh` и `build_linux.sh`
(тесты, сборка, самопроверка) и кладёт tar.gz и журналы в `<каталог>/ubuntu_24.04/`. В 2.1.0-rc.2 — 634 теста OK (7 пропусков), в 2.1.0-rc.1 — 633, в 2.0.0-rc.3 — 596.

## GitHub Actions

| Workflow | Запуск | Что делает |
|---|---|---|
| `ci.yml` | push, pull_request, вручную | Ubuntu 24.04, Python 3.12: `ruff check .`, тесты offscreen (ключи AI не используются) |
| `build-windows.yml` | вручную / из release | windows-2022, Python 3.13: тесты, PyInstaller, самопроверка EXE и CLI, portable ZIP, Setup.exe, `SHA256SUMS.txt`; артефакт хранится 1 день |
| `build-linux.yml` | вручную / из release | Ubuntu 24.04, Python 3.12: тесты, PyInstaller, самопроверка, архивы и SHA-256; артефакт 1 день |
| `qgis-tests.yml` | вручную | контейнер `qgis/qgis:release-3_40`: `tests.test_qgis_runner` (сверка Native/QGIS) |
| `security.yml` | вручную | `pip-audit -r requirements-gui.txt`, поиск шаблонов ключей в дереве |
| `release.yml` | только вручную | вызывает сборки Windows и Linux; релиз **не публикуется** — артефакты (`retention-days: 1`) скачивает и публикует владелец |

Ни один workflow не запускался (Actions в репозитории отключены); их работоспособность не подтверждена.

## Версия

Версия берётся из `cartalyze/__init__.py` (`__version__ = '2.1.0-rc.2'`) и подставляется в имена архивов CI и Linux tar.gz. Самопроверка сборки (`--selftest`, `cartalyze-cli selftest`) проверяет экспорт, в том числе карты различий и тепловой карты, демо-проект, архив .czpkg и AI-инструменты офлайн.

В сборку входят только `docs/USER_GUIDE.md` и `docs/AI_ASSISTANT.md`; остальные документы (в т. ч. `ALGORITHMS.md`, `DATA_FORMATS.md`, `DIAGNOSTICS.md`) поставляются с исходниками.

## Размеры (история RC)

В 1.0.0-rc.2–rc.4 измерялась только Linux-сборка (PyInstaller 6.22, Python 3.13): папка ≈ 337 МБ, ZIP ≈ 191 МБ; основной вклад — PySide6/Qt (включая ICU), OpenCV и его FFmpeg, OpenBLAS NumPy, PROJ. В 2.0 FFmpeg OpenCV и `opengl32sw` исключены дополнительно; актуальные размеры — в `Reports/BUILD_REPORT.md`.
