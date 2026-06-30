Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = "D:\Soft\Supertonic"
WshShell.Run """D:\Soft\Supertonic\venv\Scripts\pythonw.exe"" ""D:\Soft\Supertonic\tts_tray.py""", 0, False
Set WshShell = Nothing
