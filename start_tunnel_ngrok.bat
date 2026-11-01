@echo off
chcp 65001 >nul
title Marketing OS - public tunnel (ngrok)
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
