param(
    [ValidateSet('api', 'subscriber', 'publisher', 'dashboard')]
    [string]$Service
)

# each window starts from the project root and keeps its own visible output.
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$Host.UI.RawUI.WindowTitle = "iot - $Service"
$env:PYTHONDONTWRITEBYTECODE = '1'
New-Item -ItemType Directory -Force -Path .runtime | Out-Null
Write-Host "starting $Service - press ctrl+c to stop"
$mutex = New-Object System.Threading.Mutex($false, "Local\iot-project-$Service")
if (-not $mutex.WaitOne(0)) { Write-Host "$Service is already running"; return }
try {
switch ($Service) {
    'api' { python -u -B -m uvicorn backend.api.routes:app --host 127.0.0.1 --port 8060 2>&1 | Tee-Object -FilePath .runtime/api.log }
    'subscriber' { python -u -B -m backend.ingestion.subscriber 2>&1 | Tee-Object -FilePath .runtime/subscriber.log }
    'publisher' { python -u -B data_source.py 2>&1 | Tee-Object -FilePath .runtime/publisher.log }
    'dashboard' { python -u -B -m Webpage.dashboard 2>&1 | Tee-Object -FilePath .runtime/dashboard.log }
}

} finally { $mutex.ReleaseMutex(); $mutex.Dispose() }
