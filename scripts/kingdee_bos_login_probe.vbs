Option Explicit

Dim password, login, result, loginStatus
Dim shell, env, registryRoot, loginModeKey, userName, loginMode, accountNumber
Dim accountIdField, userField

If WScript.StdIn.AtEndOfStream Then
    WScript.Echo "ERROR: missing password on stdin"
    WScript.Quit 2
End If

password = WScript.StdIn.ReadLine()

Set shell = CreateObject("WScript.Shell")
Set env = shell.Environment("Process")
registryRoot = env("KINGDEE_BOS_REGISTRY_ROOT")
loginModeKey = env("KINGDEE_BOS_LOGIN_MODE_KEY")
accountNumber = env("KINGDEE_BOS_ACCOUNT_NUMBER")
accountIdField = env("KINGDEE_BOS_ACCOUNT_ID_VALUE")
If accountIdField = "" Then accountIdField = "DemoAccountId"
userField = env("KINGDEE_BOS_USER_VALUE")
If userField = "" Then userField = "DemoUser"

If registryRoot = "" Or loginModeKey = "" Or accountNumber = "" Then
    WScript.Echo "ERROR: missing required KINGDEE_BOS_* environment settings"
    WScript.Quit 2
End If

Dim accountId
accountId = CInt(shell.RegRead(registryRoot & accountIdField))
userName = shell.RegRead(registryRoot & userField)
loginMode = shell.RegRead(loginModeKey)

On Error Resume Next
Set login = CreateObject("KDLogin.NoUILogin")
If Err.Number <> 0 Then
    WScript.Echo "ERROR: cannot create KDLogin.NoUILogin; code=" & CStr(Err.Number)
    WScript.Quit 3
End If

Err.Clear
result = login.LoginUser(loginMode, accountNumber, "", userName, password)
If Err.Number <> 0 Then
    WScript.Echo "ERROR: login call failed; code=" & CStr(Err.Number)
    WScript.Quit 4
End If

loginStatus = login.LogStatus
WScript.Echo "RESULT_LENGTH=" & CStr(Len(CStr(result)))
WScript.Echo "LOG_STATUS=" & CStr(loginStatus)
WScript.Echo "ACCOUNT_ID=[redacted]"
If CInt(loginStatus) <= 0 Then
    WScript.Echo "LOGIN_ERROR=vendor_error"
End If

login.UnRegister
Set login = Nothing

If CInt(loginStatus) <= 0 Then
    WScript.Quit 5
End If

WScript.Quit 0
