Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$Host.UI.RawUI.WindowTitle = 'iot - gradual fault demo'
$env:PYTHONDONTWRITEBYTECODE = '1'
python -u -B -m scripts.simulate_faults
