' SaveZone silent launcher: starts the engine with NO window at all.
' Used by the sign-in shortcut and by START_SaveZone.cmd. Does nothing if the
' engine runtime is not set up yet (run FIRST_RUN_Brave.cmd / SETUP_Windows.cmd).
Option Explicit
Dim shell, files, root, data, pyw, command
Set shell = CreateObject("WScript.Shell")
Set files = CreateObject("Scripting.FileSystemObject")
root = files.GetParentFolderName(WScript.ScriptFullName)
root = files.GetParentFolderName(files.GetParentFolderName(root))
data = shell.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\SaveZone"
pyw = data & "\runtime\Scripts\pythonw.exe"
If files.FileExists(pyw) Then
  command = Chr(34) & pyw & Chr(34) & " -B " & Chr(34) & root & "\src\engine\windows_supervisor.py" & Chr(34) & " run --state-dir " & Chr(34) & data & Chr(34) & " --service"
  shell.Run command, 0, False
End If
