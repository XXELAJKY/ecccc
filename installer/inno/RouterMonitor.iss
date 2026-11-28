; Graficky instalator Router Monitor (Inno Setup 6). Zostavenie: installer\inno\build.ps1
; Sprievodca zbiera nastavenia a potom spusti installer\install.ps1 (rovnaka logika ako konzolova instalacia).
#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif
#define Root "..\.."

[Setup]
AppId={{6B0C2A52-2E7B-4B53-9D5C-7A1F3C8E4D10}
AppName=Router Monitor
AppVersion={#AppVersion}
AppPublisher=Router Monitor
DefaultDirName={autopf}\RouterMonitor
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#Root}\dist
OutputBaseFilename=RouterMonitor-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName=Router Monitor
SetupLogging=yes

[Languages]
Name: "slovak"; MessagesFile: "compiler:Languages\Slovak.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Files]
Source: "{#Root}\src\*"; DestDir: "{tmp}\payload\src"; Flags: recursesubdirs ignoreversion deleteafterinstall; Excludes: "__pycache__"
Source: "{#Root}\installer\*"; DestDir: "{tmp}\payload\installer"; Flags: ignoreversion deleteafterinstall; Excludes: "inno"
Source: "{#Root}\pyproject.toml"; DestDir: "{tmp}\payload"; Flags: ignoreversion deleteafterinstall
Source: "{#Root}\requirements.txt"; DestDir: "{tmp}\payload"; Flags: ignoreversion deleteafterinstall
Source: "{#Root}\config.example.json"; DestDir: "{tmp}\payload"; Flags: ignoreversion deleteafterinstall
Source: "{#Root}\README.md"; DestDir: "{tmp}\payload"; Flags: ignoreversion deleteafterinstall

[Icons]
Name: "{autoprograms}\Router Monitor (web)"; Filename: "https://localhost:{code:GetPort}/"

[UninstallRun]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\installer\uninstall.ps1"" -InstallDir ""{app}"" -KeepInstallDir{code:RemoveDataArg}"; Flags: runhidden waituntilterminated; RunOnceId: "RmUninstall"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\venv"
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\installer"
Type: files; Name: "{app}\*.cmd"
Type: files; Name: "{app}\install-info.json"

[Code]
function SetEnvironmentVariable(Name, Value: String): Boolean;
  external 'SetEnvironmentVariableW@kernel32.dll stdcall';

var
  PageNet: TInputQueryWizardPage;
  PageAdmin: TInputQueryWizardPage;
  RemoveDataChoice: Boolean;

function GetPort(Param: String): String;
begin
  Result := PageNet.Values[1];
end;

function RemoveDataArg(Param: String): String;
begin
  if RemoveDataChoice then Result := ' -RemoveData' else Result := '';
end;

{ Parametre prikazoveho riadka pre tichu instalaciu: /Host= /Port= /Bind= /AdminUser= /AdminPassword= /Browser= }
function CmdParam(const Name, Def: String): String;
var I: Integer; S: String;
begin
  Result := Def;
  for I := 1 to ParamCount do begin
    S := ParamStr(I);
    if Pos('/' + Name + '=', S) = 1 then begin Result := Copy(S, Length(Name) + 3, MaxInt); Exit; end;
  end;
end;

procedure InitializeWizard;
begin
  PageNet := CreateInputQueryPage(wpSelectDir, 'Sieťové nastavenie',
    'Pod akým menom a na ktorom porte bude aplikácia dostupná?',
    'Port sa otvorí vo Windows Firewalle pre všetky siete (prístup aj z iných počítačov).');
  PageNet.Add('Názov servera (DNS meno):', False);
  PageNet.Add('Port HTTPS:', False);
  PageNet.Add('Adresa, na ktorej počúvať (0.0.0.0 = všetky rozhrania):', False);
  PageNet.Values[0] := CmdParam('Host', GetComputerNameString);
  PageNet.Values[1] := CmdParam('Port', '8448');
  PageNet.Values[2] := CmdParam('Bind', '0.0.0.0');

  PageAdmin := CreateInputQueryPage(PageNet.ID, 'Účet administrátora',
    'Vytvorí sa prvý administrátor aplikácie.',
    'Heslo musí mať aspoň 12 znakov. Po prvom prihlásení ho môžete zmeniť.');
  PageAdmin.Add('Používateľské meno:', False);
  PageAdmin.Add('Heslo:', True);
  PageAdmin.Add('Heslo znova:', True);
  PageAdmin.Values[0] := CmdParam('AdminUser', 'admin');
  PageAdmin.Values[1] := CmdParam('AdminPassword', '');
  PageAdmin.Values[2] := CmdParam('AdminPassword', '');
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var P: Integer;
begin
  Result := True;
  if CurPageID = PageNet.ID then begin
    P := StrToIntDef(PageNet.Values[1], 0);
    if (Trim(PageNet.Values[0]) = '') or (P < 1) or (P > 65535) or (Trim(PageNet.Values[2]) = '') then begin
      MsgBox('Zadajte platný názov servera, port (1-65535) a adresu.', mbError, MB_OK);
      Result := False;
    end;
  end else if CurPageID = PageAdmin.ID then begin
    if Trim(PageAdmin.Values[0]) = '' then begin
      MsgBox('Zadajte používateľské meno.', mbError, MB_OK); Result := False;
    end else if Length(PageAdmin.Values[1]) < 12 then begin
      MsgBox('Heslo musí mať aspoň 12 znakov.', mbError, MB_OK); Result := False;
    end else if PageAdmin.Values[1] <> PageAdmin.Values[2] then begin
      MsgBox('Heslá sa nezhodujú.', mbError, MB_OK); Result := False;
    end;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var Rc: Integer; Params: String;
begin
  if CurStep = ssPostInstall then begin
    WizardForm.StatusLabel.Caption := 'Inštalujem Router Monitor (Python, závislosti, prehliadač, služba)... môže trvať niekoľko minút.';
    Params := '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{tmp}\payload\installer\install.ps1') + '"' +
      ' -NonInteractive -InstallDir "' + ExpandConstant('{app}') + '"' +
      ' -Hostname "' + Trim(PageNet.Values[0]) + '" -Port ' + Trim(PageNet.Values[1]) +
      ' -BindAddress "' + Trim(PageNet.Values[2]) + '" -AdminUser "' + Trim(PageAdmin.Values[0]) + '"';
    if CmdParam('Browser', '') <> '' then Params := Params + ' -BrowserExecutable "' + CmdParam('Browser', '') + '"';
    { heslo sa predava cez premennu prostredia, nie cez prikazovy riadok }
    SetEnvironmentVariable('ROUTERMON_ADMIN_PASSWORD', PageAdmin.Values[1]);
    if not Exec('powershell.exe', Params, '', SW_HIDE, ewWaitUntilTerminated, Rc) or (Rc <> 0) then begin
      MsgBox('Inštalácia zlyhala (kód ' + IntToStr(Rc) + '). Podrobnosti: ' + GetEnv('TEMP') + '\routermon-install.log' + #13#10 +
        'Skúste inštaláciu spustiť znova alebo použite installer\install.cmd.', mbError, MB_OK);
      RaiseException('Router Monitor: inštalácia zlyhala');
    end;
    SetEnvironmentVariable('ROUTERMON_ADMIN_PASSWORD', '');
  end;
end;

function InitializeUninstall: Boolean;
var I: Integer;
begin
  Result := True;
  if UninstallSilent then begin
    { tichy rezim: ziadna otazka; data sa zachovaju, ak nie je zadany parameter /RemoveData }
    RemoveDataChoice := False;
    for I := 1 to ParamCount do
      if CompareText(ParamStr(I), '/RemoveData') = 0 then RemoveDataChoice := True;
  end else
    RemoveDataChoice := MsgBox('Odstrániť aj dáta (databáza, certifikáty, nastavenia)?' + #13#10 + 'Zvoľte „Nie“, ak chcete dáta zachovať.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
end;
