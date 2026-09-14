Option Explicit
Dim args, command, fso, item, scriptDir, shell
Set args = WScript.Arguments
If args.Count = 0 Then
    WScript.StdErr.WriteLine "patrol command required"
    WScript.Quit 2
End If
Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
command = Quote(scriptDir & "\patrol-sentinel.cmd")
For Each item In args
    command = command & " " & Quote(CStr(item))
Next
Set shell = CreateObject("WScript.Shell")
WScript.Quit shell.Run(command, 0, True)

Function Quote(value)
    Quote = Chr(34) & Replace(value, Chr(34), Chr(34) & Chr(34)) & Chr(34)
End Function
