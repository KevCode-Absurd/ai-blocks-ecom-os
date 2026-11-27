@echo off
rem Double-click to install and set up the Meta media-buying agent (Windows). Safe to run again.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1" %*
echo.
pause
