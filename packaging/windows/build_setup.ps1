<#
.SYNOPSIS
  Сборка Cartalyze-Setup.exe встроенным в Windows IExpress из готового portable ZIP.
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File packaging\windows\build_setup.ps1 -Zip dist\Cartalyze-2.0.0-windows-x64-portable.zip -Version 2.0.0 -Out dist\Cartalyze-2.0.0-Setup.exe
#>
# Команды запуска содержат явный путь .\install.cmd: при NoDefaultCurrentDirectoryInExePath=1 (политика или среда
# процесса) cmd.exe не ищет команды в текущем каталоге, и «cmd /c install.cmd» молча не выполнялся (причина сбоя rc.1/rc.2).
# Итоговое сообщение показывает install.ps1 (успех или ошибка); строк не-ASCII в SED нет — IExpress читает SED в ANSI.
param([Parameter(Mandatory)][string]$Zip, [Parameter(Mandatory)][string]$Version, [Parameter(Mandatory)][string]$Out)
$ErrorActionPreference = 'Stop'
$Zip = (Resolve-Path -LiteralPath $Zip).Path
$Out = [IO.Path]::GetFullPath($Out)
$stage = Join-Path ([IO.Path]::GetTempPath()) ('cz-setup-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $stage | Out-Null
Copy-Item -LiteralPath $Zip -Destination (Join-Path $stage 'Cartalyze-portable.zip')
foreach ($f in 'install.ps1','uninstall.ps1','install.cmd') { Copy-Item -LiteralPath (Join-Path $PSScriptRoot $f) -Destination $stage }
Set-Content -LiteralPath (Join-Path $stage 'VERSION.txt') -Value $Version -Encoding ascii
$sed = @"
[Version]
Class=IEXPRESS
SEDVersion=3
[Options]
PackagePurpose=InstallApp
ShowInstallProgramWindow=0
HideExtractAnimation=1
UseLongFileName=1
InsideCompressed=0
CAB_FixedSize=0
CAB_ResvCodeSigning=0
RebootMode=N
InstallPrompt=
DisplayLicense=
FinishMessage=
TargetName=$Out
FriendlyName=Cartalyze $Version
AppLaunched=cmd /c .\install.cmd
PostInstallCmd=<None>
AdminQuietInstCmd=cmd /c .\install.cmd -Quiet
UserQuietInstCmd=cmd /c .\install.cmd -Quiet
SourceFiles=SourceFiles
[Strings]
FILE0="Cartalyze-portable.zip"
FILE1="install.ps1"
FILE2="uninstall.ps1"
FILE3="install.cmd"
FILE4="VERSION.txt"
[SourceFiles]
SourceFiles0=$stage\
[SourceFiles0]
%FILE0%=
%FILE1%=
%FILE2%=
%FILE3%=
%FILE4%=
"@
$sedPath = Join-Path $stage 'cartalyze.sed'
Set-Content -LiteralPath $sedPath -Value $sed -Encoding ascii
if (Test-Path -LiteralPath $Out) { Remove-Item -LiteralPath $Out -Force }
$p = Start-Process -FilePath "$env:SystemRoot\System32\iexpress.exe" -ArgumentList '/N','/Q',$sedPath -Wait -PassThru
if (-not (Test-Path -LiteralPath $Out)) { throw "IExpress не создал $Out (код $($p.ExitCode))" }
Remove-Item -LiteralPath $stage -Recurse -Force
Get-Item -LiteralPath $Out | Select-Object FullName, Length
