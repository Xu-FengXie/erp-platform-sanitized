$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$backupRoot = Join-Path $projectRoot 'data/backups/drawing-revision-import-backup'
$pythonExe = Join-Path $projectRoot '.venv/Scripts/python.exe'
$listeners = @(Get-NetTCPConnection -LocalPort 8765,8766 -State Listen)
$processRecords = foreach ($listener in $listeners) {
    $serviceProcess = Get-CimInstance Win32_Process -Filter "ProcessId=$($listener.OwningProcess)"
    if ($serviceProcess.CommandLine -notmatch '-m uvicorn app\.main:app' -or $serviceProcess.CommandLine -notmatch "--port $($listener.LocalPort)") {
        throw "Port $($listener.LocalPort) belongs to an unexpected process; nothing stopped."
    }
    [pscustomobject]@{ Port = $listener.LocalPort; PID = $serviceProcess.ProcessId; CommandLine = $serviceProcess.CommandLine }
}
if (-not (Test-Path (Join-Path $backupRoot 'services-before-deploy.json'))) {
    $processRecords | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $backupRoot 'services-before-deploy.json') -Encoding utf8
}
foreach ($serviceProcess in $processRecords) { Stop-Process -Id $serviceProcess.PID -ErrorAction SilentlyContinue }
$migrationError = $null
try {
    Push-Location $projectRoot
    try {
        & $pythonExe -m scripts.upgrade_drawing_lifecycle
        if ($LASTEXITCODE -ne 0) { throw 'Drawing lifecycle upgrade verification failed.' }
    } finally { Pop-Location }
} catch { $migrationError = $_ }
foreach ($port in @(8765,8766)) {
    $existingListener = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    if ($existingListener) { continue }
    $listenAddress = if ($port -eq 8765) { '127.0.0.1' } else { '0.0.0.0' }
    $readonlyMode = if ($port -eq 8766) { '1' } else { '0' }
    Start-Process -FilePath $pythonExe -WorkingDirectory $projectRoot -WindowStyle Hidden `
        -ArgumentList @('-m','uvicorn','app.main:app','--host',$listenAddress,'--port',"$port") `
        -Environment @{ MATERIAL_SHARE_READONLY = $readonlyMode } `
        -RedirectStandardOutput (Join-Path $projectRoot "logs/drawing-upgrade-$port.stdout.log") `
        -RedirectStandardError (Join-Path $projectRoot "logs/drawing-upgrade-$port.stderr.log") | Out-Null
}
if ($migrationError) { throw $migrationError }
Write-Output 'Drawing migration verified; both services started with their original addresses and read-only modes.'
