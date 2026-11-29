' Uso: wscript.exe rodar_invisivel.vbs nome_do_arquivo.bat
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
pasta = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = pasta
sh.Run Chr(34) & pasta & "\" & WScript.Arguments(0) & Chr(34), 0, False
