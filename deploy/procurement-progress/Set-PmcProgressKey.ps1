param([switch]$Remove)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$target = Join-Path $root 'data/procurement-progress-key.bin'
if ($Remove) {
    if (Test-Path -LiteralPath $target -PathType Leaf) {
        Remove-Item -LiteralPath $target
    }
    Write-Output 'Local procurement progress credential cleared.'
    return
}
$secure = Read-Host 'Enter the dedicated procurement progress key' -AsSecureString
$pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
try {
    $key = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer)
    if ($key -notmatch '^[!-~]{32,256}$') { throw 'Use 32 to 256 ASCII characters without spaces.' }
    Add-Type -AssemblyName System.Security
    $bytes = [Text.Encoding]::UTF8.GetBytes($key)
    try {
        $protected = [Security.Cryptography.ProtectedData]::Protect(
            $bytes, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser)
        [IO.File]::WriteAllBytes($target, $protected)
    } finally {
        [Array]::Clear($bytes, 0, $bytes.Length)
    }
} finally {
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer)
}
Write-Output 'Local procurement progress credential saved for the current Windows user.'
