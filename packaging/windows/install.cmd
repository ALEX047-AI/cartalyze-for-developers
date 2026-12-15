@echo off
rem Launched by Setup.exe (IExpress). Arguments are passed to install.ps1.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
exit /b %errorlevel%
