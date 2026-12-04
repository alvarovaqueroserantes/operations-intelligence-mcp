#requires -Version 7.0

$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$logDirectory = Join-Path $repoRoot 'work'
New-Item -ItemType Directory -Path $logDirectory -Force | Out-Null
$logPath = Join-Path $logDirectory 'public-refresh-audit.jsonl'
$stamp = (Get-Date).ToUniversalTime().ToString('o')
$summary = [ordered]@{ at = $stamp; job = 'public_registry_refresh'; status = 'not_started' }

try {
    $running = & docker inspect --type container --format '{{.State.Running}}' operations-intelligence-core 2>$null
    if ($LASTEXITCODE -ne 0 -or $running -ne 'true') {
        throw 'Private core is not running; no public source was queried.'
    }
    $output = & docker exec operations-intelligence-core python -m operations_brain.public_refresh `
        --plan /app/data/public_refresh_plan.json --apply --max-queries 1 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw 'Public refresh exited unsuccessfully; inspect the local core before retrying.'
    }
    $result = $output | Out-String | ConvertFrom-Json
    if ($result.data_boundary -ne 'public_evidence_only' -or $result.graph_promotion -ne 'never_automatic') {
        throw 'Public refresh returned an unexpected safety boundary.'
    }
    $summary.status = 'completed'
    $summary.queries_executed = [int]$result.queries_executed
    $summary.results = @($result.results | ForEach-Object {
        [ordered]@{ query_id = $_.query_id; status = $_.status; candidates_staged = $_.candidates_staged }
    })
} catch {
    $summary.status = 'failed_or_unavailable'
    $summary.error_type = $_.Exception.GetType().Name
    $summary.at = (Get-Date).ToUniversalTime().ToString('o')
} finally {
    Add-Content -LiteralPath $logPath -Value ($summary | ConvertTo-Json -Compress -Depth 5) -Encoding utf8
}

if ($summary.status -ne 'completed') { exit 1 }
Write-Output ($summary | ConvertTo-Json -Compress -Depth 5)
