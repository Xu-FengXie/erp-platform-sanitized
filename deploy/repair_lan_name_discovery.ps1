[CmdletBinding()]
param([Parameter(Mandatory = $true)][string]$ResultDirectory)

$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Administrator rights are required to add the local-subnet name-discovery firewall rule.'
}
New-Item -ItemType Directory -Force -Path $ResultDirectory | Out-Null
$ruleName = 'MaterialCodeSystem-LAN-LLMNR-In'
$result = [ordered]@{ rule_name = $ruleName; created = $false; success = $false; error = ''; changed_at = (Get-Date).ToString('o') }
try {
    $existing = Get-NetFirewallRule -Name $ruleName -ErrorAction SilentlyContinue
    if ($existing) {
        throw 'A rule with this name already exists; it was left unchanged. Inspect it before proceeding.'
    }
    Get-NetConnectionProfile | Export-Clixml -LiteralPath (Join-Path $ResultDirectory 'profiles-before.xml')
    Get-NetFirewallRule -Name '*LLMNR*' | Export-Clixml -LiteralPath (Join-Path $ResultDirectory 'rules-before.xml')
    New-NetFirewallRule -Name $ruleName -DisplayName 'Material platform LAN name discovery' `
        -Description 'Allow the existing Windows DNS Client LLMNR responder only from the local subnet on public networks.' `
        -Direction Inbound -Action Allow -Enabled True -Profile Public -Protocol UDP -LocalPort 5355 `
        -RemoteAddress LocalSubnet -Program "$env:SystemRoot\System32\svchost.exe" -Service Dnscache `
        -EdgeTraversalPolicy Block | Out-Null
    $result.created = $true
    $rule = Get-NetFirewallRule -Name $ruleName -PolicyStore ActiveStore
    $address = $rule | Get-NetFirewallAddressFilter
    $port = $rule | Get-NetFirewallPortFilter
    $service = $rule | Get-NetFirewallServiceFilter
    $result.success = ($rule.Enabled -eq 'True' -and $rule.Action -eq 'Allow' -and
        $address.RemoteAddress -contains 'LocalSubnet' -and $port.LocalPort -eq '5355' -and $service.Service -eq 'Dnscache')
    $result.effective_rule = [ordered]@{ enabled = [string]$rule.Enabled; profile = [string]$rule.Profile;
        remote = @($address.RemoteAddress); local_port = [string]$port.LocalPort; service = [string]$service.Service }
} catch {
    $result.error = $_.Exception.Message
} finally {
    $result | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $ResultDirectory 'firewall-result.json') -Encoding UTF8
}
if (-not $result.success) { throw ($result.error + ' See firewall-result.json for rollback state.') }
