@echo off
setlocal EnableExtensions DisableDelayedExpansion
title SaveZone - Start (background)
rem Install a recorded downloader update before the engine imports yt-dlp.
if exist "%~dp0..\..\.venv\Scripts\python.exe" (
  "%~dp0..\..\.venv\Scripts\python.exe" -B "%~dp0..\..\src\engine\preflight_install.py" >> "%~dp0..\..\engine.log" 2>&1
)
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows.ps1" -Action Background
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  pause
  exit /b %RC%
)
timeout /t 4 >nul
exit /b 0
