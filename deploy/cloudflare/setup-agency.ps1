# AI Blocks D2C OS - 1-Click Deploy to Your Own Cloudflare (Windows PowerShell)
# Run from deploy/cloudflare/:  powershell -ExecutionPolicy Bypass -File .\setup-agency.ps1
# Sets up a private Cloudflare Worker + Container + R2 bucket with zero dependency on useaiblocks.com.

$ErrorActionPreference = "Stop"

function New-RandomSecret([int]$Bytes = 36) {
  $buf = New-Object byte[] $Bytes
  [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($buf)
  return [Convert]::ToBase64String($buf).TrimEnd("=").Replace("+", "-").Replace("/", "_")
}

Write-Host ""
Write-Host "=== AI Blocks D2C OS - Bring Your Own Cloudflare Setup ===" -ForegroundColor Cyan
Write-Host "Everything runs inside YOUR Cloudflare account (~`$5-`$7/mo)." -ForegroundColor Gray
Write-Host ""

# 1. Check prerequisites
if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
  throw "Node.js 20+ is required. Install from https://nodejs.org and re-run."
}
$dockerBin = $env:WRANGLER_DOCKER_BIN
if (-not $dockerBin) {
  $candidates = @(
    "C:\Users\$env:USERNAME\AppData\Local\Programs\DockerDesktop\resources\bin\docker.exe",
    "C:\Program Files\Docker\Docker\resources\bin\docker.exe"
  )
  foreach ($c in $candidates) {
    if (Test-Path $c) { $dockerBin = $c; break }
  }
}
if ($dockerBin) {
  $env:WRANGLER_DOCKER_BIN = $dockerBin
  Write-Host "[ok] Docker CLI: $dockerBin" -ForegroundColor Green
} else {
  Write-Host "[warn] Docker Desktop not found in default paths. Make sure Docker is running before deploy." -ForegroundColor Yellow
}

# 2. Install Wrangler deps
if (-not (Test-Path ".\node_modules")) {
  Write-Host "Installing Cloudflare Wrangler..." -ForegroundColor Cyan
  npm.cmd install
}

# 3. Sign in to Cloudflare
Write-Host "Checking Cloudflare login..." -ForegroundColor Cyan
npx.cmd wrangler whoami
if ($LASTEXITCODE -ne 0) {
  npx.cmd wrangler login
}

# 4. Gather agency settings
$workerName = Read-Host "Worker name (default: agency-d2c-os)"
if (-not $workerName) { $workerName = "agency-d2c-os" }

$bucketName = Read-Host "Private R2 bucket name (default: $workerName-warehouse)"
if (-not $bucketName) { $bucketName = "$workerName-warehouse" }

$publicOrigin = Read-Host "Public URL (e.g. https://os.youragency.com or leave blank for workers.dev)"
$embedOrigins = Read-Host "Website domains allowed to embed in iframe (optional, comma-separated, e.g. https://portal.youragency.com)"
$defaultBrand = Read-Host "First brand slug (default: my-brand)"
if (-not $defaultBrand) { $defaultBrand = "my-brand" }

$consolePass = Read-Host "Owner console password (min 12 chars; leave blank to auto-generate)"
if (-not $consolePass) {
  $consolePass = New-RandomSecret 18
  Write-Host "[generated] Save this Owner Password safely: $consolePass" -ForegroundColor Yellow
}

$r2AccessKey = Read-Host "Cloudflare R2 S3 Access Key ID (from R2 -> Manage R2 API Tokens)"
$r2SecretKey = Read-Host "Cloudflare R2 S3 Secret Access Key"
$cfAccountId = Read-Host "Cloudflare Account ID (32-char hex from dashboard sidebar)"

# 5. Create R2 bucket (ignore if already exists)
Write-Host "Ensuring R2 bucket '$bucketName' exists..." -ForegroundColor Cyan
npx.cmd wrangler r2 bucket create $bucketName 2>$null | Out-Null

# 6. Patch wrangler.jsonc for this agency's worker name & bucket
$wranglerPath = Join-Path $PSScriptRoot "wrangler.jsonc"
$cfg = Get-Content $wranglerPath -Raw
$cfg = [regex]::Replace($cfg, '"name"\s*:\s*"[^"]+"', "`"name`": `"$workerName`"", 1)
$cfg = [regex]::Replace($cfg, '"AIB_R2_BUCKET"\s*:\s*"[^"]+"', "`"AIB_R2_BUCKET`": `"$bucketName`"")
$cfg = [regex]::Replace($cfg, '"bucket_name"\s*:\s*"[^"]+"', "`"bucket_name`": `"$bucketName`"")
if ($publicOrigin -and $publicOrigin -match '^https://([^/]+)$') {
  $hostOnly = $Matches[1]
  if ($hostOnly -notlike "*.workers.dev") {
    $cfg = [regex]::Replace($cfg, '"pattern"\s*:\s*"[^"]+"', "`"pattern`": `"$hostOnly`"")
  }
}
Set-Content -Path $wranglerPath -Value $cfg -Encoding UTF8

# 7. Auto-generate encrypted OAuth vault key + cron secret and upload Wrangler secrets
$vaultKey = New-RandomSecret 36
$cronSecret = New-RandomSecret 36

function Set-WranglerSecret([string]$Name, [string]$Value) {
  if (-not $Value) { return }
  $Value | npx.cmd wrangler secret put $Name | Out-Null
  if ($LASTEXITCODE -ne 0) { throw "Failed to set Wrangler secret $Name" }
  Write-Host "[secret] $Name set" -ForegroundColor Green
}

Set-WranglerSecret "AIB_VAULT_KEY" $vaultKey
Set-WranglerSecret "AIB_CRON_SECRET" $cronSecret
Set-WranglerSecret "AIB_CONSOLE_PASSWORD_JSON" (@{ owner = $consolePass } | ConvertTo-Json -Compress)
Set-WranglerSecret "AIB_DEFAULT_BRAND" $defaultBrand
Set-WranglerSecret "AIB_CLOUD_BRANDS" $defaultBrand
if ($publicOrigin) { Set-WranglerSecret "AIB_PUBLIC_ORIGIN" $publicOrigin }
if ($embedOrigins) { Set-WranglerSecret "AIB_EMBED_ORIGINS" $embedOrigins }
if ($r2AccessKey) { Set-WranglerSecret "AIB_R2_ACCESS_KEY_ID" $r2AccessKey }
if ($r2SecretKey) { Set-WranglerSecret "AIB_R2_SECRET_ACCESS_KEY" $r2SecretKey }
if ($cfAccountId) { Set-WranglerSecret "CLOUDFLARE_ACCOUNT_ID" $cfAccountId }

# 8. Deploy Worker + Container
Write-Host ""
Write-Host "Deploying Cloudflare Worker + Container..." -ForegroundColor Cyan
npx.cmd wrangler deploy --containers-rollout=immediate
if ($LASTEXITCODE -ne 0) { throw "Wrangler deploy failed. Make sure Docker Desktop is running." }

Write-Host ""
Write-Host "=== Done! Your private D2C OS is live ===" -ForegroundColor Green
if ($publicOrigin) {
  Write-Host "Open:  $publicOrigin" -ForegroundColor Cyan
  Write-Host "OAuth: $publicOrigin/oauth/mcp-client.json" -ForegroundColor Gray
}
Write-Host "Next step: Open Settings -> Connections and click Sign in on Meta Ads, Shopify, and Google Ads." -ForegroundColor White
