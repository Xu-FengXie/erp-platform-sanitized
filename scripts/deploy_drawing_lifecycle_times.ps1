$ErrorActionPreference='Stop'
$projectRoot=Split-Path -Parent $PSScriptRoot
$backupRoot=Join-Path $projectRoot 'data/backups/drawing-lifecycle-times-backup'
$pythonExe=Join-Path $projectRoot '.venv/Scripts/python.exe'
$records=foreach($port in @(8765,8766)) {
    $listener=Get-NetTCPConnection -LocalPort $port -State Listen
    $serviceProcess=Get-CimInstance Win32_Process -Filter "ProcessId=$($listener.OwningProcess)"
    if($serviceProcess.CommandLine -notmatch '-m uvicorn app\.main:app' -or $serviceProcess.CommandLine -notmatch "--port $port") {
        throw "Unexpected service on $port; no services stopped."
    }
    [pscustomobject]@{Port=$port;PID=$serviceProcess.ProcessId;Address=$listener.LocalAddress;CommandLine=$serviceProcess.CommandLine}
}
if(Test-Path (Join-Path $backupRoot 'services-before.json')) {throw 'Deployment already recorded; inspect state first.'}
$records | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $backupRoot 'services-before.json') -Encoding utf8
Push-Location $projectRoot
try {
    & $pythonExe -c "import sqlite3; source=sqlite3.connect('data/materials.db'); target=sqlite3.connect('data/backups/drawing-lifecycle-times-backup/materials-before.db'); source.backup(target); target.close(); source.close()"
    if($LASTEXITCODE -ne 0) {throw 'Database snapshot failed; nothing stopped.'}
    foreach($record in $records) {Stop-Process -Id $record.PID -ErrorAction Stop}
    & $pythonExe -c "from app.database import init_db; init_db()"
    if($LASTEXITCODE -ne 0) {throw 'Schema migration failed; inspect database snapshot before recovery.'}
    foreach($record in $records) {
        $readonlyMode=if($record.Port -eq 8766){'1'}else{'0'}
        Start-Process -FilePath $pythonExe -WorkingDirectory $projectRoot -WindowStyle Hidden `
            -ArgumentList @('-m','uvicorn','app.main:app','--host',$record.Address,'--port',"$($record.Port)") `
            -Environment @{MATERIAL_SHARE_READONLY=$readonlyMode} `
            -RedirectStandardOutput (Join-Path $projectRoot "logs/drawing-times-$($record.Port).stdout.log") `
            -RedirectStandardError (Join-Path $projectRoot "logs/drawing-times-$($record.Port).stderr.log") | Out-Null
    }
} finally {Pop-Location}
Write-Output 'Services restarted with original addresses and read-only settings. HTTP verification required.'
