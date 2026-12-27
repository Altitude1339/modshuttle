; dist\ModShuttle (made by build-windows.bat) -> dist\ModShuttle-Setup.exe, with Inno Setup: ISCC /DVersion=0.1.0 packaging\windows.iss
; Installs for this user only, so Windows doesn't ask for an administrator. Uninstalling leaves the mods and settings alone.
#ifndef Version
  #define Version "0.0.0"
#endif
[Setup]
AppId={{6B0E5B0C-6C0B-4E0E-9A53-5D2C7E1F8A41}
AppName=ModShuttle
AppVersion={#Version}
AppPublisher=ModShuttle
DefaultDirName={autopf}\ModShuttle
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes
DisableDirPage=yes
SetupIconFile=..\modshuttle\data\icon.ico
UninstallDisplayIcon={app}\ModShuttle.exe
OutputDir=..\dist
OutputBaseFilename=ModShuttle-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
[InstallDelete]
; An update must not leave parts of the old version behind.
Type: filesandordirs; Name: "{app}\_internal"
[Files]
Source: "..\dist\ModShuttle\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
[Tasks]
Name: desktop; Description: "Put ModShuttle on the desktop"
[Icons]
Name: "{autoprograms}\ModShuttle"; Filename: "{app}\ModShuttle.exe"
Name: "{autodesktop}\ModShuttle"; Filename: "{app}\ModShuttle.exe"; Tasks: desktop
[Run]
Filename: "{app}\ModShuttle.exe"; Description: "Start ModShuttle"; Flags: nowait postinstall skipifsilent
