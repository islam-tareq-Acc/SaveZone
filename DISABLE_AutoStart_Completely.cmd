@echo off
setlocal EnableExtensions DisableDelayedExpansion
title SaveZone - Turn off all automatic starting
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows.ps1" -Action DisableAll
set "RC=%ERRORLEVEL%"
echo.
pause
exit /b %RC%
