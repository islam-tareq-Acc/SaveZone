@echo off
setlocal EnableExtensions DisableDelayedExpansion
title SaveZone - First run (Brave)
echo ============================================================
echo  SaveZone first run
echo ============================================================
echo.
set "PYOK="
py -3 -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)" >nul 2>&1 && set "PYOK=1"
rem Two plain lines: cmd applies "&&" outside an "if", so the one-line form
rem could set PYOK even when python is missing. No labels, no parentheses.
if not defined PYOK python -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)" >nul 2>&1
if not defined PYOK if not errorlevel 1 set "PYOK=1"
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
echo Building the extension folder...
py -3 -B "%~dp0..\..\tools\build_extension.py" >nul 2>&1
if not exist "%~dp0..\..\dist\extension\manifest.json" python -B "%~dp0..\..\tools\build_extension.py"
if not exist "%~dp0..\..\dist\extension\manifest.json" (
  echo Could not build the extension folder. Run SETUP_Windows.cmd and read the error.
  pause
  exit /b 1
)
echo ONE MANUAL STEP (the browser requires it, it cannot be automated):
echo   1. Brave opens on the Extensions page. Turn on "Developer mode".
echo   2. Click "Load unpacked" and choose the "dist\extension" folder two levels up
echo      (an Explorer window is opening on it).
echo   3. Come back to this window. The engine setup runs below.
echo.
set "BRAVE="
for %%P in ("%ProgramFiles%\BraveSoftware\Brave-Browser\Application\brave.exe" "%ProgramFiles(x86)%\BraveSoftware\Brave-Browser\Application\brave.exe" "%LocalAppData%\BraveSoftware\Brave-Browser\Application\brave.exe") do if exist %%P set "BRAVE=%%~P"
if defined BRAVE (
  start "" "%BRAVE%" brave://extensions
) else (
  echo Brave was not found in the usual places. Open brave://extensions yourself.
)
start "" explorer.exe "%~dp0..\..\dist\extension"
echo.
echo First run downloads the engine libraries (internet needed, a few minutes).
echo This window is only needed once. When it says DONE you can close it:
echo the engine then runs in the background with no window. It does NOT start
echo with Windows. The browser extension starts it when it is needed.
echo.
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows.ps1" -Action Setup
if errorlevel 1 goto failed
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows.ps1" -Action RegisterHost
if errorlevel 1 goto failed
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows.ps1" -Action Background
if errorlevel 1 goto failed
echo.
echo ============================================================
echo  DONE. The engine is running in the background (no window).
echo  After you load the extension, refresh YouTube. You can close this window.
echo  Stop the engine any time with STOP_SaveZone.cmd.
echo ============================================================
pause
exit /b 0
:failed
echo.
echo Something failed. Read the message above. You can run this file again.
echo If it keeps failing, send a screenshot of this window.
pause
exit /b 1
