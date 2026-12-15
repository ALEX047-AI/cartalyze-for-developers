#!/usr/bin/env bash
# Установка окружения разработки (Ubuntu 22.04/24.04). Нужны python3, python3-venv.
set -euo pipefail
cd "$(dirname "$0")"
command -v python3 >/dev/null || { echo "[ОШИБКА] Не найден python3" >&2; exit 1; }
python3 -m venv .venv || { echo "[ОШИБКА] Установите python3-venv: sudo apt install python3-venv" >&2; exit 1; }
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements-dev.txt
echo "Для Qt могут понадобиться: sudo apt install libegl1 libxkbcommon-x11-0 libxcb-cursor0"
echo "Готово. Запуск: ./start_linux.sh"
