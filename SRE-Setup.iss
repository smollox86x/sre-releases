; Inno Setup: SRE-Setup.exe — installa SRE.exe, icona desktop, disinstallazione.
; Compilato su Windows / GitHub Actions (Inno Setup preinstallato sui runner).
#define AppName "S.R.E. - Sara Radiance Entity"
#define AppVersion "0.7.3"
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

[Languages]
Name: "italian"; MessagesFile: "compiler:Languages\Italian.isl"

[Tasks]
Name: "desktopicon"; Description: "Crea icona sul desktop"; GroupDescription: "Icone:"

[Files]
Source: "dist\{#AppExe}"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autodesktop}\S.R.E. - Sara Radiance Entity"; Filename: "{app}\{#AppExe}"; IconFilename: "{app}\{#AppExe}"; WorkingDir: "{app}"
Name: "{autoprograms}\S.R.E. - Sara Radiance Entity"; Filename: "{app}\{#AppExe}"

[InstallDelete]
; Vecchi lanciatori HTML/VBS nella stessa cartella: l'icona deve aprire solo l'exe.
Type: files; Name: "{app}\Avvia-SRE.vbs"
Type: files; Name: "{app}\Crea-icona-SRE.vbs"
Type: files; Name: "{app}\Installa-SRE.vbs"
Type: files; Name: "{app}\SRE-nuova.exe"

[Run]
Filename: "{app}\{#AppExe}"; Description: "Avvia S.R.E. ora"; Flags: nowait postinstall skipifsilent
