# file flow:
# choose the requested services -> open separate visible project terminals -> leave
# credentials in private settings.

param(
    [switch]$RefreshOnly,
    [ValidateSet("api", "subscriber", "dashboard", "publisher")]
    [string]$Only
)

# open one visible terminal per stage; no credentials are passed in process arguments.
$runner = Join-Path $PSScriptRoot 'run_live.ps1'

# select one service, refresh the readers, or start the complete pipeline.
$services = if ($Only) {
    @($Only)
} elseif ($RefreshOnly) {
    @('api', 'subscriber', 'dashboard')
} else {
    @('api', 'subscriber', 'dashboard', 'publisher')
}

foreach ($service in $services) {
    Start-Process powershell.exe -ArgumentList @('-NoExit', '-File', "`"$runner`"", '-Service', $service)
}
Write-Host 'live dashboard: http://127.0.0.1:8053'
