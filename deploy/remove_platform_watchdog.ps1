$ErrorActionPreference = "Stop"

$TaskName = "DemoErpWatchdog"
Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
Write-Output "Removed scheduled task: $TaskName"
