@echo off
setlocal
cd /d "%~dp0"
title EDWIN Desktop App
where py >nul 2>nul
if %errorlevel%==0 (
 set "PY=py -3"
) else (
 where python >nul 2>nul
 if errorlevel 1 (
  echo Python 3.11 or newer is required. Install Python from python.org, then run this file again.
  pause
  exit /b 1
 )
 set "PY=python"
)
if not exist ".venv\Scripts\python.exe" (
 echo [EDWIN] Creating local Python environment...
 %PY% -m venv ".venv"
 if errorlevel 1 goto error
)
echo [EDWIN] Checking/installing dependencies (first run needs internet)...
".venv\Scripts\python.exe" -m pip install -r requirements.txt --disable-pip-version-check -q
if errorlevel 1 goto error
echo [EDWIN] Opening the EDWIN desktop app. Keep this window open.
".venv\Scripts\python.exe" server.py --desktop
if errorlevel 1 goto error
exit /b 0
:error
echo.
echo Setup or startup failed. Check the error above.
pause
exit /b 1
