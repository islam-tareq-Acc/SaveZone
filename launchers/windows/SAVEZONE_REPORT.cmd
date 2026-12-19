@echo off
setlocal EnableExtensions DisableDelayedExpansion
title SaveZone - Read-only report
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0SaveZone_Report.ps1"
echo.
pause
