@echo off
setlocal EnableExtensions DisableDelayedExpansion
title SaveZone - Start (visible window, for troubleshooting)
echo This runs the engine in THIS window. Closing the window stops it.
echo For normal use run START_SaveZone.cmd or FIRST_RUN_Brave.cmd instead.
echo.
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows.ps1" -Action Start
set "RC=%ERRORLEVEL%"
echo.
pause
exit /b %RC%
