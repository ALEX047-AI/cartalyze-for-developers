#!/usr/bin/env bash
# Тесты -> PyInstaller onedir -> самопроверка -> ZIP + SHA-256.
set -euo pipefail
cd "$(dirname "$0")"
[ -x ".venv/bin/python" ] || { echo "[ОШИБКА] Сначала запустите ./install_linux.sh" >&2; exit 1; }
export QT_QPA_PLATFORM=offscreen
.venv/bin/python -m unittest discover -s tests -t .
.venv/bin/python -m PyInstaller --noconfirm --distpath dist --workpath build cartalyze.spec
dist/Cartalyze/Cartalyze --selftest
( cd dist && python3 -c "import shutil; shutil.make_archive('Cartalyze-linux-x64','zip','.','Cartalyze')" \
  && sha256sum Cartalyze-linux-x64.zip > Cartalyze-linux-x64.zip.sha256 )
du -sm dist/Cartalyze dist/Cartalyze-linux-x64.zip
echo "Сборка готова: dist/Cartalyze-linux-x64.zip"
# 2.0: консольный исполняемый файл и tar.gz (сохраняет права на исполнение)
dist/Cartalyze/cartalyze-cli selftest
V=$(.venv/bin/python -c "import cartalyze; print(cartalyze.__version__)")
( cd dist && tar -czf "Cartalyze-$V-linux-x64.tar.gz" Cartalyze && sha256sum "Cartalyze-$V-linux-x64.tar.gz" > "Cartalyze-$V-linux-x64.tar.gz.sha256" )
echo "Архив: dist/Cartalyze-$V-linux-x64.tar.gz"
