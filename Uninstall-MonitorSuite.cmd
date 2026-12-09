@echo off
setlocal
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows\MonitorSuite.ps1" -Mode Uninstall %*
set "result=%errorlevel%"
if not "%result%"=="0" echo MonitorSuite exited with error %result%.
pause
exit /b %result%
