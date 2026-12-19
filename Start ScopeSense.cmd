@echo off
cd /d "%~dp0"
"%LOCALAPPDATA%\ScopeSense\venv\Scripts\python.exe" launch.py --browser
if errorlevel 1 pause
