@echo off
cd /d "%~dp0\..\.."
setlocal
set "NEXT_PUBLIC_OWL_SAME_ORIGIN=1"
call npm run build
exit /b %errorlevel%
