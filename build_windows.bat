@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo [ОШИБКА] Сначала запустите install_windows.bat
  exit /b 1
)
".venv\Scripts\python.exe" -m unittest discover -s tests -t . || (echo [ОШИБКА] Тесты не пройдены & exit /b 1)
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --distpath "dist" --workpath "build" cartalyze.spec || exit /b 1
if exist selftest.log del selftest.log
start /wait "" "dist\Cartalyze\Cartalyze.exe" --selftest
if errorlevel 1 (echo [ОШИБКА] Самопроверка сборки не пройдена & exit /b 1)
if not exist selftest.log (echo [ОШИБКА] Самопроверка не оставила протокол & exit /b 1)
type selftest.log
"dist\Cartalyze\cartalyze-cli.exe" selftest || (echo [ОШИБКА] cartalyze-cli selftest & exit /b 1)
powershell -NoProfile -Command "Compress-Archive -Path 'dist\Cartalyze' -DestinationPath 'dist\Cartalyze-windows-x64.zip' -Force" || exit /b 1
powershell -NoProfile -Command "(Get-FileHash 'dist\Cartalyze-windows-x64.zip' -Algorithm SHA256).Hash.ToLower() + '  Cartalyze-windows-x64.zip' | Set-Content -Encoding ascii 'dist\Cartalyze-windows-x64.zip.sha256'"
echo Сборка готова: dist\Cartalyze-windows-x64.zip
endlocal
