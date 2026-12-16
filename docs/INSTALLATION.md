# Установка Cartalyze 2.0.0-rc.1

## Готовая сборка для Windows

Сборка — PyInstaller onedir: в папке `Cartalyze\` два исполняемых файла — `Cartalyze.exe` (окно) и `cartalyze-cli.exe` (консоль). Python не нужен. Сборка не подписана: Windows SmartScreen может показать предупреждение. Целостность проверяйте по SHA-256 (`SHA256SUMS.txt` или файл `.sha256` рядом с архивом):

```powershell
Get-FileHash .\Cartalyze-2.0.0-rc.1-windows-x64-portable.zip -Algorithm SHA256
```

Имена артефактов зависят от способа сборки (см. [BUILD_GUIDE.md](BUILD_GUIDE.md)); размеры — в `Reports/BUILD_REPORT.md` комплекта поставки.

### Вариант 1. Portable ZIP
Распакуйте ZIP в любую папку (пробелы и кириллица в пути допустимы) и запустите `Cartalyze\Cartalyze.exe`.

### Вариант 2. Setup.exe (IExpress)
`Cartalyze-<версия>-Setup.exe` распаковывает portable-сборку и запускает `install.ps1`:

- установка для текущего пользователя, без прав администратора: `%LOCALAPPDATA%\Programs\Cartalyze\app`;
- ярлыки в меню «Пуск» и на рабочем столе, запись в «Программы и компоненты» (HKCU);
- протокол `install.log` в каталоге установки;
- обновление заменяет только каталог `app`.

> **Статус проверки (2.0.0-rc.1).** Проверены: распаковка `Setup.exe /Q /T:<каталог> /C` и установка тем же
> `install.cmd`/`install.ps1` в каталоги с пробелами и кириллицей, запуск установленной копии, удаление с сохранением
> проектов. Установка двойным щелчком по `Setup.exe` в профиль пользователя (ярлыки, запись HKCU) **не подтверждена**:
> единственный тихий запуск `Setup.exe /Q` на машине сборки завершился кодом 0 без установки, причина не установлена.
> Если установка не произошла — используйте portable ZIP или распакуйте Setup и запустите `install.cmd`:
>
> ```powershell
> .\Cartalyze-2.0.0-rc.1-Setup.exe /Q /T:C:\Temp\cz-setup /C
> C:\Temp\cz-setup\install.cmd
> ```

Ручная установка из ZIP тем же сценарием:

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1 -Zip .\Cartalyze-portable.zip [-InstallDir D:\Apps\Cartalyze] [-NoShortcuts] [-NoRegistry] [-Quiet]
```

Коды выхода `install.ps1`: 0 — успех, 2 — не найден архив, 3 — в архиве нет `Cartalyze\Cartalyze.exe`.

### Удаление
«Программы и компоненты» или `uninstall.ps1` в каталоге установки. Удаляются программа (`app`), ярлыки и запись реестра. **Проекты пользователя и каталог данных приложения в `%APPDATA%` (журнал, автосохранения несохранённых проектов, кэш тайлов) сохраняются.**

MSI-пакет не собирается (нет WiX).

## Готовая сборка для Linux

`build_linux.sh` создаёт `Cartalyze-linux-x64.zip` и `Cartalyze-<версия>-linux-x64.tar.gz` (tar сохраняет права на исполнение). Распакуйте и запустите `Cartalyze/Cartalyze` или `Cartalyze/cartalyze-cli`. Могут понадобиться `libegl1`, `libxkbcommon-x11-0`, `libxcb-cursor0`. **В 2.0 Linux-сборка не проверялась** (нет среды).

## Из исходников

Требуется Python 3.10–3.13 x64.

- Windows: `install_windows.bat` (создаёт `.venv`), затем `start_windows.bat`.
- Ubuntu 22.04/24.04: `./install_linux.sh`, затем `./start_linux.sh`.
- Вручную:
  ```text
  python -m venv .venv
  .venv\Scripts\python -m pip install -r requirements-gui.txt     (Linux: .venv/bin/python)
  .venv\Scripts\python -m cartalyze                              окно
  .venv\Scripts\python run_cli.py engines                         CLI
  ```

Зависимости: `requirements.txt` (numpy, opencv-python-headless, Pillow, shapely, pyproj, tifffile), `requirements-gui.txt` (+ PySide6-Essentials), `requirements-dev.txt` (+ ruff, pyinstaller, keyring). `psutil`, если установлен, используется для сведений о памяти в манифестах экспериментов.

## Параметры запуска окна

```text
Cartalyze.exe                     обычный запуск
Cartalyze.exe проект.czproj       открыть проект
Cartalyze.exe --demo              открыть демонстрационный проект
Cartalyze.exe --selftest          самопроверка, протокол selftest.log в текущем каталоге
Cartalyze.exe --screenshots DIR   снимки окна на демо-проекте (PNG, 1366×768 и 1920×1080, обе темы)
```

## QGIS/GDAL (необязательно)

QGIS в сборку не входит. Приложение ищет установку QGIS в таком порядке: окружение conda-forge из переменной `CARTALYZE_QGIS_ENV` (каталог окружения с `python.exe` и `Library/python/qgis`), `QGIS_PREFIX_PATH`, `C:\OSGeo4W*`, `C:\Program Files\QGIS*`, `qgis_process` в PATH; в Linux — `qgis_process` и системный `python3` с PyQGIS. Вычисление выполняется в отдельном процессе интерпретатора QGIS с переменными окружения conda (PATH, PROJ, GDAL). Без QGIS доступен Native-движок, о чём приложение сообщает (`cartalyze-cli engines`).

Проверенный вариант (rc.3): QGIS 4.4.0 / GDAL 3.13.3 из conda-forge в отдельный каталог без прав администратора:

```powershell
miniforge3\Scripts\conda.exe create -p C:\Cartalyze\qgis_env -c conda-forge qgis -y
$env:CARTALYZE_QGIS_ENV = 'C:\Cartalyze\qgis_env'
cartalyze-cli engines
```

Сверка Native/QGIS (CT-35) — `tests/test_qgis_runner.py`: три преобразования, допуски `qgis_runner.DEFAULT_TOLERANCES`.

## AI Center (необязательно)

Задайте ключ переменной окружения (`MISTRAL_API_KEY`, `CARTALYZE_API_KEY_GROQ`, `CARTALYZE_API_KEY_OPENROUTER`, `CARTALYZE_API_KEY_ANTHROPIC`, `CARTALYZE_API_KEY_GEMINI`, `CARTALYZE_API_KEY_CUSTOM`) или введите его в AI Center («Ввести ключ…»; с флажком «Сохранить ключ в системном хранилище» ключ сохраняется в `keyring`, если пакет установлен — он входит в `requirements-dev.txt` и в сборку Windows). Ollama работает локально без ключа; режимы Offline и Mock не требуют ни ключа, ни сети. См. [AI_ASSISTANT.md](AI_ASSISTANT.md).
