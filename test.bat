@echo off
setlocal
cd /d "%~dp0"
set "PYTHONPATH=src"
set "PYTHONUTF8=1"
.venv\Scripts\python.exe -B -m unittest discover -s tests -v
exit /b %errorlevel%
