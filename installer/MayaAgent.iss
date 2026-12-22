; Maya Agent — Windows commercial installer (Inno Setup 6)
; Build: installer\build.bat  (requires ISCC + optional vendor_cache)
;
; No system Python required on the end-user machine: post-install runs mayapy.

#define MyAppName "Maya Agent"
#define MyAppVersion "2.0.2"
#define MyAppPublisher "MayaAgent"
#define MyAppURL "https://github.com/"
#define MyAppExeName "install.bat"
#define ProjRoot ".."

[Setup]
AppId={{A7E3C2B1-9F40-4D6E-8C1A-5B6D7E8F9A0B}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
DefaultDirName={localappdata}\MayaAgent
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
LicenseFile=LICENSE.txt
OutputDir=..\dist
OutputBaseFilename=MayaAgent-Setup-{#MyAppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
ArchitecturesInstallIn64BitMode=x64compatible
InfoAfterFile=FINISH.txt
SetupLogging=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut to the install folder"; GroupDescription: "Additional icons:"; Flags: unchecked

[Files]
; Application tree
Source: "{#ProjRoot}\maya_agent\*"; DestDir: "{app}\maya_agent"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#ProjRoot}\config\*"; DestDir: "{app}\config"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#ProjRoot}\resources\*"; DestDir: "{app}\resources"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#ProjRoot}\scripts\*"; DestDir: "{app}\scripts"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#ProjRoot}\rules\*"; DestDir: "{app}\rules"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#ProjRoot}\Skill\*"; DestDir: "{app}\Skill"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#ProjRoot}\VERSION"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#ProjRoot}\requirements.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#ProjRoot}\requirements-mcp.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#ProjRoot}\bin\maya_mcp.exe"; DestDir: "{app}\bin"; Flags: ignoreversion
Source: "{#ProjRoot}\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#ProjRoot}\pyproject.toml"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#ProjRoot}\install.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#ProjRoot}\uninstall.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#ProjRoot}\install_dragdrop.mel"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#ProjRoot}\recover_tools_dragdrop.mel"; DestDir: "{app}"; Flags: ignoreversion
; Offline deps (built by scripts\build_vendor_cache.py) — optional at compile time
Source: "{#ProjRoot}\vendor_cache\*"; DestDir: "{app}\vendor_cache"; Flags: ignoreversion recursesubdirs createallsubdirs skipifsourcedoesntexist
; Installer helpers
Source: "run_engine.bat"; DestDir: "{app}\installer"; Flags: ignoreversion
Source: "LICENSE.txt"; DestDir: "{app}\installer"; Flags: ignoreversion
Source: "FINISH.txt"; DestDir: "{app}\installer"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName} Folder"; Filename: "{app}"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}"; Tasks: desktopicon

[Code]
var
  VersionPage: TWizardPage;
  Cb2020, Cb2022, Cb2023, Cb2024, Cb2025, Cb2026: TNewCheckBox;
  VersionsFile: string;

function MayaLikelyInstalled(const Ver: string): Boolean;
var
  DocsMaya, PrefsPath, InstallPath: string;
begin
  Result := False;
  DocsMaya := ExpandConstant('{userdocs}') + '\maya\' + Ver;
  if DirExists(DocsMaya) then
  begin
    Result := True;
    Exit;
  end;
  PrefsPath := ExpandConstant('{userdocs}') + '\maya\' + Ver + '\prefs';
  if DirExists(PrefsPath) then
  begin
    Result := True;
    Exit;
  end;
  if RegQueryStringValue(HKLM64,
       'SOFTWARE\Autodesk\Maya\' + Ver + '\Setup\InstallPath',
       'MAYA_INSTALL_LOCATION', InstallPath) then
  begin
    if DirExists(InstallPath) then
      Result := True;
  end;
end;

procedure CreateVersionPage;
begin
  VersionPage := CreateCustomPage(wpSelectDir,
    'Maya versions',
    'Select which Maya versions should load Maya Agent (detected versions are checked).');

  Cb2020 := TNewCheckBox.Create(VersionPage);
  Cb2020.Parent := VersionPage.Surface;
  Cb2020.Caption := 'Maya 2020';
  Cb2020.Top := ScaleY(8);
  Cb2020.Left := ScaleX(8);
  Cb2020.Width := ScaleX(300);
  Cb2020.Checked := MayaLikelyInstalled('2020');

  Cb2022 := TNewCheckBox.Create(VersionPage);
  Cb2022.Parent := VersionPage.Surface;
  Cb2022.Caption := 'Maya 2022';
  Cb2022.Top := Cb2020.Top + ScaleY(28);
  Cb2022.Left := ScaleX(8);
  Cb2022.Width := ScaleX(300);
  Cb2022.Checked := MayaLikelyInstalled('2022');

  Cb2023 := TNewCheckBox.Create(VersionPage);
  Cb2023.Parent := VersionPage.Surface;
  Cb2023.Caption := 'Maya 2023';
  Cb2023.Top := Cb2022.Top + ScaleY(28);
  Cb2023.Left := ScaleX(8);
  Cb2023.Width := ScaleX(300);
  Cb2023.Checked := MayaLikelyInstalled('2023');

  Cb2024 := TNewCheckBox.Create(VersionPage);
  Cb2024.Parent := VersionPage.Surface;
  Cb2024.Caption := 'Maya 2024';
  Cb2024.Top := Cb2023.Top + ScaleY(28);
  Cb2024.Left := ScaleX(8);
  Cb2024.Width := ScaleX(300);
  Cb2024.Checked := MayaLikelyInstalled('2024');

  Cb2025 := TNewCheckBox.Create(VersionPage);
  Cb2025.Parent := VersionPage.Surface;
  Cb2025.Caption := 'Maya 2025';
  Cb2025.Top := Cb2024.Top + ScaleY(28);
  Cb2025.Left := ScaleX(8);
  Cb2025.Width := ScaleX(300);
  Cb2025.Checked := MayaLikelyInstalled('2025');

  Cb2026 := TNewCheckBox.Create(VersionPage);
  Cb2026.Parent := VersionPage.Surface;
  Cb2026.Caption := 'Maya 2026';
  Cb2026.Top := Cb2025.Top + ScaleY(28);
  Cb2026.Left := ScaleX(8);
  Cb2026.Width := ScaleX(300);
  Cb2026.Checked := MayaLikelyInstalled('2026');
end;

function SelectedVersions: string;
begin
  Result := '';
  if Cb2020.Checked then Result := Result + '2020 ';
  if Cb2022.Checked then Result := Result + '2022 ';
  if Cb2023.Checked then Result := Result + '2023 ';
  if Cb2024.Checked then Result := Result + '2024 ';
  if Cb2025.Checked then Result := Result + '2025 ';
  if Cb2026.Checked then Result := Result + '2026 ';
  Result := Trim(Result);
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Sel: string;
begin
  Result := True;
  if CurPageID = VersionPage.ID then
  begin
    Sel := SelectedVersions;
    if Sel = '' then
    begin
      MsgBox('Please select at least one Maya version.', mbError, MB_OK);
      Result := False;
    end;
  end;
end;

procedure WriteVersionsFile(const Path, Versions: string);
var
  S: string;
begin
  { One version per line — install_engine parses whitespace/newlines }
  S := Versions;
  StringChange(S, ' ', #13#10);
  SaveStringToFile(Path, S + #13#10, False);
end;

{ cmd.exe /S /C strips the first and the last quote of everything after /C
  whenever that text starts with a quote. Launching
    /C "C:\Program Files\App\run.bat" --log "C:\Program Files\App\log"
  becomes the illegal
    C:\Program Files\App\run.bat" --log "C:\Program Files\App\log
  and cmd exits 1 before the batch file starts (no install_engine.log).
  Wrap the real command in one extra pair so stripping restores it:
    /S /C ""C:\Program Files\App\run.bat" --log "C:\Program Files\App\log""
  /S forces that strip rule, including the single-quoted-path case.
  scripts/test_install_chain.py::test_inno_cmd_quote_wrapping locks this. }
function CmdExecParams(const Command: string): string;
begin
  Result := '/S /C "' + Command + '"';
end;

function ExecCmd(const Command, WorkingDir: string; var ResultCode: Integer): Boolean;
var
  Params: string;
begin
  Params := CmdExecParams(Command);
  Log('Running: ' + Params);
  Result := Exec(
    ExpandConstant('{cmd}'),
    Params,
    WorkingDir,
    SW_SHOW,
    ewWaitUntilTerminated,
    ResultCode
  );
end;

function RunEngine(const ExtraArgs: string): Boolean;
var
  ResultCode: Integer;
  Command, LogFile, VerFile, CacheArg: string;
begin
  ResultCode := -1;
  VerFile := ExpandConstant('{app}\unins_versions.txt');
  LogFile := ExpandConstant('{app}\install_engine.log');
  WriteVersionsFile(VerFile, SelectedVersions);

  CacheArg := '';
  if DirExists(ExpandConstant('{app}\vendor_cache')) then
    CacheArg := ' --vendor-cache "' + ExpandConstant('{app}\vendor_cache') + '"';

  Command := '"' + ExpandConstant('{app}\installer\run_engine.bat') + '"' +
             ' --versions-from-file "' + VerFile + '"' +
             ' --log-file "' + LogFile + '"';
  if CacheArg <> '' then
    Command := Command + CacheArg;
  if Trim(ExtraArgs) <> '' then
    Command := Command + ' ' + Trim(ExtraArgs);

  Result := ExecCmd(Command, ExpandConstant('{app}'), ResultCode);
  if not Result then
  begin
    MsgBox('Failed to launch install engine.', mbError, MB_OK);
    Exit;
  end;
  if ResultCode <> 0 then
  begin
    MsgBox(
      'Install engine finished with code ' + IntToStr(ResultCode) + '.' + #13#10 +
      'Hooks may still be partial. See:' + #13#10 + LogFile + #13#10 +
      'You can also drag install_dragdrop.mel into Maya.',
      mbInformation,
      MB_OK
    );
  end;
  Result := True;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    WizardForm.StatusLabel.Caption := 'Configuring Maya hooks and dependencies…';
    RunEngine('');
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  ResultCode: Integer;
  VerFile, Command: string;
  Launched: Boolean;
begin
  if CurUninstallStep = usUninstall then
  begin
    ResultCode := -1;
    VerFile := ExpandConstant('{app}\unins_versions.txt');
    Command := '"' + ExpandConstant('{app}\installer\run_engine.bat') + '" --uninstall';
    if FileExists(VerFile) then
      Command := Command + ' --versions-from-file "' + VerFile + '"';
    Launched := ExecCmd(Command, ExpandConstant('{app}'), ResultCode);
    if not Launched then
      MsgBox('Failed to launch uninstall engine.', mbError, MB_OK)
    else if ResultCode <> 0 then
      MsgBox(
        'Uninstall engine finished with code ' + IntToStr(ResultCode) + '.' + #13#10 +
        'Maya hooks may still be present. See install_engine.log in the install folder.',
        mbInformation,
        MB_OK
      );
  end;
end;

procedure InitializeWizard;
begin
  CreateVersionPage;
end;
