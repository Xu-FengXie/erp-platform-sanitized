$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Startup = [Environment]::GetFolderPath("Startup")
$PowerShell = Join-Path $PSHOME "powershell.exe"
$StartScript = Join-Path $Root "start_direct_share.ps1"
$ShortcutPath = Join-Path $Startup "material-code-share-direct.lnk"
$OldShortcuts = @(
    (Join-Path $Startup "demo-fixed-share.lnk"),
    (Join-Path $Startup "demo-alt-share.lnk")
)

foreach ($shortcut in $OldShortcuts) {
    Remove-Item -LiteralPath $shortcut -Force -ErrorAction SilentlyContinue
}

$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut($ShortcutPath)
$link.TargetPath = $PowerShell
$link.Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$StartScript`""
$link.WorkingDirectory = $Root
$link.Description = "Material requisition direct share"
$link.Save()

& $StartScript

$state = @(
    "Startup shortcut: $ShortcutPath",
    "Start script: $StartScript",
    "Updated: $((Get-Date).ToString('yyyy-MM-dd HH:mm:ss'))"
) -join [Environment]::NewLine
$state | Out-File -LiteralPath (Join-Path $Root "data\startup_share_state.txt") -Encoding utf8
