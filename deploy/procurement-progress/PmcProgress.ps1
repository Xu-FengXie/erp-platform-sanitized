function Invoke-PmcProgressApi {
    param([hashtable]$Request, $Stream, [string]$Path, $Config, [string]$StatePath)
    if ($Path -ne '/api/integrations/demo/progress') { return $false }
    if ($Request.Method -ne 'GET') {
        Send-Text $Stream 405 'Method Not Allowed' '{"ok":false}' 'application/json; charset=utf-8'
        return $true
    }
    if ($Config.pmcProgressEnabled -isnot [bool] -or -not $Config.pmcProgressEnabled) {
        Send-Text $Stream 503 'Service Unavailable' '{"ok":false}' 'application/json; charset=utf-8'
        return $true
    }
    if (-not (Test-PmcImportKey ([string]$Request.Headers['x-demo-progress-key']) ([string]$Config.demoProgressKeySha256))) {
        Send-Text $Stream 401 'Unauthorized' '{"ok":false}' 'application/json; charset=utf-8'
        return $true
    }
    try {
        $state = Read-PmcState $StatePath
        $fields = @('uid', 'pmcSourceTrace', 'code', 'oa', 'pr', 'project', 'qty', 'status', 'agreedDate', 'expectedDate', 'warning', 'po', 'contract', 'supplier')
        $rows = @(Get-EffectiveRecords $state | Select-Object -Property $fields)
        $body = @{ ok = $true; records = $rows } | ConvertTo-Json -Depth 5 -Compress
        Send-Text $Stream 200 'OK' $body 'application/json; charset=utf-8' @{ 'Cache-Control' = 'no-store' }
    } catch {
        Send-Text $Stream 503 'Service Unavailable' '{"ok":false}' 'application/json; charset=utf-8'
    }
    return $true
}
