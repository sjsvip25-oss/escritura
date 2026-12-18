# Inno Setup installer. User data lives under LocalAppData and is not removed on uninstall.
#define AppName "Escritura Inteligente Server"
#define AppVersion "2.0.0-rc.5"
#define AppPublisher "SONE"

[Setup]
AppId={{C78A3C17-9B0E-4A0D-8C6A-5A63A12B6F81}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={localappdata}\Programs\SONE\Escritura Inteligente Server
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
OutputDir=..\dist-installer
OutputBaseFilename=EscrituraInteligenteServer-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
ArchitecturesInstallIn64BitMode=x64
UninstallDisplayIcon={app}\EscrituraServer.exe
SetupLogging=yes

[Tasks]
Name: "desktopicon"; Description: "Criar atalho na área de trabalho"; GroupDescription: "Atalhos:"; Flags: unchecked

[Files]
Source: "..\dist\EscrituraServer\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "tesseract\*"; DestDir: "{app}\_internal\tesseract"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\EscrituraServer.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\EscrituraServer.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\EscrituraServer.exe"; Description: "Abrir {#AppName}"; Flags: postinstall nowait skipifsilent
