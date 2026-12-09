Set Fso = CreateObject("Scripting.FileSystemObject")
Set WshShell = CreateObject("WScript.Shell")
Base = Fso.GetParentFolderName(WScript.ScriptFullName)
WshShell.CurrentDirectory = Base
Result = WshShell.Run("schtasks.exe /Run /TN ""\DouyinLiveRecorder_MonitorSuiteCommunity""", 0, True)
If Result <> 0 Then
    WshShell.Run """" & Base & "\.runtime\Scripts\pythonw.exe"" """ & Base & "\start_headless.py""", 0, False
End If
