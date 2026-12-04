param(
    [Parameter(Mandatory = $true)] [string] $ConfigHome,
    [Parameter(Mandatory = $true)] [string] $TunnelId
)

$ErrorActionPreference = 'Stop'
$gatewayDir = Join-Path (Split-Path -Parent $PSScriptRoot) 'cloudflare\gateway'
$wrangler = Join-Path $gatewayDir 'node_modules\.bin\wrangler.cmd'
$resolvedConfig = (Resolve-Path -LiteralPath $ConfigHome).Path

if (-not (Test-Path -LiteralPath $wrangler -PathType Leaf)) {
    throw 'Wrangler is not installed in cloudflare/gateway. Run npm ci there first.'
}
if ($TunnelId -notmatch '^[0-9a-fA-F-]{36}$') {
    throw 'TunnelId must be a Cloudflare tunnel UUID.'
}

$env:XDG_CONFIG_HOME = $resolvedConfig
Set-Location -LiteralPath $gatewayDir
& $wrangler tunnel run $TunnelId
exit $LASTEXITCODE
