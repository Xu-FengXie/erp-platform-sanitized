Option Explicit

Dim shell, env, registryRoot, subIdField, accountIdField, subId, accountId, login, result, loginStatus

Set shell = CreateObject("WScript.Shell")
Set env = shell.Environment("Process")
registryRoot = env("KINGDEE_BOS_REGISTRY_ROOT")
subIdField = env("KINGDEE_BOS_PROFILE_ID_VALUE")
If subIdField = "" Then subIdField = "DemoProfileId"
accountIdField = env("KINGDEE_BOS_ACCOUNT_ID_VALUE")
If accountIdField = "" Then accountIdField = "DemoAccountId"

If registryRoot = "" Then
    WScript.Echo "ERROR: missing required KINGDEE_BOS_REGISTRY_ROOT setting"
    WScript.Quit 2
End If

subId = shell.RegRead(registryRoot & subIdField)
accountId = CInt(shell.RegRead(registryRoot & accountIdField))

On Error Resume Next
Set login = CreateObject("KDLogin.clsLogin")
If Err.Number <> 0 Then
    WScript.Echo "ERROR: cannot create KDLogin.clsLogin; code=" & CStr(Err.Number)
    WScript.Quit 3
End If

Err.Clear
result = login.LoginStraight(subId, "", accountId)
If Err.Number <> 0 Then
    WScript.Echo "ERROR: LoginStraight failed; code=" & CStr(Err.Number)
    WScript.Quit 4
End If

WScript.Echo "LOGIN_ATTEMPT_COMPLETE=1"
loginStatus = login.LogStatus
WScript.Echo "LOGIN_STATUS=" & CStr(loginStatus)
WScript.Echo "ACCOUNT_ID=[redacted]"

login.ShutDown
Set login = Nothing
Set shell = Nothing

If CInt(result) <= 0 Or CInt(loginStatus) <= 0 Then
    WScript.Quit 5
End If

WScript.Quit 0
