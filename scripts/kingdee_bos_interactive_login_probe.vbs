Option Explicit

Dim shell, env, loginUser, login, result, userCancelled, productVersion, accountTypeFilter

Set shell = CreateObject("WScript.Shell")
Set env = shell.Environment("Process")
loginUser = env("KINGDEE_BOS_LOGIN_USER")
If loginUser = "" Then
    WScript.Echo "ERROR: missing required KINGDEE_BOS_LOGIN_USER setting"
    WScript.Quit 2
End If

On Error Resume Next
Set login = CreateObject("KDLogin.clsLogin")
If Err.Number <> 0 Then
    WScript.Echo "ERROR: cannot create KDLogin.clsLogin; code=" & CStr(Err.Number)
    WScript.Quit 3
End If

userCancelled = False
productVersion = "KEE"
Set accountTypeFilter = CreateObject("KFO.Vector")
Err.Clear
result = login.Login(loginUser, "BOS", False, accountTypeFilter, userCancelled, productVersion, 1)
If Err.Number <> 0 Then
    WScript.Echo "ERROR: interactive login failed; code=" & CStr(Err.Number)
    WScript.Quit 4
End If

WScript.Echo "LOGIN_ATTEMPT_COMPLETE=1"
WScript.Echo "CANCELLED=" & CStr(userCancelled)
WScript.Echo "LOGIN_STATUS=" & CStr(login.LogStatus)
WScript.Echo "ACCOUNT_ID=[redacted]"
WScript.Echo "PROPS_LENGTH=" & CStr(Len(CStr(login.PropsString)))

WScript.Sleep 5000
login.ShutDown
Set login = Nothing
Set accountTypeFilter = Nothing
Set shell = Nothing

If CInt(result) <= 0 Then
    WScript.Quit 5
End If

WScript.Quit 0
