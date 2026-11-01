@echo off
cd /d "%~dp0"
start "Marketing OS - tunnel" "%~dp0start_tunnel.bat"
timeout /t 2 >nul
call "%~dp0restart_server.bat"
