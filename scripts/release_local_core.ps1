#requires -Version 7.0

param(
    [switch]$EnableEvidenceMutation
)

$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$containerName = 'operations-intelligence-core'
$head = (& git -C $repoRoot rev-parse HEAD).Trim()
$remote = (& git -C $repoRoot rev-parse origin/main).Trim()
$changes = & git -C $repoRoot status --porcelain
if ($LASTEXITCODE -ne 0 -or $head -ne $remote -or $changes) {
    throw 'Release requires a clean local main matching origin/main.'
}

$inspection = & docker inspect --type container $containerName | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or @($inspection).Count -ne 1) {
    throw 'The existing private core container is unavailable.'
}
$current = @($inspection)[0]
$binding = @($current.HostConfig.PortBindings.'8000/tcp')
$runtime = @($current.Mounts | Where-Object { $_.Destination -eq '/app/runtime' -and $_.Type -eq 'volume' })
if ($binding.Count -ne 1 -or $binding[0].HostIp -ne '127.0.0.1' -or $binding[0].HostPort -ne '8800' -or
    $runtime.Count -ne 1 -or $runtime[0].Name -ne 'operations-intelligence-runtime' -or
    $current.HostConfig.NetworkMode -ne 'bridge' -or $current.HostConfig.RestartPolicy.Name -ne 'unless-stopped') {
    throw 'The current container differs from the audited private pilot; refusing an automatic recreation.'
}

$originalEnv = @{}
try {
$envNames = @()
foreach ($entry in $current.Config.Env) {
    $separator = $entry.IndexOf('=')
    if ($separator -lt 1) { throw 'Container environment contains a malformed entry.' }
    $name = $entry.Substring(0, $separator)
    if ($name -notmatch '^(OPERATIONS_BRAIN_|MCP_)' -and $name -notin @('WTO_API_KEY', 'SEC_USER_AGENT')) {
        continue
    }
    $originalEnv[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
    [Environment]::SetEnvironmentVariable($name, $entry.Substring($separator + 1), 'Process')
    $envNames += $name
}
if ($EnableEvidenceMutation) {
    if (-not $originalEnv.ContainsKey('OPERATIONS_BRAIN_EVIDENCE_MUTATION_ENABLED')) {
        $originalEnv['OPERATIONS_BRAIN_EVIDENCE_MUTATION_ENABLED'] = [Environment]::GetEnvironmentVariable('OPERATIONS_BRAIN_EVIDENCE_MUTATION_ENABLED', 'Process')
    }
    [Environment]::SetEnvironmentVariable('OPERATIONS_BRAIN_EVIDENCE_MUTATION_ENABLED', 'true', 'Process')
    if ($envNames -notcontains 'OPERATIONS_BRAIN_EVIDENCE_MUTATION_ENABLED') {
        $envNames += 'OPERATIONS_BRAIN_EVIDENCE_MUTATION_ENABLED'
    }
}

$image = 'operations-intelligence-core:' + $head.Substring(0, 12)
& docker build --tag $image $repoRoot
if ($LASTEXITCODE -ne 0) { throw 'Docker image build failed; the live core was not touched.' }

$suffix = Get-Date -Format 'yyyyMMdd-HHmmss'
$backupRoot = Join-Path $repoRoot 'work/release-backups'
New-Item -ItemType Directory -Path $backupRoot -Force | Out-Null
$backupName = 'pre-' + $head.Substring(0, 12) + '-' + $suffix + '-' + [guid]::NewGuid().ToString('N').Substring(0, 8)
$backupPath = Join-Path $backupRoot $backupName
New-Item -ItemType Directory -Path $backupPath | Out-Null
$backupPath = (Resolve-Path -LiteralPath $backupPath).Path
& docker run --rm --network none --read-only `
    --mount 'type=volume,source=operations-intelligence-runtime,target=/app/runtime,readonly' `
    --mount "type=bind,source=$backupPath,target=/backup" `
    --entrypoint python $image -B -m operations_brain.runtime_backup `
    --runtime /app/runtime --output /backup --release-tag $head
if ($LASTEXITCODE -ne 0) { throw 'Public evidence backup failed; the live core was not touched.' }
$manifestPath = Join-Path $backupPath 'manifest.json'
if (-not (Test-Path -LiteralPath $manifestPath)) { throw 'Backup manifest is missing; the live core was not touched.' }
$manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
if ($manifest.release_tag -ne $head) { throw 'Backup release tag does not match the commit; the live core was not touched.' }
$requiredBackupFiles = @('global_evidence.sqlite3')
if (Test-Path -LiteralPath (Join-Path $backupPath 'public_evidence_graph.json')) {
    $requiredBackupFiles += 'public_evidence_graph.json'
}
foreach ($fileName in $requiredBackupFiles) {
    $filePath = Join-Path $backupPath $fileName
    $entry = $manifest.files.PSObject.Properties[$fileName]
    if (-not (Test-Path -LiteralPath $filePath) -or -not $entry) {
        throw "Backup file or digest missing: $fileName; the live core was not touched."
    }
    $actualHash = (Get-FileHash -LiteralPath $filePath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actualHash -ne $entry.Value.sha256) {
        throw "Backup digest mismatch: $fileName; the live core was not touched."
    }
}

$previousName = "$containerName-previous-$suffix"
$failedName = "$containerName-failed-$suffix"
$stopped = $false
$renamed = $false
try {
    & docker stop $containerName | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not stop the previous core.' }
    $stopped = $true
    & docker rename $containerName $previousName
    if ($LASTEXITCODE -ne 0) { throw 'Could not preserve the previous core container.' }
    $renamed = $true

    $runArgs = @('run', '-d', '--name', $containerName, '--restart', 'unless-stopped',
        '-p', '127.0.0.1:8800:8000', '-v', 'operations-intelligence-runtime:/app/runtime')
    foreach ($name in $envNames) { $runArgs += @('-e', $name) }
    $runArgs += $image
    & docker @runArgs | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'The replacement core failed to start.' }

    $ready = $false
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        try {
            $response = Invoke-WebRequest -Uri 'http://127.0.0.1:8800/mcp' -Method Get -SkipHttpErrorCheck -TimeoutSec 2
            if ($response.StatusCode -eq 401) { $ready = $true; break }
        } catch { }
        Start-Sleep -Seconds 1
    }
    if (-not $ready) { throw 'The replacement core did not become ready on loopback.' }
    & python (Join-Path $repoRoot 'scripts/smoke_running_core.py')
    if ($LASTEXITCODE -ne 0) { throw 'The signed-role smoke test failed.' }
    Write-Output "Released $image; previous container retained as $previousName; pre-migration backup: $backupPath"
} catch {
    $releaseError = $_
    if ($renamed) {
        & docker stop $containerName 2>$null | Out-Null
        & docker rename $containerName $failedName 2>$null | Out-Null
        & docker rename $previousName $containerName | Out-Null
        & docker start $containerName | Out-Null
        Write-Warning "Release rolled back; failed container retained as $failedName"
    } elseif ($stopped) {
        & docker start $containerName | Out-Null
    }
    throw $releaseError
}
} finally {
    foreach ($name in $originalEnv.Keys) {
        [Environment]::SetEnvironmentVariable($name, $originalEnv[$name], 'Process')
    }
}
