@echo off
rem The older app with its own database, on port 8471. Connect Android.cmd needs this one.
cd /d "%~dp0"
"%LOCALAPPDATA%\ScopeSense\venv\Scripts\python.exe" launch.py --browser
if errorlevel 1 pause
