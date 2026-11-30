param([switch]$RefreshOnly, [ValidateSet("api", "subscriber", "dashboard", "publisher")][string]$Only)

# open one visible terminal per stage; no credentials are passed in process arguments.
$runner = Join-Path $PSScriptRoot 'run_live.ps1'
$services = if ($Only) { @($Only) } elseif ($RefreshOnly) { @('api', 'subscriber', 'dashboard') } else { @('api', 'subscriber', 'dashboard', 'publisher') }
foreach ($service in $services) {
    Start-Process powershell.exe -ArgumentList @('-NoExit', '-File', "`"$runner`"", '-Service', $service)
}
Write-Host 'live dashboard: http://127.0.0.1:8053'
