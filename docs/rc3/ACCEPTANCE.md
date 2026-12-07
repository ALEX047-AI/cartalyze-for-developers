# Приёмка rc.3 — короткая инструкция

1. Проверьте `SHA256SUMS.txt`: `sha256sum -c SHA256SUMS.txt`.
2. Исходники: распакуйте `Cartalyze-1.0.0-rc.3-full.zip`, `pip install -r requirements.txt -r requirements-gui.txt`, `python run_cartalyze.py`. Тесты: `QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests -t .` (ожидается 160 тестов, 3 пропуска без QGIS).
3. Linux: распакуйте `Cartalyze-linux-x64.zip`, `./Cartalyze/Cartalyze --selftest`, затем `./Cartalyze/Cartalyze` (нужна `libxcb-cursor0`).
4. Windows (**не проверялось**): распакуйте `Cartalyze-1.0.0-rc.3-full.zip`, запустите `install_windows.bat`, затем `build_windows.bat`; результат — `dist\Cartalyze-windows-x64.zip`, лог — `selftest.log`. Либо запустите workflow Actions.
5. Git: `git clone <репозиторий>; git am` не нужен: `git apply --check cartalyze-1.0.0-rc.3.patch` на коммите 177bc36, либо `git bundle verify cartalyze-1.0.0-rc.3.bundle`. Ничего не опубликовано.
6. Проверка помощника: `MISTRAL_API_KEY=… python tools/verify_mistral.py` (нужен бюджет API).
7. Сценарий вручную: «Демонстрационный проект» → «Сравнить карты» → «Результат» → «Область интереса» → «Экспорт» → «Сохранить».
