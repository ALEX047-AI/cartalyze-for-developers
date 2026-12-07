@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  echo [ОШИБКА] Не найден Python Launcher ^(py^). Установите Python 3.10-3.13 x64 с python.org.
  exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
  py -3 -m venv ".venv" || (echo [ОШИБКА] Не удалось создать виртуальное окружение & exit /b 1)
)
".venv\Scripts\python.exe" -m pip install --upgrade pip || exit /b 1
".venv\Scripts\python.exe" -m pip install -r "requirements-dev.txt" || (echo [ОШИБКА] Не удалось установить зависимости & exit /b 1)
echo Готово. Запуск: start_windows.bat
endlocal
