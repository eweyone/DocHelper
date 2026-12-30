@echo off
setlocal
cd /d "%~dp0"
.venv\Scripts\python.exe -B publisher.py setup
set "result=%errorlevel%"
pause
exit /b %result%
