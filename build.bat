@echo off
setlocal
cd /d "%~dp0"
if exist "build\verified.json" del "build\verified.json"
if exist "build\verified.json" exit /b 1
set "PYTHONUTF8=1"
call test.bat || exit /b 1
.venv\Scripts\python.exe -B build_windows.py || exit /b 1
if /i "%~1"=="--no-package" exit /b 0
for /f "tokens=2 delims=:" %%C in ('chcp') do set "previousCP=%%C"
chcp 65001 >nul
echo.
echo 1. Только собрать программу
echo 2. Подготовить подписанный пакет обновления и открыть папку
echo 3. Подготовить пакет и загрузить его в черновик GitHub без публикации
echo    Для уже подписанной версии используется её сохранённый пакет.
choice /C 123 /M "Выберите действие"
set "answer=%errorlevel%"
if defined previousCP chcp %previousCP% >nul
if "%answer%"=="3" goto draft
if not "%answer%"=="2" exit /b 0
call prepare_update.bat
exit /b %errorlevel%

:draft
.venv\Scripts\python.exe -B publisher.py draft
set "result=%errorlevel%"
pause
exit /b %result%
