; Inno Setup — ملف التثبيت لـ MMB-piano
; بيتبني بعد PyInstaller:  iscc packaging\installer.iss

#define MyAppName "MMB-piano"
#define MyAppNameAr "MMB-piano"
#ifndef MyAppVersion
  #define MyAppVersion "1.1.0"
#endif
#define MyAppExe "MMB-piano.exe"

[Setup]
AppId={{8C5E2B1A-4F3D-4B7A-9E61-6A2D9C0F7B31}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher=Personal
DefaultDirName={autopf}\MMB-piano
UsePreviousAppDir=no
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=..\Output
OutputBaseFilename=MMB-piano-Setup-{#MyAppVersion}
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\{#MyAppExe}
UninstallDisplayName={#MyAppName}
; ضغط أخف عشان المكتبات الكبيرة (PyTorch) ما تخلّصش ذاكرة الـ compiler
Compression=lzma2/max
SolidCompression=no
LZMAUseSeparateProcess=yes
LZMANumBlockThreads=2
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequiredOverridesAllowed=dialog
DiskSpanning=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: checkedonce

[Files]
Source: "..\dist\MMB-piano\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"; IconFilename: "{app}\{#MyAppExe}"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppNameAr}"; Filename: "{app}\{#MyAppExe}"; IconFilename: "{app}\{#MyAppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExe}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent

[InstallDelete]
; الاختصار القديم (قبل ما الاسم يبقى MMB-piano)
Type: files; Name: "{autodesktop}\محلل المقامات.lnk"
Type: files; Name: "{group}\Maqam Analyzer.lnk"
Type: filesandordirs; Name: "{autopf}\MaqamAnalyzer"

[UninstallDelete]
Type: filesandordirs; Name: "{localappdata}\MaqamAnalyzer\cache"
