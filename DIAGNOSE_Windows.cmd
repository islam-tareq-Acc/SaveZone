@echo off
setlocal EnableExtensions DisableDelayedExpansion
title SaveZone - Doctor
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows.ps1" -Action Doctor
set "RC=%ERRORLEVEL%"
echo.
pause
exit /b %RC%
