[CmdletBinding()]
param(
    [ValidateSet('Probe', 'Apply', 'Rollback')][string]$Mode = 'Probe',
    [string]$ResultDirectory = 'C:\erp-demo\outputs\share-access-backup\unattended-runtime'
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $projectRoot '.venv\Scripts\pythonw.exe'
$entry = Join-Path $projectRoot 'platform_service.py'
$watchdog = Join-Path $projectRoot 'platform_watchdog.py'
$candidateName = 'DemoErpShareCandidate'
$shareName = 'DemoErpShare'
$oldWatchdogName = 'DemoErpWatchdog'
$shareWatchdogName = 'DemoErpShareWatchdog'
$result = [ordered]@{ mode=$Mode; started_at=(Get-Date -Format o); success=$false; changes_applied=$false; rolled_back=$false; checks=@() }
New-Item -ItemType Directory -Path $ResultDirectory -Force | Out-Null
$resultPath = Join-Path $ResultDirectory ($Mode.ToLowerInvariant() + '-result.json')

function Save-Result {
    $result | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $resultPath -Encoding UTF8
}

function Require-Administrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    if (-not ([Security.Principal.WindowsPrincipal]$identity).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Windows administrator authorization is required to register an unattended task.'
    }
}

function Request-Local {
    param([int]$Port, [string]$Path, [switch]$PrefixOnly)
    $request = [Net.HttpWebRequest]::Create("http://127.0.0.1:${Port}${Path}")
    $request.Proxy = $null
    $request.Timeout = 8000
    $request.ReadWriteTimeout = 8000
    try { $response = $request.GetResponse() }
    catch [Net.WebException] {
        if ($_.Exception.Response) {
            $status = [int]$_.Exception.Response.StatusCode
            $_.Exception.Response.Close()
            return @{ status=$status; text='' }
        }
        throw
    }
    try {
        if ($PrefixOnly) {
            $buffer = New-Object byte[] 8
            $count = 0
            while ($count -lt 8) {
                $read = $response.GetResponseStream().Read($buffer, $count, 8 - $count)
                if ($read -eq 0) { break }
                $count += $read
            }
            $body = [Text.Encoding]::ASCII.GetString($buffer, 0, $count)
        } else {
            $reader = New-Object IO.StreamReader($response.GetResponseStream(), [Text.Encoding]::UTF8)
            try { $body = $reader.ReadToEnd() } finally { $reader.Dispose() }
        }
        return @{ status=[int]$response.StatusCode; text=$body }
    } finally { $response.Close() }
}

function Wait-Ready {
    param([int]$Port)
    $deadline = (Get-Date).AddSeconds(120)
    do {
        try {
            $probe = Request-Local $Port '/health/ready'
            if ($probe.status -eq 200 -and ($probe.text | ConvertFrom-Json).status -eq 'ready') { return }
        } catch { }
        Start-Sleep -Seconds 2
    } while ((Get-Date) -lt $deadline)
    throw "Candidate port $Port did not become ready; see platform-service-$Port.log."
}

function Register-RuntimeTask {
    param([string]$Name, [string]$Arguments, [switch]$Periodic)
    $action = New-ScheduledTaskAction -Execute $pythonw -Argument $Arguments -WorkingDirectory $projectRoot
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $trigger.Delay = 'PT20S'
    $limit = if ($Periodic) { New-TimeSpan -Minutes 3 } else { New-TimeSpan -Seconds 0 }
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit $limit -MultipleInstances IgnoreNew -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
    $principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Limited
    $task = New-ScheduledTask -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Description 'Material share unattended runtime; verified candidate and rollback records required.'
    Register-ScheduledTask -TaskName $Name -InputObject $task -Force | Out-Null
    if ($Periodic) {
        $xml = [xml](Export-ScheduledTask -TaskName $Name)
        $ns = 'http://schemas.microsoft.com/windows/2004/02/mit/task'
        $time = $xml.CreateElement('TimeTrigger', $ns)
        $repeat = $xml.CreateElement('Repetition', $ns)
        $interval = $xml.CreateElement('Interval', $ns)
        $interval.InnerText = 'PT1M'
        $repeat.AppendChild($interval) | Out-Null
        $time.AppendChild($repeat) | Out-Null
        $boundary = $xml.CreateElement('StartBoundary', $ns)
        $boundary.InnerText = (Get-Date).AddMinutes(1).ToString('yyyy-MM-ddTHH:mm:ss')
        $time.AppendChild($boundary) | Out-Null
        $xml.Task.Triggers.AppendChild($time) | Out-Null
        Register-ScheduledTask -TaskName $Name -Xml $xml.OuterXml -Force | Out-Null
    }
}

function Stop-OwnedRuntime {
    param([string]$TaskName, [int]$Port)
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($task) { Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue }
    Start-Sleep -Milliseconds 500
    $listeners = @(Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue)
    foreach ($listener in $listeners) {
        $process = Get-CimInstance Win32_Process -Filter "ProcessId=$($listener.OwningProcess)"
        if (-not $process) { continue }
        if ($process.CommandLine -notlike "*$entry*" -or $process.CommandLine -notmatch "--port\s+$Port(?:\s|$)") {
            throw "Port $Port belongs to an unexpected process; refusing to terminate it."
        }
        Stop-Process -Id $listener.OwningProcess -Force -ErrorAction Stop
    }
}

function Remove-OwnedCandidate {
    $task = Get-ScheduledTask -TaskName $candidateName -ErrorAction SilentlyContinue
    if (-not $task) { return }
    $actions = @($task.Actions)
    $expectedArguments = '"{0}" --port 18766 --share --local-only' -f $entry
    if ($actions.Count -ne 1 -or $actions[0].Execute -ine $pythonw -or
        $actions[0].Arguments -cne $expectedArguments -or
        $task.Principal.UserId -notin @('SYSTEM','S-1-5-18') -or
        $task.Description -ne 'Material share unattended runtime; verified candidate and rollback records required.') {
        throw 'Candidate task is not owned by this deployment; it was left unchanged.'
    }
    Stop-OwnedRuntime $candidateName 18766
    Unregister-ScheduledTask -TaskName $candidateName -Confirm:$false
    $result.previous_candidate_removed = $true
}

function Test-ShareRuntime {
    param([int]$Port)
    $checks = @()
    foreach ($path in @('/health/live','/health/ready','/material-share','/drawing-share','/production-share','/api/materials?page=1&page_size=1&compact=1','/api/public/production-orders?page=1&page_size=1')) {
        $response = Request-Local $Port $path
        if ($response.status -ne 200) { throw "Runtime check failed: $path HTTP $($response.status)" }
        $checks += @{ path=$path; status=$response.status }
    }
    $blocked = Request-Local $Port '/api/drawings'
    if ($blocked.status -ne 403) { throw 'Candidate did not enforce share-only permissions.' }
    $checks += @{ path='/api/drawings'; status=$blocked.status; expected_denied=$true }
    $listing = Request-Local $Port '/api/public/drawings?compact=1'
    $parsedRows = ConvertFrom-Json -InputObject $listing.text
    $rows = @($parsedRows)
    $pdf = $rows | Where-Object { $_.has_pdf } | Select-Object -First 1
    if (-not $pdf) { throw 'No effective PDF was available to validate the unattended file identity.' }
    $detail = Request-Local $Port ('/api/public/drawings/' + [Uri]::EscapeDataString($pdf.drawing_no))
    $file = ($detail.text | ConvertFrom-Json).files | Where-Object { $_.preview_url } | Select-Object -First 1
    $preview = Request-Local $Port $file.preview_url -PrefixOnly
    if ($preview.status -ne 200 -or -not $preview.text.StartsWith('%PDF-')) { throw 'Unattended PDF preview failed or file bytes were unavailable under this identity.' }
    $download = Request-Local $Port $file.download_url -PrefixOnly
    if ($download.status -ne 200 -or -not $download.text.StartsWith('%PDF-')) { throw 'Unattended PDF download failed.' }
    $checks += @{ path='effective PDF preview and download'; status=200; pdf_signature_verified=$true; drawing_count=$rows.Count }
    return $checks
}

function Restore-OriginalTasks {
    foreach ($required in @($shareName, $oldWatchdogName)) {
        if (-not (Test-Path -LiteralPath (Join-Path $ResultDirectory ($required + '.before.xml')))) {
            throw "Original task backup missing: $required. Current runtime was not stopped."
        }
    }
    Stop-OwnedRuntime $shareName 8766
    foreach ($name in @($shareName, $oldWatchdogName, $shareWatchdogName)) {
        $backup = Join-Path $ResultDirectory ($name + '.before.xml')
        if (Test-Path -LiteralPath $backup) {
            Register-ScheduledTask -TaskName $name -Xml ([IO.File]::ReadAllText($backup)) -Force | Out-Null
        } elseif ($name -eq $shareWatchdogName) {
            Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
        }
    }
    Start-ScheduledTask -TaskName $shareName
    $result.rolled_back = $true
}

try {
    Require-Administrator
    if ($Mode -eq 'Rollback') {
        Restore-OriginalTasks
        Wait-Ready 8766
        $result.success = $true
    } else {
        foreach ($name in @($shareName,$oldWatchdogName,$shareWatchdogName)) {
            $existing = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
            $backup = Join-Path $ResultDirectory ($name + '.before.xml')
            if ($existing -and -not (Test-Path -LiteralPath $backup)) {
                Export-ScheduledTask -TaskName $name | Out-File -LiteralPath $backup -Encoding UTF8
            }
        }
        Remove-OwnedCandidate
        if (Get-NetTCPConnection -State Listen -LocalPort 18766 -ErrorAction SilentlyContinue) { throw 'Candidate port 18766 is occupied.' }
        Register-RuntimeTask $candidateName ('"{0}" --port 18766 --share --local-only' -f $entry)
        try {
            Start-ScheduledTask -TaskName $candidateName
            Wait-Ready 18766
            $result.checks = @(Test-ShareRuntime 18766)
            $result.candidate_account = 'SYSTEM'
            $result.candidate_passed = $true
        } catch {
            $result.probe_error = $_.Exception.Message
            throw
        } finally {
            Stop-OwnedRuntime $candidateName 18766
            Unregister-ScheduledTask -TaskName $candidateName -Confirm:$false -ErrorAction SilentlyContinue
        }
        if ($Mode -eq 'Apply') {
            try {
                Stop-ScheduledTask -TaskName $oldWatchdogName -ErrorAction SilentlyContinue
                Disable-ScheduledTask -TaskName $oldWatchdogName | Out-Null
                if (Get-ScheduledTask -TaskName $shareWatchdogName -ErrorAction SilentlyContinue) {
                    Stop-ScheduledTask -TaskName $shareWatchdogName -ErrorAction SilentlyContinue
                    Disable-ScheduledTask -TaskName $shareWatchdogName | Out-Null
                }
                Stop-OwnedRuntime $shareName 8766
                Register-RuntimeTask $shareName ('"{0}" --port 8766 --share' -f $entry)
                Register-RuntimeTask $shareWatchdogName ('"{0}" --ports 8766' -f $watchdog) -Periodic
                $oldXml = [xml]([IO.File]::ReadAllText((Join-Path $ResultDirectory ($oldWatchdogName + '.before.xml'))))
                $oldXml.Task.Actions.Exec.Arguments = '"{0}" --ports 8765' -f $watchdog
                Register-ScheduledTask -TaskName $oldWatchdogName -Xml $oldXml.OuterXml -Force | Out-Null
                Start-ScheduledTask -TaskName $shareName
                Wait-Ready 8766
                $result.live_checks = @(Test-ShareRuntime 8766)
                Start-ScheduledTask -TaskName $shareWatchdogName
                $result.task_configuration = @()
                foreach ($name in @($shareName,$shareWatchdogName,$oldWatchdogName)) {
                    $task = Get-ScheduledTask -TaskName $name
                    Export-ScheduledTask -TaskName $name | Out-File -LiteralPath (Join-Path $ResultDirectory ($name + '.after.xml')) -Encoding UTF8
                    $result.task_configuration += @{
                        name=$name; user=$task.Principal.UserId; logon_type=[string]$task.Principal.LogonType
                        arguments=[string]$task.Actions.Arguments; state=[string]$task.State
                        triggers=@($task.Triggers | ForEach-Object { $_.CimClass.CimClassName })
                    }
                }
                $result.changes_applied = $true
            } catch {
                $result.apply_error = $_.Exception.Message
                Restore-OriginalTasks
                throw
            }
        }
        $result.success = $true
    }
} catch {
    $result.error = $_.Exception.Message
} finally {
    $result.finished_at = Get-Date -Format o
    Save-Result
}
$result | ConvertTo-Json -Depth 8
if (-not $result.success) { exit 1 }
