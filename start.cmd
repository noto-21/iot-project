@echo off
rem start the laptop services; the raspberry pi publishes living room separately.
setlocal
cd /d "%~dp0"
set "source_mode=-RealSensor -HardwareOn"
if /I "%~1"=="sim" set "source_mode=-SimulateAll"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start_live.ps1" %source_mode%
set "pipeline_exit=%errorlevel%"
if not "%pipeline_exit%"=="0" pause
exit /b %pipeline_exit%
