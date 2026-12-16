<#
.SYNOPSIS
  Удаление Cartalyze, установленного install.ps1. Проекты и данные пользователя НЕ удаляются.
#>
param([switch]$Quiet, [switch]$NoRegistry, [switch]$NoShortcuts)
$ErrorActionPreference = 'Stop'
$InstallDir = $PSScriptRoot
$app = Join-Path $InstallDir 'app'
if (-not (Test-Path -LiteralPath (Join-Path $app 'Cartalyze.exe'))) { Write-Host "Не похоже на каталог установки Cartalyze: $InstallDir"; exit 2 }
$running = Get-Process -Name 'Cartalyze','cartalyze-cli' -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($app, [StringComparison]::OrdinalIgnoreCase) }
if ($running) {
  $m = 'Закройте Cartalyze и повторите удаление.'
  if ($Quiet) { Write-Host $m } else { Add-Type -AssemblyName System.Windows.Forms; [void][System.Windows.Forms.MessageBox]::Show($m, 'Удаление Cartalyze') }
  exit 4
}
if (-not $NoShortcuts) {
  foreach ($dir in @([Environment]::GetFolderPath('Programs'), [Environment]::GetFolderPath('Desktop'))) {
    $l = Join-Path $dir 'Cartalyze.lnk'
    if (Test-Path -LiteralPath $l) { Remove-Item -LiteralPath $l -Force }
  }
}
if (-not $NoRegistry) { Remove-Item -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Cartalyze' -Recurse -ErrorAction SilentlyContinue }
Remove-Item -LiteralPath $app -Recurse -Force
foreach ($f in @('install.log')) { $p = Join-Path $InstallDir $f; if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Force } }
# каталог установки удаляется, только если в нём не осталось посторонних файлов
$rest = Get-ChildItem -LiteralPath $InstallDir -Force | Where-Object { $_.Name -ne 'uninstall.ps1' }
if (-not $rest) {
  Start-Process -WindowStyle Hidden cmd.exe -ArgumentList "/c timeout /t 2 >nul & rmdir /s /q `"$InstallDir`""
}
if (-not $Quiet) {
  Add-Type -AssemblyName System.Windows.Forms
  [void][System.Windows.Forms.MessageBox]::Show('Cartalyze удалён. Проекты и настройки (%APPDATA%\Cartalyze) сохранены.', 'Удаление Cartalyze')
}
exit 0
