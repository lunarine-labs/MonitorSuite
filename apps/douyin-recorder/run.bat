@echo off
set "PYTHONPATH=%~dp0"
"%~dp0.runtime\Scripts\python.exe" "%~dp0main.py" %*
