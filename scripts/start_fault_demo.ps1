# file flow:
# shortcut launcher for the optional fault-demo window; start_live.ps1 already supplies a
# publisher window.

$runner = Join-Path $PSScriptRoot 'run_fault_demo.ps1'
Start-Process powershell.exe -ArgumentList @('-NoExit', '-File', "`"$runner`"")
