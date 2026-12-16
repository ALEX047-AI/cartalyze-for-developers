; Установщик Cartalyze для Inno Setup 6 (https://jrsoftware.org/isinfo.php).
; Установка для текущего пользователя, без прав администратора: %LOCALAPPDATA%\Programs\Cartalyze.
; Сборка (из корня репозитория, после PyInstaller):
;   ISCC.exe /DAppVersion=2.0.0-rc.3 /DSourceDir=dist\Cartalyze /DOutputDir=dist packaging\windows\cartalyze.iss
; Проекты и настройки пользователя (%APPDATA%\Cartalyze, документы) не затрагиваются ни при установке, ни при удалении.

#ifndef AppVersion
  #define AppVersion "0.0.0-dev"
#endif
#ifndef SourceDir
  #define SourceDir "..\..\dist\Cartalyze"
#endif
#ifndef OutputDir
  #define OutputDir "..\..\dist"
#endif

[Setup]
AppId={{6E8F0C2A-3B1D-4C8E-9A57-CA27A1F2D0B3}
AppName=Cartalyze
AppVersion={#AppVersion}
AppVerName=Cartalyze {#AppVersion}
AppPublisher=Cartalyze team
VersionInfoVersion=2.0.0.0
DefaultDirName={autopf}\Cartalyze
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#OutputDir}
OutputBaseFilename=Cartalyze-{#AppVersion}-Setup-Inno
SetupIconFile=..\cartalyze.ico
UninstallDisplayIcon={app}\app\Cartalyze.exe
UninstallDisplayName=Cartalyze {#AppVersion}
Compression=lzma2/max
SolidCompression=yes
LZMAUseSeparateProcess=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
SetupLogging=yes

[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; Обновление: прежняя версия программы удаляется целиком (только каталог app), данные пользователя не трогаются
Type: filesandordirs; Name: "{app}\app"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}\app"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Cartalyze"; Filename: "{app}\app\Cartalyze.exe"; WorkingDir: "{app}\app"; Comment: "Cartalyze — сравнение и анализ карт"
Name: "{autodesktop}\Cartalyze"; Filename: "{app}\app\Cartalyze.exe"; WorkingDir: "{app}\app"; Tasks: desktopicon

[Run]
Filename: "{app}\app\Cartalyze.exe"; Description: "{cm:LaunchProgram,Cartalyze}"; Flags: nowait postinstall skipifsilent

[Code]
{ Установка поверх варианта IExpress (install.ps1): его запись «Программы и компоненты» и ярлыки заменяются записью Inno Setup. }
procedure CurStepChanged(CurStep: TSetupStep);
var Key: String;
begin
  if CurStep = ssPostInstall then
  begin
    Key := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\Cartalyze';
    if RegKeyExists(HKCU, Key) then
    begin
      RegDeleteKeyIncludingSubkeys(HKCU, Key);
      DeleteFile(ExpandConstant('{app}\uninstall.ps1'));
      DeleteFile(ExpandConstant('{app}\install.log'));
      if not WizardIsTaskSelected('desktopicon') then
        DeleteFile(ExpandConstant('{userdesktop}\Cartalyze.lnk'));
    end;
  end;
end;
