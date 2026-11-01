@echo off
chcp 65001 >nul
title Marketing OS - server
cd /d "%~dp0"

echo [1/3] Clearing stale PUBLIC_BASE_URL and killing this project's python + port-8000 owners...
set "PUBLIC_BASE_URL="
powershell -NoProfile -Command "$ErrorActionPreference='SilentlyContinue'; 1..6 | ForEach-Object { Get-Process python,pythonw | Where-Object { $_.Path -like '*project-marketing-os*' } | ForEach-Object { Write-Host ('kill project python ' + $_.Id); Stop-Process -Id $_.Id -Force }; Get-NetTCPConnection -LocalPort 8000 -State Listen | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object { Write-Host ('kill port owner ' + $_); Stop-Process -Id $_ -Force }; Start-Sleep -Milliseconds 600 }"

echo [2/3] Confirming port 8000 is free...
powershell -NoProfile -Command "if (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) { Write-Host 'PORT STILL IN USE - run this file as Administrator' } else { Write-Host 'PORT FREE' }"

echo [3/3] Starting Marketing OS (no reload) on http://localhost:8000 ...
cd backend
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000
) else (
  python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
)
echo.
echo Server stopped. Press a key to close.
pause >nul
