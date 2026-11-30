$runner = Join-Path $PSScriptRoot 'run_fault_demo.ps1'
Start-Process powershell.exe -ArgumentList @('-NoExit', '-File', "`"$runner`"")
