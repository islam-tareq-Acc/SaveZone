@echo off
setlocal
set "PYW=%LOCALAPPDATA%\SaveZone\runtime\Scripts\pythonw.exe"
if not exist "%PYW%" set "PYW=python"
"%PYW%" -B "%~dp0..\..\src\engine\native_host.py"
