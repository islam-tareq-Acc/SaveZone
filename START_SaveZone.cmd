@echo off
setlocal EnableExtensions DisableDelayedExpansion
title SaveZone - Start
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows.ps1" -Action Start
set "RC=%ERRORLEVEL%"
echo.
pause
exit /b %RC%
