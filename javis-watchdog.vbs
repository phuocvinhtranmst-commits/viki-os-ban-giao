' Compatibility forwarder: the old name of viki-watchdog.vbs (kept so existing shortcuts and autostart entries keep working).
Dim fso, sh, d
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
d = fso.GetParentFolderName(WScript.ScriptFullName)
sh.Run "wscript.exe //nologo """ & d & "\viki-watchdog.vbs""", 0, True
