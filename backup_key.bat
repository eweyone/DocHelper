@echo off
setlocal
cd /d "%~dp0"
.venv\Scripts\python.exe -B publisher.py backup
set "result=%errorlevel%"
pause
exit /b %result%
