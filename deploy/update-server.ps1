<#
Marketing OS - one-click server update. Double-click UPDATE-SERVER.bat in the project folder.

  1. checks nothing local would be lost
  2. switches to main and takes the latest merged code from GitHub
  3. uploads it to the server (backup first, data untouched) and restarts it
  4. confirms the server now runs exactly that version, then opens the site
#>
param([string]$Server = "", [string]$Site = "https://marketing-os.duckdns.org")
$ErrorActionPreference = "Stop"
function Step($m) { Write-Host "`n==> $m" -ForegroundColor Green }
function Fail($m) { Write-Host "`nERROR: $m" -ForegroundColor Red; exit 1 }

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
if (-not $Server) {
  $cfg = Join-Path $PSScriptRoot "server.txt"   # optional: put another server IP in deploy\server.txt
  $Server = if (Test-Path $cfg) { (Get-Content $cfg -TotalCount 1).Trim() } else { "150.230.243.208" }
}
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Fail "git is not installed (git-scm.com)" }

Step "1/4 Checking for local changes"
$dirty = git status --porcelain --untracked-files=no
if ($dirty) {
  $dirty | Write-Host
  Fail "There are local changes (above). They were NOT touched. Commit or undo them, then run this again."
}

Step "2/4 Getting the latest code (main) from GitHub"
git fetch origin main
if ($LASTEXITCODE -ne 0) { Fail "could not reach GitHub (internet / login?)" }
$branch = git rev-parse --abbrev-ref HEAD
if ($branch -ne "main") {
  Write-Host "Switching from '$branch' to 'main'"
  git checkout main
  if ($LASTEXITCODE -ne 0) { Fail "could not switch to main" }
}
git merge --ff-only origin/main
if ($LASTEXITCODE -ne 0) { Fail "your local main differs from GitHub's main; nothing was changed. Ask for help." }
$hash = git rev-parse --short HEAD
Write-Host ("Version to deploy: " + (git log -1 --format="%h  %s  (%cr)"))

Step "3/4 Uploading to the server $Server"
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "upload-to-server.ps1") update $Server
if ($LASTEXITCODE -ne 0) { Fail "the upload failed (see the messages above)" }

Step "4/4 Checking that the site runs the new version"
$ok = $false
for ($i = 0; $i -lt 30 -and -not $ok; $i++) {
  try {
    $h = Invoke-RestMethod -Uri "$Site/health" -TimeoutSec 10
    if ($h.version -eq $hash) { $ok = $true; break }
  } catch { }
  Start-Sleep -Seconds 3
}
if (-not $ok) {
  $running = if ($h) { $h.version } else { "no answer" }
  Fail "the site still reports version '$running' (expected $hash). Check: ssh ... sudo journalctl -u marketing-os -n 50"
}
try {
  $ready = Invoke-RestMethod -Uri "$Site/health/ready" -TimeoutSec 10
  Write-Host ("Workers: " + $ready.status)
} catch { Write-Host "Workers: not ready yet (check $Site/health/ready in a minute)" -ForegroundColor Yellow }

Write-Host "`nDONE: the site now runs version $hash" -ForegroundColor Green
Start-Process $Site
