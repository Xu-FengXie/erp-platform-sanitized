$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSCommandPath
& (Join-Path $Root "deploy\install_share_tunnel.ps1")
& (Join-Path $Root "start_direct_share.ps1")
