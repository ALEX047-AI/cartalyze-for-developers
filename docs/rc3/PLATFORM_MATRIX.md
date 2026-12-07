# PLATFORM_MATRIX — rc.3

| Платформа / компонент | Исходный код + тесты | Сборка | Запуск | Статус |
|---|---|---|---|---|
| Linux x64 (Ubuntu 24.04), Python 3.13, Native | 157 ок / 3 пропуск | PyInstaller 6.22: 337 МБ, ZIP 191 МиБ | selftest + Xvfb | VERIFIED |
| Linux, Python 3.12 + QGIS 3.34.4 / GDAL 3.8.4 | 3 из 3 | не входит в портативную сборку | — | VERIFIED |
| Windows 10/11 x64 | не запускались | `build_windows.bat`, `cartalyze.spec`, GitHub Actions (`windows-latest`) подготовлены | — | IMPLEMENTED_NOT_VERIFIED |
| macOS | — | не поддерживается | — | NOT_IMPLEMENTED |
| ИИ (Mistral) | mock | — | реальный вызов: HTTP 402 | BLOCKED |

Портативная сборка не содержит QGIS; при его отсутствии движок QGIS недоступен и интерфейс сообщает причину. На целевом Linux-хосте нужна `libxcb-cursor0`.
Размер сборки выше целевых 350/150 МБ по ZIP (191 МиБ): QtWidgets/QtSvg/OpenCV/PROJ неизбежны без отказа от возможностей.
