@echo off
chcp 65001 >nul
title Marketing OS - public tunnel (Pinggy)
echo Copy the https:// link below, then run:  set_public_url.bat https://THE-LINK
echo Keep this window open. The free link expires after 60 minutes.
echo.
ssh -p 443 -R0:localhost:8000 a.pinggy.io
pause
