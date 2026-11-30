# file flow:
# enter the project root -> acquire one service mutex -> run that service -> release the
# mutex on exit.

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

# a second launch must not create another publisher or subscriber for the same service.
if (-not $mutex.WaitOne(0)) {
    Write-Host "$Service is already running";
    return
}
# the switch is the only place that selects which long-running command to start.
try {
    switch ($Service) {
        'api' {
            python -u -B -m uvicorn backend.api.routes:app --host 127.0.0.1 --port 8060 2>&1 | Tee-Object -FilePath .runtime/api.log
        }
        'subscriber' {
            python -u -B -m backend.ingestion.subscriber 2>&1 | Tee-Object -FilePath .runtime/subscriber.log
        }
        'publisher' {
            python -u -B data_source.py 2>&1 | Tee-Object -FilePath .runtime/publisher.log
        }
        'dashboard' {
            python -u -B -m Webpage.dashboard 2>&1 | Tee-Object -FilePath .runtime/dashboard.log
        }
    }
} finally {
    # release ownership when the service exits, including after ctrl+c.
    $mutex.ReleaseMutex();
    $mutex.Dispose()
}
