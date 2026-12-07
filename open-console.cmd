@echo off
rem Double-click to open AI Blocks D2C OS for the active brand (Windows). Close this window to stop it.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Not installed yet. Double-click setup.cmd first.
  pause
  exit /b 1
)
set PYTHONIOENCODING=utf-8
start /b "" powershell -NoProfile -WindowStyle Hidden -Command "for($i=0;$i -lt 40;$i++){try{$r=Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8767/healthz -TimeoutSec 1;if($r.StatusCode -eq 200){Start-Process http://127.0.0.1:8767;break}}catch{}Start-Sleep -Milliseconds 300}"
".venv\Scripts\python.exe" -m core.console %*
pause
