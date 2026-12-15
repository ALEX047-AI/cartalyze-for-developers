# BUILD_REPORT — rc.4
- Инструмент: PyInstaller 6.22, onedir, Python 3.13, PySide6-Essentials 6.12.1 (QtSvg включён).
- Результат: каталог 337 MiB, ZIP 200 861 046 байт (≈191,6 MiB), selftest OK.
- Цели размера: ZIP ≤150 MB и установленный ≤350 MB. Каталог (337 MiB) укладывается в 350, ZIP (≈192 MiB) цель 150 MB НЕ выполняет.
- Windows-сборка: не выполнялась (build_windows.bat не проверен).
- QGIS/GDAL в сборку не входят (независимый движок работает только при наличии PyQGIS в системе).
