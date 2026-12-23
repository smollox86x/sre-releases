; Inno Setup: SRE-Setup.exe — installa S.R.E. onedir (SRE.exe + _internal),
; icona desktop, disinstallazione. Niente cartella temporanea _MEI (0.7.5).
; Compilato su Windows / GitHub Actions (Inno Setup preinstallato sui runner).
#define AppName "S.R.E. - Sara Radiance Entity"
#ifndef AppVersion
  #define AppVersion "0.9.12"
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
; Niente CloseApplicationsFilter stretto: deve vedere anche DLL e WebView2.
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

function RinominaConAttesa(Origine, Destinazione: String): Boolean;
var
  Tentativo: Integer;
begin
  { La vecchia S.R.E. (updater 0.7.5) lancia il setup mentre e ancora in
    chiusura: rinominare subito _internal fallisce (DLL WebView2 aperte) e
    con /SILENT /SUPPRESSMSGBOXES l'installazione si annullava in silenzio
    restando alla versione vecchia. Aspetta e riprova fino a 300 secondi:
    il processo vecchio esce da solo entro pochi secondi. }
  Result := False;
  for Tentativo := 1 to 600 do
  begin
    if RenameFile(Origine, Destinazione) then
    begin
      Result := True;
      Exit;
    end;
    Sleep(500);
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ExeVecchio, InternalVecchio: String;
begin
  { 0.7.6: mai bloccarsi a meta installazione con DeleteFile codice 32.
    Se la vecchia S.R.E. tiene ancora exe o _internal (processo senza
    finestra in chiusura), spostali da parte: Windows consente di
    rinominare un exe in esecuzione. La nuova S.R.E. li pulisce all'avvio.
    Se neanche la rinomina riesce, fermati PRIMA di toccare i file con un
    messaggio chiaro in italiano, non con Riprova/Salta a meta estrazione. }
  Result := '';
  ExeVecchio := ExpandConstant('{app}\SRE-vecchia-in-uso-' + GetDateTimeString('yyyymmddhhnnss', #0, #0) + '.exe');
  InternalVecchio := ExpandConstant('{app}\_internal-vecchio-' + GetDateTimeString('yyyymmddhhnnss', #0, #0));
  if FileExists(ExpandConstant('{app}\SRE.exe')) then
  begin
    if not RinominaConAttesa(ExpandConstant('{app}\SRE.exe'), ExeVecchio) then
    begin
      Result := 'S.R.E. risulta ancora aperta (anche senza finestra). ' +
        'Chiudila da Gestione attivita, scheda Dettagli, processo SRE.exe, ' +
        'oppure riavvia il PC, poi riprova l''installazione.';
      Exit;
    end;
  end;
  if DirExists(ExpandConstant('{app}\_internal')) then
  begin
    if not RinominaConAttesa(ExpandConstant('{app}\_internal'), InternalVecchio) then
    begin
      { Rimetti l'exe al suo posto: installazione non iniziata. }
      RenameFile(ExeVecchio, ExpandConstant('{app}\SRE.exe'));
      Result := 'I file di S.R.E. sono ancora in uso. Chiudi S.R.E. da ' +
        'Gestione attivita, scheda Dettagli, oppure riavvia il PC, ' +
        'poi riprova l''installazione.';
      Exit;
    end;
  end;
end;
