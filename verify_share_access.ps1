[CmdletBinding()]
param(
    [switch]$SkipPublic,
    [switch]$AsJson
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$ShareHost = if ($env:MATERIAL_SHARE_HOST) { $env:MATERIAL_SHARE_HOST } else { "materials.demo.invalid" }
$InternalUrl = "http://${ShareHost}:8766/material-share"
$LocalUrl = "http://127.0.0.1:8766/material-share"
$ShareUrlFile = Join-Path $Root "data\current_public_share_url.txt"

function Test-SharePage {
    param([string]$Url)

    $timer = [System.Diagnostics.Stopwatch]::StartNew()
    try {
        $request = [System.Net.HttpWebRequest]::Create($Url)
        $request.Proxy = $null
        $request.Timeout = 10000
        $request.ReadWriteTimeout = 10000
        $request.KeepAlive = $false
        $response = $request.GetResponse()
        try {
            $reader = New-Object System.IO.StreamReader($response.GetResponseStream(), [System.Text.Encoding]::UTF8)
            try { $content = $reader.ReadToEnd() } finally { $reader.Dispose() }
            $statusCode = [int]$response.StatusCode
        } finally { $response.Close() }
        $timer.Stop()
        $title = [regex]::Match(
            $content,
            "<title>(.*?)</title>",
            [System.Text.RegularExpressions.RegexOptions]::IgnoreCase
        ).Groups[1].Value
        $isApplication = $statusCode -eq 200 -and -not [string]::IsNullOrWhiteSpace($title)
        $isNgrokNotice = $statusCode -eq 200 -and $content -match "ERR_NGROK_6024"
        return [ordered]@{
            ok = ($isApplication -or $isNgrokNotice)
            status = $statusCode
            title = $title
            mode = if ($isApplication) { "application" } elseif ($isNgrokNotice) { "ngrok_notice" } else { "unexpected" }
            notice_required = $isNgrokNotice
            elapsed_ms = [int]$timer.ElapsedMilliseconds
            error = ""
        }
    }
    catch {
        $timer.Stop()
        return [ordered]@{
            ok = $false
            status = 0
            title = ""
            mode = "unreachable"
            notice_required = $false
            elapsed_ms = [int]$timer.ElapsedMilliseconds
            error = $_.Exception.Message
        }
    }
}

function Get-PublicShareUrl {
    if (-not (Test-Path -LiteralPath $ShareUrlFile)) {
        return ""
    }

    $content = Get-Content -LiteralPath $ShareUrlFile -Raw -ErrorAction SilentlyContinue
    $match = [regex]::Match(
        $content,
        "https://[a-z0-9.-]+\.[a-z]{2,}"
    )
    if (-not $match.Success) {
        return ""
    }

    return $match.Value.TrimEnd('/') + "/material-share"
}

$listeners = @(Get-NetTCPConnection -LocalPort 8766 -State Listen -ErrorAction SilentlyContinue)
$listener = $listeners |
    Where-Object { $_.LocalAddress -in @("0.0.0.0", "::") } |
    Select-Object -First 1
$listenerOk = $null -ne $listener

$checks = [ordered]@{
    listener = [ordered]@{
        ok = $listenerOk
        address = if ($listener) { [string]$listener.LocalAddress } else { "" }
        port = 8766
        all_addresses = @($listeners | ForEach-Object { [string]$_.LocalAddress } | Sort-Object -Unique)
    }
    local = Test-SharePage -Url $LocalUrl
    internal = Test-SharePage -Url $InternalUrl
}

# A successful request to 127.0.0.1 does not verify the other addresses a browser
# can receive for the configured share host. Test each address with a new connection and no proxy.
$addressChecks = @()
$resolutionError = ''
try {
    foreach ($address in [System.Net.Dns]::GetHostAddresses($ShareHost)) {
        $hostText = $address.ToString()
        if ($address.AddressFamily -eq [System.Net.Sockets.AddressFamily]::InterNetworkV6) {
            $hostText = '[' + $hostText + ']'
        }
        $addressUrl = "http://${hostText}:8766/material-share"
        $addressChecks += [ordered]@{ address = $address.ToString(); url = $addressUrl; check = Test-SharePage -Url $addressUrl }
    }
} catch { $resolutionError = $_.Exception.Message }
$checks.resolved_addresses = [ordered]@{
    ok = ($addressChecks.Count -gt 0 -and @($addressChecks | Where-Object { -not $_.check.ok }).Count -eq 0)
    addresses = $addressChecks
    error = $resolutionError
}

$PublicUrl = ""
if (-not $SkipPublic) {
    $PublicUrl = Get-PublicShareUrl
    if ($PublicUrl) {
        $checks.public = Test-SharePage -Url $PublicUrl
    }
    else {
        $checks.public = [ordered]@{
            ok = $false
            status = 0
            title = ""
            mode = "missing"
            notice_required = $false
            elapsed_ms = 0
            error = "No active public share URL was found."
        }
    }
}

$success = $checks.listener.ok -and $checks.local.ok -and $checks.internal.ok -and $checks.resolved_addresses.ok
if (-not $SkipPublic) {
    $success = $success -and $checks.public.ok
}

$result = [ordered]@{
    success = $success
    checked_at = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    internal_url = $InternalUrl
    public_url = $PublicUrl
    checks = $checks
}

if ($AsJson) {
    $result | ConvertTo-Json -Depth 6 -Compress
}
else {
    Write-Host "Share access verification"
    Write-Host ("[{0}] listener 0.0.0.0:8766" -f $(if ($checks.listener.ok) { "PASS" } else { "FAIL" }))
    Write-Host ("[{0}] internal {1} ({2} ms)" -f $(if ($checks.internal.ok) { "PASS" } else { "FAIL" }), $InternalUrl, $checks.internal.elapsed_ms)
    foreach ($item in $addressChecks) {
        Write-Host ("[{0}] resolved address {1} ({2} ms)" -f $(if ($item.check.ok) { "PASS" } else { "FAIL" }), $item.address, $item.check.elapsed_ms)
    }
    if (-not $SkipPublic) {
        Write-Host ("[{0}] external {1} ({2} ms)" -f $(if ($checks.public.ok) { "PASS" } else { "FAIL" }), $PublicUrl, $checks.public.elapsed_ms)
        if ($checks.public.notice_required) {
            Write-Host "[INFO] The ngrok first-visit notice is active; no bypass is configured."
        }
    }
}

if ($success) {
    exit 0
}
exit 1
