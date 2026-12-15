<#
.SYNOPSIS
  Установка Cartalyze для текущего пользователя (без прав администратора и без Python).
.DESCRIPTION
  Распаковывает Cartalyze-portable.zip в каталог установки, создаёт ярлыки и запись
  «Программы и компоненты» (HKCU). Пользовательские проекты и данные (%APPDATA%\Cartalyze,
  документы) не затрагиваются. Протокол: <каталог>\install.log.
#>
param(
  [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'Programs\Cartalyze'),
  [string]$Zip = (Join-Path $PSScriptRoot 'Cartalyze-portable.zip'),
  [switch]$NoShortcuts,
  [switch]$NoRegistry,
  [switch]$Quiet
)
$ErrorActionPreference = 'Stop'
function Say($t) { if (-not $Quiet) { Write-Host $t }; Add-Content -LiteralPath $script:Log -Value ("{0:s} {1}" -f (Get-Date), $t) -Encoding UTF8 }
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
$script:Log = Join-Path $InstallDir 'install.log'
Say "Установка Cartalyze в: $InstallDir"
if (-not (Test-Path -LiteralPath $Zip)) { Say "ОШИБКА: не найден архив $Zip"; exit 2 }
$app = Join-Path $InstallDir 'app'
if (Test-Path -LiteralPath $app) {
  Say 'Обновление: удаляется прежняя версия программы (только каталог app)'
  Remove-Item -LiteralPath $app -Recurse -Force
}
$tmp = Join-Path $InstallDir ('.extract-' + [guid]::NewGuid().ToString('N'))
# .NET напрямую: Expand-Archive в Windows PowerShell 5.1 ломается, если сессия унаследовала PSModulePath от PowerShell 7
Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::ExtractToDirectory($Zip, $tmp)
$inner = Join-Path $tmp 'Cartalyze'
if (-not (Test-Path -LiteralPath (Join-Path $inner 'Cartalyze.exe'))) { Remove-Item -LiteralPath $tmp -Recurse -Force; Say 'ОШИБКА: в архиве нет Cartalyze\Cartalyze.exe'; exit 3 }
Move-Item -LiteralPath $inner -Destination $app
Remove-Item -LiteralPath $tmp -Recurse -Force
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'uninstall.ps1') -Destination (Join-Path $InstallDir 'uninstall.ps1') -Force
$exe = Join-Path $app 'Cartalyze.exe'
$ver = (Get-Content -LiteralPath (Join-Path $PSScriptRoot 'VERSION.txt') -ErrorAction SilentlyContinue | Select-Object -First 1)
if (-not $NoShortcuts) {
  $sh = New-Object -ComObject WScript.Shell
  foreach ($dir in @([Environment]::GetFolderPath('Programs'), [Environment]::GetFolderPath('Desktop'))) {
    $lnk = $sh.CreateShortcut((Join-Path $dir 'Cartalyze.lnk'))
    $lnk.TargetPath = $exe; $lnk.WorkingDirectory = $app; $lnk.Description = 'Cartalyze — сравнение и анализ карт'; $lnk.Save()
    Say "Ярлык: $dir\Cartalyze.lnk"
  }
}
if (-not $NoRegistry) {
  $key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Cartalyze'
  New-Item -Path $key -Force | Out-Null
  $un = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$InstallDir\uninstall.ps1`""
  Set-ItemProperty -Path $key -Name DisplayName -Value 'Cartalyze'
  Set-ItemProperty -Path $key -Name DisplayVersion -Value $ver
  Set-ItemProperty -Path $key -Name Publisher -Value 'Cartalyze team'
  Set-ItemProperty -Path $key -Name InstallLocation -Value $InstallDir
  Set-ItemProperty -Path $key -Name DisplayIcon -Value $exe
  Set-ItemProperty -Path $key -Name UninstallString -Value $un
  Set-ItemProperty -Path $key -Name NoModify -Value 1 -Type DWord
  Set-ItemProperty -Path $key -Name NoRepair -Value 1 -Type DWord
  Say 'Запись удаления: HKCU ...\Uninstall\Cartalyze'
}
Say "Готово. Запуск: $exe"
exit 0
