@echo off
setlocal
title Install Auto Monitor

echo ========================================
echo   CyberPower background query setup
echo   (every 2 hours + start on logon)
echo ========================================
echo.

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install_auto_task.ps1"
if errorlevel 1 (
    echo.
    echo [FAIL] Setup did not complete. Run as Administrator if it keeps failing.
)

echo.
pause
