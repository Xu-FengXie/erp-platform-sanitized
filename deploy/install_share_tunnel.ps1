$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $PSCommandPath)
$TaskName = "DemoErpShareTunnel"
$UserId = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$Pythonw = Join-Path $Root ".venv\Scripts\pythonw.exe"
$ServiceScript = Join-Path $Root "share_tunnel_service.py"
if (-not (Test-Path -LiteralPath $Pythonw) -or -not (Test-Path -LiteralPath $ServiceScript)) {
    throw "Public-share runtime is missing."
}
$backupDir = Join-Path $Root ("deploy\backups\share-tunnel-task-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
New-Item -ItemType Directory -Path $backupDir -Force | Out-Null
if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Export-ScheduledTask -TaskName $TaskName | Out-File -LiteralPath (Join-Path $backupDir "$TaskName.xml") -Encoding utf8
}
$action = New-ScheduledTaskAction -Execute $Pythonw -Argument ('"{0}"' -f $ServiceScript) -WorkingDirectory $Root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $UserId
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -StartWhenAvailable `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
$settings.IdleSettings.StopOnIdleEnd = $false
$principal = New-ScheduledTaskPrincipal -UserId $UserId -LogonType Interactive -RunLevel Limited
$task = New-ScheduledTask -Action $action -Trigger $trigger -Settings $settings -Principal $principal `
    -Description "Keeps the existing public share tunnel running; reconnects independently of Codex."
Register-ScheduledTask -TaskName $TaskName -InputObject $task -Force | Out-Null
$xml = [xml](Export-ScheduledTask -TaskName $TaskName)
$namespace = "http://schemas.microsoft.com/windows/2004/02/mit/task"
$time = $xml.CreateElement("TimeTrigger", $namespace)
$repeat = $xml.CreateElement("Repetition", $namespace)
$interval = $xml.CreateElement("Interval", $namespace)
$interval.InnerText = "PT2M"
$repeat.AppendChild($interval) | Out-Null
$time.AppendChild($repeat) | Out-Null
$boundary = $xml.CreateElement("StartBoundary", $namespace)
$boundary.InnerText = (Get-Date).AddMinutes(2).ToString("yyyy-MM-ddTHH:mm:ss")
$time.AppendChild($boundary) | Out-Null
$xml.Task.Triggers.AppendChild($time) | Out-Null
Register-ScheduledTask -TaskName $TaskName -Xml $xml.OuterXml -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName
Write-Output "Registered persistent public-share task. Backup: $backupDir"
