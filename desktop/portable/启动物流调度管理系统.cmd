@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Launch.ps1" %*
if errorlevel 1 (
  echo.
  echo Logistics Dispatch failed to start. Extract the entire archive and try again.
  pause
)
endlocal
