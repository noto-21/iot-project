# file flow:
# optional shortcut to the same demo publisher; it is not a separate ingestion
# implementation.

Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$Host.UI.RawUI.WindowTitle = 'iot - gradual fault demo'
$env:PYTHONDONTWRITEBYTECODE = '1'
python -u -B -m scripts.simulate_faults
