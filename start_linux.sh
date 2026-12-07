#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if [ -x "Cartalyze/Cartalyze" ]; then exec "Cartalyze/Cartalyze" "$@"; fi
[ -x ".venv/bin/python" ] || { echo "[ОШИБКА] Сначала запустите ./install_linux.sh" >&2; exit 1; }
exec .venv/bin/python -m cartalyze "$@"
