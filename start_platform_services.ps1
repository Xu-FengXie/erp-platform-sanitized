param(
    [ValidateRange(10, 120)]
    [int]$StartupTimeoutSeconds = 120,
    [string[]]$Ports = @("8765", "8766")
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$LogDirectory = Join-Path $Root "logs"
New-Item -ItemType Directory -Path $LogDirectory -Force | Out-Null
$IsSystemAccount = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value -eq "S-1-5-18"
$SelectedPorts = @($Ports | ForEach-Object {
    foreach ($value in $_.Split(',')) {
        if ($value -notmatch '^(8765|8766)$') { throw "Unsupported platform port: $value" }
        [int]$value
    }
} | Select-Object -Unique)
if ($SelectedPorts.Count -eq 0) { throw "At least one platform port is required." }
if ($IsSystemAccount) {
    $SelectedPorts = @($SelectedPorts | Where-Object { $_ -ne 8765 })
    if ($SelectedPorts.Count -eq 0) { throw "SYSTEM recovery of main port 8765 is forbidden." }
}

function Write-StartupLog {
    param([string]$Message)
    Add-Content -LiteralPath (Join-Path $LogDirectory "platform-startup.log") `
        -Value ("{0} {1}" -f (Get-Date -Format "yyyy-MM-ddTHH:mm:sszzz"), $Message) -Encoding utf8
}

function Test-Endpoint {
    param([string]$Url)
    $request = [System.Net.HttpWebRequest]::Create($Url)
    $request.Proxy = $null
    $request.AllowAutoRedirect = $false
    $request.Timeout = 3000
    $request.ReadWriteTimeout = 3000
    try {
        $response = $request.GetResponse()
        try {
            if ([int]$response.StatusCode -ne 200) { return $false }
            $reader = [IO.StreamReader]::new($response.GetResponseStream())
            try { $payload = $reader.ReadToEnd() | ConvertFrom-Json } finally { $reader.Dispose() }
            return ($payload.status -eq 'ok' -and $null -ne $payload.uptime_seconds -and
                $payload.uptime_seconds -is [ValueType] -and $payload.uptime_seconds -isnot [bool] -and
                [double]$payload.uptime_seconds -ge 0 -and
                -not [double]::IsInfinity([double]$payload.uptime_seconds) -and
                -not [double]::IsNaN([double]$payload.uptime_seconds))
        } finally { $response.Close() }
    } catch { return $false }
}

function Test-OwnedPlatformProcess {
    param($ProcessInfo, [int]$Port)
    if (-not $ProcessInfo -or -not $ProcessInfo.CommandLine -or -not $ProcessInfo.CreationDate) { return $false }
    if (-not ('MaterialPlatformRecoveryCommandLine' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class MaterialPlatformRecoveryCommandLine {
    [DllImport("shell32.dll", SetLastError = true)]
    private static extern IntPtr CommandLineToArgvW([MarshalAs(UnmanagedType.LPWStr)] string command, out int count);
    [DllImport("kernel32.dll")]
    private static extern IntPtr LocalFree(IntPtr memory);
    public static string[] Split(string command) {
        int count;
        IntPtr memory = CommandLineToArgvW(command, out count);
        if (memory == IntPtr.Zero) throw new System.ComponentModel.Win32Exception();
        try {
            string[] result = new string[count];
            for (int i = 0; i < count; i++)
                result[i] = Marshal.PtrToStringUni(Marshal.ReadIntPtr(memory, i * IntPtr.Size));
            return result;
        } finally { LocalFree(memory); }
    }
}
'@
    }
    try {
        $arguments = [MaterialPlatformRecoveryCommandLine]::Split($ProcessInfo.CommandLine)
        $entry = Join-Path $Root 'platform_service.py'
        if ($arguments.Count -lt 3 -or
            [IO.Path]::GetFileName($arguments[0]) -notin @('python.exe', 'pythonw.exe') -or
            -not [IO.Path]::IsPathRooted($arguments[1]) -or
            [IO.Path]::GetFullPath($arguments[1]) -ine [IO.Path]::GetFullPath($entry)) { return $false }
        $portValues = @()
        for ($index = 2; $index -lt $arguments.Count; $index++) {
            if ($arguments[$index] -ceq '--port') {
                if (++$index -ge $arguments.Count) { return $false }
                $portValues += $arguments[$index]
            } elseif ($arguments[$index].StartsWith('--port=')) {
                $portValues += $arguments[$index].Substring(7)
            }
        }
        return ($portValues.Count -eq 1 -and $portValues[0] -ceq [string]$Port)
    } catch { return $false }
}

function Get-OwnedPlatformListeners {
    param([int]$Port)
    if ($Port -notin $SelectedPorts -or ($IsSystemAccount -and $Port -eq 8765)) {
        throw "Listener access is forbidden for port $Port."
    }
    $connections = @(Get-NetTCPConnection -State Listen -ErrorAction Stop)
    $owners = @($connections | Where-Object { $_.LocalPort -eq $Port } |
        Select-Object -ExpandProperty OwningProcess -Unique)
    foreach ($ownerId in $owners) {
        if (@($connections | Where-Object { $_.OwningProcess -eq $ownerId -and $_.LocalPort -ne $Port }).Count) {
            throw "Listener PID $ownerId also serves another port; refusing to stop it."
        }
        $processInfo = Get-CimInstance Win32_Process -Filter "ProcessId=$ownerId" -ErrorAction Stop
        if (-not $processInfo) {
            $remaining = @(Get-NetTCPConnection -State Listen -ErrorAction Stop |
                Where-Object { $_.LocalPort -eq $Port -and $_.OwningProcess -eq $ownerId })
            if (-not $remaining.Count) { continue }
        }
        if (-not (Test-OwnedPlatformProcess $processInfo $Port)) {
            throw "Port $Port belongs to an unexpected or unverifiable process PID $ownerId; refusing recovery."
        }
        $processInfo
    }
}

function Stop-OwnedPlatformListeners {
    param([int]$Port, [object[]]$OriginalListeners)
    $remaining = @(Get-OwnedPlatformListeners $Port)
    foreach ($listener in $remaining) {
        $original = @($OriginalListeners | Where-Object {
            $_.ProcessId -eq $listener.ProcessId -and $_.CreationDate -eq $listener.CreationDate -and
            $_.CommandLine -ceq $listener.CommandLine
        })
        if ($original.Count -ne 1) { throw "Listener identity changed on port $Port; refusing to terminate a replacement process." }
    }
    foreach ($listener in $remaining) {
        $current = Get-CimInstance Win32_Process -Filter "ProcessId=$($listener.ProcessId)" -ErrorAction Stop
        if (-not $current) { continue }
        if ($current.CreationDate -ne $listener.CreationDate -or
            $current.CommandLine -cne $listener.CommandLine -or -not (Test-OwnedPlatformProcess $current $Port)) {
            throw "Listener identity changed on port $Port; refusing to terminate PID $($listener.ProcessId)."
        }
        Stop-Process -Id $listener.ProcessId -Force -ErrorAction Stop
        Write-StartupLog "Stopped residual listener PID $($listener.ProcessId) on port $Port."
    }
}

function Wait-PlatformStopped {
    param($Service, [object[]]$OriginalListeners, [datetime]$Deadline)
    # Task stop is asynchronous. Allow ten seconds for natural exit, then
    # clear only unchanged owned listeners and confirm release before starting.
    for ($attempt = 0; $attempt -le 15; $attempt++) {
        $task = Get-ScheduledTask -TaskName $Service.Task -ErrorAction Stop
        $listeners = @(Get-OwnedPlatformListeners $Service.Port)
        if ($task.State -in @('Ready', 'Disabled') -and -not $listeners.Count) { return }
        if ($attempt -eq 10 -and $listeners.Count) {
            Stop-OwnedPlatformListeners $Service.Port $OriginalListeners
        }
        if ($attempt -eq 15 -or (Get-Date) -ge $Deadline) {
            throw "Task $($Service.Task) or port $($Service.Port) did not stop; no new instance was started."
        }
        Start-Sleep -Seconds 1
    }
}

function Test-FreshPlatformListener {
    param($Service)
    $listeners = @(Get-OwnedPlatformListeners $Service.Port)
    if (-not $listeners.Count) { return $false }
    foreach ($listener in $listeners) {
        if (@($Service.PreviousListeners | Where-Object {
            $_.ProcessId -eq $listener.ProcessId -and $_.CreationDate -eq $listener.CreationDate
        }).Count) { return $false }
    }
    Write-StartupLog "Fresh listener verified for port $($Service.Port): PID $($listeners.ProcessId -join ',')."
    return $true
}

$services = @(
    @{ Port = 8765; Task = "DemoErpMain"; Url = "http://127.0.0.1:8765/health/live" },
    @{ Port = 8766; Task = "DemoErpShare"; Url = "http://127.0.0.1:8766/health/live" }
) | Where-Object { $_.Port -in $SelectedPorts }
$mutex = [System.Threading.Mutex]::new($false, "Local\MaterialCodeSystemStartup")
$ownsMutex = $false
try {
    try { $ownsMutex = $mutex.WaitOne(0) }
    catch [System.Threading.AbandonedMutexException] { $ownsMutex = $true }
    if (-not $ownsMutex) {
        Write-Output "Platform recovery is already in progress."
        return
    }
    $pending = @()
    $errors = @()
    $deadline = (Get-Date).AddSeconds($StartupTimeoutSeconds)
    # Request only the selected Windows-owned tasks before waiting.
    foreach ($service in $services) {
        try {
            if (Test-Endpoint $service.Url) { continue }
            $task = Get-ScheduledTask -TaskName $service.Task -ErrorAction Stop
            if ($task.State -eq "Running") {
                $info = Get-ScheduledTaskInfo -TaskName $service.Task
                $taskAgeSeconds = ((Get-Date) - $info.LastRunTime).TotalSeconds
                if ($taskAgeSeconds -lt 0 -or $taskAgeSeconds -ge 120) {
                    $service.PreviousListeners = @(Get-OwnedPlatformListeners $service.Port)
                    Write-StartupLog "Restarting unresponsive task $($service.Task)."
                    Stop-ScheduledTask -TaskName $service.Task
                    Wait-PlatformStopped $service $service.PreviousListeners $deadline
                    Start-ScheduledTask -TaskName $service.Task
                }
            } else {
                $service.PreviousListeners = @(Get-OwnedPlatformListeners $service.Port)
                Wait-PlatformStopped $service $service.PreviousListeners $deadline
                Start-ScheduledTask -TaskName $service.Task
            }
            Write-StartupLog "Windows task requested: $($service.Task), port $($service.Port)."
            $pending += $service
        } catch {
            $errors += "$($service.Task): $($_.Exception.Message)"
        }
    }
    while ($pending.Count -gt 0 -and (Get-Date) -lt $deadline) {
        $waiting = @()
        foreach ($service in $pending) {
            if ((Test-Endpoint $service.Url) -and
                (-not $service.ContainsKey('PreviousListeners') -or (Test-FreshPlatformListener $service))) {
                Write-StartupLog "HTTP verified for port $($service.Port)."
            } else { $waiting += $service }
        }
        $pending = $waiting
        if ($pending.Count -gt 0) { Start-Sleep -Seconds 1 }
    }
    foreach ($service in $pending) {
        $errors += "Port $($service.Port) not live after $StartupTimeoutSeconds seconds; see logs/platform-service-$($service.Port).log"
    }
    if ($errors.Count -gt 0) { throw ($errors -join "; ") }
    Write-Output "Selected platform ports are live: $($SelectedPorts -join ',')."
} catch {
    Write-StartupLog "Recovery failed: $($_.Exception.Message)"
    throw
} finally {
    if ($ownsMutex) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
