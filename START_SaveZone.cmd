@echo off
setlocal EnableExtensions DisableDelayedExpansion
title SaveZone - Start (background)
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows.ps1" -Action Background
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  pause
  exit /b %RC%
)
timeout /t 4 >nul
exit /b 0
