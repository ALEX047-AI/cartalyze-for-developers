# Установка

## Готовая сборка
Распакуйте `Cartalyze-windows-x64.zip` или `Cartalyze-linux-x64.zip` в любую папку (пути с пробелами и кириллицей допустимы) и запустите `Cartalyze.exe` / `Cartalyze`. Python не нужен. Целостность: сравните SHA-256 с файлом `.sha256`.

## Из исходников
Требуется Python 3.10–3.13 x64.
- Windows: `install_windows.bat`, затем `start_windows.bat`.
- Ubuntu 22.04/24.04: `./install_linux.sh`, затем `./start_linux.sh`. Могут понадобиться `libegl1`, `libxkbcommon-x11-0`, `libxcb-cursor0`.

QGIS/GDAL устанавливается отдельно (Ubuntu: `sudo apt install python3-qgis python3-gdal`, запуск `python3 -m cartalyze` системным Python; Windows — OSGeo4W/QGIS и его Python) и в сборку не входит; без него доступен только Native-движок, о чём приложение сообщает.

## Помощник
Задайте `MISTRAL_API_KEY` (и при необходимости `MISTRAL_MODEL`, `MISTRAL_BASE_URL`) в окружении либо введите ключ в «Помощник → Настройки». См. [AI_ASSISTANT.md](AI_ASSISTANT.md).
