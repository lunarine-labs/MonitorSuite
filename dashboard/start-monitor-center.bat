@echo off
setlocal
REM One entrypoint for the complete local center. Existing monitor tasks and
REM disabled legacy tasks are never registered or edited by this launcher.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-center.ps1" -Mode dev
