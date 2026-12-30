@echo off
setlocal
cd /d "%~dp0"
.venv\Scripts\python.exe -B publisher.py prepare --open
set "result=%errorlevel%"
pause
exit /b %result%
