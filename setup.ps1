# One-click setup of AI Blocks D2C OS for Windows. Double-click setup.cmd (it runs this), or run:  powershell -ExecutionPolicy Bypass -File setup.ps1
# It makes a private Python environment in .venv, installs the app, checks it, then asks who you are and sets up
# your first brand. Run it again any time: it skips what is already done. It never asks for or prints a key.
param([switch]$SkipTests, [switch]$NoConsole, [Parameter(ValueFromRemainingArguments = $true)] $SetupArgs)
$ErrorActionPreference = "Continue"   # pip and pytest print warnings on stderr; each step checks its exit code instead
Set-Location -LiteralPath $PSScriptRoot
$env:PYTHONIOENCODING = "utf-8"

function Say($t) { Write-Host ""; Write-Host "== $t" -ForegroundColor White }
Write-Host "AI Blocks D2C OS setup" -ForegroundColor White

Say "1/5  Python"
# Python 3.11 first: the Windows desktop app (AI Blocks D2C OS.exe) is built on 3.11 and uses this .venv for its jobs
# only when the versions match. Newer Pythons still work for the console and the command line.
$py = $null
foreach ($c in @(@("py", "-3.11"), @("python"), @("python3"))) {
  try {
    $v = & $c[0] $c[1..9] -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
    if ($LASTEXITCODE -eq 0 -and "$v" -eq "3.11") { $py = $c; break }
  } catch {}
}
if (-not $py) {
  foreach ($c in @(@("py", "-3.13"), @("py", "-3.12"), @("python"), @("python3"))) {
    try {
      $v = & $c[0] $c[1..9] -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
      if ($LASTEXITCODE -eq 0 -and [version]$v -ge [version]"3.11") { $py = $c; break }
    } catch {}
  }
  if ($py) {
    Write-Host "Python 3.11 was not found, so setup uses Python $v. The console and the commands work, but the desktop app" -ForegroundColor Yellow
    Write-Host "(AI Blocks D2C OS.exe) is built on 3.11, and with $v its jobs run without some packages. If you will use the" -ForegroundColor Yellow
    Write-Host "desktop app: install Python 3.11 from https://www.python.org/downloads/, delete the .venv folder, run setup again." -ForegroundColor Yellow
  }
}
if (-not $py) {
  Write-Host "Python 3.11 is not installed. Get it from https://www.python.org/downloads/ (tick 'Add python.exe to PATH'), then run setup again." -ForegroundColor Yellow
  exit 1
}
Write-Host "using $($py -join ' ') ($v)"
if ((Test-Path ".venv\pyvenv.cfg") -and -not (Select-String -LiteralPath ".venv\pyvenv.cfg" -Pattern "^version\s*=\s*$([regex]::Escape("$v"))\." -Quiet)) {
  Write-Host "Note: the .venv folder was made with another Python version. To match the desktop app, delete .venv and run setup again." -ForegroundColor Yellow
}

Say "2/5  Private environment (.venv)"
if (-not (Test-Path ".venv\Scripts\python.exe")) { & $py[0] $py[1..9] -m venv .venv }
$vpy = (Resolve-Path ".venv\Scripts\python.exe").Path
& $vpy -m pip install --quiet --disable-pip-version-check --upgrade pip
& $vpy -m pip install --quiet -e ".[dev,agent]"
if ($LASTEXITCODE -ne 0) { Write-Host "Install failed. Read the lines above, fix, and run setup again." -ForegroundColor Red; exit 1 }
Write-Host "installed"

Say "3/5  Checking the install"
if ($SkipTests) { Write-Host "skipped (-SkipTests)" }
else {
  & $vpy -m pytest core/test -q -x -p no:cacheprovider
  if ($LASTEXITCODE -ne 0) { Write-Host "A check failed. Send the lines above to whoever gave you this pack." -ForegroundColor Red; exit 1 }
}

Say "4/5  Claude Code (the AI runs on your Claude plan)"
if (Get-Command claude -ErrorAction SilentlyContinue) { Write-Host "found. If it is not signed in yet, run 'claude' once and sign in." }
else { Write-Host "not found. Install it from https://claude.com/claude-code and sign in to your Claude plan. Everything else works without it; questions, reviews and writing need it." -ForegroundColor Yellow }

Say "5/5  Your business"
& $vpy -m core.pack setup @SetupArgs
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

if (-not $NoConsole) {
  $open = Read-Host "`nOpen the console now? (Y/n)"
  if ($open -notmatch "^[nN]") {
    Start-Process "http://127.0.0.1:8767"
    Write-Host "AI Blocks D2C OS is running at http://127.0.0.1:8767. Close this window to stop it. Next time, double-click open-console.cmd."
    & $vpy -m core.console
  }
}
