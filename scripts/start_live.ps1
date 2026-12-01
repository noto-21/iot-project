# prepare the environment and start all services in this window.
param(
    [switch]$SetupOnly,
    [switch]$RefreshOnly,
    [switch]$RealSensor,
    [switch]$HardwareOn,
    [switch]$SimulateAll,
    [ValidateSet('ali', 'sami')]
    [string]$Laptop,
    [ValidateSet("api", "subscriber", "dashboard", "publisher")]
    [string]$Only
)

$ErrorActionPreference = 'Stop'
# one shared demo publisher avoids competing fake readings from both laptops.
if ($Laptop) {
    $RealSensor = $true
    if ($Laptop -eq 'sami') { $RefreshOnly = $true }
    if ($Only) { throw '-Laptop starts its complete profile; do not combine it with -Only.' }
}
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$python = Join-Path (Get-Location) '.venv\Scripts\python.exe'

# create the local environment automatically; python itself must already be installed.
if (-not (Test-Path -LiteralPath $python)) {
    Write-Host 'creating the project environment...'
    if (Get-Command py -ErrorAction SilentlyContinue) {
        & py -3.13 -m venv .venv
    } elseif (Get-Command python -ErrorAction SilentlyContinue) {
        & python -m venv .venv
    } else {
        throw 'install 64-bit python 3.13, then rerun this launcher.'
    }
    if ($LASTEXITCODE -ne 0) { throw 'could not create .venv; install python 3.13.' }
}
& $python -B -c "import sys; sys.exit(0 if sys.version_info[:2] == (3, 13) else 1)"
if ($LASTEXITCODE -ne 0) { throw '.venv must use python 3.13; recreate it with that version.' }

# skip installation on later starts unless requirements changed or imports are missing.
$requirements = @('requirements.txt', 'backend/requirements.txt',
    'backend/ml/requirements-runtime.txt', 'Webpage/requirements.txt')
# python is already available here; avoid optional powershell utility-module loading.
$hashRequirements = 'import hashlib, pathlib, sys; print(chr(58).join(hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest().upper() for p in sys.argv[1:]))'
$fingerprint = & $python -B -c $hashRequirements @requirements
if ($LASTEXITCODE -ne 0) { throw 'could not read the runtime requirements files.' }
$stamp = '.venv/.iot-requirements'
$installed = if (Test-Path -LiteralPath $stamp) { Get-Content -Raw $stamp } else { '' }
$imports = 'import dash, dash_svg, plotly, fastapi, uvicorn, psycopg, pydantic, dotenv, httpx, numpy, pandas, sklearn, joblib, paho.mqtt.client'
$needsInstall = $installed.Trim() -ne $fingerprint
if (-not $needsInstall) {
    & $python -B -c $imports
    $needsInstall = $LASTEXITCODE -ne 0
}
if ($needsInstall) {
    Write-Host 'installing dependencies; first setup may take a few minutes...'
    & $python -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'installation failed; review the pip error above.' }
    & $python -B -c $imports
    if ($LASTEXITCODE -ne 0) { throw 'a required package could not be imported.' }
    & $python -m pip check
    if ($LASTEXITCODE -ne 0) { throw 'installed dependencies are incompatible.' }
    Set-Content -LiteralPath $stamp -Value $fingerprint -NoNewline
}

# never overwrite private settings or invent cloud credentials.
if (-not (Test-Path -LiteralPath '.env')) {
    Copy-Item -LiteralPath '.env.example' -Destination '.env'
    throw 'created .env. fill in its private settings, then rerun this launcher.'
}
$checkSettings = @'
import os
from pathlib import Path
from dotenv import load_dotenv
load_dotenv('.env', override=False)
required = (
    'SUPABASE_READ_DATABASE_URL', 'SUPABASE_WRITE_DATABASE_URL',
    'SUPABASE_DIAGNOSTIC_DATABASE_URL', 'MQTT_HOST', 'MQTT_PORT',
    'MQTT_USERNAME', 'MQTT_PASSWORD', 'MQTT_PUBLISHER_USERNAME',
    'MQTT_PUBLISHER_PASSWORD', 'IOT_NOAH_TOKEN', 'IOT_SAMI_TOKEN', 'IOT_ADMIN_TOKEN',
)
missing = [key for key in required if not os.getenv(key, '').strip()]
if missing:
    print('fill these settings in .env: ' + ', '.join(missing))
    raise SystemExit(1)
certificate = os.getenv('MQTT_CA_CERT')
if certificate and not Path(certificate).is_file():
    print('mqtt certificate missing; check MQTT_CA_CERT in .env')
    raise SystemExit(1)
from backend.api.auth import TokenAuthenticator
TokenAuthenticator({name: os.environ['IOT_' + name.upper() + '_TOKEN'] for name in ('noah', 'sami', 'admin')})
from backend.ml.inference import load_model, model_enabled
if model_enabled():
    load_model()
print('settings and runtime dependencies ready')
'@
& $python -B -c $checkSettings
if ($LASTEXITCODE -ne 0) { throw 'configuration check failed; update .env and rerun.' }
if ($SetupOnly) { return }

if ($SimulateAll) {
    if ($HardwareOn -or $RealSensor -or $Laptop) { throw '-SimulateAll cannot be combined with hardware profiles.' }
    & $python -B -c "from scripts.pi_mode import request_mode; request_mode('simulation')"
    if ($LASTEXITCODE -ne 0) { throw 'could not request simulation mode; check mqtt permissions.' }
}

if ($HardwareOn) {
    & $python -B -m scripts.pi_mode
    if ($LASTEXITCODE -ne 0) { throw 'could not request pi hardware mode; check mqtt publishing permissions.' }
}

$services = if ($Only) { @($Only) } elseif ($RefreshOnly) {
    @('api', 'subscriber', 'dashboard')
} else { @('api', 'subscriber', 'dashboard', 'publisher') }
$extraArguments = if ($RealSensor) { @('--real-device', 'temp-sensor-001') } else { @() }
if ($SimulateAll) { $extraArguments += @('--local-living-room') }
if ($Laptop) {
    $clientId = if ($Laptop -eq 'sami') { 'ali-temperature-SamisLaptop2' } else { 'ali-temperature-Ali' }
    $extraArguments += @('--subscriber-id', $clientId)
    Write-Host "mqtt subscriber: $clientId; living room supplied by the raspberry pi"
}
& $python -u -B -m scripts.live_pipeline --services $services @extraArguments
exit $LASTEXITCODE
