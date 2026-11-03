@echo off
rem Double-click to update the live site with the latest merged code (main). Safe: backs up first, keeps all data.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0deploy\update-server.ps1" %*
pause
