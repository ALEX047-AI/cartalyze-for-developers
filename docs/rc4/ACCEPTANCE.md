# ACCEPTANCE — приёмка rc.4

1. `sha256sum -c SHA256SUMS.txt`.
2. Исходники: распаковать `Cartalyze-1.0.0-rc.4-full.zip`; `pip install -r requirements.txt -r requirements-gui.txt`; `python run_cartalyze.py`. Тесты: `QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests -t .` — ожидается см. `TEST_REPORT.md` (пропущены тесты QGIS без среды QGIS).
3. QGIS: Ubuntu 24.04 `apt install python3-qgis python3-gdal python3-pyqt5.sip`, затем `/usr/bin/python3.12 -m unittest tests.test_qgis`.
4. Linux-сборка: распаковать `Cartalyze-linux-x64.zip`, `./Cartalyze/Cartalyze --selftest`, затем `./Cartalyze/Cartalyze` (нужна `libxcb-cursor0`).
5. Windows (**не проверялось**): `install_windows.bat`, `build_windows.bat` (результат `dist\Cartalyze-windows-x64.zip`, лог `selftest.log`) либо workflow GitHub Actions. Проверить масштаб 100/125/150 %.
6. Git: `git apply --check Cartalyze-1.0.0-rc.4.patch` на коммите 177bc369; `git bundle verify Cartalyze-1.0.0-rc.4.bundle`; ветка `release/cartalyze-1.0.0-rc.4`. Публикацию выполняет владелец.
7. Сценарий руками: «Демонстрационный проект» → режим «Точки» → «Сравнить карты» → режимы «Наложение/Шторка/Изменения» → «Объекты» → «Область интереса» → «Экспорт» → «Сохранить» → закрыть → открыть из недавних → «3D Studio» → «Research Studio».
8. Проверка без QGIS, без ИИ, без сети: вкладка «Движки» сообщает о недоступности QGIS; помощник неактивен без настройки; всё остальное работает.
9. Реальный вызов ИИ: `MISTRAL_API_KEY=… python tools/verify_mistral.py` (нужен бюджет API; платные запросы без вашего разрешения не выполнялись).
