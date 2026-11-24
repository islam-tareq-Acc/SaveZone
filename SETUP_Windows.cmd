@echo off
setlocal EnableExtensions DisableDelayedExpansion
title SaveZone - Setup
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows.ps1" -Action Setup
set "RC=%ERRORLEVEL%"
echo.
pause
exit /b %RC%
