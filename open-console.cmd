@echo off
rem Double-click to open AI Blocks D2C OS for the active brand (Windows). Close this window to stop it.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Not installed yet. Double-click setup.cmd first.
  pause
  exit /b 1
)
set PYTHONIOENCODING=utf-8
start "" "http://127.0.0.1:8767"
".venv\Scripts\python.exe" -m core.console %*
pause
