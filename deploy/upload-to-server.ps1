<#
Marketing OS - deploy from this Windows PC to the server (Oracle Cloud or any Ubuntu VPS).

  First time (code + your data: database, media/designs/videos, .env):
    deploy\upload-to-server.bat first 1.2.3.4 -Domain marketing-os.duckdns.org -DuckDnsToken xxxxxxxx

  Later updates (code only; the server keeps its data):
    deploy\upload-to-server.bat update 1.2.3.4

Options: -Key <path to the SSH private key> (default: %USERPROFILE%\.ssh\oracle-marketing-os.key)
         -User <ssh user> (default: ubuntu)   -Email <for the HTTPS certificate, optional>
         -ForceData  replace a database that already exists on the server (first mode only)
#>
param(
  [Parameter(Mandatory = $true, Position = 0)][ValidateSet("first", "update")] [string]$Mode,
  [Parameter(Mandatory = $true, Position = 1)] [string]$Server,
  [string]$Key = "$env:USERPROFILE\.ssh\oracle-marketing-os.key",
  [string]$User = "ubuntu",
  [string]$Domain = "",
  [string]$DuckDnsToken = "",
  [string]$Email = "",
  [switch]$ForceData
)
$ErrorActionPreference = "Stop"

function Step($m) { Write-Host "`n==> $m" -ForegroundColor Green }
function Fail($m) { Write-Host "ERROR: $m" -ForegroundColor Red; exit 1 }

$Root = Split-Path -Parent $PSScriptRoot
foreach ($tool in "ssh", "scp", "tar", "git") {
  if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { Fail "$tool is not installed (Windows 10/11 include ssh, scp and tar; git from git-scm.com)" }
}
if (-not (Test-Path $Key)) { Fail "SSH key not found: $Key  (save the private key Oracle gave you there, or pass -Key)" }
if ($Mode -eq "first" -and -not $Domain) { Fail "-Domain is required the first time, e.g. -Domain marketing-os.duckdns.org" }

Step "Securing the SSH key file (Windows OpenSSH refuses keys other users can read)"
icacls $Key /inheritance:r /grant:r "$($env:USERNAME):R" | Out-Null

$Tmp = Join-Path $env:TEMP "mos-deploy"
New-Item -ItemType Directory -Force -Path $Tmp | Out-Null
$CodeTar = Join-Path $Tmp "mos-code.tar.gz"
$DataTar = Join-Path $Tmp "mos-data.tar.gz"
Remove-Item -Force -ErrorAction SilentlyContinue $CodeTar, $DataTar

Step "Packing the code (the last commit of the current branch)"
$dirty = git -C $Root status --porcelain --untracked-files=no
if ($dirty) { Write-Host "Note: uncommitted changes are NOT uploaded - commit them first if you need them:" -ForegroundColor Yellow; $dirty | Write-Host }
$branch = git -C $Root rev-parse --abbrev-ref HEAD
$commit = git -C $Root log -1 --format="%h %s"
Write-Host "Branch: $branch  |  $commit"
$hash = git -C $Root rev-parse --short HEAD
# VERSION lets the server report which commit it runs (/health), so an update can be confirmed
$gitVer = [version](((git --version) -replace '^git version (\d+\.\d+).*$', '$1'))
if ($gitVer -ge [version]"2.40") {
  git -C $Root archive --format=tar.gz "--add-virtual-file=VERSION:$hash" -o $CodeTar HEAD
} else {
  Write-Host "Note: git $gitVer is older than 2.40, so the server will not know its version (update git to fix)" -ForegroundColor Yellow
  git -C $Root archive --format=tar.gz -o $CodeTar HEAD
}
if ($LASTEXITCODE -ne 0) { Fail "git archive failed" }

$files = @($CodeTar)
if ($Mode -eq "first") {
  Step "Packing your data (database, media/designs/videos, settings)"
  if (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) {
    Fail "Marketing OS is still running on this PC (port 8000). Close its window first, so the database copy is complete."
  }
  $items = @(@(".env", "backend\.env", "backend\marketing.db", "backend\marketing.db-wal", "backend\var\storage") |
    Where-Object { Test-Path (Join-Path $Root $_) } | ForEach-Object { $_ -replace "\\", "/" })
  if (-not ($items -contains "backend/marketing.db")) { Fail "backend\marketing.db not found - nothing to move" }
  tar -czf $DataTar -C $Root @items
  if ($LASTEXITCODE -ne 0) { Fail "packing the data failed" }
  "{0:N1} MB of data" -f ((Get-Item $DataTar).Length / 1MB) | Write-Host
  $files += $DataTar
}

$target = "$User@$Server"
$sshOpts = @("-i", $Key, "-o", "StrictHostKeyChecking=accept-new", "-o", "ServerAliveInterval=30")

Step "Uploading to $Server"
scp @sshOpts @files "${target}:/tmp/"
if ($LASTEXITCODE -ne 0) { Fail "upload failed (check the server IP, the key, and that port 22 is open)" }

Step "Installing on the server (the first time takes 5-10 minutes)"
$installArgs = "--code /tmp/mos-code.tar.gz"
if ($Mode -eq "first") { $installArgs += " --data /tmp/mos-data.tar.gz" }
if ($Domain) { $installArgs += " --domain '$Domain'" }
if ($DuckDnsToken) { $installArgs += " --duckdns-token '$DuckDnsToken'" }
if ($Email) { $installArgs += " --email '$Email'" }
if ($ForceData) { $installArgs += " --force-data" }
$remote = "rm -rf /tmp/mos-src && mkdir -p /tmp/mos-src && tar -xzf /tmp/mos-code.tar.gz -C /tmp/mos-src deploy/install.sh && sed -i 's/\r$//' /tmp/mos-src/deploy/install.sh && " +
          "sudo bash /tmp/mos-src/deploy/install.sh $installArgs"
ssh @sshOpts -t $target $remote
$rc = $LASTEXITCODE
ssh @sshOpts $target "rm -f /tmp/mos-data.tar.gz /tmp/mos-code.tar.gz" | Out-Null
Remove-Item -Force -ErrorAction SilentlyContinue $DataTar
if ($rc -ne 0) { Fail "installation failed on the server (see the messages above)" }

if ($Mode -eq "first") {
  Step "Stopping publishing from this PC (the server publishes now - two copies would post everything twice)"
  $envFile = Join-Path $Root ".env"
  if (Test-Path $envFile) {
    $lines = @(Get-Content $envFile | Where-Object { $_ -notmatch "^\s*WORKER_ENABLED\s*=" })
    $lines += "# moved to the server $(Get-Date -Format yyyy-MM-dd): this PC must not publish or schedule"
    $lines += "WORKER_ENABLED=false"
    Set-Content -Path $envFile -Value $lines -Encoding utf8
    Write-Host "Set WORKER_ENABLED=false in this PC's .env"
  }
}
Write-Host "`nDone. Open https://$(if ($Domain) { $Domain } else { '<your domain>' })" -ForegroundColor Green
