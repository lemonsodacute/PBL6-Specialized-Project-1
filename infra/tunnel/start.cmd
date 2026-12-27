@echo off
cd /d "%~dp0"
"..\..\backend\.venv\Scripts\python.exe" -B local_control.py start
if errorlevel 1 pause
