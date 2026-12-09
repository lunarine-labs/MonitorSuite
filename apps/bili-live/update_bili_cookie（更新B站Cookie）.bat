@echo off
chcp 65001 >nul
cd /d "%~dp0"
"%~dp0..\bili-dynamic\.runtime\Scripts\python.exe" "update_bili_cookie（更新B站Cookie）.py"
echo.
pause
