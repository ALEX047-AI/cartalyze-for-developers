#!/usr/bin/env bash
# Сборка и проверка Cartalyze для Linux x64 в чистом контейнере Ubuntu (Docker).
# Использование (из корня репозитория, на машине с Docker):
#   bash packaging/linux/docker_build.sh <out_dir> [ubuntu:24.04|ubuntu:22.04]
# Источник — git archive HEAD (только закоммиченные файлы). Результат: <out_dir>/<образ>/ (tar.gz, sha256, журналы).
set -euo pipefail
OUT=${1:?каталог результатов}; IMG=${2:-ubuntu:24.04}
TAG=$(echo "$IMG" | tr ':/' '__')
mkdir -p "$OUT/$TAG"
OUT_ABS=$(cd "$OUT/$TAG" && pwd -W 2>/dev/null || pwd)
git archive --format=tar HEAD -o "$OUT/$TAG/src.tar"
MSYS_NO_PATHCONV=1 docker run --rm -v "$OUT_ABS:/out" "$IMG" bash -c '
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq >/dev/null
apt-get install -y -qq python3 python3-venv python3-dev binutils libgl1 libegl1 libglib2.0-0 libxkbcommon0 libfontconfig1 \
  libdbus-1-3 fonts-dejavu-core >/dev/null
mkdir -p /src && tar -xf /out/src.tar -C /src && cd /src
. /etc/os-release; echo "ОС: $PRETTY_NAME; $(python3 --version)" | tee /out/env.txt
bash install_linux.sh > /out/install.log 2>&1 || { echo "install_linux.sh: ошибка"; tail -20 /out/install.log; exit 1; }
bash build_linux.sh > /out/build.log 2>&1; rc=$?
echo "build_linux.sh exit=$rc" | tee -a /out/env.txt
cp dist/*.tar.gz dist/*.sha256 /out/ 2>/dev/null || true
grep -E "^Ran |^OK|^FAILED" /out/build.log | tee -a /out/env.txt
exit $rc
'
rm -f "$OUT/$TAG/src.tar"
