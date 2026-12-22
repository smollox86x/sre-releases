Option Explicit
Dim fso, shell, base, desktop, link
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
base = fso.GetParentFolderName(WScript.ScriptFullName)
If fso.GetFileName(fso.GetParentFolderName(base)) = "versions" Then base = fso.GetParentFolderName(fso.GetParentFolderName(base))
desktop = shell.SpecialFolders("Desktop")
Set link = shell.CreateShortcut(desktop & "\S.R.E. - Sara Radiance Entity.lnk")
link.TargetPath = shell.ExpandEnvironmentStrings("%WINDIR%\System32\wscript.exe")
link.Arguments = Chr(34) & base & "\Avvia-SRE.vbs" & Chr(34)
link.WorkingDirectory = base
link.IconLocation = base & "\versions\" & Trim(CreateObject("Scripting.FileSystemObject").OpenTextFile(base & "\current.txt",1).ReadAll) & "\SRE.ico"
link.Description = "S.R.E. - Sara Radiance Entity"
link.Save
MsgBox "Icona S.R.E. creata sul desktop.", vbInformation, "S.R.E."
