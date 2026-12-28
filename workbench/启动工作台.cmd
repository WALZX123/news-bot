@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1" -Action Open
if errorlevel 1 (
    pause
    exit /b %errorlevel%
)
exit /b 0
