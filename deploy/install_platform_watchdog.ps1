$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$PythonwPath = Join-Path $Root ".venv\Scripts\pythonw.exe"
$UserId = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$BackupDirectory = Join-Path $Root ("deploy\backups\runtime-tasks-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
New-Item -ItemType Directory -Path $BackupDirectory -Force | Out-Null
foreach ($file in @($PythonwPath, (Join-Path $Root "platform_service.py"), (Join-Path $Root "platform_watchdog.py"))) {
    if (-not (Test-Path -LiteralPath $file)) { throw "Required runtime missing: $file" }
}

function Register-PlatformTask {
    param([string]$Name, [string]$Arguments, [bool]$Periodic)
    $existing = Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue
    if ($existing) {
        Export-ScheduledTask -TaskName $Name | Out-File -LiteralPath (Join-Path $BackupDirectory "$Name.xml") -Encoding utf8
    }
    $action = New-ScheduledTaskAction -Execute $PythonwPath -Argument $Arguments -WorkingDirectory $Root
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $UserId
    $limit = if ($Periodic) { New-TimeSpan -Minutes 3 } else { New-TimeSpan -Seconds 0 }
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit $limit -MultipleInstances IgnoreNew -StartWhenAvailable `
        -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
    $settings.IdleSettings.StopOnIdleEnd = $false
    $principal = New-ScheduledTaskPrincipal -UserId $UserId -LogonType Interactive -RunLevel Limited
    $task = New-ScheduledTask -Action $action -Trigger $trigger -Settings $settings -Principal $principal `
        -Description "Independent material platform runtime; no Codex process required."
    # Register in place: a registration error must not delete the old definition.
    Register-ScheduledTask -TaskName $Name -InputObject $task -Force | Out-Null
    if ($Periodic) {
        $xml = [xml](Export-ScheduledTask -TaskName $Name)
        $ns = "http://schemas.microsoft.com/windows/2004/02/mit/task"
        $time = $xml.CreateElement("TimeTrigger", $ns)
        $repetition = $xml.CreateElement("Repetition", $ns)
        $interval = $xml.CreateElement("Interval", $ns)
        $interval.InnerText = "PT1M"
        $repetition.AppendChild($interval) | Out-Null
        $time.AppendChild($repetition) | Out-Null
        $boundary = $xml.CreateElement("StartBoundary", $ns)
        $boundary.InnerText = (Get-Date).AddMinutes(1).ToString("yyyy-MM-ddTHH:mm:ss")
        $time.AppendChild($boundary) | Out-Null
        $xml.Task.Triggers.AppendChild($time) | Out-Null
        Register-ScheduledTask -TaskName $Name -Xml $xml.OuterXml -Force | Out-Null
    }
    Write-Output "Registered: $Name"
}

Register-PlatformTask -Name "DemoErpMain" -Arguments ('"{0}" --port 8765' -f (Join-Path $Root "platform_service.py")) -Periodic $false
Register-PlatformTask -Name "DemoErpShare" -Arguments ('"{0}" --port 8766' -f (Join-Path $Root "platform_service.py")) -Periodic $false
Register-PlatformTask -Name "DemoErpWatchdog" -Arguments ('"{0}"' -f (Join-Path $Root "platform_watchdog.py")) -Periodic $true
Write-Output "Task backup: $BackupDirectory"
Start-ScheduledTask -TaskName "DemoErpWatchdog"
