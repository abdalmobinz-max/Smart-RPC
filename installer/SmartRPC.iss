; Inno Setup 6 script: compiles SmartRPC into a single compressed automatic installer .exe.
[Setup]
AppId={{8D6B4F7A-91C2-4D3E-A57B-3F81290C11E4}
AppName=SmartRPC
AppVersion=2.0.0
AppPublisher=Project Luna
DefaultDirName={localappdata}\Programs\SmartRPC
DefaultGroupName=SmartRPC
OutputDir=..\release\v2.0.0
OutputBaseFilename=SmartRPC-v2.0.0-Setup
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
AppMutex=Global\SmartRPC_SingleInstance_Mutex,Global\SmartRPC_ProjectLuna_v2_Mutex

[Files]
Source: "..\release\v2.0.0\SmartRPC-v2.0.0.exe"; DestDir: "{app}"; DestName: "SmartRPC.exe"; Flags: ignoreversion
Source: "..\smart_rpc_extension\*"; DestDir: "{app}\smart_rpc_extension"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\SmartRPC"; Filename: "{app}\SmartRPC.exe"
Name: "{userdesktop}\SmartRPC"; Filename: "{app}\SmartRPC.exe"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "SmartRPC"; ValueData: """{app}\SmartRPC.exe"" --minimized"; Flags: uninsdeletevalue

[Run]
Filename: "{app}\SmartRPC.exe"; Description: "Launch SmartRPC"; Flags: nowait skipifsilent
