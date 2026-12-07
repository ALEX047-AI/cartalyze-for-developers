@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
if exist "Cartalyze\Cartalyze.exe" (
  start "" "Cartalyze\Cartalyze.exe"
  exit /b 0
)
if not exist ".venv\Scripts\python.exe" (
  echo [ОШИБКА] Окружение не найдено. Сначала запустите install_windows.bat
  exit /b 1
)
".venv\Scripts\python.exe" -m cartalyze
endlocal
