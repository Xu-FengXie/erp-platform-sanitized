$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$NgrokPackageRoot = Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Packages"
$Ngrok = Get-ChildItem -LiteralPath $NgrokPackageRoot -Directory -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -like "Ngrok.Ngrok_*" } |
    ForEach-Object {
        Get-ChildItem -LiteralPath $_.FullName -Filter "ngrok.exe" -File -ErrorAction SilentlyContinue
    } |
    Select-Object -ExpandProperty FullName -First 1
$LogFile = Join-Path $Root "data\ngrok_direct_share.log"
$ErrFile = Join-Path $Root "data\ngrok_direct_share.err.log"
$StartupLogFile = Join-Path $Root "data\direct_share_startup.log"
$StateFile = Join-Path $Root "data\current_public_share_url.txt"
$AllUrlsFile = Join-Path $Root "data\current_share_urls.txt"
$ShareHost = if ($env:MATERIAL_SHARE_HOST) { $env:MATERIAL_SHARE_HOST } else { "materials.demo.invalid" }
$InternalNameUrl = "http://${ShareHost}:8766/material-share"
$lanIPv4 = Get-NetIPConfiguration -ErrorAction SilentlyContinue |
    Where-Object { $_.IPv4DefaultGateway -and $_.NetAdapter.Status -eq 'Up' } |
    ForEach-Object { $_.IPv4Address } |
    Where-Object { $_.IPAddress -notlike '169.254.*' -and $_.IPAddress -ne '127.0.0.1' } |
    Select-Object -ExpandProperty IPAddress -First 1
$InternalUrl = if ($lanIPv4) { "http://${lanIPv4}:8766/material-share" } else { $InternalNameUrl }

function Write-StartupEvent {
    param([string]$Message)

    ("{0} {1}" -f (Get-Date).ToString("yyyy-MM-dd HH:mm:ss"), $Message) |
        Out-File -LiteralPath $StartupLogFile -Encoding utf8 -Append
}

function Test-PortListening {
    param([int]$Port)

    return $null -ne (
        Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
            Select-Object -First 1
    )
}

function Get-NgrokPublicUrl {
    try {
        $response = Invoke-RestMethod -Uri "http://127.0.0.1:4040/api/tunnels" -TimeoutSec 3
        return [string](
            $response.tunnels |
                Where-Object { $_.proto -eq "https" -and $_.config.addr -match "8766" } |
                Select-Object -ExpandProperty public_url -First 1
        )
    }
    catch {
        return ""
    }
}

function Test-PublicEndpoint {
    param([string]$BaseUrl)

    try {
        $response = Invoke-WebRequest `
            -Uri ($BaseUrl.TrimEnd('/') + "/material-share") `
            -UseBasicParsing `
            -TimeoutSec 20
        return [int]$response.StatusCode -eq 200
    }
    catch {
        return $false
    }
}

function Save-ShareUrls {
    param([string]$PublicBaseUrl)

    $publicUrl = $PublicBaseUrl.TrimEnd('/') + "/material-share"
    $content = @(
        "Material requisition share addresses",
        "",
        "Internal (company LAN): $InternalUrl",
        "Internal hostname (requires LAN name resolution): $InternalNameUrl",
        "External (Internet): $publicUrl",
        "",
        "Recommended on company LAN: use the numeric IP URL above to avoid single-label host-name lookup delays.",
        "Use the external URL from other networks or when the internal host name cannot be resolved.",
        "The external ngrok URL is fixed. On the first browser visit, click Visit Site on the official ngrok notice page.",
        "No warning-page bypass, Worker, Pages proxy, or other relay is configured."
    ) -join [Environment]::NewLine

    $desktop = [Environment]::GetFolderPath("Desktop")
    $legacyName = ((0x7269, 0x6599, 0x7F16, 0x7801, 0x5206, 0x4EAB, 0x5730, 0x5740 | ForEach-Object { [char]$_ }) -join "") + ".txt"
    $requisitionName = ((0x7269, 0x6599, 0x8BF7, 0x8D2D, 0x5206, 0x4EAB, 0x5730, 0x5740 | ForEach-Object { [char]$_ }) -join "") + ".txt"
    $targets = @(
        $StateFile,
        $AllUrlsFile,
        (Join-Path $desktop $legacyName),
        (Join-Path $desktop $requisitionName)
    )
    $legacyFolders = @(
        (Join-Path $desktop ((0x6587, 0x4EF6 | ForEach-Object { [char]$_ }) -join "")),
        (Join-Path $desktop ((0x7269, 0x6599, 0x7F16, 0x7801, 0x7BA1, 0x7406 | ForEach-Object { [char]$_ }) -join ""))
    )
    foreach ($folder in $legacyFolders) {
        if (Test-Path -LiteralPath $folder) {
            $targets += Join-Path $folder $legacyName
        }
    }
    foreach ($target in ($targets | Select-Object -Unique)) {
        $content | Out-File -LiteralPath $target -Encoding utf8
    }
}

if (-not $Ngrok -or -not (Test-Path -LiteralPath $Ngrok)) {
    throw "ngrok.exe was not found under $NgrokPackageRoot"
}

Write-StartupEvent -Message "startup requested"

if (-not (Test-PortListening -Port 8766)) {
    & (Join-Path $Root "start_platform_services.ps1")
    for ($attempt = 0; $attempt -lt 20 -and -not (Test-PortListening -Port 8766); $attempt++) {
        Start-Sleep -Seconds 1
    }
}
if (-not (Test-PortListening -Port 8766)) {
    throw "The read-only share service did not start on port 8766."
}

$PublicUrl = Get-NgrokPublicUrl
if ($PublicUrl -and (Test-PublicEndpoint -BaseUrl $PublicUrl)) {
    Save-ShareUrls -PublicBaseUrl $PublicUrl
    Write-StartupEvent -Message ("existing ngrok tunnel verified and saved: " + $PublicUrl)
    exit 0
}

$TaskName = "DemoErpShareTunnel"
$task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if (-not $task -or $task.Actions.Execute -notlike "*pythonw.exe") {
    & (Join-Path $Root "deploy\install_share_tunnel.ps1")
} elseif ($task.State -ne "Running") {
    Start-ScheduledTask -TaskName $TaskName
}
Write-StartupEvent -Message "Windows persistent public-share task requested."
$deadline = (Get-Date).AddSeconds(90)
while ((Get-Date) -lt $deadline) {
    $PublicUrl = Get-NgrokPublicUrl
    if ($PublicUrl -and (Test-PublicEndpoint -BaseUrl $PublicUrl)) {
        Save-ShareUrls -PublicBaseUrl $PublicUrl
        Write-StartupEvent -Message ("Windows-managed tunnel verified and saved: " + $PublicUrl)
        exit 0
    }
    Start-Sleep -Seconds 2
}
Write-StartupEvent -Message "Public URL not ready yet; Windows task remains running and reconnecting."
throw "Public share is not ready. The Windows task continues reconnecting; see logs/share-tunnel-service.log."
