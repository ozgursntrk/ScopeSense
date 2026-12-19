@echo off
setlocal
set "ADB=%LOCALAPPDATA%\ScopeSense\android\platform-tools\adb.exe"
"%ADB%" devices
"%ADB%" reverse tcp:8471 tcp:8471
if errorlevel 1 (
  echo Check the USB connection and authorize debugging on the phone.
) else (
  echo Open ScopeSense on the phone and use http://127.0.0.1:8471
)
pause
