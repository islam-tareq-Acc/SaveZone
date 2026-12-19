@echo off
setlocal EnableExtensions DisableDelayedExpansion
title SaveZone - Optional: start with Windows
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows.ps1" -Action Install
set "RC=%ERRORLEVEL%"
echo.
pause
exit /b %RC%
