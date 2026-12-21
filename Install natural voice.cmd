@echo off
cd /d "%~dp0"
echo This downloads about 100 MB, once.
pause
"%LOCALAPPDATA%\ScopeSense\venv\Scripts\python.exe" tools\install_voice.py
pause
