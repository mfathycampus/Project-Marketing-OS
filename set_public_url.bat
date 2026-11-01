@echo off
chcp 65001 >nul
cd /d "%~dp0"
if "%~1"=="" (
  echo Usage: set_public_url.bat https://your-tunnel-link
  pause
  exit /b 1
)
powershell -NoProfile -Command "$p='.env'; $u='%~1'; $l=[IO.File]::ReadAllLines($p); $f=$false; $o=foreach($x in $l){ if($x -match '^PUBLIC_BASE_URL='){ $f=$true; 'PUBLIC_BASE_URL='+$u } else { $x } }; if(-not $f){ $o=@($o)+('PUBLIC_BASE_URL='+$u) }; [IO.File]::WriteAllLines($p,$o,(New-Object Text.UTF8Encoding($false)))"
echo PUBLIC_BASE_URL updated. Now run restart_server.bat
pause
