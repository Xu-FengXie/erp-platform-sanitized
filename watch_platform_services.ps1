param(
    [ValidateRange(10, 300)]
    [int]$IntervalSeconds = 20,
    [switch]$Once,
    [string[]]$Ports = @("8765", "8766")
)

$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$LogDirectory = Join-Path $Root "logs"
$LogFile = Join-Path $LogDirectory "platform-watchdog.log"

New-Item -ItemType Directory -Path $LogDirectory -Force | Out-Null
$PythonPath = Join-Path $Root ".venv\Scripts\python.exe"
$WatchdogPath = Join-Path $Root "platform_watchdog.py"
$PortArguments = @($Ports | ForEach-Object {
    foreach ($value in $_.Split(',')) {
        if ($value -notmatch '^(8765|8766)$') { throw "Unsupported platform port: $value" }
        $value
    }
} | Select-Object -Unique)
if ($PortArguments.Count -eq 0) { throw "At least one platform port is required." }
if (-not (Test-Path -LiteralPath $PythonPath)) { throw "Python runtime not found: $PythonPath" }

function Write-WatchdogLog {
    param([string]$Message)

    $line = "{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
    Add-Content -LiteralPath $LogFile -Value $line -Encoding utf8
}

while ($true) {
    try {
        # Both entry points use the same persisted liveness state machine.
        & $PythonPath $WatchdogPath --ports @PortArguments
        if ($LASTEXITCODE -ne 0) { throw "Python watchdog exited with code $LASTEXITCODE" }
    } catch {
        Write-WatchdogLog ("Watchdog error: {0}" -f $_.Exception.Message)
    }

    if ($Once) {
        break
    }
    Start-Sleep -Seconds $IntervalSeconds
}
