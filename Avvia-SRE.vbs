Option Explicit
Dim fso, shell, base, currentFile, version, script, pythonw, cmd, exitCode, health, pending, previous, i
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
base = fso.GetParentFolderName(WScript.ScriptFullName)
' Se siamo nella cartella di una versione, risali alla radice installazione.
If fso.GetFileName(fso.GetParentFolderName(base)) = "versions" Then base = fso.GetParentFolderName(fso.GetParentFolderName(base))
pythonw = ""
Dim candidates, c
candidates = Array(shell.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\Python\Python314\pythonw.exe"), shell.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\Python\Python313\pythonw.exe"), shell.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe"), "C:\Program Files\Python314\pythonw.exe", "C:\Program Files\Python313\pythonw.exe", "C:\Program Files\Python312\pythonw.exe")
For Each c In candidates
  If pythonw = "" And fso.FileExists(c) Then pythonw = c
Next
If pythonw = "" Then
  MsgBox "Python non trovato. Installa Python da python.org spuntando Add python.exe to PATH.", vbExclamation, "S.R.E."
  WScript.Quit 1
End If

Function ReadText(path)
  If fso.FileExists(path) Then
    Dim f: Set f = fso.OpenTextFile(path, 1): ReadText = Trim(f.ReadAll): f.Close
  Else ReadText = "" End If
End Function
Sub WriteText(path, text)
  Dim f: Set f = fso.CreateTextFile(path, True): f.Write text: f.Close
End Sub

For i = 1 To 3
  version = ReadText(base & "\current.txt")
  If version = "" Then version = "0.6.3"
  script = base & "\versions\" & version & "\sara_agente.py"
  If Not fso.FileExists(script) Then script = base & "\sara_agente.py"
  If fso.FileExists(base & "\health.txt") Then fso.DeleteFile base & "\health.txt", True
  cmd = Chr(34) & pythonw & Chr(34) & " " & Chr(34) & script & Chr(34)
  exitCode = shell.Run(cmd, 0, True)
  pending = ReadText(base & "\pending.txt")
  health = ReadText(base & "\health.txt")
  ' Riavvio richiesto dopo aggiornamento/rollback.
  If exitCode = 42 Then
    ' continua il ciclo e avvia la versione in current.txt
  ElseIf pending <> "" And health <> pending Then
    ' Nuova versione non partita: rollback automatico alla precedente.
    previous = ReadText(base & "\previous.txt")
    If previous <> "" And previous <> pending Then
      WriteText base & "\current.txt", previous
      If fso.FileExists(base & "\pending.txt") Then fso.DeleteFile base & "\pending.txt", True
      MsgBox "La nuova versione di S.R.E. non si e avviata: sono tornata alla versione precedente " & previous & ".", vbExclamation, "S.R.E."
      ' continua il ciclo con la precedente
    Else
      Exit For
    End If
  Else
    Exit For
  End If
Next
