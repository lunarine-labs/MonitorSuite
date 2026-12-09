@echo off
setlocal

set "SCRIPT=%~dp0bili_dynamic_watch.py"
set "WATCHDOG=%~dp0watchdog.py"
set "PYTHON=%~dp0.runtime\Scripts\python.exe"
set "PYTHONW=%~dp0.runtime\Scripts\pythonw.exe"

if not exist "%PYTHON%" (
    echo [ERROR] Project runtime not found: %PYTHON%
    echo Restore the .runtime directory before starting the monitor.
    exit /b 1
)

if "%1"=="--watchdog" (
    start "" "%PYTHONW%" "%WATCHDOG%" %2 %3 %4 %5 %6 %7 %8 %9
) else if "%1"=="--console" (
    "%PYTHON%" "%SCRIPT%" %2 %3 %4 %5 %6 %7 %8 %9
) else (
    start "" "%PYTHONW%" "%SCRIPT%" %*
)
