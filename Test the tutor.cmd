@echo off
cd /d "%~dp0"
"%LOCALAPPDATA%\ScopeSense\venv\Scripts\python.exe" tools\test_brain.py
pause
