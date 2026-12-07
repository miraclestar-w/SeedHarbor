@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
if exist ".venv\Scripts\python.exe" goto run
where py >nul 2>&1
if errorlevel 1 (
  python -m venv .venv
) else (
  py -3 -m venv .venv
)
if errorlevel 1 goto failed
:run
".venv\Scripts\python.exe" scripts\bootstrap.py
if errorlevel 1 goto failed
exit /b 0
:failed
echo SeedHarbor could not start. Install Python 3.11 or newer and check the error above.
pause
exit /b 1
