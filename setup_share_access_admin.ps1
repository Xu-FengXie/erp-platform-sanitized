$ErrorActionPreference = "Stop"

function Test-IsAdministrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

if (-not (Test-IsAdministrator)) {
    Start-Process -FilePath "powershell.exe" `
        -Verb RunAs `
        -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$PSCommandPath`"")
    exit
}

$ruleName = "Material Code Share Platform 8766"

try {
    $existing = @(Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue)
    if ($existing.Count -gt 0) {
        $existing | Select-Object -First 1 | Set-NetFirewallRule -Enabled True -Action Allow -Profile Any
        if ($existing.Count -gt 1) {
            $existing | Select-Object -Skip 1 | Remove-NetFirewallRule
        }
    } else {
        New-NetFirewallRule `
            -DisplayName $ruleName `
            -Direction Inbound `
            -Action Allow `
            -Protocol TCP `
            -LocalPort 8766 `
            -Profile Any | Out-Null
    }

    Write-Host ""
    Write-Host "已完成：已放行物料编码分享平台端口 8766。" -ForegroundColor Green
    Write-Host "请保持 start_material_share.bat 启动窗口运行。"
    Write-Host "同事访问地址：http://192.0.2.10:8766/"
} catch {
    Write-Host ""
    Write-Host "设置失败：" -ForegroundColor Red
    Write-Host $_.Exception.Message
    Write-Host ""
    Write-Host "可以让 IT 手动放行本机 TCP 入站端口 8766。"
}

Write-Host ""
Read-Host "按 Enter 关闭窗口"
