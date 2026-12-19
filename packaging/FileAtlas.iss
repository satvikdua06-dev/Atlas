; Installer for the File Atlas desktop app (Inno Setup 7).  Build the app first:  pyinstaller FileAtlas.spec
; then:  ISCC packaging\FileAtlas.iss   ->  dist\FileAtlas-Setup.exe
#define AppVersion "1.0.0"

[Setup]
AppId={{E5686AB9-1E5F-4EDE-B012-D6227D792AB8}
AppName=File Atlas
AppVersion={#AppVersion}
AppPublisher=File Atlas
AppComments=Organises your downloads with AI that runs on your own computer.
DefaultDirName={localappdata}\Programs\FileAtlas
DefaultGroupName=File Atlas
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=FileAtlas-Setup
SetupIconFile=..\web\icon.ico
UninstallDisplayIcon={app}\FileAtlas.exe
Compression=lzma2/ultra64
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
WizardStyle=modern
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Put a File Atlas shortcut on the desktop"; GroupDescription: "Shortcuts:"

[Files]
Source: "..\dist\FileAtlas\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\File Atlas"; Filename: "{app}\FileAtlas.exe"
Name: "{autoprograms}\File Atlas (shared)"; Filename: "{app}\FileAtlas.exe"; Parameters: "--shared"; Comment: "Share a folder with people on your network"
Name: "{autodesktop}\File Atlas"; Filename: "{app}\FileAtlas.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\FileAtlas.exe"; Description: "Open File Atlas now"; Flags: nowait postinstall skipifsilent

[Code]
function WebView2Installed(): Boolean;
var v: String;
begin
  Result := RegQueryStringValue(HKLM, 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', v)
         or RegQueryStringValue(HKCU, 'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', v);
end;

function InitializeSetup(): Boolean;
var code: Integer;
begin
  Result := True;
  if not WebView2Installed() then
    if MsgBox('File Atlas needs Microsoft Edge WebView2 to show its window. It comes with Windows 11; on Windows 10 ' +
              'you may need to install it first. Open the Microsoft download page now?', mbConfirmation, MB_YESNO) = IDYES then
      ShellExec('open', 'https://developer.microsoft.com/microsoft-edge/webview2/', '', '', SW_SHOWNORMAL, ewNoWait, code);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and DirExists(ExpandConstant('{localappdata}\FileAtlas')) then
    if MsgBox('Also delete your File Atlas index, settings and downloaded AI models?' + #13#10 +
              '(Your own files are never touched either way.)', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      DelTree(ExpandConstant('{localappdata}\FileAtlas'), True, True, True);
end;
