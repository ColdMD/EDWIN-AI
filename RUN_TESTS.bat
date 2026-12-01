@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
 echo Run START_EDWIN.bat first.
 pause
 exit /b 1
)
".venv\Scripts\python.exe" -m pip install pytest -q
".venv\Scripts\python.exe" -m pytest -v tests\test_backend.py tests\test_advanced.py
if errorlevel 1 (
 pause
 exit /b 1
)
".venv\Scripts\python.exe" tests\browser_smoke.py
pause
