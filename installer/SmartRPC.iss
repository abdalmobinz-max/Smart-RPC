; Inno Setup 6 script: compiles SmartRPC into a single compressed automatic installer .exe.
[Setup]
AppId={{8D6B4F7A-91C2-4D3E-A57B-3F81290C11E4}
AppName=SmartRPC
AppVersion=1.0.1
AppPublisher=Project Luna
DefaultDirName={localappdata}\Programs\SmartRPC
DefaultGroupName=SmartRPC
OutputDir=..\release
OutputBaseFilename=SmartRPC (1.0.1)
SetupIconFile=..\smartrpc\assets\smartrpc.ico
UninstallDisplayIcon={app}\SmartRPC.exe
Compression=lzma2/max
SolidCompression=yes
PrivilegesRequired=lowest
WizardStyle=modern
DisableWelcomePage=yes
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
DisableFinishedPage=yes
CloseApplications=yes
AppMutex=Global\SmartRPC_ProjectLuna_v2_Mutex

[Files]
Source: "..\dist\SmartRPC\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\SmartRPC"; Filename: "{app}\SmartRPC.exe"
Name: "{userdesktop}\SmartRPC"; Filename: "{app}\SmartRPC.exe"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "SmartRPC"; ValueData: """{app}\SmartRPC.exe"" --minimized"; Flags: uninsdeletevalue

[Run]
Filename: "{app}\SmartRPC.exe"; Description: "Launch SmartRPC"; Flags: nowait skipifsilent
