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

# prefer the project environment even when the user forgot to activate it.
$python = Join-Path (Get-Location) '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    Write-Host 'missing project environment. run:'
    Write-Host 'py -3.13 -m venv .venv'
    Write-Host '.\.venv\Scripts\python.exe -m pip install -r requirements.txt'
    exit 1
}
# explain missing packages before launching any background process.
& $python -B -c "import dash, dash_svg, plotly, fastapi, uvicorn, psycopg, pydantic, dotenv, httpx, numpy, pandas, sklearn, joblib, paho.mqtt.client"
if ($LASTEXITCODE -ne 0) {
    Write-Host 'install the pipeline packages first:'
    Write-Host '.\.venv\Scripts\python.exe -m pip install -r requirements.txt'
    exit 1
}
& $python -u -B -m scripts.live_pipeline --services $services
