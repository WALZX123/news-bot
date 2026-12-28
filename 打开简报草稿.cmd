@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0workbench\start.ps1" -Action Open -Page drafts
if errorlevel 1 (
    pause
    exit /b %errorlevel%
)
exit /b 0
