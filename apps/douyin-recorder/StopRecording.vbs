Option Explicit

' Compatibility launcher retained for upstream users. The legacy version
' terminated every ffmpeg.exe on the machine. This version delegates to a
' project-scoped helper and never touches unrelated or packaging processes.
Dim shell, fso, scriptDir, pythonExe, helper, exitCode
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
pythonExe = fso.BuildPath(scriptDir, ".runtime\Scripts\python.exe")
helper = fso.BuildPath(scriptDir, "stop_recording_safe.py")

If Not fso.FileExists(pythonExe) Or Not fso.FileExists(helper) Then
    MsgBox "Douyin recorder runtime or helper is missing.", vbExclamation, "MonitorSuite"
    WScript.Quit 1
End If

exitCode = shell.Run(Chr(34) & pythonExe & Chr(34) & " " & Chr(34) & helper & Chr(34), 0, True)
If exitCode = 0 Then
    MsgBox "Douyin live recording has been paused safely. Notifications remain enabled.", vbInformation, "MonitorSuite"
Else
    MsgBox "Unable to pause Douyin recording. Check logs\dlr_game_gate.log.", vbExclamation, "MonitorSuite"
End If

Set shell = Nothing
Set fso = Nothing
