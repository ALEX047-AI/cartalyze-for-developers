@echo off
rem Запускается из Setup.exe (IExpress). Аргументы передаются install.ps1.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
exit /b %errorlevel%
