@echo off
setlocal EnableExtensions DisableDelayedExpansion
title SaveZone - First run (Brave)
echo ============================================================
echo  SaveZone first run
echo ============================================================
echo.
set "PYOK="
py -3 -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)" >nul 2>&1 && set "PYOK=1"
if not defined PYOK python -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)" >nul 2>&1 && set "PYOK=1"
if not defined PYOK (
  echo Python 3.10 or newer was not found.
  echo Install 64-bit Python from https://www.python.org/downloads/
  echo and tick "Add python.exe to PATH" in the installer. Then run this file again.
  echo.
  start "" "https://www.python.org/downloads/windows/"
  pause
  exit /b 1
)
echo Python found.
echo.
echo ONE MANUAL STEP (the browser requires it, it cannot be automated):
echo   1. Brave opens on the Extensions page. Turn on "Developer mode".
echo   2. Click "Load unpacked" and choose the "extension" folder
echo      (an Explorer window is opening on it).
echo   3. Come back here. The engine setup and start run below.
echo.
set "BRAVE="
for %%P in ("%ProgramFiles%\BraveSoftware\Brave-Browser\Application\brave.exe" "%ProgramFiles(x86)%\BraveSoftware\Brave-Browser\Application\brave.exe" "%LocalAppData%\BraveSoftware\Brave-Browser\Application\brave.exe") do if exist %%P set "BRAVE=%%~P"
if defined BRAVE (
  start "" "%BRAVE%" brave://extensions
) else (
  echo Brave was not found in the usual places. Open brave://extensions yourself.
)
start "" explorer.exe "%~dp0extension"
echo.
echo First run downloads the engine libraries (internet needed, a few minutes).
echo Wait for READY, then leave this window open and refresh YouTube.
echo.
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows.ps1" -Action Start
set "RC=%ERRORLEVEL%"
echo.
pause
exit /b %RC%
