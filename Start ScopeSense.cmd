@echo off
title ScopeSense
cd /d "%~dp0"
"%LOCALAPPDATA%\ScopeSense\venv\Scripts\python.exe" bench.py
echo.
echo ScopeSense is closed. If you did not close it yourself, look into tmp\start.log
pause
