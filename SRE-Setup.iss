; Inno Setup: SRE-Setup.exe — installa S.R.E. onedir (SRE.exe + _internal),
; icona desktop, disinstallazione. Niente cartella temporanea _MEI (0.7.5).
; Compilato su Windows / GitHub Actions (Inno Setup preinstallato sui runner).
#define AppName "S.R.E. - Sara Radiance Entity"
#ifndef AppVersion
  #define AppVersion "0.7.5"
#endif
#define AppExe "SRE.exe"

[Setup]
AppId={{8F3A2C41-7B6D-4E2A-9C1F-SRE070000001}
AppName={#AppName}
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\SRE
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=dist
OutputBaseFilename=SRE-Setup
SetupIconFile=SRE.ico
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
CloseApplicationsFilter=SRE.exe
RestartApplications=no

[Languages]
Name: "italian"; MessagesFile: "compiler:Languages\Italian.isl"

[Tasks]
Name: "desktopicon"; Description: "Crea icona sul desktop"; GroupDescription: "Icone:"

[Files]
Source: "dist\SRE\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autodesktop}\S.R.E. - Sara Radiance Entity"; Filename: "{app}\{#AppExe}"; IconFilename: "{app}\{#AppExe}"; WorkingDir: "{app}"
Name: "{autoprograms}\S.R.E. - Sara Radiance Entity"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"

[InstallDelete]
; Vecchi lanciatori HTML/VBS e aggiornamento onefile pendente.
Type: files; Name: "{app}\Avvia-SRE.vbs"
Type: files; Name: "{app}\Crea-icona-SRE.vbs"
Type: files; Name: "{app}\Installa-SRE.vbs"
Type: files; Name: "{app}\SRE-nuova.exe"
; _internal sempre pulita: niente file vecchi di versioni precedenti.
Type: filesandordirs; Name: "{app}\_internal"

[Run]
Filename: "{app}\{#AppExe}"; Description: "Avvia S.R.E. ora"; Flags: nowait postinstall skipifsilent
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: AvviaDopoAggiornamentoSilenzioso

[Code]
function AvviaDopoAggiornamentoSilenzioso: Boolean;
begin
  { Aggiornamento da Permessi > Aggiorna: riapri da sola.
    Prova automatica su GitHub: /NOLANCIA=1, non aprire la finestra. }
  Result := WizardSilent and (ExpandConstant('{param:NOLANCIA|0}') <> '1');
end;
