@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
 echo Run START_EDWIN.bat at least once first.
 pause
 exit /b 1
)
echo Installing isolated Chromium browser for EDWIN browser automation...
".venv\Scripts\python.exe" -m playwright install chromium
if errorlevel 1 (echo Installation failed. & pause & exit /b 1)
echo Done. Browser automation is now available. & pause
