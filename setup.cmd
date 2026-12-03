@echo off
rem Double-click to install and set up AI Blocks D2C OS (Windows). Safe to run again.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1" %*
echo.
pause
