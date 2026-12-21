@echo off
cd /d "%~dp0"
"%LOCALAPPDATA%\ScopeSense\venv\Scripts\python.exe" bench.py
if errorlevel 1 pause
