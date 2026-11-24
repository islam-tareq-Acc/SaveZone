' SaveZone compatibility launcher. Resolves the script location, not the current folder.
Option Explicit
Dim shell, files, root, command
Set shell = CreateObject("WScript.Shell")
Set files = CreateObject("Scripting.FileSystemObject")
root = files.GetParentFolderName(WScript.ScriptFullName)
command = "powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File " & Chr(34) & root & "\windows.ps1" & Chr(34) & " -Action Start -NoSetup -Service"
shell.Run command, 7, False
