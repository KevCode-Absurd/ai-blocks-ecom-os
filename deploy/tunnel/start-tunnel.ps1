# Open AI Blocks D2C OS from your phone or share it with your team, while it keeps running on this computer.
#
#   powershell -ExecutionPolicy Bypass -File deploy\tunnel\start-tunnel.ps1                 # quick tunnel, to try it
#   powershell -ExecutionPolicy Bypass -File deploy\tunnel\start-tunnel.ps1 -Named aib-d2c  # your named tunnel (config.yml)
#
# What it does, in order:
#   1. checks that the active brand has a console password, and asks you to set one if not (agency installs: every
#      brand needs its own, because whoever opens the link signs in to the brand that is active);
#   2. starts the console on 127.0.0.1 (this computer only) if it is not already running;
#   3. runs cloudflared, which carries the https link to the console. Nothing listens on your network.
# Close this window (or press Ctrl+C) to stop the tunnel. The console keeps running until you close its window.
param([string]$Named = "", [int]$Port = 8767)
$ErrorActionPreference = "Stop"
$Pack = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location -LiteralPath $Pack
$env:PYTHONIOENCODING = "utf-8"

$py = Join-Path $Pack ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
  Write-Host "Not installed yet. Double-click setup.cmd first, then run this again." -ForegroundColor Yellow
  exit 1
}

# 1. Which brands, which one is active, and which have a console password.
$brandsJson = & $py -c "import json; from core.pack.agency import Agency; a = Agency(); ids = [b for b in a.ids() if (a.clients / b).is_dir()]; print(json.dumps({'active': a.active() or (ids[0] if ids else ''), 'ids': ids}))"
$brands = $brandsJson | ConvertFrom-Json
if (-not $brands.active) {
  Write-Host "No brand yet. Run setup.cmd (or python -m core.pack setup) first." -ForegroundColor Yellow
  exit 1
}

function Test-BrandPassword($b) {
  $s = & $py -m core.console.access password "clients/$b" --status | ConvertFrom-Json
  return [bool]$s.set
}

function Set-BrandPassword($b) {
  Write-Host ""
  Write-Host "Set the console password for $b. People who open the link sign in with it. Use 10 or more characters, and keep it out of chat and email."
  & $py -m core.console.access password "clients/$b"
  return ($LASTEXITCODE -eq 0)
}

Write-Host "Active brand: $($brands.active)"
if (-not (Test-BrandPassword $brands.active)) {
  if (-not (Set-BrandPassword $brands.active)) { Write-Host "No password set, so no tunnel. Run this again when ready." -ForegroundColor Yellow; exit 1 }
}
$missing = @($brands.ids | Where-Object { $_ -ne $brands.active -and -not (Test-BrandPassword $_) })
if ($missing.Count -gt 0) {
  Write-Host ""
  Write-Host "These brands have no console password yet: $($missing -join ', ')" -ForegroundColor Yellow
  Write-Host "If someone switches the console to one of them, people on the link cannot sign in until it has one."
  foreach ($b in $missing) {
    $ans = Read-Host "Set a password for $b now? (y/N)"
    if ($ans -match "^[yY]") { [void](Set-BrandPassword $b) }
  }
}

# 2. The console, on this computer only.
function Test-Console {
  $c = New-Object System.Net.Sockets.TcpClient
  try { $c.Connect("127.0.0.1", $Port); return $true } catch { return $false } finally { $c.Close() }
}
if (Test-Console) {
  Write-Host "The console is already running on http://127.0.0.1:$Port"
} else {
  Write-Host "Starting the console on http://127.0.0.1:$Port (this computer only) in its own window..."
  Start-Process -FilePath $py -ArgumentList @("-m", "core.console", "--host", "127.0.0.1", "--port", "$Port") -WorkingDirectory $Pack -WindowStyle Minimized
  $ok = $false
  for ($i = 0; $i -lt 30; $i++) { Start-Sleep -Seconds 1; if (Test-Console) { $ok = $true; break } }
  if (-not $ok) { Write-Host "The console did not start. Run open-console.cmd to see why." -ForegroundColor Red; exit 1 }
}

# 3. The tunnel.
if (-not (Get-Command cloudflared -ErrorAction SilentlyContinue)) {
  Write-Host ""
  Write-Host "cloudflared is not installed. Install it, open a new window, and run this again:" -ForegroundColor Yellow
  Write-Host "  winget install --id Cloudflare.cloudflared"
  Write-Host "  (or download it from https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/)"
  exit 1
}
Write-Host ""
if ($Named) {
  $cfg = Join-Path $PSScriptRoot "config.yml"
  if (-not (Test-Path $cfg)) {
    Write-Host "No deploy\tunnel\config.yml yet. Copy config.yml.example to config.yml and fill it in (see deploy\tunnel\README.md)." -ForegroundColor Yellow
    exit 1
  }
  Write-Host "Running your named tunnel '$Named'. Its address is the hostname in config.yml. Ctrl+C stops it."
  & cloudflared tunnel --config $cfg run $Named
} else {
  Write-Host "Starting a quick tunnel. Look below for a line with https://....trycloudflare.com: that is your link."
  Write-Host "The link changes every time. For a fixed address with Cloudflare Access in front, use a named tunnel."
  Write-Host "Ctrl+C stops it."
  & cloudflared tunnel --url "http://127.0.0.1:$Port"
}
