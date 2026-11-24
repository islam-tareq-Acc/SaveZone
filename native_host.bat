@echo off
setlocal
set "PYW=%LOCALAPPDATA%\SaveZone\runtime\Scripts\python.exe"
if not exist "%PYW%" set "PYW=python"
"%PYW%" -B "%~dp0native_host.py"
