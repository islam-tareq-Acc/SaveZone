@echo off
setlocal EnableExtensions
title SaveZone
if /I "%~1"=="" goto START
if /I "%~1"=="--install" goto INSTALL
if /I "%~1"=="--uninstall" goto UNINSTALL
if /I "%~1"=="--doctor" goto DOCTOR
if /I "%~1"=="--silent" goto BACKGROUND
if /I "%~1"=="--help" goto HELP
if /I "%~1"=="-h" goto HELP
echo Unknown option: %~1
goto HELP

:START
set "ACTION=Start"
goto RUN
:INSTALL
set "ACTION=Install"
goto RUN
:UNINSTALL
set "ACTION=Uninstall"
goto RUN
:DOCTOR
set "ACTION=Doctor"
goto RUN
:BACKGROUND
set "ACTION=Background"
goto RUN

:RUN
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows.ps1" -Action %ACTION%
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" pause
exit /b %RC%

:HELP
echo Usage: start_audio_engine.bat [--install ^| --uninstall ^| --doctor ^| --silent]
echo For normal use run START_SaveZone.cmd.
pause
exit /b 0
