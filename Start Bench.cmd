@echo off
title ScopeSense, new version
cd /d "%~dp0"
"%LOCALAPPDATA%\ScopeSense\venv\Scripts\python.exe" bench.py
echo.
echo ScopeSense is closed. If you did not close it yourself, send tmp\start.log
pause
