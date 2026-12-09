@echo off
chcp 65001 >nul
title Monitor status
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0monitoring-control.ps1" -Mode Status
echo.
pause
