@echo off
setlocal EnableExtensions DisableDelayedExpansion
title SaveZone - Stop
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows.ps1" -Action Stop
set "RC=%ERRORLEVEL%"
echo.
pause
exit /b %RC%
