@echo off
chcp 65001 >nul
title Resume all three monitors
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0monitoring-control.ps1" -Mode Resume
echo.
pause
