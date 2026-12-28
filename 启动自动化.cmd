@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0automation.ps1" -Action Start -Mode Full
if errorlevel 1 (
    pause
    exit /b %errorlevel%
)
exit /b 0
