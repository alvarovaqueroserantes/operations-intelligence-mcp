[CmdletBinding()]
param(
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
$expectedAccountId = '50967ceaa27626e345233ea952b140a1'
$expectedEmail = 'user-bd214d@example.com'
$repoRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$workspaceRoot = [System.IO.Path]::GetFullPath((Join-Path $repoRoot '..\..'))
$wrangler = Join-Path $repoRoot 'cloudflare\gateway\node_modules\.bin\wrangler.cmd'
$configPath = Join-Path $repoRoot 'cloudflare\site\wrangler.jsonc'
$siteIndex = Join-Path $repoRoot 'site\index.html'

if (-not (Test-Path -LiteralPath $wrangler -PathType Leaf)) {
    throw 'Wrangler is not installed. Run npm ci in cloudflare/gateway first.'
}
if (-not (Test-Path -LiteralPath $configPath -PathType Leaf)) {
    throw 'The isolated static-site deployment configuration is missing.'
}
if (-not (Test-Path -LiteralPath $siteIndex -PathType Leaf)) {
    throw 'The landing source site/index.html is missing.'
}

# This ignored profile keeps the approved Gmail account separate from any other
# Wrangler login on this machine. Do not fall back to the default profile.
$env:XDG_CONFIG_HOME = Join-Path $workspaceRoot 'work\wrangler-gmail-config'
$identity = (& $wrangler whoami 2>&1 | Out-String)
if ($LASTEXITCODE -ne 0) {
    throw 'Wrangler could not verify the isolated Cloudflare login. Authenticate that profile first.'
}
$emailMatches = $identity.Contains($expectedEmail)
$accountMatches = $identity.Contains($expectedAccountId)
if (-not $emailMatches -or -not $accountMatches) {
    throw "Refusing to deploy: approved-account checks failed (email match: $emailMatches; account ID match: $accountMatches)."
}

$wranglerArgs = @('deploy', '--config', $configPath)
if ($DryRun) {
    $wranglerArgs += '--dry-run'
}
& $wrangler @wranglerArgs
if ($LASTEXITCODE -ne 0) {
    throw 'Cloudflare did not accept the landing deployment.'
}
