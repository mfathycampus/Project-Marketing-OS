@echo off
chcp 65001 >nul
title Marketing OS - public tunnel (Pinggy)
findstr /r /b /c:"APP_PASSWORD=." "%~dp0.env" "%~dp0backend\.env" >nul 2>&1
if errorlevel 1 (
  echo ERROR: APP_PASSWORD is missing. Refusing to expose Marketing OS publicly.
  echo Set APP_PASSWORD in .env or backend\.env, then run this script again.
  pause
  exit /b 1
)
echo Copy the https:// link below, then run:  set_public_url.bat https://THE-LINK
echo Keep this window open. The free link expires after 60 minutes.
echo.
ssh -p 443 -R0:localhost:8000 a.pinggy.io
pause
