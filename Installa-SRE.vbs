Option Explicit
Dim fso, shell, source, root, versionDir, answer
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
source = fso.GetParentFolderName(WScript.ScriptFullName)
root = shell.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\SRE")
versionDir = root & "\versions\0.6.3"
answer = MsgBox("Installo S.R.E. 0.6.3 in " & root & " e creo l'icona sul desktop?" & vbCrLf & vbCrLf & "Niente finestra nera nell'uso normale. Gli aggiornamenti futuri partiranno solo con il tuo clic su Aggiorna.", vbYesNo + vbQuestion, "Installa S.R.E.")
If answer <> vbYes Then WScript.Quit 0
' Chiudi eventuale S.R.E. precedente ancora accesa in background:
' senza questo, la nuova apertura riuserebbe la vecchia sessione.
Dim wmi, processi, proc
Set wmi = GetObject("winmgmts:\\.\root\cimv2")
Set processi = wmi.ExecQuery("SELECT * FROM Win32_Process WHERE Name='pythonw.exe' OR Name='python.exe'")
For Each proc In processi
  If Not IsNull(proc.CommandLine) Then
    If InStr(1, proc.CommandLine, "\Programs\SRE\versions\", vbTextCompare) > 0 And InStr(1, proc.CommandLine, "sara_agente.py", vbTextCompare) > 0 Then proc.Terminate
  End If
Next
WScript.Sleep 1200

If Not fso.FolderExists(root) Then fso.CreateFolder root
If Not fso.FolderExists(root & "\versions") Then fso.CreateFolder root & "\versions"
If Not fso.FolderExists(versionDir) Then fso.CreateFolder versionDir
Dim files, f
files = Array("sara_agente.py","interfaccia.html","sfondo-sre.jpg","SRE.ico","README.md","Avvia-SRE.vbs","Crea-icona-SRE.vbs","Installa-SRE.vbs")
For Each f In files
  If fso.FileExists(source & "\" & f) Then fso.CopyFile source & "\" & f, versionDir & "\" & f, True
Next
fso.CopyFile source & "\Avvia-SRE.vbs", root & "\Avvia-SRE.vbs", True
fso.CopyFile source & "\Crea-icona-SRE.vbs", root & "\Crea-icona-SRE.vbs", True
Dim out, oldCurrent
oldCurrent = ""
If fso.FileExists(root & "\current.txt") Then
  Set out = fso.OpenTextFile(root & "\current.txt", 1): oldCurrent = Trim(out.ReadAll): out.Close
End If
If oldCurrent <> "" And oldCurrent <> "0.6.3" Then
  Set out = fso.CreateTextFile(root & "\previous.txt", True): out.Write oldCurrent: out.Close
End If
If fso.FileExists(root & "\pending.txt") Then fso.DeleteFile root & "\pending.txt", True
If fso.FileExists(root & "\health.txt") Then fso.DeleteFile root & "\health.txt", True
Set out = fso.CreateTextFile(root & "\current.txt", True): out.Write "0.6.3": out.Close
shell.Run Chr(34) & root & "\Crea-icona-SRE.vbs" & Chr(34), 1, True
MsgBox "S.R.E. installata. Da ora usa l'icona sul desktop: niente BAT e niente finestra nera.", vbInformation, "S.R.E."
shell.Run Chr(34) & root & "\Avvia-SRE.vbs" & Chr(34), 0, False
