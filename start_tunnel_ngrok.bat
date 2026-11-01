@echo off
chcp 65001 >nul
title Marketing OS - public tunnel (ngrok)
findstr /r /b /c:"APP_PASSWORD=." "%~dp0.env" "%~dp0backend\.env" >nul 2>&1
if errorlevel 1 (
  echo ERROR: APP_PASSWORD is missing. Refusing to expose Marketing OS publicly.
  echo Set APP_PASSWORD in .env or backend\.env, then run this script again.
  pause
  exit /b 1
)
where ngrok >nul 2>&1 || (
  echo ngrok is not installed. Run:  winget install ngrok.ngrok
  pause
  exit /b 1
)
echo Look for the line "Forwarding https://....ngrok-free.app" below.
echo Then run in another window:  set_public_url.bat https://THE-LINK   and then restart_server.bat
echo Keep this window open.
echo.
ngrok http 8000
pause
