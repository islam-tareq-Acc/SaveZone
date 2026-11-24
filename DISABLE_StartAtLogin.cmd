@echo off
setlocal EnableExtensions DisableDelayedExpansion
title SaveZone - Uninstall
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows.ps1" -Action Uninstall
set "RC=%ERRORLEVEL%"
echo.
pause
exit /b %RC%
