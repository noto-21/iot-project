@echo off
rem start the laptop services; the raspberry pi publishes living room separately.
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start_live.ps1" -RealSensor -HardwareOn
set "pipeline_exit=%errorlevel%"
if not "%pipeline_exit%"=="0" pause
exit /b %pipeline_exit%
