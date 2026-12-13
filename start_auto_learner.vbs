Set fso = CreateObject("Scripting.FileSystemObject")
Set WshShell = CreateObject("WScript.Shell")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
WshShell.CurrentDirectory = scriptDir
pythonwPath = fso.BuildPath(scriptDir, "venv\Scripts\pythonw.exe")

WshShell.Run """" & pythonwPath & """ teach_agent.py", 0, False