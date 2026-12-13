; Inno Setup Installer Script for Infinity Kingdom Agent (IK-Agent)
; Produces ONE single standalone Windows installer: IK-Agent-Setup-x64.exe
; Installs per-user under %LocalAppData%\Programs\IK-Agent (no Admin UAC prompt,
; zero Python setup, automatic Desktop & Start Menu shortcuts, clean Uninstall).

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

#define AppName "Infinity Kingdom Agent"
#define AppExeName "IK-Agent.exe"
#define AppPublisher "Infinity Kingdom Agent"
#define AppURL "https://github.com/Noor-Junior45/InfinityKingdom_agents"

[Setup]
AppId={{8F6C2B7E-4A91-4E53-B1C0-5E83A1C4D902}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}/issues
AppUpdatesURL={#AppURL}/releases
DefaultDirName={localappdata}\Programs\IK-Agent
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
CloseApplications=yes
CloseApplicationsFilter=*.exe
RestartApplications=no
OutputDir=..\dist
OutputBaseFilename=IK-Agent-Setup-x64
SetupIconFile=..\assets\ik_agent.ico
UninstallDisplayIcon={app}\{#AppExeName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &Desktop shortcut"; GroupDescription: "Additional shortcuts:"

[Files]
Source: "..\dist\IK-Agent\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\assets\ik_agent.ico"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\assets\ik_agent.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "Launch {#AppName}"; WorkingDir: "{app}"; Flags: nowait postinstall skipifsilent
