Option Explicit

Dim props, login, shell, env, executablePath, launchResult

If WScript.StdIn.AtEndOfStream Then
    WScript.Echo "ERROR: missing active ERP session context"
    WScript.Quit 2
End If

props = WScript.StdIn.ReadLine()
If Len(props) = 0 Then
    WScript.Echo "ERROR: empty active ERP session context"
    WScript.Quit 2
End If

Set shell = CreateObject("WScript.Shell")
Set env = shell.Environment("Process")
executablePath = env("KINGDEE_BOS_EXCHANGE_EXE")
If executablePath = "" Then
    WScript.Echo "ERROR: missing required KINGDEE_BOS_EXCHANGE_EXE setting"
    WScript.Quit 2
End If

On Error Resume Next
Set login = CreateObject("KDLogin.clsLogin")
If Err.Number <> 0 Then
    WScript.Echo "ERROR: cannot create KDLogin.clsLogin; code=" & CStr(Err.Number)
    WScript.Quit 3
End If

Err.Clear
login.SetLoginProp props
If Err.Number <> 0 Then
    WScript.Echo "ERROR: cannot reuse active ERP session; code=" & CStr(Err.Number)
    WScript.Quit 4
End If

If CInt(login.LogStatus) <= 0 Then
    WScript.Echo "ERROR: active ERP session was rejected"
    WScript.Quit 5
End If

launchResult = shell.Run(Chr(34) & executablePath & Chr(34), 1, False)
WScript.Echo "LOGIN_STATUS=" & CStr(login.LogStatus)
WScript.Echo "ACCOUNT_ID=[redacted]"
WScript.Echo "LAUNCH_RESULT=" & CStr(launchResult)

WScript.Sleep 15000
Set login = Nothing
Set shell = Nothing
WScript.Quit 0
