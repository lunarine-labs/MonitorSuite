@echo off
setlocal EnableExtensions EnableDelayedExpansion
set "PYTHONW=%~dp0.runtime\Scripts\pythonw.exe"
set "SCRIPT=%~dp0bili_live_monitor.py"
set "CONFIG=%~dp0config.json"

if not exist "%PYTHONW%" (
    echo Project runtime not found: %PYTHONW%
    exit /b 1
)
if not exist "%SCRIPT%" (
    echo Script not found: %SCRIPT%
    exit /b 1
)
if not exist "%CONFIG%" (
    echo Config not found: %CONFIG%
    exit /b 1
)

REM Prefer the managed on-demand task so Task Scheduler owns the real process.
schtasks.exe /Run /TN "\BiliLiveMonitor_MonitorSuiteCommunity" >nul 2>nul
if not errorlevel 1 exit /b 0

REM Fallback for machines where the managed task has not been registered.
start "" "%PYTHONW%" "%SCRIPT%" --config "%CONFIG%"
