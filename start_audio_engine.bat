@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "ACTION=Start"
set "NOSYNC="
if "%~1"=="--help" goto HELP
if "%~1"=="-h" goto HELP
if "%~1"=="--install" set "ACTION=Install"
if "%~1"=="--uninstall" set "ACTION=Uninstall"
if "%~1"=="--doctor" set "ACTION=Doctor"
if "%~1"=="--stop" set "ACTION=Stop"
if "%~1"=="--no-sync" set "NOSYNC=-NoSetup"
if "%~1"=="--bootstrap-uv" set "ACTION=Setup"
if "%~1"=="--silent" goto LEGACY_SILENT
if not "%~2"=="" goto BADARGS
if "%~1"=="" goto RUN
if "%~1"=="--install" goto RUN
if "%~1"=="--uninstall" goto RUN
if "%~1"=="--doctor" goto RUN
if "%~1"=="--stop" goto RUN
if "%~1"=="--no-sync" goto RUN
if "%~1"=="--bootstrap-uv" goto RUN
goto BADARGS
:RUN
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows.ps1" -Action %ACTION% %NOSYNC%
set "RC=%ERRORLEVEL%"
echo.
pause
exit /b %RC%
:LEGACY_SILENT
rem Compatibility for an old startup shortcut. Stays minimized, not a detached job.
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows.ps1" -Action Start -NoSetup -Service
exit /b %ERRORLEVEL%
:BADARGS
echo Invalid option. Use --help. This launcher accepts one option at a time.
exit /b 1
:HELP
echo SaveZone for Windows
 echo Default: start engine. No uv installation is needed.
echo --install       Start at Windows sign-in ^(minimized, current user^)
echo --uninstall     Disable start at sign-in; keep files and downloads
echo --doctor        Check local setup and engine status
echo --stop          Stop only this launcher's engine
echo --no-sync       Start using an existing runtime without setup
echo --bootstrap-uv  Legacy alias for setup; uv is no longer required
echo Double-click SETUP_Windows.cmd for first setup.
exit /b 0
