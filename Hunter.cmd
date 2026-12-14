@echo off
setlocal
wsl.exe --cd "%~dp0." bash Hunter.command
if errorlevel 1 pause
