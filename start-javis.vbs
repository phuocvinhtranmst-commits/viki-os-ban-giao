' Compatibility forwarder: the old name of start-viki.vbs (kept so existing shortcuts and autostart entries keep working).
Dim fso, sh, d
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
d = fso.GetParentFolderName(WScript.ScriptFullName)
sh.Run "wscript.exe //nologo """ & d & "\start-viki.vbs""", 0, True
