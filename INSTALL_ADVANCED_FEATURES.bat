@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
 echo Run START_EDWIN.bat first to create the environment.
 pause
 exit /b 1
)
echo Installing optional AES ZIP, OpenCV biometric and Whisper libraries.
echo Whisper downloads model weights later when first used.
".venv\Scripts\python.exe" -m pip uninstall -y opencv-python >nul 2>nul
".venv\Scripts\python.exe" -m pip install -r requirements-optional.txt
if errorlevel 1 (
 echo Optional installation failed. Check output and try again.
 pause
 exit /b 1
)
echo Optional dependencies installed.
pause
