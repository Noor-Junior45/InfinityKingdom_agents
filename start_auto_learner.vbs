Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = "C:\Users\mdhas\Downloads\ik-agent"
WshShell.Run """C:\Users\mdhas\Downloads\ik-agent\venv\Scripts\pythonw.exe"" teach_agent.py", 0, False