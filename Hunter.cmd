@echo off
setlocal
where wsl.exe >nul 2>&1 || goto :setup
wsl.exe -d Ubuntu --exec true >nul 2>&1 || goto :setup
wsl.exe -d Ubuntu --cd "%~dp0." bash Hunter.command
if errorlevel 1 pause
exit /b
:setup
echo Huong dan: https://github.com/www-donghanhcungban-org/X-Agents/blob/main/HUONG-DAN-HUNTER.md
echo Hunter can Ubuntu tren WSL 2. Mo PowerShell voi quyen quan tri va chay:
echo wsl --install -d Ubuntu
echo Sau khi thiet lap Ubuntu, mo lai Hunter.cmd.
pause
exit /b 1
