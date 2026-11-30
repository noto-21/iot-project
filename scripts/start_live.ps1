# run the pipeline in this window; ctrl+c stops its background services.
param(
    [switch]$RefreshOnly,
    [ValidateSet("api", "subscriber", "dashboard", "publisher")]
    [string]$Only
)

Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$services = if ($Only) { @($Only) } elseif ($RefreshOnly) {
    @('api', 'subscriber', 'dashboard')
} else { @('api', 'subscriber', 'dashboard', 'publisher') }

python -u -B -m scripts.live_pipeline --services $services
