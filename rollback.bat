@echo off
setlocal
cd /d "%~dp0"
.venv\Scripts\python.exe -B publisher.py rollback
set "result=%errorlevel%"
pause
exit /b %result%
